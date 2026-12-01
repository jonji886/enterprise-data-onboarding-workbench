from __future__ import annotations

import uuid

from fastapi import APIRouter, Query
from sqlalchemy import func, select

from app.ai import evaluation, service as ai_service
from app.api import serializers
from app.api.deps import Ctx, CurrentUser, DbContext, EngineerUser
from app.core.errors import ApiError
from app.models import AiTask, EvalRun, MigrationProject, ValidationResult, ValidationRule
from app.schemas import EvalRequest, ExplainRequest

router = APIRouter(tags=["ai"])


@router.get("/ai/config")
def ai_config(user: CurrentUser):
    return ai_service.get_config()


@router.get("/projects/{project_id}/ai-tasks")
def ai_tasks(
    project_id: uuid.UUID,
    user: CurrentUser,
    db: DbContext,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
):
    stmt = select(AiTask).where(AiTask.project_id == project_id, AiTask.tenant_id == user.tenant_id)
    total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    rows = db.scalars(stmt.order_by(AiTask.created_at.desc()).offset((page - 1) * page_size).limit(page_size)).all()
    return {"items": [serializers.ai_task(t) for t in rows], "total": total, "page": page, "page_size": page_size}


@router.post("/ai/explain-anomaly")
def explain(payload: ExplainRequest, user: CurrentUser, db: DbContext):
    result = db.scalar(
        select(ValidationResult).where(
            ValidationResult.id == uuid.UUID(payload.validation_result_id),
            ValidationResult.tenant_id == user.tenant_id,
        )
    )
    if not result:
        raise ApiError("NOT_FOUND", "校验结果不存在", 404)
    rule = db.get(ValidationRule, result.rule_id) if result.rule_id else None
    rule_dict = (
        {
            "code": rule.code,
            "name": rule.name,
            "rule_type": rule.rule_type,
            "target_fields": rule.target_fields,
            "config": rule.config,
            "severity": rule.severity,
        }
        if rule
        else {"code": "TRANSFORM", "name": "转换失败", "rule_type": "transform", "severity": "ERROR"}
    )
    project = db.get(MigrationProject, result.project_id)
    explanation = ai_service.explain_anomaly(
        db,
        project=project,
        tenant_id=user.tenant_id,
        rule=rule_dict,
        message=result.message,
        details=result.details,
    )
    db.commit()
    return explanation


@router.post("/ai/eval/runs", status_code=201)
def run_eval(payload: EvalRequest, user: EngineerUser, db: DbContext, ctx: Ctx):
    report = evaluation.evaluate(limit=payload.limit, provider=payload.provider, db=db, tenant_id=user.tenant_id)
    record = EvalRun(
        tenant_id=user.tenant_id,
        provider=report["provider"],
        model="baseline-v1" if report["mode"] == "deterministic_baseline" else "configured",
        prompt_version="heuristic-v1" if report["mode"] == "deterministic_baseline" else "mapping-v1.2.0",
        dataset_version=report["dataset_version"] or "",
        sample_count=report["sample_count"],
        metrics=report["metrics"],
        duration_ms=report["metrics"]["duration_ms"],
        notes=report["disclaimer"],
    )
    db.add(record)
    db.commit()
    return {
        "id": str(record.id),
        "provider": report["provider"],
        "mode": report["mode"],
        "dataset_version": report["dataset_version"],
        "sample_count": report["sample_count"],
        "metrics": report["metrics"],
        "disclaimer": report["disclaimer"],
        "worst_cases": [r for r in report["results"] if not r["correct"]][:15],
    }


@router.get("/ai/eval/runs")
def list_evals(user: CurrentUser, db: DbContext):
    rows = db.scalars(
        select(EvalRun).where(EvalRun.tenant_id == user.tenant_id).order_by(EvalRun.created_at.desc()).limit(20)
    ).all()
    return {
        "items": [
            {
                "id": str(r.id),
                "provider": r.provider,
                "mode": "llm" if r.provider not in ("heuristic", "baseline") else "deterministic_baseline",
                "dataset_version": r.dataset_version,
                "sample_count": r.sample_count,
                "metrics": r.metrics,
                "created_at": serializers.dt(r.created_at),
            }
            for r in rows
        ]
    }
