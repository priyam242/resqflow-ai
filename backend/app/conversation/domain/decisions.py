"""Structured decision contract returned by process_turn."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from .events import ExecutionCommand
from .proposals import ActionProposal
from .state import ConversationContextModel, ConversationStage


class ConversationDecision(BaseModel):
    """Deterministic output returned by the shared conversation core engine."""

    next_stage: ConversationStage
    legacy_state: str
    updated_context: ConversationContextModel
    detected_intent: str
    extracted_entities: dict[str, Any] = Field(default_factory=dict)
    missing_information: list[str] = Field(default_factory=list)
    conflicts_and_corrections: list[str] = Field(default_factory=list)
    proposed_action: ActionProposal | None = None
    confirmation_status: str = "not_required"
    response_text: str | None = None
    response_intent: str | None = None
    execution_command: ExecutionCommand | None = None
    pincode_check_needed: str | None = None
    suppress_reply: bool = False
    is_duplicate_event: bool = False
    reason_codes: list[str] = Field(default_factory=list)
    decision_source: str = "rule"
    audit_metadata: dict[str, Any] = Field(default_factory=dict)
