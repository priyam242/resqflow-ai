"""Conversation and Message ORM models."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..database import Base
from .shipment import utc_now

_JSON_VARIANT = JSON().with_variant(JSONB(), "postgresql")


class Conversation(Base):
    """Customer recovery conversation tied to a tenant-scoped failed shipment."""

    __tablename__ = "conversations"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    shipment_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("shipments.id", ondelete="CASCADE"), index=True, nullable=False
    )
    awb: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    tms_api_key_hash: Mapped[str] = mapped_column(
        String(64), default="local_default", index=True, nullable=False
    )
    language: Mapped[str | None] = mapped_column(String(16), nullable=True)
    preferred_language: Mapped[str | None] = mapped_column(String(16), nullable=True)
    last_meaningful_language: Mapped[str | None] = mapped_column(String(16), nullable=True)
    state: Mapped[str] = mapped_column(String(64), default="init", nullable=False)
    assigned_mode: Mapped[str] = mapped_column(String(16), default="ai", nullable=False)
    reminder_sent: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    pending_action: Mapped[str | None] = mapped_column(String(64), nullable=True)
    pending_payload_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    context_json: Mapped[dict | None] = mapped_column(_JSON_VARIANT, nullable=True)
    state_version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    proposal_version: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    encrypted_tms_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    resolved_outcome: Mapped[str | None] = mapped_column(String(64), nullable=True)
    llm_calls_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    estimated_cost_inr: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )

    shipment: Mapped["Shipment"] = relationship(back_populates="conversations")  # type: ignore[name-defined]
    messages: Mapped[list[Message]] = relationship(
        back_populates="conversation", cascade="all, delete-orphan"
    )

    def __repr__(self) -> str:
        return (
            f"Conversation(id={self.id!r}, awb={self.awb!r}, "
            f"state={self.state!r}, assigned_mode={self.assigned_mode!r})"
        )


class Message(Base):
    """Individual message turn inside a recovery conversation."""

    __tablename__ = "messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    conversation_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("conversations.id", ondelete="CASCADE"), index=True, nullable=False
    )
    sender: Mapped[str] = mapped_column(String(16), nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    intent_detected: Mapped[str | None] = mapped_column(String(64), nullable=True)
    resolution_source: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )

    conversation: Mapped[Conversation] = relationship(back_populates="messages")
