"""Privacy-safe persistent runtime telemetry for external integrations and scheduler runs."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, DateTime, Float, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from ..database import Base
from .shipment import utc_now


class IntegrationHealthRecord(Base):
    """Stores aggregated non-PII, secret-free runtime health telemetry per subsystem."""

    __tablename__ = "integration_health_records"

    subsystem: Mapped[str] = mapped_column(String(64), primary_key=True)
    last_attempt_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_success_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_failure_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_status: Mapped[str] = mapped_column(
        String(32), default="never_verified", nullable=False
    )
    last_error_category: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_trigger_source: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_duration_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    total_attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    total_successes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    total_failures: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    total_rate_limits: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    details_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )
