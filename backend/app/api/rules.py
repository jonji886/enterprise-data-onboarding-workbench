from __future__ import annotations

import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Query
from sqlalchemy import select

from app.api import serializers
from app.api.deps import Ctx, CurrentUser, DbContext, EngineerUser
from app.core.errors import ApiError, ValidationRuleError
from app.models import (
    FieldMapping,
    SourceRow,
    SourceSchema,
    TargetSchema,
    TransformationRule,
    ValidationRule,
)
from app.schemas import (
    RuleTestRequest,
    TransformPreviewRequest,
    TransformRuleCreate,
    TransformRuleUpdate,
    ValidationRuleCreate,
    ValidationRuleUpdate,
)
from app.services import audit, pipeline, transform as transform_service, validation as validation_service

router = APIRouter(tags=["rules"])


def _target(db, target_id: uuid.UUID, tenant_id: uuid.UUID) -> TargetSchema:
    target = db.scalar(select(TargetSchema).where(TargetSchema.id == target_id, TargetSchema.tenant_id == tenant_id))
    if not target:
        raise ApiError("NOT_FOUND", "目标 Schema 不存在", 404)
    return target


def _rule(db, rule_id: uuid.UUID, tenant_id: uuid.UUID) -> TransformationRule:
    rule = db.scalar(
        select(TransformationRule).where(TransformationRule.id == rule_id, TransformationRule.tenant_id == tenant_id)
    )
    if not rule:
        raise ApiError("NOT_FOUND", "规则不存在", 404)
    return rule


@router.get("/target-schemas/{target_id}/transform-rules")
def list_transform_rules(target_id: uuid.UUID, user: CurrentUser, db: DbContext):
    target = _target(db, target_id, user.tenant_id)
    rows = db.scalars(
        select(TransformationRule)
        .where(TransformationRule.target_schema_id == target.id)
        .order_by(TransformationRule.target_field, TransformationRule.priority)
    ).all()
    return {
        "items": [serializers.transform_rule(r) for r in rows],
        "catalog": transform_service.RULE_CATALOG,
        "fields": [f["name"] for f in target.fields],
    }


@router.post("/target-schemas/{target_id}/transform-rules", status_code=201)
def create_transform_rule(
    target_id: uuid.UUID, payload: TransformRuleCreate, user: EngineerUser, db: DbContext, ctx: Ctx
):
    target = _target(db, target_id, user.tenant_id)
    allowed = {f["name"] for f in target.fields}
    if payload.target_field not in allowed:
        raise ApiError("VALIDATION_FAILED", "目标字段不存在", 422)
    try:
        transform_service.validate_config(payload.rule_type, payload.config, set())
    except ValidationRuleError as exc:
        raise ApiError("VALIDATION_FAILED", str(exc), 422) from exc
    rule = TransformationRule(
        tenant_id=user.tenant_id,
        project_id=target.project_id,
        target_schema_id=target.id,
        target_field=payload.target_field,
        name=payload.name or f"{payload.rule_type}@{payload.target_field}",
        rule_type=payload.rule_type,
        config=payload.config,
        priority=payload.priority,
        status="DRAFT",
        rationale=payload.rationale,
        created_by=user.id,
    )
    db.add(rule)
    db.flush()
    audit.log(
        db,
        tenant_id=user.tenant_id,
        project_id=target.project_id,
        action="transform_rule.created",
        entity_type="transformation_rule",
        entity_id=str(rule.id),
        actor=user,
        detail={"field": rule.target_field, "type": rule.rule_type, "status": rule.status},
        ip=ctx.ip,
        request_id=ctx.request_id,
    )
    db.commit()
    return serializers.transform_rule(rule)


@router.patch("/transform-rules/{rule_id}")
def update_transform_rule(
    rule_id: uuid.UUID, payload: TransformRuleUpdate, user: EngineerUser, db: DbContext, ctx: Ctx
):
    rule = _rule(db, rule_id, user.tenant_id)
    if rule.status == "APPROVED":
        rule.status = "DRAFT"
        rule.approved_at = None
        rule.approved_by = None
    changes = payload.model_dump(exclude_none=True)
    if "config" in changes:
        try:
            transform_service.validate_config(rule.rule_type, changes["config"], set())
        except ValidationRuleError as exc:
            raise ApiError("VALIDATION_FAILED", str(exc), 422) from exc
    for key, value in changes.items():
        setattr(rule, key, value)
    rule.version += 1
    audit.log(
        db,
        tenant_id=user.tenant_id,
        project_id=rule.project_id,
        action="transform_rule.updated",
        entity_type="transformation_rule",
        entity_id=str(rule.id),
        actor=user,
        detail={"version": rule.version, "changes": list(changes.keys())},
        ip=ctx.ip,
        request_id=ctx.request_id,
    )
    db.commit()
    return serializers.transform_rule(rule)


@router.post("/transform-rules/{rule_id}/approve")
def approve_transform_rule(rule_id: uuid.UUID, user: EngineerUser, db: DbContext, ctx: Ctx):
    rule = _rule(db, rule_id, user.tenant_id)
    rule.status = "APPROVED"
    rule.approved_by = user.id
    rule.approved_at = datetime.now(timezone.utc)
    rule.version += 1
    audit.log(
        db,
        tenant_id=user.tenant_id,
        project_id=rule.project_id,
        action="transform_rule.approved",
        entity_type="transformation_rule",
        entity_id=str(rule.id),
        actor=user,
        detail={"field": rule.target_field, "type": rule.rule_type, "version": rule.version},
        ip=ctx.ip,
        request_id=ctx.request_id,
    )
    db.commit()
    return serializers.transform_rule(rule)


@router.post("/target-schemas/{target_id}/transform-rules/approve-all")
def approve_all(target_id: uuid.UUID, user: EngineerUser, db: DbContext, ctx: Ctx):
    target = _target(db, target_id, user.tenant_id)
    rules = db.scalars(
        select(TransformationRule).where(
            TransformationRule.target_schema_id == target.id, TransformationRule.status == "DRAFT"
        )
    ).all()
    for rule in rules:
        rule.status = "APPROVED"
        rule.approved_by = user.id
        rule.approved_at = datetime.now(timezone.utc)
        rule.version += 1
    audit.log(
        db,
        tenant_id=user.tenant_id,
        project_id=target.project_id,
        action="transform_rule.bulk_approved",
        entity_type="target_schema",
        entity_id=str(target.id),
        actor=user,
        detail={"count": len(rules), "fields": sorted({r.target_field for r in rules})},
        ip=ctx.ip,
        request_id=ctx.request_id,
    )
    db.commit()
    return {"approved": len(rules)}


@router.post("/transform-rules/{rule_id}/test")
def test_rule(rule_id: uuid.UUID, payload: RuleTestRequest, user: CurrentUser, db: DbContext):
    rule = _rule(db, rule_id, user.tenant_id)
    target = db.get(TargetSchema, rule.target_schema_id)
    allowed = {f["name"] for f in target.fields} if target else set()
    results = transform_service.test_rule(rule.rule_type, rule.config, payload.values[:50], allowed)
    return {"rule_id": str(rule.id), "results": results}


@router.post("/target-schemas/{target_id}/transform-preview")
def transform_preview(
    target_id: uuid.UUID,
    payload: TransformPreviewRequest,
    user: CurrentUser,
    db: DbContext,
    source_schema_id: uuid.UUID = Query(...),
):
    target = _target(db, target_id, user.tenant_id)
    source = db.scalar(
        select(SourceSchema).where(SourceSchema.id == source_schema_id, SourceSchema.tenant_id == user.tenant_id)
    )
    if not source:
        raise ApiError("NOT_FOUND", "源 Schema 不存在", 404)
    mappings = pipeline.load_approved_mappings(db, source.id, target.id)
    rules = pipeline.load_approved_rules(db, target.id)
    ctx = pipeline.build_context(db, rules, source, target, user.tenant_id)
    rows = db.scalars(
        select(SourceRow)
        .where(SourceRow.source_schema_id == source.id, SourceRow.is_empty.is_(False))
        .order_by(SourceRow.row_number)
        .limit(payload.rows)
    ).all()
    out = []
    for row in rows:
        values, lineage, errors = pipeline.transform_row(row.data or {}, mappings, rules, ctx, target.fields)
        out.append(
            {
                "row_number": row.row_number,
                "source": row.data,
                "transformed": {k: transform_service._safe_preview(v) for k, v in values.items()},
                "rules_applied": lineage,
                "errors": errors,
            }
        )
    return {
        "items": out,
        "approved_mappings": len(mappings),
        "approved_rules": sum(len(v) for v in rules.values()),
        "note": "仅执行 APPROVED 状态的规则与映射",
    }


@router.post("/target-schemas/{target_id}/transform-rules/suggest")
def suggest_rules(target_id: uuid.UUID, user: EngineerUser, db: DbContext, ctx: Ctx, source_schema_id: uuid.UUID = Query(...)):
    """Deterministic rule suggestions from profiling evidence. Not an LLM call."""
    target = _target(db, target_id, user.tenant_id)
    source = db.scalar(
        select(SourceSchema).where(SourceSchema.id == source_schema_id, SourceSchema.tenant_id == user.tenant_id)
    )
    if not source:
        raise ApiError("NOT_FOUND", "源 Schema 不存在", 404)
    mappings = pipeline.load_approved_mappings(db, source.id, target.id)
    existing = {
        (r.target_field, r.rule_type)
        for r in db.scalars(select(TransformationRule).where(TransformationRule.target_schema_id == target.id))
    }
    created = []
    for field in target.fields:
        mapping = mappings.get(field["name"])
        if not mapping:
            continue
        source_field = next((f for f in source.fields if f["name"] == mapping.source_field), None)
        if not source_field:
            continue
        stype, ttype = source_field.get("inferred_type"), field.get("type")
        samples = " ".join(str(s) for s in (source_field.get("samples") or []))
        proposals = []
        if ttype == "phone" and (field["name"], "phone_normalize") not in existing:
            proposals.append(("phone_normalize", {}, "目标为手机号，建议标准化国家码与分隔符"))
        if ttype == "decimal" and any(ch in samples for ch in "¥$€£,") and (field["name"], "currency_parse") not in existing:
            proposals.append(("currency_parse", {"quantize": "0.01"}, "样例含币种符号或千分位，需金额规范化"))
        if ttype in ("date", "datetime") and (field["name"], "date_parse") not in existing:
            proposals.append(("date_parse", {"formats": ["%Y-%m-%d", "%Y/%m/%d", "%Y%m%d"]}, "统一日期格式"))
        if stype in ("string", "enum") and ttype in ("string", "enum") and (field["name"], "trim") not in existing:
            proposals.append(("trim", {}, "去除首尾空格，避免唯一键误判"))
        for rule_type, config, rationale in proposals:
            rule = TransformationRule(
                tenant_id=user.tenant_id,
                project_id=target.project_id,
                target_schema_id=target.id,
                target_field=field["name"],
                name=f"{rule_type}@{field['name']}",
                rule_type=rule_type,
                config=config,
                priority=10,
                status="DRAFT",
                rationale=f"{rationale}（确定性建议，需人工审批）",
                created_by=user.id,
            )
            db.add(rule)
            created.append(rule)
    db.flush()
    audit.log(
        db,
        tenant_id=user.tenant_id,
        project_id=target.project_id,
        action="transform_rule.suggested",
        entity_type="target_schema",
        entity_id=str(target.id),
        actor=user,
        detail={"created": len(created)},
        ip=ctx.ip,
        request_id=ctx.request_id,
    )
    db.commit()
    return {"created": len(created), "items": [serializers.transform_rule(r) for r in created]}


@router.get("/target-schemas/{target_id}/validation-rules")
def list_validation_rules(target_id: uuid.UUID, user: CurrentUser, db: DbContext):
    target = _target(db, target_id, user.tenant_id)
    rows = db.scalars(
        select(ValidationRule)
        .where(ValidationRule.target_schema_id == target.id)
        .order_by(ValidationRule.code)
    ).all()
    return {
        "items": [serializers.validation_rule(r) for r in rows],
        "types": validation_service.VALIDATION_TYPES,
    }


@router.post("/target-schemas/{target_id}/validation-rules", status_code=201)
def create_validation_rule(
    target_id: uuid.UUID, payload: ValidationRuleCreate, user: EngineerUser, db: DbContext, ctx: Ctx
):
    target = _target(db, target_id, user.tenant_id)
    allowed = {f["name"] for f in target.fields}
    try:
        validation_service.validate_rule_config(payload.rule_type, payload.config, payload.target_fields, allowed)
    except ValidationRuleError as exc:
        raise ApiError("VALIDATION_FAILED", str(exc), 422) from exc
    rule = ValidationRule(
        tenant_id=user.tenant_id,
        project_id=target.project_id,
        target_schema_id=target.id,
        code=payload.code,
        name=payload.name,
        rule_type=payload.rule_type,
        target_fields=payload.target_fields,
        config=payload.config,
        severity=payload.severity,
        message_template=payload.message_template,
        status="ACTIVE",
    )
    db.add(rule)
    audit.log(
        db,
        tenant_id=user.tenant_id,
        project_id=target.project_id,
        action="validation_rule.created",
        entity_type="validation_rule",
        entity_id=str(rule.id),
        actor=user,
        detail={"code": rule.code, "type": rule.rule_type, "severity": rule.severity},
        ip=ctx.ip,
        request_id=ctx.request_id,
    )
    db.commit()
    return serializers.validation_rule(rule)


@router.patch("/validation-rules/{rule_id}")
def update_validation_rule(
    rule_id: uuid.UUID, payload: ValidationRuleUpdate, user: EngineerUser, db: DbContext, ctx: Ctx
):
    rule = db.scalar(
        select(ValidationRule).where(ValidationRule.id == rule_id, ValidationRule.tenant_id == user.tenant_id)
    )
    if not rule:
        raise ApiError("NOT_FOUND", "校验规则不存在", 404)
    target = db.get(TargetSchema, rule.target_schema_id)
    changes = payload.model_dump(exclude_none=True)
    if "config" in changes:
        try:
            validation_service.validate_rule_config(
                rule.rule_type, changes["config"], rule.target_fields, {f["name"] for f in target.fields}
            )
        except ValidationRuleError as exc:
            raise ApiError("VALIDATION_FAILED", str(exc), 422) from exc
    for key, value in changes.items():
        setattr(rule, key, value)
    rule.version += 1
    audit.log(
        db,
        tenant_id=user.tenant_id,
        project_id=rule.project_id,
        action="validation_rule.updated",
        entity_type="validation_rule",
        entity_id=str(rule.id),
        actor=user,
        detail={"version": rule.version, "changes": list(changes.keys())},
        ip=ctx.ip,
        request_id=ctx.request_id,
    )
    db.commit()
    return serializers.validation_rule(rule)
