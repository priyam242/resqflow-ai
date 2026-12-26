"""Unified interpretation contract mapping Gate 1 / Gate 2 / Gate 3 outputs."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from ..domain.events import (
    ApprovedKnowledgeHit,
    BusinessClock,
    ConfidenceBand,
    InterpretationResult,
)
from ..domain.state import ConversationContextModel, ConversationStage, to_legacy_state
from ...intelligence.rules_engine import RuleMatch, nearest_valid_ist_date, run_rules_engine
from ...schemas.tms import validate_ist_reattempt_date


def _resolve_relative_payload(
    day_offset: int,
    slot: str | None,
    today_ist: date,
) -> tuple[dict[str, Any], str | None, str | None]:
    target = today_ist + timedelta(days=day_offset)
    try:
        valid = validate_ist_reattempt_date(target, today_ist=today_ist)
        return {"date": valid.isoformat(), "slot": slot, "date_explicitly_provided": True}, None, None
    except ValueError:
        valid = nearest_valid_ist_date(target, today_ist)
        return (
            {
                "date": valid.isoformat(),
                "slot": slot or "morning",
                "date_explicitly_provided": True,
            },
            "sunday_or_out_of_range",
            valid.isoformat(),
        )


def _derive_confidence_band(match: RuleMatch | None, source: str) -> tuple[ConfidenceBand, bool]:
    """Compute evidence-based confidence band without fabricated numerical scores."""
    if match is None or match.intent in {"clarify", "clarify_pending", "invalid_calendar_date"}:
        return "low", True
    if match.intent == "reattempt":
        has_date = bool(match.payload.get("date")) and bool(match.payload.get("date_explicitly_provided", True))
        has_slot = bool(match.payload.get("slot")) and not bool(match.payload.get("ambiguous_hour"))
        if has_date and has_slot and not match.validation_error:
            return "high", False
        if has_date or has_slot:
            return "medium", True
        return "low", True
    if match.intent == "address_update":
        has_pin = bool(str(match.payload.get("pincode") or "").strip())
        has_line1 = bool(str(match.payload.get("line1") or "").strip())
        return ("high", False) if (has_pin and has_line1) else ("medium", True)
    if match.intent in {"confirm_pending", "reject_pending", "prepaid", "rto", "human_request", "request_new_schedule", "request_new_address"}:
        return ("high" if source in {"rule", "approved_pattern"} else "medium"), False
    return "medium", True


def build_rule_or_kb_interpretation(
    text: str,
    *,
    stage: ConversationStage,
    ctx: ConversationContextModel,
    clock: BusinessClock,
    shipment_city: str | None = None,
    last_agent_text: str = "",
    approved_hit: ApprovedKnowledgeHit | None = None,
) -> InterpretationResult | None:
    """Run Gate 1 deterministic Python rules (plus numbered choice ladder) and Gate 2 KB."""
    stripped = (text or "").strip()
    if "1)" in last_agent_text and stripped in {"1", "2", "3", "4"}:
        if stripped in {"1", "2"}:
            slot_choice = "morning" if stripped == "1" else "evening"
            target_d = nearest_valid_ist_date(clock.today_ist + timedelta(days=1), clock.today_ist)
            return InterpretationResult(
                intent="reattempt",
                entities={"date": target_d.isoformat(), "slot": slot_choice, "date_explicitly_provided": True},
                confidence="high",
                requires_clarification=False,
                source="rule",
                reason_codes=["numbered_menu_selection"],
            )
        if stripped == "3":
            return InterpretationResult(
                intent="prepaid",
                entities={"mode": "prepaid"},
                confidence="high",
                requires_clarification=False,
                source="rule",
                reason_codes=["numbered_menu_selection"],
            )
        return InterpretationResult(
            intent="human_request",
            confidence="high",
            requires_clarification=False,
            source="rule",
            reason_codes=["numbered_menu_selection"],
        )

    pending_action = ctx.current_proposal.action_type if ctx.current_proposal else None
    pending_payload = dict(ctx.current_proposal.normalized_payload) if ctx.current_proposal else None
    if pending_payload is None and stage in {ConversationStage.AWAITING_SLOT, ConversationStage.AWAITING_DATE, ConversationStage.AWAITING_PINCODE}:
        pending_payload = {}
        if ctx.requested_date:
            pending_payload["date"] = ctx.requested_date
        if ctx.requested_slot:
            pending_payload["slot"] = ctx.requested_slot
        if ctx.address_draft:
            pending_payload.update(ctx.address_draft)
        pending_action = pending_action or ctx.current_intent

    legacy_st = to_legacy_state(stage, resolved_outcome=ctx.resolved_outcome)
    match = run_rules_engine(
        text,
        state=legacy_st,
        pending_action=pending_action,
        pending_payload=pending_payload,
        default_city=shipment_city,
        today_ist=clock.today_ist,
    )
    if match is not None:
        conf, req_clarify = _derive_confidence_band(match, "rule")
        missing: list[str] = []
        if match.intent == "reattempt":
            if not match.payload.get("slot"):
                missing.append("slot")
            if not match.payload.get("date_explicitly_provided", True):
                missing.append("date")
        elif match.intent == "address_update" and not match.payload.get("pincode"):
            missing.append("pincode")
        clarify_type = match.payload.get("clarify_type")
        reasons: list[str] = [match.validation_error] if match.validation_error else []
        if clarify_type:
            reasons.append(f"targeted_clarify:{clarify_type}")
        return InterpretationResult(
            intent=match.intent,
            entities=dict(match.payload),
            missing_fields=missing,
            confidence=conf,
            requires_clarification=req_clarify,
            source="rule",
            reason_codes=reasons,
            validation_error=match.validation_error,
            suggested_date=match.suggested_date,
        )

    if approved_hit is not None:
        payload: dict[str, Any] = {}
        val_err: str | None = None
        suggested: str | None = None
        if approved_hit.intent == "reattempt" and approved_hit.day_offset is not None:
            payload, val_err, suggested = _resolve_relative_payload(
                approved_hit.day_offset, approved_hit.slot, clock.today_ist
            )
        elif approved_hit.intent == "prepaid":
            payload = {"mode": "prepaid"}
        elif approved_hit.intent == "rto":
            payload = {"reason": approved_hit.rto_reason or "customer_requested_return"}
        kb_match = RuleMatch(
            intent=approved_hit.intent,
            payload=payload,
            validation_error=val_err,
            suggested_date=suggested,
        )
        conf, req_clarify = _derive_confidence_band(kb_match, "approved_pattern")
        return InterpretationResult(
            intent=approved_hit.intent,
            entities=payload,
            confidence=conf,
            requires_clarification=req_clarify,
            source="approved_pattern",
            reason_codes=["gate2_approved_pattern"],
            validation_error=val_err,
            suggested_date=suggested,
        )

    return None
