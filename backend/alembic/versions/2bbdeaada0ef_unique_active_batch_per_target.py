"""unique active batch per target

同一目标表同一时刻只允许一个 READY/RUNNING 批次。
否则两个批次会并发 UPSERT 同一批自然键，导致后写覆盖先写、
pre_image 与最终值不一致，回滚时无法判断归属。

Revision ID: 2bbdeaada0ef
Revises: 67b119dcc22d
Create Date: 2026-12-02 09:57:37.176417
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "2bbdeaada0ef"
down_revision = "67b119dcc22d"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 历史脏数据兜底：把长期停在 READY/RUNNING 的批次标记为 FAILED，
    # 否则唯一索引创建会失败。
    op.execute(
        """
        UPDATE migration_batches
        SET status = 'FAILED',
            error_summary = COALESCE(error_summary, '{}'::jsonb)
                || '{"note": "auto-closed before unique active index"}'::jsonb
        WHERE status IN ('READY', 'RUNNING')
          AND created_at < now() - interval '1 hour'
        """
    )
    op.create_index(
        "uq_batch_active_target",
        "migration_batches",
        ["target_schema_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('READY', 'RUNNING')"),
    )


def downgrade() -> None:
    op.drop_index("uq_batch_active_target", table_name="migration_batches")
