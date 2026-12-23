"""Adaptive Intelligence Gate 2 knowledge base and brand config ORM models."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, Boolean, DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from ..database import Base
from .shipment import utc_now


class ApprovedPattern(Base):
    """Human-approved multilingual expression pattern for deterministic Gate 2 lookup."""

    __tablename__ = "approved_patterns"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    pattern_text: Mapped[str] = mapped_column(Text, nullable=False)
    normalized_pattern: Mapped[str] = mapped_column(String(512), index=True, nullable=False)
    language: Mapped[str] = mapped_column(String(16), index=True, nullable=False)
    intent: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    slots_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    approved_by: Mapped[str] = mapped_column(String(128), nullable=False)
    usage_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )


class PatternCandidate(Base):
    """PII-free pattern candidate queued from Gate 3 AI fallback for human review."""

    __tablename__ = "pattern_candidates"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    scrubbed_sample: Mapped[str] = mapped_column(Text, nullable=False)
    proposed_pattern: Mapped[str] = mapped_column(String(512), nullable=False)
    language: Mapped[str] = mapped_column(String(16), index=True, nullable=False)
    proposed_intent: Mapped[str] = mapped_column(String(64), nullable=False)
    slots_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="pending_approval", index=True, nullable=False)
    reviewed_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class BrandConfig(Base):
    """Per-brand messaging tone and allowed action configuration."""

    __tablename__ = "brand_configs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    brand: Mapped[str] = mapped_column(String(128), unique=True, index=True, nullable=False)
    tone: Mapped[str] = mapped_column(String(64), default="helpful_concise", nullable=False)
    allowed_actions_json: Mapped[list | None] = mapped_column(JSON, nullable=True)
    languages_json: Mapped[list | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )
