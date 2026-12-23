"""Restricted, token-guarded maintenance trigger endpoint for external cron schedulers.

Separated from /api/ops/* so an external scheduler (e.g. GitHub Actions cron or
Render cron) can wake a sleeping free-tier web dyno and run bounded polling,
single-reminder escalation, and pending STOP retries WITHOUT holding or risking
global-admin Operations Console credentials.
"""

from __future__ import annotations

import secrets
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, status
from sqlalchemy.orm import Session

from ..config import get_settings
from ..database import get_db_session
from ..services.scheduler import run_maintenance_cycle

router = APIRouter(prefix="/maintenance", tags=["maintenance"])


def require_maintenance_token(
    x_maintenance_token: str | None = Header(default=None, alias="X-Maintenance-Token"),
) -> None:
    """Validate dedicated MAINTENANCE_TRIGGER_TOKEN in constant time (fail closed)."""
    expected = get_settings().MAINTENANCE_TRIGGER_TOKEN.strip()
    if not expected:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Maintenance trigger token is not configured.",
        )
    if not x_maintenance_token or not secrets.compare_digest(
        x_maintenance_token.strip().encode("utf-8"),
        expected.encode("utf-8"),
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid maintenance trigger token.",
        )


@router.post("/tick", dependencies=[Depends(require_maintenance_token)])
async def trigger_scheduled_maintenance(
    db: Session = Depends(get_db_session),
) -> dict[str, Any]:
    """Execute one bounded maintenance cycle and return non-PII aggregate counts only."""
    return await run_maintenance_cycle(db)
