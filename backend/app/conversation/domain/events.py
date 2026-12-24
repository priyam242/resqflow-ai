"""Typed inputs and execution commands for the pure conversation core engine."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

ConfidenceBand = Literal["high", "medium", "low"]


class BusinessClock(BaseModel):
    """Injected Asia/Kolkata clock permitting deterministic frozen testing."""

    now_ist: datetime
    today_ist: date
    strict_clock: bool = True


class BrandPolicySnapshot(BaseModel):
    """Normalized brand configuration passed into pure core decision logic."""

    brand: str | None = None
    default_language: str | None = None
    allow_prepaid: bool = True
    allow_address_update: bool = True
    allow_reattempt: bool = True
    allow_rto: bool = True


class CustomerEvent(BaseModel):
    """Normalized inbound turn event."""

    event_id: str | None = None
    text: str
    confirmation_ref: str | None = None
    shipment_city: str | None = None
    shipment_reason_code: str = "CUSTOMER_NOT_REACHABLE"
    shipment_brand: str | None = None
    shipment_status: str = "open"
    cod_amount: float | None = None


class ApprovedKnowledgeHit(BaseModel):
    """Validated Gate 2 human-approved reusable pattern candidate passed into core."""

    pattern_id: int | None = None
    intent: str
    day_offset: int | None = None
    slot: str | None = None
    rto_reason: str | None = None


class InterpretationResult(BaseModel):
    """Unified structured NLU contract emitted by Gate 1 / Gate 2 / Gate 3."""

    intent: str = "clarify"
    intent_candidates: list[str] = Field(default_factory=list)
    entities: dict[str, Any] = Field(default_factory=dict)
    negated_entities: dict[str, Any] = Field(default_factory=dict)
    corrections: list[str] = Field(default_factory=list)
    missing_fields: list[str] = Field(default_factory=list)
    conflicts: list[str] = Field(default_factory=list)
    confidence: ConfidenceBand = "low"
    requires_clarification: bool = True
    source: Literal["rule", "approved_pattern", "gemini", "fallback"] = "fallback"
    reason_codes: list[str] = Field(default_factory=list)
    validation_error: str | None = None
    suggested_date: str | None = None
    llm_cost_inr: float = 0.0


class ExecutionCommand(BaseModel):
    """Side-effect execution command returned by core for adapters to fulfill."""

    action_type: Literal["reattempt", "address_update", "prepaid", "rto", "opt_out"]
    awb: str
    tenant_scope: str
    proposal_id: str | None = None
    proposal_version: int = 0
    payload: dict[str, Any] = Field(default_factory=dict)
    payload_fingerprint: str = ""
    logical_action_key: str = ""
