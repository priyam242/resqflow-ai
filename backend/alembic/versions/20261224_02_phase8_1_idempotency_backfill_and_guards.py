"""Phase 8.1 forward repair migration: deterministic historical backfill & outbox guards.

Revision ID: 20261224_02
Revises: 20261224_01
Create Date: 2026-12-24
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

from app.database import backfill_historical_phase8_data

revision = "20261224_02"
down_revision = "20261224_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    backfill_historical_phase8_data(bind)

    insp = inspect(bind)
    if insp.has_table("conversations"):
        c_cols = {c["name"] for c in insp.get_columns("conversations")}
        if "state_version" in c_cols:
            bind.execute(sa.text("UPDATE conversations SET state_version = 1 WHERE state_version < 1"))
        if "proposal_version" in c_cols:
            bind.execute(sa.text("UPDATE conversations SET proposal_version = 0 WHERE proposal_version < 0"))


def downgrade() -> None:
    """Non-destructive downgrade: preserve backfilled audit states and conversation context."""
    return
