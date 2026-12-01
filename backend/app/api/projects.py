from __future__ import annotations

import uuid

from fastapi import APIRouter, Response
from sqlalchemy import func, select

from app.adapters import get_spec, list_templates
from app.api import serializers
from app.api.deps import AdminUser, Ctx, CurrentUser, DbContext, EngineerUser
from app.core.errors import ApiError
from app.models import (
    FieldMapping,
    MigrationBatch,
    MigrationProject,
    SourceFile,
    SourceSchema,
    TargetSchema,
    TransformationRule,
    ValidationRule,
)
from app.schemas import ProjectCreate, ProjectUpdate, TargetSchemaCreate
from app.services import audit

router = APIRouter(tags=["projects"])


def get_project(db, project_id: uuid.UUID, tenant_id: uuid.UUID, *, active: bool = False) -> MigrationProject:
    project = db.scalar(
        select(MigrationProject).where(MigrationProject.id == project_id, MigrationProject.tenant_id == tenant_id)
    )
    if not project:
        raise ApiError("NOT_FOUND", "项目不存在", 404)
    if active and project.status == "ARCHIVED":
        raise ApiError("PROJECT_ARCHIVED", "项目已归档，禁止继续变更数据", 409)
    return project


@router.get("/industry-templates")
def industry_templates(user: CurrentUser):
    return {"items": list_templates()}


@router.get("/projects")
def list_projects(user: CurrentUser, db: DbContext, response: Response):
    rows = db.scalars(
        select(MigrationProject)
        .where(MigrationProject.tenant_id == user.tenant_id)
        .order_by(MigrationProject.created_at.desc())
    ).all()
    items = []
    for p in rows:
        items.append(
            {
                **serializers.project(p),
                "files": int(
                    db.scalar(select(func.count(SourceFile.id)).where(SourceFile.project_id == p.id)) or 0
                ),
                "batches": int(
                    db.scalar(select(func.count(MigrationBatch.id)).where(MigrationBatch.project_id == p.id)) or 0
                ),
                "migrated": int(
                    db.scalar(
                        select(func.coalesce(func.sum(MigrationBatch.succeeded + MigrationBatch.updated), 0)).where(
                            MigrationBatch.project_id == p.id,
                            MigrationBatch.status.in_(("COMPLETED", "PARTIAL_SUCCESS")),
                        )
                    )
                    or 0
                ),
            }
        )
    response.headers["X-Total-Count"] = str(len(items))
    return {"items": items, "total": len(items)}


@router.post("/projects", status_code=201)
def create_project(payload: ProjectCreate, user: EngineerUser, db: DbContext, ctx: Ctx):
    project = MigrationProject(
        tenant_id=user.tenant_id,
        name=payload.name,
        description=payload.description,
        industry=payload.industry,
        source_system=payload.source_system,
        target_system=payload.target_system,
        business_context=payload.business_context,
        created_by=user.id,
    )
    db.add(project)
    db.flush()
    audit.log(
        db,
        tenant_id=user.tenant_id,
        project_id=project.id,
        action="project.created",
        entity_type="migration_project",
        entity_id=str(project.id),
        actor=user,
        detail={"name": project.name, "industry": project.industry},
        ip=ctx.ip,
        request_id=ctx.request_id,
    )
    db.commit()
    return serializers.project(project)


@router.get("/projects/{project_id}")
def project_detail(project_id: uuid.UUID, user: CurrentUser, db: DbContext):
    project = get_project(db, project_id, user.tenant_id)
    files = db.scalars(
        select(SourceFile).where(SourceFile.project_id == project.id).order_by(SourceFile.created_at.desc())
    ).all()
    targets = db.scalars(
        select(TargetSchema).where(TargetSchema.project_id == project.id).order_by(TargetSchema.created_at)
    ).all()
    batches = db.scalars(
        select(MigrationBatch).where(MigrationBatch.project_id == project.id).order_by(MigrationBatch.batch_no.desc())
    ).all()
    return {
        **serializers.project(project),
        "files": [serializers.file(f) for f in files],
        "target_schemas": [serializers.target_schema(t) for t in targets],
        "batches": [serializers.batch(b) for b in batches],
    }


@router.patch("/projects/{project_id}")
def update_project(project_id: uuid.UUID, payload: ProjectUpdate, user: EngineerUser, db: DbContext, ctx: Ctx):
    project = get_project(db, project_id, user.tenant_id, active=True)
    changes = payload.model_dump(exclude_none=True)
    for key, value in changes.items():
        setattr(project, key, value)
    audit.log(
        db,
        tenant_id=user.tenant_id,
        project_id=project.id,
        action="project.updated",
        entity_type="migration_project",
        entity_id=str(project.id),
        actor=user,
        detail={"changes": changes},
        ip=ctx.ip,
        request_id=ctx.request_id,
    )
    db.commit()
    return serializers.project(project)


@router.delete("/projects/{project_id}")
def archive_project(project_id: uuid.UUID, user: AdminUser, db: DbContext, ctx: Ctx):
    project = get_project(db, project_id, user.tenant_id)
    project.status = "ARCHIVED"
    audit.log(
        db,
        tenant_id=user.tenant_id,
        project_id=project.id,
        action="project.archived",
        entity_type="migration_project",
        entity_id=str(project.id),
        actor=user,
        ip=ctx.ip,
        request_id=ctx.request_id,
    )
    db.commit()
    return {"ok": True}


@router.get("/projects/{project_id}/target-schemas")
def list_target_schemas(project_id: uuid.UUID, user: CurrentUser, db: DbContext):
    project = get_project(db, project_id, user.tenant_id)
    rows = db.scalars(
        select(TargetSchema).where(TargetSchema.project_id == project.id).order_by(TargetSchema.created_at)
    ).all()
    return {"items": [serializers.target_schema(t) for t in rows], "total": len(rows)}


@router.post("/projects/{project_id}/target-schemas", status_code=201)
def create_target_schema(
    project_id: uuid.UUID, payload: TargetSchemaCreate, user: EngineerUser, db: DbContext, ctx: Ctx
):
    project = get_project(db, project_id, user.tenant_id, active=True)
    spec = get_spec(payload.template_code, payload.entity)
    existing = db.scalar(
        select(TargetSchema).where(
            TargetSchema.project_id == project.id,
            TargetSchema.industry == spec.industry,
            TargetSchema.entity == spec.entity,
        )
    )
    if existing:
        raise ApiError("VALIDATION_FAILED", "该项目已存在同实体目标 Schema", 409, {"id": str(existing.id)})
    target = TargetSchema(
        tenant_id=user.tenant_id,
        project_id=project.id,
        industry=spec.industry,
        entity=spec.entity,
        name=spec.name,
        version=1,
        physical_table=spec.physical_table,
        fields=spec.fields,
        natural_key=spec.natural_key,
        is_active=True,
    )
    db.add(target)
    db.flush()

    for r in spec.transform_rules:
        db.add(
            TransformationRule(
                tenant_id=user.tenant_id,
                project_id=project.id,
                target_schema_id=target.id,
                target_field=r["target_field"],
                name=r["name"],
                rule_type=r["rule_type"],
                config=r["config"],
                priority=r["priority"],
                status="DRAFT",
                rationale="行业模板默认规则，需人工审批后生效",
                created_by=user.id,
            )
        )
    for r in spec.validation_rules:
        db.add(
            ValidationRule(
                tenant_id=user.tenant_id,
                project_id=project.id,
                target_schema_id=target.id,
                code=r["code"],
                name=r["name"],
                rule_type=r["rule_type"],
                target_fields=r["target_fields"],
                config=r["config"],
                severity=r["severity"],
                message_template=r["message_template"],
                status="ACTIVE",
            )
        )
    audit.log(
        db,
        tenant_id=user.tenant_id,
        project_id=project.id,
        action="target_schema.created",
        entity_type="target_schema",
        entity_id=str(target.id),
        actor=user,
        detail={
            "entity": spec.entity,
            "physical_table": spec.physical_table,
            "seeded_transform_rules": len(spec.transform_rules),
            "seeded_validation_rules": len(spec.validation_rules),
        },
        ip=ctx.ip,
        request_id=ctx.request_id,
    )
    db.commit()
    return serializers.target_schema(target)


@router.get("/target-schemas/{target_id}")
def target_detail(target_id: uuid.UUID, user: CurrentUser, db: DbContext):
    target = db.scalar(
        select(TargetSchema).where(TargetSchema.id == target_id, TargetSchema.tenant_id == user.tenant_id)
    )
    if not target:
        raise ApiError("NOT_FOUND", "目标 Schema 不存在", 404)
    mappings = db.scalars(
        select(FieldMapping).where(FieldMapping.target_schema_id == target.id).order_by(FieldMapping.target_field)
    ).all()
    return {
        **serializers.target_schema(target),
        "mappings": [serializers.mapping(m) for m in mappings],
    }
