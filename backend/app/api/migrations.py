from __future__ import annotations

import logging

import uuid

from fastapi import APIRouter, Query
from fastapi.responses import PlainTextResponse
from sqlalchemy import func, or_, select, text

from app.api import serializers
from app.api.deps import Ctx, CurrentUser, DbContext, EngineerUser
from app.core.errors import ApiError
from app.models import (
    MigrationBatch,
    MigrationRecord,
    TargetSchema,
    ValidationResult,
    ValidationRule,
)
from app.schemas import MigrationCreate, RollbackRequest
from app.services import audit, migration as migration_service, reporting
from app.services.migration import batch_detail, qident

logger = logging.getLogger(__name__)

router = APIRouter(tags=["migration"])


def _batch(db, batch_id: uuid.UUID, tenant_id: uuid.UUID) -> MigrationBatch:
    batch = db.scalar(
        select(MigrationBatch).where(MigrationBatch.id == batch_id, MigrationBatch.tenant_id == tenant_id)
    )
    if not batch:
        raise ApiError("NOT_FOUND", "迁移批次不存在", 404)
    return batch


@router.post("/projects/{project_id}/migrations", status_code=201)
def create_migration(
    project_id: uuid.UUID, payload: MigrationCreate, user: EngineerUser, db: DbContext, ctx: Ctx
):
    batch = migration_service.create_batch(
        db,
        project_id=project_id,
        target_schema_id=uuid.UUID(payload.target_schema_id),
        tenant_id=user.tenant_id,
        user=user,
        chunk_size=payload.chunk_size,
        idempotency_key=payload.idempotency_key,
        inject_fault_at=payload.inject_fault_at,
        dry_run=payload.dry_run,
        ip=ctx.ip,
        request_id=ctx.request_id,
    )
    if batch.status == "READY":
        batch = migration_service.execute_batch(db, batch=batch, user=user, ip=ctx.ip, request_id=ctx.request_id)
    else:
        db.commit()
    return serializers.batch(batch)


@router.get("/projects/{project_id}/migrations")
def list_batches(project_id: uuid.UUID, user: CurrentUser, db: DbContext):
    rows = db.scalars(
        select(MigrationBatch)
        .where(MigrationBatch.project_id == project_id, MigrationBatch.tenant_id == user.tenant_id)
        .order_by(MigrationBatch.batch_no.desc())
    ).all()
    return {"items": [batch_detail(db, b) for b in rows], "total": len(rows)}


@router.get("/migrations/{batch_id}")
def batch_detail_endpoint(batch_id: uuid.UUID, user: CurrentUser, db: DbContext):
    return batch_detail(db, _batch(db, batch_id, user.tenant_id))


@router.post("/migrations/{batch_id}/retry")
def retry(batch_id: uuid.UUID, user: EngineerUser, db: DbContext, ctx: Ctx):
    batch = _batch(db, batch_id, user.tenant_id)
    if batch.status not in ("PARTIAL_SUCCESS", "FAILED"):
        raise ApiError("MIGRATION_NOT_READY", f"状态 {batch.status} 无需重试", 422)
    audit.log(
        db,
        tenant_id=user.tenant_id,
        project_id=batch.project_id,
        action="migration.retry",
        entity_type="migration_batch",
        entity_id=str(batch.id),
        actor=user,
        detail={"from_checkpoint": batch.checkpoint, "retry_count": batch.retry_count + 1},
        ip=ctx.ip,
        request_id=ctx.request_id,
    )
    db.commit()
    batch = migration_service.execute_batch(db, batch=batch, user=user, ip=ctx.ip, request_id=ctx.request_id)
    return batch_detail(db, batch)


@router.post("/migrations/{batch_id}/rollback")
def rollback(batch_id: uuid.UUID, payload: RollbackRequest, user: EngineerUser, db: DbContext, ctx: Ctx):
    if user.role != "ADMIN":
        raise ApiError("FORBIDDEN", "回滚需要 ADMIN 角色", 403)
    batch = _batch(db, batch_id, user.tenant_id)
    result = migration_service.rollback_batch(
        db, batch=batch, user=user, confirm=payload.confirm, ip=ctx.ip, request_id=ctx.request_id
    )
    return {**result, "batch": batch_detail(db, batch)}


@router.get("/migrations/{batch_id}/records")
def records(
    batch_id: uuid.UUID,
    user: CurrentUser,
    db: DbContext,
    status: str | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=200),
):
    batch = _batch(db, batch_id, user.tenant_id)
    stmt = select(MigrationRecord).where(MigrationRecord.batch_id == batch.id)
    if status:
        stmt = stmt.where(MigrationRecord.status == status)
    total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    rows = db.scalars(
        stmt.order_by(MigrationRecord.migrated_at).offset((page - 1) * page_size).limit(page_size)
    ).all()
    return {"items": [serializers.migration_record(r) for r in rows], "total": total, "page": page, "page_size": page_size}


@router.get("/migrations/{batch_id}/target-rows")
def target_rows(
    batch_id: uuid.UUID,
    user: CurrentUser,
    db: DbContext,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=200),
):
    batch = _batch(db, batch_id, user.tenant_id)
    target = db.get(TargetSchema, batch.target_schema_id)
    if not target:
        raise ApiError("NOT_FOUND", "目标 Schema 不存在", 404)
    table = qident(target.physical_table)
    try:
        total = int(
            db.scalar(text(f'SELECT count(*) FROM {table} WHERE "_migration_id" = :bid').bindparams(bid=batch.id))
            or 0
        )
        rows = db.execute(
            text(
                f'SELECT * FROM {table} WHERE "_migration_id" = :bid ORDER BY id OFFSET :off LIMIT :lim'
            ).bindparams(bid=batch.id, off=(page - 1) * page_size, lim=page_size)
        ).mappings().all()
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        raise ApiError("NOT_FOUND", f"目标表不可用: {exc}", 404) from exc
    return {
        "items": [{k: (str(v) if v is not None else None) for k, v in row.items()} for row in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
        "table": target.physical_table,
    }


@router.get("/target-schemas/{target_id}/rows")
def target_table_rows(
    target_id: uuid.UUID,
    user: CurrentUser,
    db: DbContext,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=200),
):
    target = db.get(TargetSchema, target_id)
    if not target or target.tenant_id != user.tenant_id:
        raise ApiError("NOT_FOUND", "目标 Schema 不存在", 404)
    table = qident(target.physical_table)
    try:
        total = int(db.scalar(text(f"SELECT count(*) FROM {table}")) or 0)
        rows = db.execute(
            text(f"SELECT * FROM {table} ORDER BY id OFFSET :off LIMIT :lim").bindparams(
                off=(page - 1) * page_size, lim=page_size
            )
        ).mappings().all()
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        raise ApiError("NOT_FOUND", f"目标表不可用: {exc}", 404) from exc
    return {
        "items": [{k: (str(v) if v is not None else None) for k, v in row.items()} for row in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
        "table": target.physical_table,
    }


def _fresh_report(db, batch: MigrationBatch) -> dict:
    """核对报告按当前库内状态重新计算。

    报告一旦落库就会过期（目标表可能被后续批次或人工改动），因此读取时重算并回写；
    已回滚批次保留当时的快照，作为历史留档。
    """
    if batch.status in ("ROLLED_BACK", "ROLLING_BACK") and batch.report:
        return batch.report
    data = reporting.build_report(db, batch)
    batch.report = data
    db.commit()
    return data


@router.get("/migrations/{batch_id}/report")
def report(batch_id: uuid.UUID, user: CurrentUser, db: DbContext):
    return _fresh_report(db, _batch(db, batch_id, user.tenant_id))


@router.get("/migrations/{batch_id}/report.md", response_class=PlainTextResponse)
def report_markdown(batch_id: uuid.UUID, user: CurrentUser, db: DbContext):
    batch = _batch(db, batch_id, user.tenant_id)
    md = reporting.render_markdown(_fresh_report(db, batch))
    return PlainTextResponse(
        md,
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="migration-report-{batch.batch_no}.md"'},
    )


@router.get("/projects/{project_id}/reports")
def project_reports(project_id: uuid.UUID, user: CurrentUser, db: DbContext):
    rows = db.scalars(
        select(MigrationBatch)
        .where(MigrationBatch.project_id == project_id, MigrationBatch.tenant_id == user.tenant_id)
        .order_by(MigrationBatch.batch_no.desc())
    ).all()
    return {
        "items": [
            {
                "batch_id": str(b.id),
                "batch_no": b.batch_no,
                "status": b.status,
                "report": b.report,
                "finished_at": serializers.dt(b.finished_at),
            }
            for b in rows
        ]
    }


@router.get("/projects/{project_id}/reports/summary")
def reports_summary(project_id: uuid.UUID, user: CurrentUser, db: DbContext):
    return reporting.project_summary(db, project_id)


@router.get("/lineage/target/{target_record_id}")
def lineage_target(
    target_record_id: str,
    user: CurrentUser,
    db: DbContext,
    table: str | None = Query(default=None),
):
    stmt = select(MigrationRecord).where(
        MigrationRecord.tenant_id == user.tenant_id, MigrationRecord.target_record_id == target_record_id
    )
    if table:
        stmt = stmt.where(MigrationRecord.target_table == table)
    record = db.scalar(stmt.order_by(MigrationRecord.migrated_at.desc()).limit(1))
    if not record:
        raise ApiError("NOT_FOUND", "未找到该目标记录的迁移记录", 404)
    return _build_lineage(db, record)


@router.get("/lineage/source/{source_row_id}")
def lineage_source(source_row_id: uuid.UUID, user: CurrentUser, db: DbContext):
    # 目标表的 "_source_record_id" 写的是 source_record_id（业务幂等键），
    # 而 SourceRow 主键是 source_row_id；两个 ID 都可能被调用方传入，这里都接受。
    record = db.scalar(
        select(MigrationRecord)
        .where(
            or_(
                MigrationRecord.source_row_id == source_row_id,
                MigrationRecord.source_record_id == source_row_id,
            ),
            MigrationRecord.tenant_id == user.tenant_id,
        )
        .order_by(MigrationRecord.migrated_at.desc())
        .limit(1)
    )
    if not record:
        raise ApiError("NOT_FOUND", "该源行尚未迁移", 404)
    return _build_lineage(db, record)


def _build_lineage(db, record: MigrationRecord) -> dict:
    from app.models import FieldMapping, SourceFile, SourceRow, SourceSchema, TransformationRule

    batch = db.get(MigrationBatch, record.batch_id)
    source_row = db.get(SourceRow, record.source_row_id)
    source_schema = db.get(SourceSchema, source_row.source_schema_id) if source_row else None
    source_file = db.get(SourceFile, source_schema.source_file_id) if source_schema else None
    target = db.get(TargetSchema, batch.target_schema_id) if batch else None

    mappings = db.scalars(
        select(FieldMapping).where(
            FieldMapping.source_schema_id == source_schema.id if source_schema else False,
            FieldMapping.target_schema_id == batch.target_schema_id if batch else False,
            FieldMapping.status == "APPROVED",
        )
    ).all() if source_schema and batch else []

    rules = db.scalars(
        select(TransformationRule).where(
            TransformationRule.target_schema_id == batch.target_schema_id if batch else False,
            TransformationRule.status == "APPROVED",
        )
    ).all() if batch else []

    results = []
    if batch and batch.validation_run_id and source_row:
        results = db.scalars(
            select(ValidationResult).where(
                ValidationResult.run_id == batch.validation_run_id,
                ValidationResult.source_row_id == source_row.id,
            )
        ).all()
    rule_names = {
        r.id: r
        for r in db.scalars(select(ValidationRule).where(ValidationRule.tenant_id == record.tenant_id)).all()
    }

    target_record = None
    if target:
        try:
            row = db.execute(
                text(f'SELECT * FROM {qident(target.physical_table)} WHERE "_source_record_id" = :sid ORDER BY id DESC LIMIT 1')
                .bindparams(sid=record.source_record_id)
            ).mappings().first()
            target_record = {k: (str(v) if v is not None else None) for k, v in row.items()} if row else None
        except Exception as exc:  # noqa: BLE001
            logger.warning("lineage target lookup failed: %s", exc)
            db.rollback()

    return {
        "target_record_id": record.target_record_id,
        "target_table": record.target_table,
        "source": {
            "file": source_file.original_filename if source_file else None,
            "file_id": str(source_file.id) if source_file else None,
            "file_sha256": source_file.content_sha256 if source_file else None,
            "sheet": source_schema.sheet_name if source_schema else None,
            "row_number": source_row.row_number if source_row else None,
            "source_record_id": str(record.source_record_id),
            "row_data": source_row.data if source_row else None,
        },
        "mappings": [
            {"source_field": m.source_field, "target_field": m.target_field, "method": m.method,
             "confidence": float(m.confidence or 0), "version": m.version, "reviewed_at": serializers.dt(m.reviewed_at)}
            for m in mappings
        ],
        "rules": [
            {"id": str(r.id), "field": r.target_field, "type": r.rule_type, "version": r.version,
             "status": r.status, "approved_at": serializers.dt(r.approved_at)}
            for r in rules
        ],
        "rules_applied": record.lineage.get("rules", []) if record.lineage else [],
        "validation": [
            {
                "rule": rule_names[r.rule_id].code if r.rule_id and r.rule_id in rule_names else "TRANSFORM",
                "severity": r.severity,
                "status": r.status,
                "message": r.message,
                "rule_version": r.rule_version,
            }
            for r in results
        ],
        "batch": {
            "id": str(batch.id) if batch else None,
            "batch_no": batch.batch_no if batch else None,
            "status": batch.status if batch else None,
            "validation_run_id": str(batch.validation_run_id) if batch and batch.validation_run_id else None,
            "finished_at": serializers.dt(batch.finished_at) if batch else None,
            "reviewed_rules_version_note": "规则版本取自 migration_records.lineage 快照",
        },
        "migration_record": serializers.migration_record(record),
        "target_record": target_record,
    }


@router.get("/projects/{project_id}/audit-logs")
def audit_logs(
    project_id: uuid.UUID,
    user: CurrentUser,
    db: DbContext,
    action: str | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
):
    from app.models import AuditLog

    stmt = select(AuditLog).where(AuditLog.project_id == project_id, AuditLog.tenant_id == user.tenant_id)
    if action:
        stmt = stmt.where(AuditLog.action.like(f"{action}%"))
    total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    rows = db.scalars(
        stmt.order_by(AuditLog.created_at.desc()).offset((page - 1) * page_size).limit(page_size)
    ).all()
    return {"items": [serializers.audit_log(a) for a in rows], "total": total, "page": page, "page_size": page_size}
