from __future__ import annotations

import re
import time
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import ApiError
from app.core.masking import jsonable
from app.models import (
    FieldMapping,
    MigrationProject,
    MigrationBatch,
    MigrationRecord,
    SourceRow,
    SourceSchema,
    TargetSchema,
    TransformationRule,
    User,
    ValidationResult,
)
from app.services import audit, reporting
from app.services.pipeline import (
    build_context,
    coerce_value,
    load_approved_mappings,
    load_approved_rules,
    transform_row,
)
from app.services.validation import (
    latest_run,
    quarantined_row_ids,
    unresolved_quarantine_count,
)

IDENT_RE = re.compile(r"^[a-z][a-z0-9_]{2,62}$")

SQL_TYPES = {
    "string": "TEXT",
    "phone": "TEXT",
    "email": "TEXT",
    "integer": "INTEGER",
    "decimal": "NUMERIC({precision},{scale})",
    "date": "DATE",
    "datetime": "TIMESTAMPTZ",
    "boolean": "BOOLEAN",
}


def qident(name: str) -> str:
    if not IDENT_RE.match(name or ""):
        raise ApiError("VALIDATION_FAILED", f"非法标识符: {name}", 422)
    return f'"{name}"'


def sql_type(field: dict[str, Any]) -> str:
    ftype = field.get("type", "string")
    if ftype not in SQL_TYPES:
        raise ApiError("VALIDATION_FAILED", f"不支持的字段类型 {ftype}", 422)
    if ftype == "decimal":
        precision = int(field.get("precision") or 18)
        scale = int(field.get("scale") or 2)
        if not (1 <= precision <= 38 and 0 <= scale <= precision):
            raise ApiError("VALIDATION_FAILED", "decimal 精度配置非法", 422)
        return SQL_TYPES[ftype].format(precision=precision, scale=scale)
    return SQL_TYPES[ftype]


def ensure_target_table(db: Session, target: TargetSchema) -> None:
    table = qident(target.physical_table)
    columns = [f"  {qident(f['name'])} {sql_type(f)}" for f in target.fields]
    ddl = (
        f"CREATE TABLE IF NOT EXISTS {table} (\n"
        "  id BIGSERIAL PRIMARY KEY,\n"
        + ",\n".join(columns)
        + ",\n  _source_record_id UUID NOT NULL,\n"
        "  _migration_id UUID NOT NULL,\n"
        "  _row_version INTEGER NOT NULL DEFAULT 1,\n"
        "  _loaded_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n"
        "  _updated_at TIMESTAMPTZ NOT NULL DEFAULT now()\n)"
    )
    db.execute(text(ddl))
    for field in target.fields:
        db.execute(text(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {qident(field['name'])} {sql_type(field)}"))
    db.execute(text(f"CREATE INDEX IF NOT EXISTS ix_{target.physical_table}_mig ON {table} (_migration_id)"))
    nk = [qident(k) for k in target.natural_key]
    if not nk:
        raise ApiError("VALIDATION_FAILED", "目标 Schema 未定义自然键，无法保证幂等", 422)
    db.execute(
        text(
            f"CREATE UNIQUE INDEX IF NOT EXISTS ux_{target.physical_table}_nk ON {table} ({', '.join(nk)})"
        )
    )
    db.flush()


def _next_batch_no(db: Session, project_id: uuid.UUID) -> int:
    return int(db.scalar(select(func.coalesce(func.max(MigrationBatch.batch_no), 0)).where(
        MigrationBatch.project_id == project_id
    )) or 0) + 1


def create_batch(
    db: Session,
    *,
    project_id: uuid.UUID,
    target_schema_id: uuid.UUID,
    tenant_id: uuid.UUID,
    user: User | None = None,
    chunk_size: int = 500,
    idempotency_key: str | None = None,
    inject_fault_at: int | None = None,
    dry_run: bool = False,
    ip: str | None = None,
    request_id: str | None = None,
) -> MigrationBatch:
    target = db.scalar(
        select(TargetSchema).where(TargetSchema.id == target_schema_id, TargetSchema.tenant_id == tenant_id)
    )
    if not target or target.project_id != project_id:
        raise ApiError("NOT_FOUND", "目标 Schema 不存在", 404)

    project = db.get(MigrationProject, project_id)
    if project and project.status == "ARCHIVED":
        raise ApiError("PROJECT_ARCHIVED", "项目已归档，禁止执行迁移", 409)

    mapping_ids = db.scalars(
        select(FieldMapping.source_schema_id)
        .where(FieldMapping.target_schema_id == target.id, FieldMapping.status == "APPROVED")
        .distinct()
    ).all()
    if len(mapping_ids) != 1:
        raise ApiError(
            "MIGRATION_NOT_READY",
            "迁移需要唯一数据源且映射已全部审批",
            422,
            {"approved_source_schemas": len(mapping_ids)},
        )
    source_schema = db.scalar(
        select(SourceSchema).where(SourceSchema.id == mapping_ids[0], SourceSchema.tenant_id == tenant_id)
    )
    if not source_schema:
        raise ApiError("NOT_FOUND", "源 Schema 不存在", 404)

    approved = {m.target_field for m in db.scalars(
        select(FieldMapping).where(
            FieldMapping.source_schema_id == source_schema.id,
            FieldMapping.target_schema_id == target.id,
            FieldMapping.status == "APPROVED",
        )
    )}
    missing_required = [f["name"] for f in target.fields if f.get("required") and f["name"] not in approved]
    if missing_required:
        raise ApiError(
            "MAPPING_INCOMPLETE",
            "必填字段未完成映射审批",
            422,
            {"unmapped_required": missing_required},
        )

    run = latest_run(db, project_id, target.id)
    if not run or run.status != "COMPLETED":
        raise ApiError("MIGRATION_NOT_READY", "必须先执行一次完整的数据质量校验", 422)

    pending_rules = int(
        db.scalar(
            select(func.count(TransformationRule.id)).where(
                TransformationRule.target_schema_id == target.id,
                TransformationRule.status != "APPROVED",
            )
        )
        or 0
    )
    if pending_rules:
        raise ApiError(
            "MIGRATION_NOT_READY",
            "存在未审批的清洗规则，不能执行迁移",
            422,
            {"pending_rules": pending_rules},
        )

    if idempotency_key:
        existing = db.scalar(
            select(MigrationBatch).where(
                MigrationBatch.project_id == project_id, MigrationBatch.idempotency_key == idempotency_key
            )
        )
        if existing:
            audit.log(
                db,
                tenant_id=tenant_id,
                project_id=project_id,
                action="migration.idempotent_hit",
                entity_type="migration_batch",
                entity_id=str(existing.id),
                actor=user,
                detail={"idempotency_key": idempotency_key, "status": existing.status},
                ip=ip,
                request_id=request_id,
            )
            return existing
    if inject_fault_at is not None and not settings.allow_fault_injection:
        raise ApiError("FORBIDDEN", "故障注入已关闭", 403)

    def _build(batch_no: int) -> MigrationBatch:
        return MigrationBatch(
            tenant_id=tenant_id,
            project_id=project_id,
            target_schema_id=target.id,
            source_schema_id=source_schema.id,
            validation_run_id=run.id,
            batch_no=batch_no,
            status="VALIDATING",
            idempotency_key=idempotency_key or f"auto-{uuid.uuid4().hex}",
            chunk_size=max(1, min(chunk_size, 5000)),
            injected_fault_at=inject_fault_at,
            dry_run=dry_run,
            quarantined=len(quarantined_row_ids(db, run.id)),
            created_by=user.id if user else None,
        )

    # 并发创建：幂等键唯一约束 + 批次号唯一约束 + 活跃批次唯一索引都会在 flush 时暴露冲突。
    # 用 SAVEPOINT 包住插入，冲突时回滚到保存点再决定「返回已有批次」还是「换号重试」，
    # 避免整个请求事务被标记为失败。
    batch: MigrationBatch | None = None
    for attempt in range(4):
        try:
            with db.begin_nested():
                batch = _build(_next_batch_no(db, project_id))
                db.add(batch)
                db.flush()
            break
        except IntegrityError as exc:
            batch = None
            if idempotency_key:
                existing = db.scalar(
                    select(MigrationBatch).where(
                        MigrationBatch.project_id == project_id,
                        MigrationBatch.idempotency_key == idempotency_key,
                    )
                )
                if existing:
                    audit.log(
                        db,
                        tenant_id=tenant_id,
                        project_id=project_id,
                        action="migration.idempotent_hit",
                        entity_type="migration_batch",
                        entity_id=str(existing.id),
                        actor=user,
                        detail={"idempotency_key": idempotency_key, "race": True, "status": existing.status},
                        ip=ip,
                        request_id=request_id,
                    )
                    return existing
            active = db.scalar(
                select(MigrationBatch).where(
                    MigrationBatch.target_schema_id == target.id,
                    MigrationBatch.status.in_(("VALIDATING", "READY", "RUNNING")),
                )
            )
            if active:
                raise ApiError(
                    "MIGRATION_CONFLICT",
                    "该目标表已有进行中的迁移批次",
                    409,
                    {"active_batch_id": str(active.id), "status": active.status, "batch_no": active.batch_no},
                ) from exc
            if attempt >= 3:
                raise ApiError("MIGRATION_CONFLICT", "批次号分配冲突，请重试", 409) from exc
    if batch is None:
        raise ApiError("MIGRATION_CONFLICT", "批次创建失败", 409)

    if not dry_run:
        ensure_target_table(db, target)
    batch.total_records = int(
        db.scalar(
            select(func.count(SourceRow.id)).where(
                SourceRow.source_schema_id == source_schema.id, SourceRow.is_empty.is_(False)
            )
        )
        or 0
    )
    batch.status = "READY"
    db.flush()
    audit.log(
        db,
        tenant_id=tenant_id,
        project_id=project_id,
        action="migration.created",
        entity_type="migration_batch",
        entity_id=str(batch.id),
        actor=user,
        detail={
            "batch_no": batch.batch_no,
            "target": target.physical_table,
            "total_records": batch.total_records,
            "quarantined": batch.quarantined,
            "dry_run": dry_run,
            "inject_fault_at": inject_fault_at,
        },
        ip=ip,
        request_id=request_id,
    )
    return batch


def _build_upsert_sql(target: TargetSchema) -> str:
    table = qident(target.physical_table)
    cols = [qident(f["name"]) for f in target.fields]
    all_cols = cols + ["_source_record_id", "_migration_id"]
    placeholders = ", ".join(f":{f['name']}" for f in target.fields)
    insert_cols = ", ".join(all_cols)
    values = f"{placeholders}, :_source_record_id, :_migration_id"
    nk = [qident(k) for k in target.natural_key]
    updates = [f"{c} = EXCLUDED.{c}" for c in cols if c not in nk]
    updates.append('"_row_version" = ' + f"{table}.\"_row_version\" + 1")
    updates.append('"_migration_id" = EXCLUDED."_migration_id"')
    updates.append('"_updated_at" = now()')
    return (
        f"INSERT INTO {table} ({insert_cols}) VALUES ({values}) "
        f"ON CONFLICT ({', '.join(nk)}) DO UPDATE SET {', '.join(updates)} "
        f"RETURNING id, (xmax = 0) AS inserted"
    )


def _target_key(values: dict[str, Any], target: TargetSchema) -> str:
    return "|".join(str(values.get(k)) for k in target.natural_key)


def _load_pre_images(db: Session, target: TargetSchema, items: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """按自然键读取目标表当前行，作为回滚时的还原快照。

    一次查询覆盖整个分片（OR 条件），避免逐行往返；快照含业务列与内部系统列。
    """
    if not items:
        return {}
    table = qident(target.physical_table)
    nk = target.natural_key
    clauses: list[str] = []
    params: dict[str, Any] = {}
    for idx, item in enumerate(items):
        parts = []
        for j, col in enumerate(nk):
            pname = f"k{idx}_{j}"
            parts.append(f"{qident(col)} = :{pname}")
            params[pname] = item["nk_values"].get(col)
        clauses.append("(" + " AND ".join(parts) + ")")
    sql = f'SELECT * FROM {table} WHERE ' + " OR ".join(clauses)
    rows = db.execute(text(sql), params).mappings().all()
    out: dict[str, dict[str, Any]] = {}
    for row in rows:
        key = "|".join(str(row[col]) for col in nk)
        out[key] = {k: jsonable(v) for k, v in row.items()}
    return out


_RECORD_MUTABLE = (
    "source_row_id",
    "pre_image",
    "target_table",
    "target_record_id",
    "status",
    "attempt",
    "error",
    "lineage",
    "duration_ms",
)


def _persist_records(
    db: Session, chunk_records: list[dict[str, Any]], known: dict[uuid.UUID, MigrationRecord]
) -> None:
    """写入迁移明细。同一 (batch_id, source_record_id) 只保留一条记录。

    - 首次执行：批量插入；
    - 断点重试：复用已有记录，原地更新状态/错误/尝试次数，避免唯一约束冲突，
      同时把 attempt 递增留痕，历史失败原因保留在上一次的 error_summary 中。
    """
    inserts: list[dict[str, Any]] = []
    for rec in chunk_records:
        prev = known.get(rec["source_record_id"])
        if prev is None:
            inserts.append(rec)
            continue
        for field in _RECORD_MUTABLE:
            if field in rec:
                setattr(prev, field, rec[field])
        prev.migrated_at = datetime.now(timezone.utc)
    if inserts:
        db.bulk_insert_mappings(MigrationRecord, inserts)  # type: ignore[arg-type]


def _rewind_checkpoint(last_row_number: int, failures: list[dict[str, Any]]) -> int:
    """断点必须停在最早失败行之前：断点越过失败行，重试就会跳过该行。

    只影响「落库的断点」，不影响本次循环的读取游标（同一次执行仍会继续处理后续分片）。
    """
    failed_rows = [int(f["row_number"]) for f in failures if f.get("row_number") is not None]
    if not failed_rows:
        return last_row_number
    return max(0, min(last_row_number, min(failed_rows) - 1))


def execute_batch(
    db: Session,
    *,
    batch: MigrationBatch,
    user: User | None = None,
    ip: str | None = None,
    request_id: str | None = None,
) -> MigrationBatch:
    # --- 执行权抢占 ---
    # 同一批次可能被两个请求（或重试与定时任务）同时触发。把「状态检查 + 置 RUNNING」
    # 放进行锁内做成原子操作；commit 后锁释放，后来者会读到 RUNNING 并收到 409。
    locked = db.scalar(select(MigrationBatch).where(MigrationBatch.id == batch.id).with_for_update())
    if locked is None:
        raise ApiError("NOT_FOUND", "迁移批次不存在", 404)
    batch = locked

    now = datetime.now(timezone.utc)
    original_status = batch.status
    if original_status == "RUNNING":
        started = batch.started_at or batch.created_at or now
        elapsed = (now - started).total_seconds()
        if elapsed < settings.migration_stale_seconds:
            raise ApiError(
                "MIGRATION_CONFLICT",
                "批次正在被其他 Worker 执行",
                409,
                {"status": batch.status, "started_at": started.isoformat(), "elapsed_seconds": int(elapsed)},
            )
        # 超过阈值仍停在 RUNNING：按 Worker 崩溃处理，允许接管（保留审计痕迹）
        audit.log(
            db,
            tenant_id=batch.tenant_id,
            project_id=batch.project_id,
            action="migration.stale_takeover",
            entity_type="migration_batch",
            entity_id=str(batch.id),
            actor=user,
            detail={"elapsed_seconds": int(elapsed), "previous_status": original_status},
            ip=ip,
            request_id=request_id,
        )
        batch.retry_count += 1
        original_status = "FAILED"
    elif original_status not in ("READY", "PARTIAL_SUCCESS", "FAILED"):
        raise ApiError("MIGRATION_NOT_READY", f"批次状态 {original_status} 不能执行", 422)
    elif original_status in ("PARTIAL_SUCCESS", "FAILED"):
        batch.retry_count += 1

    batch.status = "RUNNING"
    batch.started_at = now
    db.commit()

    target = db.get(TargetSchema, batch.target_schema_id)
    source_schema = db.get(SourceSchema, batch.source_schema_id)
    if not target or not source_schema:
        raise ApiError("NOT_FOUND", "Schema 缺失", 404)
    if not batch.dry_run:
        ensure_target_table(db, target)

    mappings = load_approved_mappings(db, source_schema.id, target.id)
    rules = load_approved_rules(db, target.id)
    ctx = build_context(db, rules, source_schema, target, batch.tenant_id)
    quarantined = quarantined_row_ids(db, batch.validation_run_id) if batch.validation_run_id else set()

    migrated = set(
        db.scalars(
            select(MigrationRecord.source_record_id).where(
                MigrationRecord.project_id == batch.project_id,
                MigrationRecord.status.in_(("SUCCESS", "UPDATED")),
            )
        ).all()
    )

    # 本批已有记录：已成功的行跳过；失败/跳过的行在重试时复用同一条 migration_record
    # （(batch_id, source_record_id) 唯一），只更新状态与错误信息，避免重复插入。
    batch_records = {
        r.source_record_id: r
        for r in db.scalars(select(MigrationRecord).where(MigrationRecord.batch_id == batch.id)).all()
    }
    settled_in_batch = {
        sid for sid, rec in batch_records.items() if rec.status in ("SUCCESS", "UPDATED", "SKIPPED_DUPLICATE")
    }
    is_retry = original_status in ("PARTIAL_SUCCESS", "FAILED")

    checkpoint = batch.checkpoint or {}
    last_row_number = int(checkpoint.get("last_row_number", 0))
    chunk_index = int(checkpoint.get("chunk_index", 0))
    succeeded = batch.succeeded
    updated = batch.updated
    failed = 0 if is_retry else batch.failed
    skipped = batch.skipped
    failures: list[dict[str, Any]] = [] if is_retry else list((batch.error_summary or {}).get("failures", []))
    if is_retry:
        batch.injected_fault_at = None  # fault injection is one-shot (demo only)
        failed_rows = [f["row_number"] for f in (batch.error_summary or {}).get("failures", []) if "row_number" in f]
        if failed_rows:
            # rewind the checkpoint to before the earliest failure so retry can re-process it
            last_row_number = min(last_row_number, min(failed_rows) - 1)

    upsert_sql = _build_upsert_sql(target)
    fields = target.fields

    while True:
        rows = db.scalars(
            select(SourceRow)
            .where(
                SourceRow.source_schema_id == source_schema.id,
                SourceRow.is_empty.is_(False),
                SourceRow.row_number > last_row_number,
            )
            .order_by(SourceRow.row_number)
            .limit(batch.chunk_size)
        ).all()
        if not rows:
            break

        prepared: list[dict[str, Any]] = []
        chunk_records: list[dict[str, Any]] = []
        for row in rows:
            last_row_number = max(last_row_number, row.row_number)
            if row.id in quarantined:
                continue
            if row.record_id in settled_in_batch:
                continue
            if row.record_id in migrated:
                skipped += 1
                chunk_records.append(
                    {
                        "tenant_id": batch.tenant_id,
                        "project_id": batch.project_id,
                        "batch_id": batch.id,
                        "source_row_id": row.id,
                        "source_record_id": row.record_id,
                        "target_table": target.physical_table,
                        "target_record_id": None,
                        "status": "SKIPPED_DUPLICATE",
                        "attempt": batch.retry_count + 1,
                        "error": "",
                        "lineage": {"reason": "source_record_already_migrated", "row_number": row.row_number},
                        "duration_ms": 0,
                    }
                )
                continue

            started = time.perf_counter()
            values, lineage_rules, errors = transform_row(row.data or {}, mappings, rules, ctx, fields)
            if errors:
                failed += 1
                failures.append({"row_number": row.row_number, "error": "; ".join(errors)})
                chunk_records.append(
                    {
                        "tenant_id": batch.tenant_id,
                        "project_id": batch.project_id,
                        "batch_id": batch.id,
                        "source_row_id": row.id,
                        "source_record_id": row.record_id,
                        "target_table": target.physical_table,
                        "target_record_id": None,
                        "status": "FAILED",
                        "attempt": batch.retry_count + 1,
                        "error": "; ".join(errors)[:1000],
                        "lineage": {"row_number": row.row_number, "errors": errors},
                        "duration_ms": int((time.perf_counter() - started) * 1000),
                    }
                )
                continue

            if batch.injected_fault_at and row.row_number == batch.injected_fault_at:
                failed += 1
                msg = f"Injected failure at row {row.row_number} (demo fault injection)"
                failures.append({"row_number": row.row_number, "error": msg})
                chunk_records.append(
                    {
                        "tenant_id": batch.tenant_id,
                        "project_id": batch.project_id,
                        "batch_id": batch.id,
                        "source_row_id": row.id,
                        "source_record_id": row.record_id,
                        "target_table": target.physical_table,
                        "target_record_id": None,
                        "status": "FAILED",
                        "attempt": batch.retry_count + 1,
                        "error": msg,
                        "lineage": {"row_number": row.row_number, "injected": True, "rules": lineage_rules},
                        "duration_ms": 0,
                    }
                )
                continue

            key = _target_key(values, target)
            params = {
                **{f["name"]: values.get(f["name"]) for f in fields},
                "_source_record_id": row.record_id,
                "_migration_id": batch.id,
            }
            prepared.append(
                {
                    "row": row,
                    "values": values,
                    "lineage_rules": lineage_rules,
                    "key": key,
                    "nk_values": {k: values.get(k) for k in target.natural_key},
                    "params": params,
                    "started": started,
                }
            )

        if batch.dry_run:
            succeeded += len(prepared)
            for item in prepared:
                chunk_records.append(
                    {
                        "tenant_id": batch.tenant_id,
                        "project_id": batch.project_id,
                        "batch_id": batch.id,
                        "source_row_id": item["row"].id,
                        "source_record_id": item["row"].record_id,
                        "target_table": target.physical_table,
                        "target_record_id": item["key"],
                        "status": "SUCCESS",
                        "attempt": batch.retry_count + 1,
                        "error": "",
                        "lineage": {"row_number": item["row"].row_number, "dry_run": True},
                        "duration_ms": 0,
                    }
                )
        elif prepared:
            pre_images = _load_pre_images(db, target, prepared)
            inserted: dict[str, tuple[int, bool]] = {}
            try:
                with db.begin_nested():
                    for item in prepared:
                        res = db.execute(text(upsert_sql), item["params"]).one()
                        inserted[item["key"]] = (int(res.id), bool(res.inserted))
            except Exception:  # noqa: BLE001 - isolate the failing row instead of losing the chunk
                for item in prepared:
                    try:
                        with db.begin_nested():
                            res = db.execute(text(upsert_sql), item["params"]).one()
                            inserted[item["key"]] = (int(res.id), bool(res.inserted))
                    except Exception as exc:  # noqa: BLE001
                        failed += 1
                        failures.append({"row_number": item["row"].row_number, "error": str(exc)[:500]})
                        chunk_records.append(
                            {
                                "tenant_id": batch.tenant_id,
                                "project_id": batch.project_id,
                                "batch_id": batch.id,
                                "source_row_id": item["row"].id,
                                "source_record_id": item["row"].record_id,
                                "target_table": target.physical_table,
                                "target_record_id": None,
                                "status": "FAILED",
                                "attempt": batch.retry_count + 1,
                                "error": str(exc)[:1000],
                                "lineage": {"row_number": item["row"].row_number},
                                "duration_ms": 0,
                            }
                        )

            for item in prepared:
                if item["key"] not in inserted:
                    continue
                target_id, was_insert = inserted[item["key"]]
                if was_insert:
                    succeeded += 1
                else:
                    updated += 1
                chunk_records.append(
                    {
                        "tenant_id": batch.tenant_id,
                        "project_id": batch.project_id,
                        "batch_id": batch.id,
                        "source_row_id": item["row"].id,
                        "source_record_id": item["row"].record_id,
                        "target_table": target.physical_table,
                        "target_record_id": item["key"],
                        "status": "SUCCESS" if was_insert else "UPDATED",
                        "attempt": batch.retry_count + 1,
                        "error": "",
                        "lineage": {
                            "source_file": source_schema.sheet_name,
                            "row_number": item["row"].row_number,
                            "source_record_id": str(item["row"].record_id),
                            "target_row_id": target_id,
                            "target_key": item["key"],
                            "rules": item["lineage_rules"],
                            "validation_run_id": str(batch.validation_run_id) if batch.validation_run_id else None,
                            "batch_no": batch.batch_no,
                            "migrated_at": datetime.now(timezone.utc).isoformat(),
                        },
                        "pre_image": pre_images.get(item["key"]),
                        "duration_ms": int((time.perf_counter() - item["started"]) * 1000),
                    }
                )

        if chunk_records:
            _persist_records(db, chunk_records, batch_records)
        chunk_index += 1
        batch.succeeded = succeeded
        batch.updated = updated
        batch.failed = failed
        batch.skipped = skipped
        batch.checkpoint = {
            "chunk_index": chunk_index,
            "last_row_number": _rewind_checkpoint(last_row_number, failures),
        }
        batch.error_summary = {"failures": failures[-50:]}
        db.commit()

    batch.finished_at = datetime.now(timezone.utc)
    batch.status = "COMPLETED" if failed == 0 else ("PARTIAL_SUCCESS" if succeeded + updated > 0 else "FAILED")
    batch.succeeded = succeeded
    batch.updated = updated
    batch.failed = failed
    batch.skipped = skipped
    batch.checkpoint = {
        "chunk_index": chunk_index,
        "last_row_number": _rewind_checkpoint(last_row_number, failures),
    }
    batch.error_summary = {"failures": failures[-100:], "failure_count": failed}
    db.flush()

    audit.log(
        db,
        tenant_id=batch.tenant_id,
        project_id=batch.project_id,
        action="migration.finished",
        entity_type="migration_batch",
        entity_id=str(batch.id),
        actor=user,
        detail={
            "status": batch.status,
            "succeeded": succeeded,
            "updated": updated,
            "failed": failed,
            "skipped": skipped,
            "retry_count": batch.retry_count,
        },
        ip=ip,
        request_id=request_id,
    )
    if not batch.dry_run:
        report = reporting.build_report(db, batch)
        batch.report = report
        db.flush()
    db.commit()
    return batch


def rollback_batch(
    db: Session,
    *,
    batch: MigrationBatch,
    user: User | None = None,
    confirm: bool = False,
    ip: str | None = None,
    request_id: str | None = None,
) -> dict[str, Any]:
    if not confirm:
        raise ApiError("VALIDATION_FAILED", "回滚需要 confirm=true", 422)
    # 锁住批次行：防止两个回滚请求并发执行，也防止与正在运行的重试互相覆盖状态
    locked = db.scalar(select(MigrationBatch).where(MigrationBatch.id == batch.id).with_for_update())
    if locked is None:
        raise ApiError("NOT_FOUND", "迁移批次不存在", 404)
    batch = locked
    if batch.status not in ("COMPLETED", "PARTIAL_SUCCESS", "FAILED"):
        raise ApiError("MIGRATION_NOT_READY", f"批次状态 {batch.status} 不能回滚", 422)
    batch.status = "ROLLING_BACK"
    db.flush()
    target = db.get(TargetSchema, batch.target_schema_id)
    if not target:
        raise ApiError("NOT_FOUND", "目标 Schema 存在异常", 404)
    table = qident(target.physical_table)
    nk = target.natural_key

    nk_select = ", ".join(qident(k) for k in nk)
    rows = db.execute(
        text(f'SELECT {nk_select}, "_row_version" FROM {table} WHERE "_migration_id" = :bid ORDER BY id'),
        {"bid": batch.id},
    ).mappings().all()
    owned = {"|".join(str(row[k]) for k in nk): row for row in rows}

    records = {
        r.target_record_id: r
        for r in db.scalars(select(MigrationRecord).where(MigrationRecord.batch_id == batch.id)).all()
        if r.target_record_id
    }
    if not records and not owned:
        batch.status = "ROLLED_BACK"
        db.flush()
        return {"deleted": 0, "restored": 0, "conflicts": [], "message": "目标区没有该批次数据"}

    now = datetime.now(timezone.utc)
    deletes: list[dict[str, Any]] = []
    restores: list[tuple[dict[str, Any], dict[str, Any]]] = []
    conflicts: list[dict[str, Any]] = []
    for key, record in records.items():
        if record.status not in ("SUCCESS", "UPDATED"):
            continue
        later = int(
            db.scalar(
                select(func.count(MigrationRecord.id)).where(
                    MigrationRecord.project_id == batch.project_id,
                    MigrationRecord.target_record_id == key,
                    MigrationRecord.batch_id != batch.id,
                    MigrationRecord.migrated_at > (batch.finished_at or batch.created_at),
                )
            )
            or 0
        )
        row = owned.get(key)
        if later:
            conflicts.append({"target_record_id": key, "row_version": 0, "later_batches": later})
            continue
        if row is None:
            # 行已不存在，或被其他批次改写并接管（_migration_id 不再指向本批次）
            conflicts.append({"target_record_id": key, "row_version": 0, "later_batches": 0, "reason": "ROW_TAKEN_OVER"})
            continue
        key_values = {k: row[k] for k in nk}
        version = int(row["_row_version"])
        if version <= 1:
            deletes.append(key_values)
        elif record.pre_image:
            restores.append((record.pre_image, key_values))
        else:
            conflicts.append({"target_record_id": key, "row_version": version, "later_batches": 0, "reason": "NO_PRE_IMAGE"})

    if conflicts:
        raise ApiError(
            "ROLLBACK_CONFLICT",
            f"{len(conflicts)} 行已被后续批次或业务修改，拒绝回滚",
            409,
            {"conflicts": conflicts[:50], "conflict_count": len(conflicts)},
        )

    business_fields = target.fields
    delete_sql = text(
        f'DELETE FROM {table} WHERE "_migration_id" = :bid AND '
        + " AND ".join(f"{qident(k)} = :w_{k}" for k in nk)
    )
    set_clause = ", ".join(f"{qident(f['name'])} = :v_{f['name']}" for f in business_fields)
    restore_sql = text(
        f'UPDATE {table} SET {set_clause}, "_source_record_id" = CAST(:src AS uuid), '
        f'"_migration_id" = CAST(:mid AS uuid), "_row_version" = :ver, "_updated_at" = now() WHERE '
        + " AND ".join(f"{qident(k)} = :w_{k}" for k in nk)
    )

    deleted = restored = 0
    for key_values in deletes:
        result = db.execute(delete_sql, {"bid": batch.id, **{f"w_{k}": v for k, v in key_values.items()}})
        deleted += result.rowcount or 0
    for pre_image, key_values in restores:
        params: dict[str, Any] = {**{f"w_{k}": v for k, v in key_values.items()}}
        for field in business_fields:
            params[f"v_{field['name']}"] = coerce_value(field, pre_image.get(field["name"]))
        params["src"] = pre_image.get("_source_record_id")
        params["mid"] = pre_image.get("_migration_id")
        params["ver"] = int(pre_image.get("_row_version") or 1)
        result = db.execute(restore_sql, params)
        restored += result.rowcount or 0

    expected = batch.succeeded + batch.updated
    if deleted + restored != expected:
        db.rollback()
        raise ApiError(
            "ROLLBACK_CONFLICT",
            "回滚行数与批次记录不一致，已回滚事务",
            409,
            {"deleted": deleted, "restored": restored, "expected": expected},
        )
    db.query(MigrationRecord).filter(MigrationRecord.batch_id == batch.id).update({"status": "ROLLED_BACK"})
    batch.status = "ROLLED_BACK"
    batch.report = {
        **(batch.report or {}),
        "rolled_back_at": now.isoformat(),
        "deleted": deleted,
        "restored": restored,
    }
    db.flush()
    audit.log(
        db,
        tenant_id=batch.tenant_id,
        project_id=batch.project_id,
        action="migration.rolled_back",
        entity_type="migration_batch",
        entity_id=str(batch.id),
        actor=user,
        detail={"deleted": deleted, "restored": restored, "batch_no": batch.batch_no},
        ip=ip,
        request_id=request_id,
    )
    db.commit()
    return {
        "deleted": deleted,
        "restored": restored,
        "conflicts": [],
        "message": f"回滚完成：删除新增 {deleted} 行，还原更新 {restored} 行",
    }


def batch_detail(db: Session, batch: MigrationBatch) -> dict[str, Any]:
    unresolved = 0
    if batch.validation_run_id:
        unresolved = int(
            db.scalar(
                select(func.count(ValidationResult.id)).where(
                    ValidationResult.run_id == batch.validation_run_id,
                    ValidationResult.is_quarantined.is_(True),
                )
            )
            or 0
        )
    return {
        "id": str(batch.id),
        "batch_no": batch.batch_no,
        "status": batch.status,
        "target_schema_id": str(batch.target_schema_id),
        "validation_run_id": str(batch.validation_run_id) if batch.validation_run_id else None,
        "idempotency_key": batch.idempotency_key,
        "total_records": batch.total_records,
        "succeeded": batch.succeeded,
        "updated": batch.updated,
        "failed": batch.failed,
        "skipped": batch.skipped,
        "quarantined": batch.quarantined,
        "chunk_size": batch.chunk_size,
        "retry_count": batch.retry_count,
        "checkpoint": batch.checkpoint,
        "dry_run": batch.dry_run,
        "injected_fault_at": batch.injected_fault_at,
        "error_summary": batch.error_summary,
        "report": batch.report,
        "started_at": batch.started_at,
        "finished_at": batch.finished_at,
        "created_at": batch.created_at,
        "unresolved_quarantine": unresolved,
    }
