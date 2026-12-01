from __future__ import annotations

from typing import Any

from app.models import (
    AiTask,
    AuditLog,
    FieldMapping,
    MigrationBatch,
    MigrationProject,
    SourceFile,
    SourceSchema,
    TargetSchema,
    TransformationRule,
    ValidationResult,
    ValidationRule,
    ValidationRun,
)


def dt(value: Any) -> str | None:
    return value.isoformat() if value else None


def project(p: MigrationProject) -> dict[str, Any]:
    return {
        "id": str(p.id),
        "name": p.name,
        "description": p.description,
        "industry": p.industry,
        "source_system": p.source_system,
        "target_system": p.target_system,
        "status": p.status,
        "business_context": p.business_context,
        "created_at": dt(p.created_at),
        "updated_at": dt(p.updated_at),
    }


def file(f: SourceFile, duplicate: bool = False) -> dict[str, Any]:
    return {
        "id": str(f.id),
        "project_id": str(f.project_id),
        "original_filename": f.original_filename,
        "size_bytes": f.size_bytes,
        "content_sha256": f.content_sha256,
        "mime_type": f.mime_type,
        "extension": f.extension,
        "encoding": f.encoding,
        "encoding_confidence": float(f.encoding_confidence or 0),
        "sheet_names": f.sheet_names,
        "version": f.version,
        "status": f.status,
        "meta": f.meta,
        "uploaded_at": dt(f.created_at),
        "duplicate": duplicate,
    }


def source_schema(s: SourceSchema, with_fields: bool = True) -> dict[str, Any]:
    return {
        "id": str(s.id),
        "project_id": str(s.project_id),
        "source_file_id": str(s.source_file_id),
        "sheet_name": s.sheet_name,
        "version": s.version,
        "row_count": s.row_count,
        "column_count": s.column_count,
        "header_row": s.header_row,
        "is_active": s.is_active,
        "fields": s.fields if with_fields else [{"name": f["name"], "inferred_type": f["inferred_type"]} for f in s.fields],
        "created_at": dt(s.created_at),
    }


def target_schema(t: TargetSchema) -> dict[str, Any]:
    return {
        "id": str(t.id),
        "project_id": str(t.project_id),
        "industry": t.industry,
        "entity": t.entity,
        "name": t.name,
        "version": t.version,
        "physical_table": t.physical_table,
        "fields": t.fields,
        "natural_key": t.natural_key,
        "is_active": t.is_active,
        "created_at": dt(t.created_at),
    }


def mapping(m: FieldMapping) -> dict[str, Any]:
    return {
        "id": str(m.id),
        "project_id": str(m.project_id),
        "source_schema_id": str(m.source_schema_id),
        "target_schema_id": str(m.target_schema_id),
        "source_field": m.source_field,
        "target_field": m.target_field,
        "status": m.status,
        "method": m.method,
        "confidence": float(m.confidence or 0),
        "business_meaning": m.business_meaning,
        "reason": m.reason,
        "requires_confirmation": m.requires_confirmation,
        "ai_task_id": str(m.ai_task_id) if m.ai_task_id else None,
        "version": m.version,
        "reviewed_by": str(m.reviewed_by) if m.reviewed_by else None,
        "reviewed_at": dt(m.reviewed_at),
        "review_note": m.review_note,
        "updated_at": dt(m.updated_at),
    }


def transform_rule(r: TransformationRule) -> dict[str, Any]:
    return {
        "id": str(r.id),
        "project_id": str(r.project_id),
        "target_schema_id": str(r.target_schema_id),
        "target_field": r.target_field,
        "name": r.name,
        "rule_type": r.rule_type,
        "config": r.config,
        "priority": r.priority,
        "version": r.version,
        "status": r.status,
        "rationale": r.rationale,
        "ai_task_id": str(r.ai_task_id) if r.ai_task_id else None,
        "approved_at": dt(r.approved_at),
    }


def validation_rule(r: ValidationRule) -> dict[str, Any]:
    return {
        "id": str(r.id),
        "project_id": str(r.project_id),
        "target_schema_id": str(r.target_schema_id),
        "code": r.code,
        "name": r.name,
        "rule_type": r.rule_type,
        "target_fields": r.target_fields,
        "config": r.config,
        "severity": r.severity,
        "message_template": r.message_template,
        "version": r.version,
        "status": r.status,
    }


def validation_run(r: ValidationRun) -> dict[str, Any]:
    return {
        "id": str(r.id),
        "project_id": str(r.project_id),
        "target_schema_id": str(r.target_schema_id),
        "source_schema_id": str(r.source_schema_id),
        "status": r.status,
        "rows_total": r.rows_total,
        "rows_passed": r.rows_passed,
        "rows_failed": r.rows_failed,
        "rows_quarantined": r.rows_quarantined,
        "duration_ms": r.duration_ms,
        "summary": r.summary,
        "created_at": dt(r.created_at),
    }


def validation_result(r: ValidationResult) -> dict[str, Any]:
    return {
        "id": str(r.id),
        "run_id": str(r.run_id),
        "rule_id": str(r.rule_id) if r.rule_id else None,
        "rule_version": r.rule_version,
        "source_row_id": str(r.source_row_id),
        "severity": r.severity,
        "status": r.status,
        "is_quarantined": r.is_quarantined,
        "message": r.message,
        "details": r.details,
        "executed_at": dt(r.executed_at),
        "waived_reason": r.waived_reason,
    }


def batch(b: MigrationBatch) -> dict[str, Any]:
    return batch_detail_safe(b)


def batch_detail_safe(b: MigrationBatch) -> dict[str, Any]:
    return {
        "id": str(b.id),
        "project_id": str(b.project_id),
        "batch_no": b.batch_no,
        "status": b.status,
        "target_schema_id": str(b.target_schema_id),
        "validation_run_id": str(b.validation_run_id) if b.validation_run_id else None,
        "idempotency_key": b.idempotency_key,
        "total_records": b.total_records,
        "succeeded": b.succeeded,
        "updated": b.updated,
        "failed": b.failed,
        "skipped": b.skipped,
        "quarantined": b.quarantined,
        "chunk_size": b.chunk_size,
        "retry_count": b.retry_count,
        "checkpoint": b.checkpoint,
        "dry_run": b.dry_run,
        "injected_fault_at": b.injected_fault_at,
        "error_summary": b.error_summary,
        "started_at": dt(b.started_at),
        "finished_at": dt(b.finished_at),
        "created_at": dt(b.created_at),
        "report": b.report,
    }


def migration_record(r) -> dict[str, Any]:
    return {
        "id": str(r.id),
        "batch_id": str(r.batch_id),
        "source_row_id": str(r.source_row_id),
        "source_record_id": str(r.source_record_id),
        "target_table": r.target_table,
        "target_record_id": r.target_record_id,
        "status": r.status,
        "attempt": r.attempt,
        "error": r.error,
        "lineage": r.lineage,
        "duration_ms": r.duration_ms,
        "migrated_at": dt(r.migrated_at),
    }


def audit_log(a: AuditLog) -> dict[str, Any]:
    return {
        "id": str(a.id),
        "action": a.action,
        "actor_email": a.actor_email,
        "entity_type": a.entity_type,
        "entity_id": a.entity_id,
        "detail": a.detail,
        "ip": a.ip,
        "created_at": dt(a.created_at),
    }


def ai_task(t: AiTask) -> dict[str, Any]:
    return {
        "id": str(t.id),
        "task_type": t.task_type,
        "provider": t.provider,
        "model": t.model,
        "prompt_version": t.prompt_version,
        "status": t.status,
        "error": t.error,
        "latency_ms": t.latency_ms,
        "prompt_tokens": t.prompt_tokens,
        "completion_tokens": t.completion_tokens,
        "injection_suspected": t.injection_suspected,
        "request": t.request,
        "parsed": t.parsed,
        "created_at": dt(t.created_at),
    }
