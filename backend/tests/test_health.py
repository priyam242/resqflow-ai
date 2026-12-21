"""Health endpoint and zero-credential configuration tests."""

import sys
from pathlib import Path

from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.config import Settings  # noqa: E402
from app.main import app  # noqa: E402


def test_health_endpoint_returns_ok() -> None:
    """Verify GET /api/health returns HTTP 200 with expected JSON payload."""
    client = TestClient(app)
    response = client.get("/api/health")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "service": "resqflow-ai",
    }


def test_settings_start_without_env_file(tmp_path: Path) -> None:
    """Verify Settings initializes safely with no .env file and no secrets."""
    settings = Settings(_env_file=tmp_path / "missing.env")

    assert settings.APP_ENV == "development"
    assert settings.EVAL_ENABLED is False
    assert settings.DATABASE_URL == ""
    assert settings.TMS_API_KEY == ""
    assert settings.GEMINI_API_KEY == ""
