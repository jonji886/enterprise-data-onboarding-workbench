from __future__ import annotations

import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Query
from sqlalchemy import func, select

from app.api import serializers
from app.api.deps import Ctx, CurrentUser, DbContext, EngineerUser
from app.core.errors import ApiError
from app.models import SourceRow, ValidationResult, ValidationRule, ValidationRun
from app.schemas import ValidationRunRequest, WaiveRequest
from app.services import audit, validation as validation_service

router = APIRouter(tags=["validation"])


@router.post("/projects/{project_id}/validation-runs", status_code=201)
def create_run(project_id: uuid.UUID, payload: ValidationRunRequest, user: EngineerUser, db: DbContext, ctx: Ctx):
    run = validation_service.run_validation(
        db,
        project_id=project_id,
        target_schema_id=uuid.UUID(payload.target_schema_id),
        tenant_id=user.tenant_id,
        user=user,
        ip=ctx.ip,
        request_id=ctx.request_id,
    )
    db.commit()
    return serializers.validation_run(run)


@router.get("/projects/{project_id}/validation-runs")
def list_runs(project_id: uuid.UUID, user: CurrentUser, db: DbContext, target_schema_id: uuid.UUID | None = None):
    stmt = select(ValidationRun).where(ValidationRun.project_id == project_id, ValidationRun.tenant_id == user.tenant_id)
    if target_schema_id:
        stmt = stmt.where(ValidationRun.target_schema_id == target_schema_id)
    rows = db.scalars(stmt.order_by(ValidationRun.created_at.desc()).limit(50)).all()
    return {"items": [serializers.validation_run(r) for r in rows]}


@router.get("/projects/{project_id}/validation-results")
def list_results(
    project_id: uuid.UUID,
    user: CurrentUser,
    db: DbContext,
    run_id: uuid.UUID | None = None,
    severity: str | None = None,
    status: str | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=200),
):
    stmt = select(ValidationResult).where(
        ValidationResult.project_id == project_id, ValidationResult.tenant_id == user.tenant_id
    )
    if run_id:
        stmt = stmt.where(ValidationResult.run_id == run_id)
    if severity:
        stmt = stmt.where(ValidationResult.severity == severity)
    if status:
        stmt = stmt.where(ValidationResult.status == status)
    total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    rows = db.scalars(
        stmt.order_by(ValidationResult.executed_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    rules = {
        r.id: r
        for r in db.scalars(
            select(ValidationRule).where(ValidationRule.tenant_id == user.tenant_id)
        ).all()
    }
    row_ids = {r.source_row_id for r in rows}
    source_rows = {
        r.id: r
        for r in db.scalars(select(SourceRow).where(SourceRow.id.in_(row_ids))).all()
    } if row_ids else {}
    items = []
    for r in rows:
        rule = rules.get(r.rule_id) if r.rule_id else None
        sr = source_rows.get(r.source_row_id)
        items.append(
            {
                **serializers.validation_result(r),
                "rule_code": rule.code if rule else "TRANSFORM",
                "rule_name": rule.name if rule else "转换失败",
                "rule_type": rule.rule_type if rule else "transform",
                "row_number": sr.row_number if sr else None,
                "row_data": sr.data if sr else None,
            }
        )
    return {"items": items, "total": total, "page": page, "page_size": page_size}


@router.get("/projects/{project_id}/quarantine")
def quarantine(
    project_id: uuid.UUID,
    user: CurrentUser,
    db: DbContext,
    run_id: uuid.UUID | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=200),
):
    if not run_id:
        latest = db.scalar(
            select(ValidationRun)
            .where(ValidationRun.project_id == project_id, ValidationRun.tenant_id == user.tenant_id)
            .order_by(ValidationRun.created_at.desc())
            .limit(1)
        )
        run_id = latest.id if latest else None
    if not run_id:
        return {"items": [], "total": 0, "run_id": None}
    stmt = select(ValidationResult).where(
        ValidationResult.run_id == run_id,
        ValidationResult.is_quarantined.is_(True),
        ValidationResult.status == "FAIL",
    )
    total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    rows = db.scalars(
        stmt.order_by(ValidationResult.executed_at.desc()).offset((page - 1) * page_size).limit(page_size)
    ).all()
    row_ids = {r.source_row_id for r in rows}
    source_rows = {r.id: r for r in db.scalars(select(SourceRow).where(SourceRow.id.in_(row_ids))).all()} if row_ids else {}
    rules = {r.id: r for r in db.scalars(select(ValidationRule).where(ValidationRule.tenant_id == user.tenant_id)).all()}
    return {
        "items": [
            {
                **serializers.validation_result(r),
                "rule_code": rules[r.rule_id].code if r.rule_id and r.rule_id in rules else "TRANSFORM",
                "row_number": source_rows[r.source_row_id].row_number if r.source_row_id in source_rows else None,
                "row_data": source_rows[r.source_row_id].data if r.source_row_id in source_rows else None,
            }
            for r in rows
        ],
        "total": total,
        "run_id": str(run_id),
    }


@router.post("/validation-results/{result_id}/waive")
def waive(result_id: uuid.UUID, payload: WaiveRequest, user: EngineerUser, db: DbContext, ctx: Ctx):
    result = db.scalar(
        select(ValidationResult).where(
            ValidationResult.id == result_id, ValidationResult.tenant_id == user.tenant_id
        )
    )
    if not result:
        raise ApiError("NOT_FOUND", "校验结果不存在", 404)
    if result.severity != "ERROR":
        raise ApiError("VALIDATION_FAILED", "只有 ERROR 级别需要豁免", 422)
    result.status = "WAIVED"
    result.is_quarantined = False
    result.waived_by = user.id
    result.waived_reason = payload.reason
    audit.log(
        db,
        tenant_id=user.tenant_id,
        project_id=result.project_id,
        action="validation.waived",
        entity_type="validation_result",
        entity_id=str(result.id),
        actor=user,
        detail={"reason": payload.reason, "message": result.message, "severity": result.severity},
        ip=ctx.ip,
        request_id=ctx.request_id,
    )
    db.commit()
    return serializers.validation_result(result)
