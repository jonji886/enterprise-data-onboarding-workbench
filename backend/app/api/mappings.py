from __future__ import annotations

import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Query
from sqlalchemy import select

from app.api import serializers
from app.api.deps import Ctx, CurrentUser, DbContext, EngineerUser
from app.core.errors import ApiError
from app.models import FieldMapping, MigrationProject, SchemaTemplate, TargetSchema, User
from app.schemas import MappingDecision, MappingTemplateCreate, MappingUpdate, SuggestMappingsRequest
from app.services import audit, mapping as mapping_service

router = APIRouter(tags=["mapping"])


def _mapping(db, mapping_id: uuid.UUID, tenant_id: uuid.UUID) -> FieldMapping:
    record = db.scalar(
        select(FieldMapping).where(FieldMapping.id == mapping_id, FieldMapping.tenant_id == tenant_id)
    )
    if not record:
        raise ApiError("NOT_FOUND", "映射不存在", 404)
    return record


@router.get("/projects/{project_id}/mappings")
def list_mappings(
    project_id: uuid.UUID,
    user: CurrentUser,
    db: DbContext,
    target_schema_id: uuid.UUID | None = Query(default=None),
    source_schema_id: uuid.UUID | None = Query(default=None),
):
    stmt = select(FieldMapping).where(FieldMapping.project_id == project_id, FieldMapping.tenant_id == user.tenant_id)
    if target_schema_id:
        stmt = stmt.where(FieldMapping.target_schema_id == target_schema_id)
    if source_schema_id:
        stmt = stmt.where(FieldMapping.source_schema_id == source_schema_id)
    rows = db.scalars(stmt.order_by(FieldMapping.target_field, FieldMapping.source_field)).all()
    return {"items": [serializers.mapping(m) for m in rows], "total": len(rows)}


@router.post("/mappings/suggest")
def suggest(payload: SuggestMappingsRequest, user: EngineerUser, db: DbContext, ctx: Ctx):
    result = mapping_service.suggest_mappings(
        db,
        source_schema_id=uuid.UUID(payload.source_schema_id),
        target_schema_id=uuid.UUID(payload.target_schema_id),
        tenant_id=user.tenant_id,
        use_ai=payload.use_ai,
        business_context=payload.business_context,
        user=user,
        ip=ctx.ip,
        request_id=ctx.request_id,
    )
    db.commit()
    return {
        "ai_status": result["ai_status"],
        "ai_error": result["ai_error"],
        "ai_fields": result["ai_fields"],
        "mappings": [serializers.mapping(m) for m in result["mappings"]],
    }


@router.patch("/mappings/{mapping_id}")
def update_mapping(mapping_id: uuid.UUID, payload: MappingUpdate, user: EngineerUser, db: DbContext, ctx: Ctx):
    record = _mapping(db, mapping_id, user.tenant_id)
    if record.status == "APPROVED" and payload.status == "APPROVED":
        return serializers.mapping(record)
    changes = payload.model_dump(exclude_none=True)
    if changes.get("status") == "APPROVED":
        mapping_service.assert_target_uniqueness(db, [record])
    if "target_field" in changes:
        target = db.get(TargetSchema, record.target_schema_id)
        if target and changes["target_field"] not in {f["name"] for f in target.fields}:
            raise ApiError("VALIDATION_FAILED", "目标字段不存在", 422)
    for key, value in changes.items():
        if key in ("target_field", "source_field"):
            setattr(record, key, value)
        elif key == "status":
            record.status = value
            record.reviewed_by = user.id
            record.reviewed_at = datetime.now(timezone.utc)
            record.version += 1
        elif key == "review_note":
            record.review_note = value
    audit.log(
        db,
        tenant_id=user.tenant_id,
        project_id=record.project_id,
        action="mapping.updated",
        entity_type="field_mapping",
        entity_id=str(record.id),
        actor=user,
        detail={"changes": changes, "target_field": record.target_field, "source_field": record.source_field},
        ip=ctx.ip,
        request_id=ctx.request_id,
    )
    db.commit()
    return serializers.mapping(record)


@router.post("/mappings/decisions")
def decide(payload: MappingDecision, user: EngineerUser, db: DbContext, ctx: Ctx):
    if len(payload.ids) > 500:
        raise ApiError("VALIDATION_FAILED", "单次最多处理 500 条", 422)
    records = [_mapping(db, uuid.UUID(raw_id), user.tenant_id) for raw_id in payload.ids]
    if payload.status == "APPROVED":
        mapping_service.assert_target_uniqueness(db, records)
    updated = []
    for record in records:
        record.status = payload.status
        record.reviewed_by = user.id
        record.reviewed_at = datetime.now(timezone.utc)
        record.review_note = payload.note[:500]
        record.version += 1
        updated.append(record)
    audit.log(
        db,
        tenant_id=user.tenant_id,
        project_id=updated[0].project_id if updated else None,
        action=f"mapping.{payload.status.lower()}",
        entity_type="field_mapping",
        entity_id=payload.ids[0] if payload.ids else None,
        actor=user,
        detail={"count": len(updated), "note": payload.note, "ids": payload.ids[:50]},
        ip=ctx.ip,
        request_id=ctx.request_id,
    )
    db.commit()
    return {"updated": len(updated), "items": [serializers.mapping(m) for m in updated]}


@router.get("/mappings/coverage")
def coverage(
    user: CurrentUser,
    db: DbContext,
    source_schema_id: uuid.UUID = Query(...),
    target_schema_id: uuid.UUID = Query(...),
):
    return mapping_service.coverage(db, source_schema_id, target_schema_id, user.tenant_id)


@router.post("/projects/{project_id}/mapping-templates", status_code=201)
def save_template(project_id: uuid.UUID, payload: MappingTemplateCreate, user: EngineerUser, db: DbContext, ctx: Ctx):
    project = db.scalar(
        select(MigrationProject).where(MigrationProject.id == project_id, MigrationProject.tenant_id == user.tenant_id)
    )
    if not project:
        raise ApiError("NOT_FOUND", "项目不存在", 404)
    rows = db.scalars(
        select(FieldMapping).where(
            FieldMapping.project_id == project_id,
            FieldMapping.source_schema_id == uuid.UUID(payload.source_schema_id),
            FieldMapping.target_schema_id == uuid.UUID(payload.target_schema_id),
            FieldMapping.status == "APPROVED",
        )
    ).all()
    if not rows:
        raise ApiError("VALIDATION_FAILED", "没有已审批映射可保存", 422)
    template = SchemaTemplate(
        tenant_id=user.tenant_id,
        project_id=project_id,
        name=payload.name,
        target_schema_id=uuid.UUID(payload.target_schema_id),
        mappings=[
            {"source_field": m.source_field, "target_field": m.target_field, "method": m.method}
            for m in rows
        ],
        version=int(
            db.scalar(
                select(SchemaTemplate.version)
                .where(SchemaTemplate.project_id == project_id, SchemaTemplate.name == payload.name)
                .order_by(SchemaTemplate.version.desc())
                .limit(1)
            )
            or 0
        )
        + 1,
    )
    db.add(template)
    audit.log(
        db,
        tenant_id=user.tenant_id,
        project_id=project_id,
        action="mapping_template.saved",
        entity_type="schema_template",
        entity_id=str(template.id),
        actor=user,
        detail={"name": payload.name, "mappings": len(rows)},
        ip=ctx.ip,
        request_id=ctx.request_id,
    )
    db.commit()
    return {"id": str(template.id), "name": template.name, "version": template.version, "mappings": len(rows)}


@router.get("/projects/{project_id}/mapping-templates")
def list_templates(project_id: uuid.UUID, user: CurrentUser, db: DbContext):
    rows = db.scalars(
        select(SchemaTemplate)
        .where(SchemaTemplate.project_id == project_id, SchemaTemplate.tenant_id == user.tenant_id)
        .order_by(SchemaTemplate.created_at.desc())
    ).all()
    return {
        "items": [
            {
                "id": str(t.id),
                "name": t.name,
                "version": t.version,
                "target_schema_id": str(t.target_schema_id),
                "mappings": len(t.mappings),
                "created_at": serializers.dt(t.created_at),
            }
            for t in rows
        ]
    }


@router.post("/projects/{project_id}/mapping-templates/{template_id}/apply")
def apply_template(
    project_id: uuid.UUID,
    template_id: uuid.UUID,
    source_schema_id: uuid.UUID,
    user: EngineerUser,
    db: DbContext,
    ctx: Ctx,
):
    template = db.scalar(
        select(SchemaTemplate).where(
            SchemaTemplate.id == template_id,
            SchemaTemplate.project_id == project_id,
            SchemaTemplate.tenant_id == user.tenant_id,
        )
    )
    if not template:
        raise ApiError("NOT_FOUND", "映射模板不存在", 404)
    target = db.get(TargetSchema, template.target_schema_id)
    created = 0
    for item in template.mappings:
        exists = db.scalar(
            select(FieldMapping).where(
                FieldMapping.source_schema_id == source_schema_id,
                FieldMapping.target_schema_id == template.target_schema_id,
                FieldMapping.target_field == item["target_field"],
            )
        )
        if exists:
            continue
        db.add(
            FieldMapping(
                tenant_id=user.tenant_id,
                project_id=project_id,
                source_schema_id=source_schema_id,
                target_schema_id=template.target_schema_id,
                source_field=item["source_field"],
                target_field=item["target_field"],
                status="SUGGESTED",
                method="TEMPLATE",
                confidence=1,
                reason=f"来自映射模板 {template.name} v{template.version}",
            )
        )
        created += 1
    audit.log(
        db,
        tenant_id=user.tenant_id,
        project_id=project_id,
        action="mapping_template.applied",
        entity_type="schema_template",
        entity_id=str(template.id),
        actor=user,
        detail={"created": created, "source_schema_id": str(source_schema_id)},
        ip=ctx.ip,
        request_id=ctx.request_id,
    )
    db.commit()
    return {"created": created, "target": target.name if target else None}
