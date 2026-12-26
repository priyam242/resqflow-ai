"""Health check, readiness probe, and non-secret runtime auth status endpoints."""

import os
import re

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import text

from ..config import get_settings
from ..database import get_engine

router = APIRouter(tags=["health"])


@router.get("/health")
def health_check(revision: bool = False) -> dict[str, str]:
    """Return fast liveness status without blocking on external databases or APIs."""
    result = {
        "status": "ok",
        "service": "resqflow-ai",
    }
    sha = os.getenv("RENDER_GIT_COMMIT", "")
    if revision and re.fullmatch(r"[0-9a-f]{40}", sha):
        result["revision"] = sha
    return result


@router.get("/ready")
def readiness_check() -> dict[str, str]:
    """Verify database connectivity without faking readiness on errors."""
    try:
        eng = get_engine()
        with eng.connect() as conn:
            conn.execute(text("SELECT 1"))
        return {
            "status": "ready",
            "service": "resqflow-ai",
            "database": eng.dialect.name,
        }
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Database readiness check failed ({type(exc).__name__}).",
        ) from exc


@router.get("/auth/ops-status")
def ops_auth_status() -> dict[str, object]:
    """Report non-secret status of Operations Console credential configuration."""
    settings = get_settings()
    configured = bool(settings.OPS_USERNAME.strip() and settings.OPS_PASSWORD.strip())
    return {
        "ops_auth_configured": configured,
        "app_env": settings.APP_ENV.strip().lower() or "development",
    }
