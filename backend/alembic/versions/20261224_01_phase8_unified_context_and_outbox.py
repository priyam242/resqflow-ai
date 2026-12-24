"""Phase 8 additive migration: bootstrap missing tables, context & outbox columns.

Revision ID: 20261224_01
Revises: None
Create Date: 2026-12-24
"""
from __future__ import annotations

import os

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect
from sqlalchemy.dialects import postgresql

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
    bind = op.get_bind()
    insp = inspect(bind)

    # Support empty-database bootstrap cleanly without altering pre-existing tables.
    required_base_tables = {
        "shipments",
        "shipment_timeline_events",
        "conversations",
        "messages",
        "tms_idempotency_records",
        "approved_patterns",
        "pattern_candidates",
        "brand_configs",
        "integration_health_records",
    }
    if not required_base_tables.issubset(set(insp.get_table_names())):
        from app import models  # noqa: F401
        from app.database import Base

        Base.metadata.create_all(bind=bind, checkfirst=True)

    json_variant = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")

    if not _has_col("conversations", "preferred_language"):
        op.add_column("conversations", sa.Column("preferred_language", sa.String(length=16), nullable=True))
    if not _has_col("conversations", "last_meaningful_language"):
        op.add_column("conversations", sa.Column("last_meaningful_language", sa.String(length=16), nullable=True))
    if not _has_col("conversations", "context_json"):
        op.add_column("conversations", sa.Column("context_json", json_variant, nullable=True))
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
    """Retain columns/data by default; only drop columns when explicitly opted in for SQLite unit tests."""
    bind = op.get_bind()
    allow_destructive = os.environ.get("RESQFLOW_ALLOW_DESTRUCTIVE_DOWNGRADE", "") == "1"
    if bind.dialect.name == "postgresql" or not allow_destructive:
        # Non-destructive production-safe rollback: preserve conversation memory & outbox columns.
        return
    for col in ("proposal_version", "lease_expires_at", "lease_owner", "execution_state"):
        if _has_col("tms_idempotency_records", col):
            op.drop_column("tms_idempotency_records", col)
    for col in ("proposal_version", "state_version", "context_json", "last_meaningful_language", "preferred_language"):
        if _has_col("conversations", col):
            op.drop_column("conversations", col)
