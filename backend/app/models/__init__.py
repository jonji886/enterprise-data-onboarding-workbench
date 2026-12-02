from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    text,
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import Base


def _uuid() -> uuid.UUID:
    return uuid.uuid4()


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class Tenant(Base, TimestampMixin):
    __tablename__ = "tenants"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    slug: Mapped[str] = mapped_column(String(60), unique=True, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class User(Base, TimestampMixin):
    __tablename__ = "users"
    __table_args__ = (UniqueConstraint("tenant_id", "email", name="uq_users_tenant_email"),)
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False)
    email: Mapped[str] = mapped_column(String(255), nullable=False)
    full_name: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    hashed_password: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[str] = mapped_column(String(20), nullable=False, default="ENGINEER")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class MigrationProject(Base, TimestampMixin):
    __tablename__ = "migration_projects"
    __table_args__ = (
        CheckConstraint("status in ('ACTIVE','ARCHIVED')", name="ck_projects_status"),
        Index("ix_projects_tenant", "tenant_id", "created_at"),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    industry: Mapped[str] = mapped_column(String(40), nullable=False)
    source_system: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    target_system: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="ACTIVE", nullable=False)
    business_context: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class SourceFile(Base, TimestampMixin):
    __tablename__ = "source_files"
    __table_args__ = (
        UniqueConstraint("project_id", "content_sha256", "version", name="uq_source_files_hash_version"),
        Index("ix_source_files_project", "project_id", "created_at"),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False)
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("migration_projects.id", ondelete="RESTRICT"), nullable=False
    )
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    stored_path: Mapped[str] = mapped_column(String(500), nullable=False)
    content_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    mime_type: Mapped[str] = mapped_column(String(150), default="", nullable=False)
    extension: Mapped[str] = mapped_column(String(10), nullable=False)
    encoding: Mapped[str] = mapped_column(String(40), default="unknown", nullable=False)
    encoding_confidence: Mapped[Decimal] = mapped_column(Numeric(5, 4), default=Decimal("0"), nullable=False)
    sheet_names: Mapped[list[str]] = mapped_column(JSONB, default=list, nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="STORED", nullable=False)
    meta: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    uploaded_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class SourceSchema(Base, TimestampMixin):
    __tablename__ = "source_schemas"
    __table_args__ = (
        UniqueConstraint("source_file_id", "sheet_name", "version", name="uq_source_schema_version"),
        Index("ix_source_schemas_project", "project_id", "sheet_name"),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False)
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("migration_projects.id", ondelete="RESTRICT"), nullable=False
    )
    source_file_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("source_files.id", ondelete="RESTRICT"), nullable=False
    )
    sheet_name: Mapped[str] = mapped_column(String(160), nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    fields: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list, nullable=False)
    row_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    column_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    header_row: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    profile: Mapped[dict[str, Any] | None] = mapped_column(JSONB)

    file: Mapped[SourceFile] = relationship()


class SourceRow(Base):
    __tablename__ = "source_rows"
    __table_args__ = (
        UniqueConstraint("source_schema_id", "row_number", name="uq_source_rows_schema_row"),
        Index("ix_source_rows_schema", "source_schema_id", "row_number"),
        Index("ix_source_rows_project_hash", "project_id", "row_hash"),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False)
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("migration_projects.id", ondelete="RESTRICT"), nullable=False
    )
    source_file_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("source_files.id", ondelete="RESTRICT"), nullable=False
    )
    source_schema_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("source_schemas.id", ondelete="RESTRICT"), nullable=False
    )
    record_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), default=_uuid, nullable=False)
    sheet_name: Mapped[str] = mapped_column(String(160), nullable=False)
    row_number: Mapped[int] = mapped_column(Integer, nullable=False)
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    row_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    is_empty: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class TargetSchema(Base, TimestampMixin):
    __tablename__ = "target_schemas"
    __table_args__ = (
        UniqueConstraint("project_id", "industry", "entity", "version", name="uq_target_schema_version"),
        Index("ix_target_schemas_project", "project_id"),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False)
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("migration_projects.id", ondelete="RESTRICT"), nullable=False
    )
    industry: Mapped[str] = mapped_column(String(40), nullable=False)
    entity: Mapped[str] = mapped_column(String(60), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    physical_table: Mapped[str] = mapped_column(String(63), nullable=False)
    fields: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list, nullable=False)
    natural_key: Mapped[list[str]] = mapped_column(JSONB, default=list, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class FieldMapping(Base, TimestampMixin):
    __tablename__ = "field_mappings"
    __table_args__ = (
        CheckConstraint(
            "status in ('PENDING','SUGGESTED','APPROVED','REJECTED','NEEDS_REVIEW')", name="ck_mapping_status"
        ),
        Index("ix_field_mappings_lookup", "project_id", "target_schema_id", "status"),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False)
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("migration_projects.id", ondelete="RESTRICT"), nullable=False
    )
    source_schema_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("source_schemas.id", ondelete="RESTRICT"), nullable=False
    )
    target_schema_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("target_schemas.id", ondelete="RESTRICT"), nullable=False
    )
    source_field: Mapped[str | None] = mapped_column(String(160))
    target_field: Mapped[str] = mapped_column(String(160), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="PENDING", nullable=False)
    method: Mapped[str] = mapped_column(String(20), default="MANUAL", nullable=False)
    confidence: Mapped[Decimal] = mapped_column(Numeric(4, 3), default=Decimal("0"), nullable=False)
    business_meaning: Mapped[str] = mapped_column(Text, default="", nullable=False)
    reason: Mapped[str] = mapped_column(Text, default="", nullable=False)
    requires_confirmation: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    ai_task_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    mapping_group: Mapped[str | None] = mapped_column(String(60))
    transform_hint: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    review_note: Mapped[str] = mapped_column(Text, default="", nullable=False)


class TransformationRule(Base, TimestampMixin):
    __tablename__ = "transformation_rules"
    __table_args__ = (
        CheckConstraint("status in ('DRAFT','APPROVED','REJECTED')", name="ck_transform_rule_status"),
        Index("ix_transform_rules_target", "target_schema_id", "target_field", "priority"),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False)
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("migration_projects.id", ondelete="RESTRICT"), nullable=False
    )
    target_schema_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("target_schemas.id", ondelete="RESTRICT"), nullable=False
    )
    target_field: Mapped[str] = mapped_column(String(160), nullable=False)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    rule_type: Mapped[str] = mapped_column(String(40), nullable=False)
    config: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    priority: Mapped[int] = mapped_column(Integer, default=10, nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="DRAFT", nullable=False)
    rationale: Mapped[str] = mapped_column(Text, default="", nullable=False)
    ai_task_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    approved_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ValidationRule(Base, TimestampMixin):
    __tablename__ = "validation_rules"
    __table_args__ = (
        CheckConstraint("severity in ('ERROR','WARNING','INFO')", name="ck_validation_severity"),
        CheckConstraint("status in ('ACTIVE','INACTIVE')", name="ck_validation_status"),
        Index("ix_validation_rules_target", "target_schema_id", "severity"),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False)
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("migration_projects.id", ondelete="RESTRICT"), nullable=False
    )
    target_schema_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("target_schemas.id", ondelete="RESTRICT"), nullable=False
    )
    code: Mapped[str] = mapped_column(String(60), nullable=False)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    rule_type: Mapped[str] = mapped_column(String(40), nullable=False)
    target_fields: Mapped[list[str]] = mapped_column(JSONB, default=list, nullable=False)
    config: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    severity: Mapped[str] = mapped_column(String(10), default="ERROR", nullable=False)
    message_template: Mapped[str] = mapped_column(Text, default="", nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="ACTIVE", nullable=False)


class ValidationRun(Base, TimestampMixin):
    __tablename__ = "validation_runs"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False)
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("migration_projects.id", ondelete="RESTRICT"), nullable=False
    )
    target_schema_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("target_schemas.id", ondelete="RESTRICT"), nullable=False
    )
    source_schema_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("source_schemas.id", ondelete="RESTRICT"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(20), default="COMPLETED", nullable=False)
    rows_total: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    rows_passed: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    rows_failed: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    rows_quarantined: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    summary: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)


class ValidationResult(Base):
    __tablename__ = "validation_results"
    __table_args__ = (
        Index("ix_validation_results_run", "run_id", "severity", "status"),
        Index("ix_validation_results_project", "project_id", "is_quarantined"),
        Index("ix_validation_results_row", "source_row_id"),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False)
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("migration_projects.id", ondelete="RESTRICT"), nullable=False
    )
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("validation_runs.id", ondelete="RESTRICT"), nullable=False)
    rule_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("validation_rules.id", ondelete="RESTRICT")
    )
    rule_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    source_row_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("source_rows.id", ondelete="RESTRICT"), nullable=False
    )
    severity: Mapped[str] = mapped_column(String(10), nullable=False)
    status: Mapped[str] = mapped_column(String(10), default="FAIL", nullable=False)
    is_quarantined: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    message: Mapped[str] = mapped_column(Text, default="", nullable=False)
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    executed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    waived_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    waived_reason: Mapped[str] = mapped_column(Text, default="", nullable=False)


class MigrationBatch(Base, TimestampMixin):
    __tablename__ = "migration_batches"
    __table_args__ = (
        UniqueConstraint("project_id", "batch_no", name="uq_batch_no"),
        UniqueConstraint("project_id", "idempotency_key", name="uq_batch_idem"),
        CheckConstraint(
            "status in ('CREATED','VALIDATING','READY','RUNNING','COMPLETED','PARTIAL_SUCCESS','FAILED','ROLLING_BACK','ROLLED_BACK')",
            name="ck_batch_status",
        ),
        Index("ix_batches_project", "project_id", "created_at"),
        # 同一目标表同一时刻只允许一个「活跃」批次（部分唯一索引）。
        # VALIDATING 也是活跃态：批次刚插入时就是 VALIDATING，若索引不覆盖它，
        # 两个并发创建会各自插入 VALIDATING 行，随后一起转 READY 才冲突，窗口内已产生双批次。
        Index(
            "uq_batch_active_target",
            "target_schema_id",
            unique=True,
            postgresql_where=text("status IN ('VALIDATING', 'READY', 'RUNNING')"),
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False)
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("migration_projects.id", ondelete="RESTRICT"), nullable=False
    )
    target_schema_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("target_schemas.id", ondelete="RESTRICT"), nullable=False
    )
    source_schema_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("source_schemas.id", ondelete="RESTRICT"), nullable=False
    )
    validation_run_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("validation_runs.id", ondelete="SET NULL")
    )
    batch_no: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="CREATED", nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(120), nullable=False)
    total_records: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    succeeded: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    updated: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    failed: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    skipped: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    quarantined: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    chunk_size: Mapped[int] = mapped_column(Integer, default=500, nullable=False)
    checkpoint: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    retry_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    injected_fault_at: Mapped[int | None] = mapped_column(Integer)
    dry_run: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error_summary: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    report: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class MigrationRecord(Base):
    __tablename__ = "migration_records"
    __table_args__ = (
        UniqueConstraint("batch_id", "source_record_id", name="uq_migration_record_source"),
        Index("ix_migration_records_target", "project_id", "target_record_id"),
        Index("ix_migration_records_batch_status", "batch_id", "status"),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False)
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("migration_projects.id", ondelete="RESTRICT"), nullable=False
    )
    batch_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("migration_batches.id", ondelete="RESTRICT"), nullable=False
    )
    source_row_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("source_rows.id", ondelete="RESTRICT"), nullable=False
    )
    source_record_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    target_table: Mapped[str] = mapped_column(String(63), nullable=False)
    target_record_id: Mapped[str | None] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(30), nullable=False)
    attempt: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    error: Mapped[str] = mapped_column(Text, default="", nullable=False)
    lineage: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    # 更新已有目标行前的原值快照（回滚时按快照还原），插入行为空
    pre_image: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    migrated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class AuditLog(Base):
    __tablename__ = "audit_logs"
    __table_args__ = (Index("ix_audit_project_time", "project_id", "created_at"),)
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    project_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    actor_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    actor_email: Mapped[str] = mapped_column(String(255), default="system", nullable=False)
    action: Mapped[str] = mapped_column(String(80), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(60), nullable=False)
    entity_id: Mapped[str | None] = mapped_column(String(80))
    detail: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    ip: Mapped[str | None] = mapped_column(String(64))
    user_agent: Mapped[str | None] = mapped_column(String(300))
    request_id: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class AiTask(Base):
    __tablename__ = "ai_tasks"
    __table_args__ = (Index("ix_ai_tasks_project", "project_id", "created_at"),)
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    project_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    task_type: Mapped[str] = mapped_column(String(40), nullable=False)
    provider: Mapped[str] = mapped_column(String(40), nullable=False)
    model: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    prompt_version: Mapped[str] = mapped_column(String(40), default="", nullable=False)
    request: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    response_raw: Mapped[str] = mapped_column(Text, default="", nullable=False)
    parsed: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(20), default="PENDING", nullable=False)
    error: Mapped[str] = mapped_column(Text, default="", nullable=False)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    prompt_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    completion_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    injection_suspected: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class IndustryTemplate(Base, TimestampMixin):
    __tablename__ = "industry_templates"
    __table_args__ = (UniqueConstraint("code", "entity", "version", name="uq_industry_template"),)
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    code: Mapped[str] = mapped_column(String(40), nullable=False)
    entity: Mapped[str] = mapped_column(String(60), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    fields: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False)
    natural_key: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    default_rules: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    synonyms: Mapped[dict[str, list[str]]] = mapped_column(JSONB, default=dict, nullable=False)


class SchemaTemplate(Base, TimestampMixin):
    __tablename__ = "schema_templates"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False)
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("migration_projects.id", ondelete="RESTRICT"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    target_schema_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("target_schemas.id", ondelete="RESTRICT"), nullable=False
    )
    mappings: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)


class EvalRun(Base, TimestampMixin):
    __tablename__ = "eval_runs"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    provider: Mapped[str] = mapped_column(String(40), nullable=False)
    model: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    prompt_version: Mapped[str] = mapped_column(String(40), default="", nullable=False)
    dataset_version: Mapped[str] = mapped_column(String(40), default="", nullable=False)
    sample_count: Mapped[int] = mapped_column(Integer, nullable=False)
    metrics: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)


class ReconciliationRun(Base, TimestampMixin):
    """一次核对运行。checks 里存 12 个维度的结构化结果，details 只留样本，全量差异进明细表。"""

    __tablename__ = "reconciliation_runs"
    __table_args__ = (Index("ix_recon_runs_batch", "batch_id", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False)
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("migration_projects.id", ondelete="CASCADE"), nullable=False
    )
    batch_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("migration_batches.id", ondelete="CASCADE"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(16), default="PASS", nullable=False)
    check_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    failed_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    difference_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    checks: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list, nullable=False)
    summary: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class ReconciliationDifference(Base):
    """差异明细：每条对应一个可定位的偏差，带源/目标引用，支持从差异跳转到记录。"""

    __tablename__ = "reconciliation_differences"
    __table_args__ = (
        Index("ix_recon_diff_run", "run_id", "dimension"),
        Index("ix_recon_diff_batch", "batch_id", "difference_type"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("reconciliation_runs.id", ondelete="CASCADE"), nullable=False
    )
    batch_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("migration_batches.id", ondelete="CASCADE"), nullable=False
    )
    project_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    dimension: Mapped[str] = mapped_column(String(40), nullable=False)
    difference_type: Mapped[str] = mapped_column(String(32), nullable=False)
    severity: Mapped[str] = mapped_column(String(10), default="ERROR", nullable=False)
    source_ref: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    target_ref: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    expected: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    actual: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    detail: Mapped[str] = mapped_column(Text, default="", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="OPEN", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
