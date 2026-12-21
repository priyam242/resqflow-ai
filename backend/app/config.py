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

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings instance."""
    return Settings()
