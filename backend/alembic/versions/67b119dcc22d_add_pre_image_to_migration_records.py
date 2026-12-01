"""add pre_image to migration_records

Revision ID: 67b119dcc22d
Revises: c87f3693c18c
Create Date: 2026-12-02 02:52:34.554189

"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = '67b119dcc22d'
down_revision = 'c87f3693c18c'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("migration_records", sa.Column("pre_image", postgresql.JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("migration_records", "pre_image")
