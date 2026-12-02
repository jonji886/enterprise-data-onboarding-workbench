"""allow rolling_back status

Revision ID: f0d2d2fd4401
Revises: 2bbdeaada0ef
Create Date: 2026-12-02 09:58:17.417762

"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = 'f0d2d2fd4401'
down_revision = '2bbdeaada0ef'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint("ck_batch_status", "migration_batches", type_="check")
    op.create_check_constraint(
        "ck_batch_status",
        "migration_batches",
        "status in ('CREATED','VALIDATING','READY','RUNNING','COMPLETED',"
        "'PARTIAL_SUCCESS','FAILED','ROLLING_BACK','ROLLED_BACK')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_batch_status", "migration_batches", type_="check")
    op.create_check_constraint(
        "ck_batch_status",
        "migration_batches",
        "status in ('CREATED','VALIDATING','READY','RUNNING','COMPLETED',"
        "'PARTIAL_SUCCESS','FAILED','ROLLED_BACK')",
    )
