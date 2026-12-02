from __future__ import annotations

import csv
import io
import uuid

from fastapi import APIRouter, Query
from fastapi.responses import PlainTextResponse
from sqlalchemy import func, select

from app.api.deps import Ctx, CurrentUser, DbContext, EngineerUser
from app.core.errors import ApiError
from app.models import MigrationBatch, ReconciliationDifference, ReconciliationRun
from app.services import audit, reconciliation

router = APIRouter(tags=["reconciliation"])

_FORMULA_PREFIX = ("=", "+", "-", "@", "\t", "\r")


def _csv_safe(value):
    """导出 CSV 防公式注入：Excel 会把 = + - @ 开头的单元格当公式执行。"""
    if isinstance(value, str) and value.startswith(_FORMULA_PREFIX):
        return "'" + value
    return value


def _batch(db, batch_id: uuid.UUID, tenant_id: uuid.UUID) -> MigrationBatch:
    batch = db.scalar(
        select(MigrationBatch).where(MigrationBatch.id == batch_id, MigrationBatch.tenant_id == tenant_id)
    )
    if not batch:
        raise ApiError("NOT_FOUND", "迁移批次不存在", 404)
    return batch


def _run(db, run_id: uuid.UUID, tenant_id: uuid.UUID) -> ReconciliationRun:
    run = db.scalar(
        select(ReconciliationRun).where(
            ReconciliationRun.id == run_id, ReconciliationRun.tenant_id == tenant_id
        )
    )
    if not run:
        raise ApiError("NOT_FOUND", "核对运行不存在", 404)
    return run


@router.post("/migrations/{batch_id}/reconciliation", status_code=201)
def run_check(batch_id: uuid.UUID, user: EngineerUser, db: DbContext, ctx: Ctx):
    batch = _batch(db, batch_id, user.tenant_id)
    if batch.status not in ("COMPLETED", "PARTIAL_SUCCESS", "FAILED", "ROLLED_BACK"):
        raise ApiError("MIGRATION_NOT_READY", f"批次状态 {batch.status} 不能核对", 422)
    result = reconciliation.run_reconciliation(db, batch=batch, user=user, persist=True)
    audit.log(
        db,
        tenant_id=batch.tenant_id,
        project_id=batch.project_id,
        action="reconciliation.finished",
        entity_type="migration_batch",
        entity_id=str(batch.id),
        actor=user,
        detail={
            "run_id": result["run_id"],
            "status": result["status"],
            "failed": result["summary"]["failed"],
            "differences": result["summary"]["differences"],
        },
        ip=ctx.ip,
        request_id=ctx.request_id,
    )
    db.commit()
    return result


@router.get("/migrations/{batch_id}/reconciliation")
def latest(batch_id: uuid.UUID, user: CurrentUser, db: DbContext):
    batch = _batch(db, batch_id, user.tenant_id)
    run = reconciliation.latest_run(db, batch)
    if not run:
        # 「还没核对」是正常状态而不是错误：返回 200 + NOT_RUN，避免前端把 404 当成异常刷控制台
        return {
            "run_id": None,
            "batch_id": str(batch.id),
            "batch_no": batch.batch_no,
            "status": "NOT_RUN",
            "checks": [],
            "summary": {"status": "NOT_RUN", "check_count": 0, "differences": 0},
            "differences": [],
            "difference_counts": {},
        }
    payload = reconciliation.run_payload(db, run)
    payload["difference_counts"] = reconciliation.check_counts(db, run.id)
    return payload


@router.get("/reconciliation/runs/{run_id}")
def get_run(run_id: uuid.UUID, user: CurrentUser, db: DbContext):
    run = _run(db, run_id, user.tenant_id)
    payload = reconciliation.run_payload(db, run)
    payload["difference_counts"] = reconciliation.check_counts(db, run.id)
    return payload


@router.get("/reconciliation/runs/{run_id}/differences")
def list_differences(
    run_id: uuid.UUID,
    user: CurrentUser,
    db: DbContext,
    dimension: str | None = None,
    difference_type: str | None = None,
    severity: str | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
):
    run = _run(db, run_id, user.tenant_id)
    stmt = select(ReconciliationDifference).where(ReconciliationDifference.run_id == run.id)
    if dimension:
        stmt = stmt.where(ReconciliationDifference.dimension == dimension)
    if difference_type:
        stmt = stmt.where(ReconciliationDifference.difference_type == difference_type)
    if severity:
        stmt = stmt.where(ReconciliationDifference.severity == severity)
    total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    rows = db.scalars(
        stmt.order_by(ReconciliationDifference.dimension, ReconciliationDifference.id)
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return {
        "items": [
            {
                "id": str(r.id),
                "dimension": r.dimension,
                "difference_type": r.difference_type,
                "severity": r.severity,
                "status": r.status,
                "source_ref": r.source_ref,
                "target_ref": r.target_ref,
                "expected": r.expected,
                "actual": r.actual,
                "detail": r.detail,
                "detected_at": r.created_at.isoformat(),
            }
            for r in rows
        ],
        "total": total,
        "page": page,
        "page_size": page_size,
    }


@router.get("/reconciliation/runs/{run_id}/export.csv", response_class=PlainTextResponse)
def export_csv(
    run_id: uuid.UUID,
    user: CurrentUser,
    db: DbContext,
    dimension: str | None = None,
    difference_type: str | None = None,
):
    run = _run(db, run_id, user.tenant_id)
    rows = reconciliation.export_rows(db, run, dimension=dimension)
    if difference_type:
        rows = [r for r in rows if r["difference_type"] == difference_type]

    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(
        [
            "dimension",
            "difference_type",
            "severity",
            "source_file",
            "source_row",
            "source_record_id",
            "target_table",
            "natural_key",
            "target_row_id",
            "field",
            "expected",
            "actual",
            "detail",
            "detected_at",
        ]
    )
    for r in rows:
        writer.writerow([_csv_safe(r[k]) for k in (
            "dimension", "difference_type", "severity", "source_file", "source_row", "source_record_id",
            "target_table", "natural_key", "target_row_id", "field", "expected", "actual", "detail", "detected_at",
        )])
    body = buffer.getvalue()
    return PlainTextResponse(
        content=body,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="reconciliation-{run.id}.csv"'},
    )
