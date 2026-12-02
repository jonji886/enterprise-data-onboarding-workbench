"""reconciliation runs and differences

数据核对从「报告里的一段 json」升级为独立模块：每次核对落一条 run（12 个维度结果）
与明细差异表（可筛选、可导出、可从差异跳回源行/目标行）。

Revision ID: b4d7c1e9a502
Revises: 9c1a4f7b2e83
Create Date: 2026-12-02 10:45:00.000000
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "b4d7c1e9a502"
down_revision = "9c1a4f7b2e83"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "reconciliation_runs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("migration_projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("batch_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("migration_batches.id", ondelete="CASCADE"), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="PASS"),
        sa.Column("check_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("failed_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("difference_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("checks", postgresql.JSONB(), nullable=False, server_default="[]"),
        sa.Column("summary", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("duration_ms", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_recon_runs_batch", "reconciliation_runs", ["batch_id", "created_at"])

    op.create_table(
        "reconciliation_differences",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("run_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("reconciliation_runs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("batch_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("migration_batches.id", ondelete="CASCADE"), nullable=False),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("dimension", sa.String(40), nullable=False),
        sa.Column("difference_type", sa.String(32), nullable=False),
        sa.Column("severity", sa.String(10), nullable=False, server_default="ERROR"),
        sa.Column("source_ref", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("target_ref", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("expected", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("actual", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("detail", sa.Text(), nullable=False, server_default=""),
        sa.Column("status", sa.String(16), nullable=False, server_default="OPEN"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_recon_diff_run", "reconciliation_differences", ["run_id", "dimension"])
    op.create_index("ix_recon_diff_batch", "reconciliation_differences", ["batch_id", "difference_type"])


def downgrade() -> None:
    op.drop_index("ix_recon_diff_batch", table_name="reconciliation_differences")
    op.drop_index("ix_recon_diff_run", table_name="reconciliation_differences")
    op.drop_table("reconciliation_differences")
    op.drop_index("ix_recon_runs_batch", table_name="reconciliation_runs")
    op.drop_table("reconciliation_runs")
