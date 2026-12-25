"""Canonical conversation state definitions, context model, and legacy mapping."""

from __future__ import annotations

from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, Field

from .proposals import ActionProposal


class ConversationStage(StrEnum):
    """Explicit centralized workflow states for Phase 8 V2 state machine."""

    NDR_RECEIVED = "NDR_RECEIVED"
    AWAITING_REPLY = "AWAITING_REPLY"
    UNDERSTANDING_INTENT = "UNDERSTANDING_INTENT"
    AWAITING_DATE = "AWAITING_DATE"
    AWAITING_SLOT = "AWAITING_SLOT"
    AWAITING_ADDRESS = "AWAITING_ADDRESS"
    AWAITING_PINCODE = "AWAITING_PINCODE"
    AWAITING_CONFIRMATION = "AWAITING_CONFIRMATION"
    EXECUTION_PENDING = "EXECUTION_PENDING"
    EXECUTING = "EXECUTING"
    RECONCILING = "RECONCILING"
    RESOLVED = "RESOLVED"
    HUMAN_ACTIVE = "HUMAN_ACTIVE"
    OPTED_OUT = "OPTED_OUT"
    FAILED_REVIEW = "FAILED_REVIEW"


OwnershipMode = Literal["ai", "human"]
LanguageCode = Literal["en", "hi", "hinglish", "ta"]


_STAGE_TO_LEGACY: dict[ConversationStage, str] = {
    ConversationStage.NDR_RECEIVED: "init",
    ConversationStage.AWAITING_REPLY: "awaiting_reply",
    ConversationStage.UNDERSTANDING_INTENT: "awaiting_reply",
    ConversationStage.AWAITING_DATE: "awaiting_date",
    ConversationStage.AWAITING_SLOT: "awaiting_slot",
    ConversationStage.AWAITING_ADDRESS: "awaiting_reply",
    ConversationStage.AWAITING_PINCODE: "awaiting_pincode",
    ConversationStage.AWAITING_CONFIRMATION: "awaiting_confirmation",
    ConversationStage.EXECUTION_PENDING: "processing_confirmation",
    ConversationStage.EXECUTING: "processing_confirmation",
    ConversationStage.RECONCILING: "processing_confirmation",
    ConversationStage.RESOLVED: "resolved",
    ConversationStage.HUMAN_ACTIVE: "human_active",
    ConversationStage.OPTED_OUT: "resolved",
    ConversationStage.FAILED_REVIEW: "human_active",
}


def to_legacy_state(
    stage: ConversationStage,
    *,
    resolved_outcome: str | None = None,
) -> str:
    """Map canonical ConversationStage to existing API/DB legacy state string."""
    if stage == ConversationStage.FAILED_REVIEW and resolved_outcome == "close_politely":
        return "escalated_abuse"
    if stage == ConversationStage.FAILED_REVIEW and resolved_outcome == "no_reply":
        return "escalated_no_reply"
    return _STAGE_TO_LEGACY.get(stage, "awaiting_reply")


def from_legacy_state(
    raw_state: str | None,
    *,
    opted_out: bool = False,
    assigned_mode: str = "ai",
    pending_action: str | None = None,
    resolved_outcome: str | None = None,
) -> ConversationStage:
    """Convert persisted legacy DB state string into canonical ConversationStage."""
    if opted_out or resolved_outcome == "opt_out":
        return ConversationStage.OPTED_OUT
    norm = (raw_state or "").strip().lower()
    if norm in {"init", "ndr_received"}:
        return ConversationStage.NDR_RECEIVED
    if norm == "awaiting_date":
        return ConversationStage.AWAITING_DATE
    if norm == "awaiting_slot":
        return ConversationStage.AWAITING_SLOT
    if norm == "awaiting_pincode":
        return ConversationStage.AWAITING_PINCODE
    if norm == "awaiting_confirmation" and pending_action:
        return ConversationStage.AWAITING_CONFIRMATION
    if norm == "processing_confirmation":
        return ConversationStage.EXECUTING
    if norm == "resolved":
        return ConversationStage.RESOLVED
    if norm in {"escalated_abuse", "escalated_no_reply", "failed_review"}:
        return ConversationStage.FAILED_REVIEW
    if norm == "human_active" or assigned_mode == "human":
        return ConversationStage.HUMAN_ACTIVE
    return ConversationStage.AWAITING_REPLY


class ConversationContextModel(BaseModel):
    """Structured workflow memory preserved across turns, corrections, and restarts."""

    conversation_id: str
    tenant_scope: str = "local_default"
    shipment_identity: str
    preferred_language: LanguageCode = "en"
    last_meaningful_language: LanguageCode = "en"
    current_intent: str | None = None
    supplied_entities: dict[str, Any] = Field(default_factory=dict)
    requested_date: str | None = None
    requested_hour: int | None = None
    requested_minute: int | None = None
    requested_slot: str | None = None
    address_draft: dict[str, str] = Field(default_factory=dict)
    pincode: str | None = None
    missing_fields: list[str] = Field(default_factory=list)
    current_proposal: ActionProposal | None = None
    proposal_version: int = 0
    deferred_proposal_version: int | None = None
    confirmation_status: Literal[
        "not_required", "required_pending", "confirmed", "rejected", "superseded", "duplicate_ignored"
    ] = "not_required"
    clarification_count: int = 0
    last_clarify_signature: str | None = None
    ownership: OwnershipMode = "ai"
    opted_out: bool = False
    last_successful_action: str | None = None
    last_action_fingerprint: str | None = None
    resolved_outcome: str | None = None
    state_version: int = 1
    inbound_event_ids: list[str] = Field(default_factory=list)
    last_updated_iso: str | None = None
