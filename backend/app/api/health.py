"""Health check and non-secret runtime auth status endpoints for ResQFlow AI."""

from fastapi import APIRouter

from ..config import get_settings

router = APIRouter(tags=["health"])


@router.get("/health")
def health_check() -> dict[str, str]:
    """Return liveness status without touching external databases or APIs."""
    return {
        "status": "ok",
        "service": "resqflow-ai",
    }


@router.get("/auth/ops-status")
def ops_auth_status() -> dict[str, object]:
    """Report non-secret status of Operations Console credential configuration."""
    settings = get_settings()
    configured = bool(settings.OPS_USERNAME.strip() and settings.OPS_PASSWORD.strip())
    return {
        "ops_auth_configured": configured,
        "app_env": settings.APP_ENV.strip().lower() or "development",
    }
