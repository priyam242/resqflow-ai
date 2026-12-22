"""Environment configuration using Pydantic Settings."""

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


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
    ALLOWED_ORIGINS: str = "http://localhost:5173"
    REMINDER_DELAY_MINUTES: int = 60
    OPS_USERNAME: str = ""
    OPS_PASSWORD: str = Field(default="", repr=False)
    APP_SECRET_KEY: str = Field(default="", repr=False)
    TMS_WEBHOOK_ENABLED: bool = False
    TMS_WEBHOOK_SECRET: str = Field(default="", repr=False)
    BACKGROUND_WORKER_ENABLED: bool = False
    BACKGROUND_POLL_INTERVAL_SECONDS: int = 300

    model_config = SettingsConfigDict(
        env_file=".env",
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


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings instance."""
    return Settings()
