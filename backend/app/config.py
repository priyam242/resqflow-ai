"""Environment configuration using Pydantic Settings."""

from functools import lru_cache
import os
from pathlib import Path
from typing import Any

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

_REPO_ROOT = Path(__file__).resolve().parents[2]
_ENV_FILE = _REPO_ROOT / ".env"
DEFAULT_GEMINI_MODEL = "gemini-2.5-flash"


class Settings(BaseSettings):
    """Application settings loaded from environment variables or optional .env file.

    All external service credentials default to empty strings so the Phase 1
    health endpoint starts cleanly without external dependencies.
    """

    APP_ENV: str = "development"
    DATABASE_URL: str = Field(default="", repr=False)
    TMS_BASE_URL: str = ""
    TMS_API_KEY: str = Field(default="", repr=False)
    LLM_PROVIDER: str = "gemini"
    GEMINI_API_KEY: str = Field(default="", repr=False)
    GEMINI_MODEL: str = ""
    EVAL_ENABLED: bool = False
    CONVERSATION_ENGINE_VERSION: str = "v2"
    ALLOWED_ORIGINS: str = "http://localhost:5173"
    REMINDER_DELAY_MINUTES: int = 60
    OPS_USERNAME: str = ""
    OPS_PASSWORD: str = Field(default="", repr=False)
    APP_SECRET_KEY: str = Field(default="", repr=False)
    TMS_WEBHOOK_ENABLED: bool = False
    TMS_WEBHOOK_SECRET: str = Field(default="", repr=False)
    BACKGROUND_WORKER_ENABLED: bool = False
    BACKGROUND_POLL_INTERVAL_SECONDS: int = 300
    MAINTENANCE_TRIGGER_TOKEN: str = Field(default="", repr=False)

    model_config = SettingsConfigDict(
        env_file=str(_ENV_FILE),
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )


_INSECURE_SECRET_VALUES = {
    "",
    "replace-with-local-random-secret",
    "resqflow-local-fallback-secret-key",
    "changeme",
    "secret",
}
_INSECURE_PASSWORD_VALUES = {
    "",
    "changeme",
    "password",
    "admin",
    "replace-with-ops-password",
}


def validate_runtime_settings(settings: Settings | None = None) -> None:
    """Fail closed when running in production with missing or unsafe core settings."""
    cfg = settings or get_settings()
    if cfg.APP_ENV.strip().lower() != "production":
        return

    errors: list[str] = []
    db_url = cfg.DATABASE_URL.strip()
    if not db_url or db_url.lower().startswith("sqlite:"):
        errors.append("DATABASE_URL must point to PostgreSQL (ephemeral SQLite is disallowed in production)")

    secret = cfg.APP_SECRET_KEY.strip()
    if secret in _INSECURE_SECRET_VALUES or len(secret) < 16:
        errors.append("APP_SECRET_KEY must be set to a non-default secret (>= 16 characters) in production")

    ops_user = cfg.OPS_USERNAME.strip()
    ops_pass = cfg.OPS_PASSWORD.strip()
    if not ops_user or ops_pass.lower() in _INSECURE_PASSWORD_VALUES or len(ops_pass) < 8:
        errors.append("OPS_USERNAME and strong OPS_PASSWORD (>= 8 characters) must be configured in production")

    if errors:
        raise RuntimeError("Unsafe production configuration: " + "; ".join(errors))


def get_effective_gemini_model(settings: Settings | None = None) -> str:
    """Resolve effective Gemini model from Settings (env > .env > DEFAULT_GEMINI_MODEL).

    Canonicalizes UI display names with spaces (e.g. 'Gemini 3.5 Flash Lite') into
    API model identifiers ('gemini-3.5-flash-lite') without mutating .env.
    """
    cfg = settings or get_settings()
    raw = cfg.GEMINI_MODEL.strip()
    if not raw:
        return DEFAULT_GEMINI_MODEL
    if " " in raw:
        return "-".join(raw.lower().split())
    return raw


def get_gemini_runtime_status(settings: Settings | None = None) -> dict[str, Any]:
    """Return non-secret Gemini configuration metadata (never exposes keys)."""
    cfg = settings or get_settings()
    env_model = os.environ.get("GEMINI_MODEL", "").strip()
    cfg_model = cfg.GEMINI_MODEL.strip()
    if env_model:
        source = "env"
    elif cfg_model:
        source = ".env"
    else:
        source = "default"
    effective = get_effective_gemini_model(cfg)
    return {
        "provider": cfg.LLM_PROVIDER.strip() or "gemini",
        "model": effective,
        "source": source,
        "canonicalized_from_display_name": bool(cfg_model and effective != cfg_model),
        "configured": bool(cfg.GEMINI_API_KEY.strip()),
    }


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings instance."""
    return Settings()
