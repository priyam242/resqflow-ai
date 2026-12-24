"""Phase 8 additive migration: unified conversation context & outbox execution columns.

Revision ID: 20261224_01
Revises: None
Create Date: 2026-12-24
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = "20261224_01"
down_revision = None
branch_labels = None
depends_on = None


def _has_col(table_name: str, col_name: str) -> bool:
    bind = op.get_bind()
    insp = inspect(bind)
    if not insp.has_table(table_name):
        return False
    return col_name in {c["name"] for c in insp.get_columns(table_name)}


def upgrade() -> None:
    if not _has_col("conversations", "preferred_language"):
        op.add_column("conversations", sa.Column("preferred_language", sa.String(length=16), nullable=True))
    if not _has_col("conversations", "last_meaningful_language"):
        op.add_column("conversations", sa.Column("last_meaningful_language", sa.String(length=16), nullable=True))
    if not _has_col("conversations", "context_json"):
        op.add_column("conversations", sa.Column("context_json", sa.JSON(), nullable=True))
    if not _has_col("conversations", "state_version"):
        op.add_column("conversations", sa.Column("state_version", sa.Integer(), server_default="1", nullable=False))
    if not _has_col("conversations", "proposal_version"):
        op.add_column("conversations", sa.Column("proposal_version", sa.Integer(), server_default="0", nullable=False))

    if not _has_col("tms_idempotency_records", "execution_state"):
        op.add_column(
            "tms_idempotency_records",
            sa.Column("execution_state", sa.String(length=32), server_default="PENDING", nullable=False),
        )
    if not _has_col("tms_idempotency_records", "lease_owner"):
        op.add_column("tms_idempotency_records", sa.Column("lease_owner", sa.String(length=64), nullable=True))
    if not _has_col("tms_idempotency_records", "lease_expires_at"):
        op.add_column(
            "tms_idempotency_records",
            sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        )
    if not _has_col("tms_idempotency_records", "proposal_version"):
        op.add_column(
            "tms_idempotency_records",
            sa.Column("proposal_version", sa.Integer(), server_default="0", nullable=False),
        )


def downgrade() -> None:
    op.drop_column("tms_idempotency_records", "proposal_version")
    op.drop_column("tms_idempotency_records", "lease_expires_at")
    op.drop_column("tms_idempotency_records", "lease_owner")
    op.drop_column("tms_idempotency_records", "execution_state")
    op.drop_column("conversations", "proposal_version")
    op.drop_column("conversations", "state_version")
    op.drop_column("conversations", "context_json")
    op.drop_column("conversations", "last_meaningful_language")
    op.drop_column("conversations", "preferred_language")
