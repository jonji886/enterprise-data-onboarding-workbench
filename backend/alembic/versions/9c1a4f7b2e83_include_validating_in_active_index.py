"""include validating in active batch index

批次插入时状态是 VALIDATING，只有 flush 之后才转 READY。
旧的索引谓词只覆盖 READY/RUNNING，因此两个并发创建请求会各自插入
一条 VALIDATING 行（互不冲突），随后同时转 READY 才报唯一冲突，
此时数据库里已经出现两条批次，幂等键不同就无法合并。

把 VALIDATING 纳入谓词后，「检查 + 插入」由数据库唯一索引保证原子性，
不再依赖先查后插的窗口。历史数据里同一目标表若已存在多条 VALIDATING，
先关闭（标 FAILED）较早的记录再重建索引。

Revision ID: 9c1a4f7b2e83
Revises: f0d2d2fd4401
Create Date: 2026-12-02 10:20:00.000000
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "9c1a4f7b2e83"
down_revision = "f0d2d2fd4401"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 保留每个目标表最早的一条活跃批次，其余标记 FAILED，避免建索引失败
    op.execute(
        """
        WITH ranked AS (
            SELECT id,
                   row_number() OVER (
                       PARTITION BY target_schema_id ORDER BY created_at, id
                   ) AS rn
            FROM migration_batches
            WHERE status IN ('VALIDATING', 'READY', 'RUNNING')
        )
        UPDATE migration_batches b
        SET status = 'FAILED',
            error_summary = COALESCE(b.error_summary, '{}'::jsonb)
                || '{"note": "auto-closed while rebuilding active batch index"}'::jsonb
        FROM ranked r
        WHERE b.id = r.id AND r.rn > 1
        """
    )
    op.drop_index("uq_batch_active_target", table_name="migration_batches")
    op.create_index(
        "uq_batch_active_target",
        "migration_batches",
        ["target_schema_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('VALIDATING', 'READY', 'RUNNING')"),
    )


def downgrade() -> None:
    op.drop_index("uq_batch_active_target", table_name="migration_batches")
    op.create_index(
        "uq_batch_active_target",
        "migration_batches",
        ["target_schema_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('READY', 'RUNNING')"),
    )
