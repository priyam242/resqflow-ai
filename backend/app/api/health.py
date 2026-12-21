"""Health check endpoint for ResQFlow AI."""

from fastapi import APIRouter

router = APIRouter(tags=["health"])


@router.get("/health")
def health_check() -> dict[str, str]:
    """Return liveness status without touching external databases or APIs."""
    return {
        "status": "ok",
        "service": "resqflow-ai",
    }
