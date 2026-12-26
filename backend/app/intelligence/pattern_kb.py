"""Gate 2: Human-approved structured cue-pattern Knowledge Base and candidate review workflow."""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models.patterns import ApprovedPattern, PatternCandidate
from ..safety.pii import (
    ALLOWED_LLM_LANGUAGES,
    ALLOWED_LLM_STATES,
    CORE_CUE_TAGS,
    MEANINGFUL_CUE_TAGS,
    AllowlistedLlmPayload,
    build_allowlisted_llm_representation,
)

AllowedPatternIntent = Literal["reattempt", "prepaid", "rto"]
AllowedSlot = Literal["morning", "afternoon", "evening"]
AllowedRtoReason = Literal[
    "customer_requested_return",
    "refused_delivery",
    "not_ordered",
    "price_or_payment_issue",
    "other",
]
AllowedContextState = Literal["awaiting_reply", "awaiting_slot"]


class InvalidCandidateStateError(ValueError):
    """Raised when approving or rejecting a PatternCandidate that is not pending_approval."""


class CuePatternSpec(BaseModel):
    """Strict, PII-free structured specification stored in pattern slots_json.

    Compatibility/migration rule:
    - Reattempt patterns MUST carry relative `day_offset` (0..3) and `slot`
      (`morning|afternoon|evening`) — resolved calendar `date` strings are forbidden.
    - Legacy literal-text rows or rows missing valid `cue_tags` are rejected during
      validation and safely skipped at runtime rather than guessed.
    """

    model_config = ConfigDict(extra="forbid")

    cue_tags: list[str] = Field(min_length=1, max_length=8)
    has_negation: bool = False
    has_uncertainty: bool = False
    allowed_states: list[AllowedContextState] = Field(
        default_factory=lambda: ["awaiting_reply"], min_length=1, max_length=2
    )
    day_offset: int | None = Field(default=None, ge=0, le=3)
    slot: AllowedSlot | None = None
    mode: Literal["prepaid"] | None = None
    rto_reason: AllowedRtoReason | None = None

    @model_validator(mode="after")
    def _normalize_and_validate_tags(self) -> "CuePatternSpec":
        deduped = sorted({str(t).strip() for t in self.cue_tags if str(t).strip()})
        if not deduped or any(t not in MEANINGFUL_CUE_TAGS for t in deduped):
            raise ValueError("cue_tags must contain only valid allowlisted cue tags.")
        core = [t for t in deduped if t in CORE_CUE_TAGS]
        if not core:
            raise ValueError("cue_tags must include at least one core semantic cue tag.")
        self.cue_tags = core
        if any(s not in ALLOWED_LLM_STATES for s in self.allowed_states):
            raise ValueError("allowed_states contains unsupported state.")
        if self.has_uncertainty:
            raise ValueError("Uncertain cue patterns cannot be stored as reusable patterns.")
        return self


def validate_pattern_spec_for_intent(intent: str, raw_slots: Any) -> CuePatternSpec | None:
    """Validate structured cue spec + intent-required slots; return None if legacy or malformed."""
    if intent not in {"reattempt", "prepaid", "rto"}:
        return None
    if not isinstance(raw_slots, dict):
        return None
    if "date" in raw_slots:
        # Reject legacy/resolved calendar date slots so stale dates can never be reused.
        return None
    try:
        spec = CuePatternSpec.model_validate(raw_slots)
    except ValidationError:
        return None

    if intent == "reattempt":
        if spec.day_offset is None or spec.slot is None:
            return None
        if spec.has_negation:
            return None
    elif intent == "prepaid":
        if spec.has_negation:
            return None
        if spec.mode is None:
            spec.mode = "prepaid"
    elif intent == "rto":
        if spec.rto_reason is None:
            spec.rto_reason = "customer_requested_return"

    return spec


def build_cue_pattern_spec(
    *,
    cue_tags: list[str],
    language: str,
    intent: str,
    has_negation: bool = False,
    has_uncertainty: bool = False,
    allowed_states: list[str] | None = None,
    day_offset: int | None = None,
    slot: str | None = None,
    rto_reason: str | None = None,
) -> tuple[str, CuePatternSpec]:
    """Build canonical cue signature + validated CuePatternSpec, failing closed on invalid input."""
    clean_lang = language.strip().lower()
    if clean_lang not in ALLOWED_LLM_LANGUAGES:
        raise ValueError("Unsupported pattern language.")
    if intent not in {"reattempt", "prepaid", "rto"}:
        raise ValueError("Unsupported pattern intent.")

    raw: dict[str, Any] = {
        "cue_tags": cue_tags,
        "has_negation": has_negation,
        "has_uncertainty": has_uncertainty,
        "allowed_states": allowed_states or ["awaiting_reply"],
    }
    if intent == "reattempt":
        if day_offset is None or slot is None:
            raise ValueError("Reattempt pattern requires day_offset (0..3) and slot.")
        if has_negation:
            raise ValueError("Negated reattempt pattern is not permitted.")
        raw["day_offset"] = day_offset
        raw["slot"] = slot
    elif intent == "prepaid":
        if day_offset is not None or slot is not None or rto_reason is not None:
            raise ValueError("Prepaid pattern does not accept reattempt or rto fields.")
        if has_negation:
            raise ValueError("Negated prepaid pattern is not permitted.")
        raw["mode"] = "prepaid"
    elif intent == "rto":
        if day_offset is not None or slot is not None:
            raise ValueError("RTO pattern does not accept reattempt date/slot fields.")
        raw["rto_reason"] = rto_reason or "customer_requested_return"

    spec = CuePatternSpec.model_validate(raw)
    canonical = " ".join(["cues", clean_lang, *spec.cue_tags])
    return canonical, spec


def normalize_pattern_text(text: str) -> str:
    """Normalize pattern signature into a deterministic whitespace-collapsed token string."""
    cleaned = re.sub(r"[^\w\s\u0900-\u097F\u0B80-\u0BFF]", " ", text.lower())
    return re.sub(r"\s+", " ", cleaned).strip()


def lookup_approved_pattern(
    db: Session,
    text: str,
    *,
    language: str,
    state: str = "awaiting_reply",
    reason_code: str | None = None,
    customer_name: str | None = None,
    address_line1: str | None = None,
) -> tuple[ApprovedPattern, CuePatternSpec] | None:
    """Match incoming message against active, human-approved structured Gate 2 cue patterns.

    Returns (ApprovedPattern, CuePatternSpec) only when:
    - The current message passes fail-closed privacy & cue derivation;
    - The pattern row has a valid CuePatternSpec (legacy literal-text or malformed rows
      are safely ignored without guessing);
    - Context state, negation/uncertainty safeguards, and exact cue_tags set all match.
    """
    if state not in {"awaiting_reply", "awaiting_slot"}:
        return None

    allowlisted, _ = build_allowlisted_llm_representation(
        text,
        language=language,
        reason_code=reason_code,
        state=state,
        customer_name=customer_name,
        address_line1=address_line1,
    )
    if allowlisted is None or allowlisted.has_uncertainty:
        return None

    current_cues = {t for t in allowlisted.cue_tags if t in CORE_CUE_TAGS}
    if not current_cues:
        return None
    candidates = db.scalars(
        select(ApprovedPattern)
        .where(
            ApprovedPattern.is_active.is_(True),
            ApprovedPattern.language.in_([language, "any"]),
        )
        .order_by(ApprovedPattern.id.asc())
    ).all()

    for pattern in candidates:
        spec = validate_pattern_spec_for_intent(pattern.intent, pattern.slots_json)
        if spec is None:
            continue
        # Only cue-prefixed generalized signatures are valid Gate 2 patterns.
        norm_sig = normalize_pattern_text(pattern.normalized_pattern or pattern.pattern_text)
        if not norm_sig.startswith("cues "):
            continue
        if state not in spec.allowed_states:
            continue
        if allowlisted.has_negation != spec.has_negation:
            continue
        if pattern.intent in {"reattempt", "prepaid"} and allowlisted.has_negation:
            continue
        if set(spec.cue_tags) != current_cues:
            continue

        pattern.usage_count += 1
        db.commit()
        return pattern, spec

    return None


def _normalized_slots_dict(slots_json: dict[str, Any] | None) -> dict[str, Any]:
    return json.loads(json.dumps(slots_json or {}, sort_keys=True))


def _find_matching_active_approved(
    db: Session,
    *,
    normalized_pattern: str,
    language: str,
    intent: str,
    slots_dict: dict[str, Any],
) -> ApprovedPattern | None:
    existing_rows = db.scalars(
        select(ApprovedPattern).where(
            ApprovedPattern.normalized_pattern == normalized_pattern,
            ApprovedPattern.language == language,
            ApprovedPattern.intent == intent,
            ApprovedPattern.is_active.is_(True),
        )
    ).all()
    target = _normalized_slots_dict(slots_dict)
    for row in existing_rows:
        if _normalized_slots_dict(row.slots_json) == target:
            return row
    return None


def _find_matching_pending_candidate(
    db: Session,
    *,
    proposed_pattern: str,
    language: str,
    proposed_intent: str,
    slots_dict: dict[str, Any],
) -> PatternCandidate | None:
    pending_rows = db.scalars(
        select(PatternCandidate)
        .where(
            PatternCandidate.proposed_pattern == proposed_pattern,
            PatternCandidate.language == language,
            PatternCandidate.proposed_intent == proposed_intent,
            PatternCandidate.status == "pending_approval",
        )
        .order_by(PatternCandidate.id.asc())
    ).all()
    target = _normalized_slots_dict(slots_dict)
    for row in pending_rows:
        if _normalized_slots_dict(row.slots_json) == target:
            return row
    return None


def record_pattern_candidate(
    db: Session,
    *,
    raw_text: str = "",
    language: str,
    proposed_intent: str,
    slots: dict[str, Any] | None = None,
    allowlisted_payload: AllowlistedLlmPayload | None = None,
    known_name: str | None = None,
    known_address: str | None = None,
) -> PatternCandidate | None:
    """Queue a strictly generalized, PII-free cue signature for operator review.

    Never persists raw customer messages, resolved calendar dates, names,
    addresses, or phone fragments. Returns None if intent/slots are incomplete
    or unsafe for reuse.
    """
    if proposed_intent not in {"reattempt", "prepaid", "rto"}:
        return None

    payload = allowlisted_payload
    if payload is None:
        payload, _ = build_allowlisted_llm_representation(
            raw_text,
            language=language,
            reason_code="UNKNOWN",
            state="awaiting_reply",
            customer_name=known_name,
            address_line1=known_address,
        )
    if payload is None or not payload.cue_tags or payload.has_uncertainty:
        return None
    if payload.conversation_state not in {"awaiting_reply", "awaiting_slot"}:
        return None

    slot_data = slots or {}
    if "date" in slot_data:
        return None

    meaningful_cues = [t for t in payload.cue_tags if t in CORE_CUE_TAGS]
    if not meaningful_cues:
        return None

    try:
        canonical, spec = build_cue_pattern_spec(
            cue_tags=meaningful_cues,
            language=payload.language,
            intent=proposed_intent,
            has_negation=payload.has_negation,
            has_uncertainty=payload.has_uncertainty,
            allowed_states=[payload.conversation_state],
            day_offset=slot_data.get("day_offset"),
            slot=slot_data.get("slot"),
            rto_reason=slot_data.get("rto_reason") or slot_data.get("reason"),
        )
    except (ValueError, ValidationError):
        return None

    norm_pattern = normalize_pattern_text(canonical)[:512]
    spec_dict = spec.model_dump(mode="json")

    if _find_matching_active_approved(
        db,
        normalized_pattern=norm_pattern,
        language=payload.language,
        intent=proposed_intent,
        slots_dict=spec_dict,
    ) is not None:
        return None

    existing_pending = _find_matching_pending_candidate(
        db,
        proposed_pattern=norm_pattern,
        language=payload.language,
        proposed_intent=proposed_intent,
        slots_dict=spec_dict,
    )
    if existing_pending is not None:
        return existing_pending

    candidate = PatternCandidate(
        scrubbed_sample=canonical[:512],
        proposed_pattern=norm_pattern,
        language=payload.language,
        proposed_intent=proposed_intent,
        slots_json=spec_dict,
        status="pending_approval",
    )
    db.add(candidate)
    db.commit()
    db.refresh(candidate)
    return candidate


def approve_pattern_candidate(
    db: Session,
    *,
    candidate_id: int,
    approved_by: str,
) -> ApprovedPattern:
    """Promote a pending PatternCandidate into the active Gate 2 knowledge base."""
    candidate = db.get(PatternCandidate, candidate_id)
    if candidate is None:
        raise LookupError(f"PatternCandidate {candidate_id} not found.")
    if candidate.status != "pending_approval":
        raise InvalidCandidateStateError(
            f"PatternCandidate {candidate_id} is '{candidate.status}', expected 'pending_approval'."
        )

    spec = validate_pattern_spec_for_intent(candidate.proposed_intent, candidate.slots_json)
    if spec is None:
        raise ValueError(
            f"PatternCandidate {candidate_id} has invalid or incomplete structured pattern metadata."
        )

    canonical = " ".join(["cues", candidate.language, *spec.cue_tags])[:512]
    norm_pattern = normalize_pattern_text(canonical)[:512]
    spec_dict = spec.model_dump(mode="json")
    now = datetime.now(timezone.utc)
    candidate.status = "approved"
    candidate.reviewed_by = approved_by
    candidate.reviewed_at = now

    approved = _find_matching_active_approved(
        db,
        normalized_pattern=norm_pattern,
        language=candidate.language,
        intent=candidate.proposed_intent,
        slots_dict=spec_dict,
    )
    if approved is None:
        approved = ApprovedPattern(
            pattern_text=canonical,
            normalized_pattern=norm_pattern,
            language=candidate.language,
            intent=candidate.proposed_intent,
            slots_json=spec_dict,
            approved_by=approved_by,
            is_active=True,
        )
        db.add(approved)
        db.flush()

    sibling_pending = db.scalars(
        select(PatternCandidate).where(
            PatternCandidate.id != candidate.id,
            PatternCandidate.proposed_pattern == candidate.proposed_pattern,
            PatternCandidate.language == candidate.language,
            PatternCandidate.proposed_intent == candidate.proposed_intent,
            PatternCandidate.status == "pending_approval",
        )
    ).all()
    for sib in sibling_pending:
        if _normalized_slots_dict(sib.slots_json) == _normalized_slots_dict(spec_dict):
            sib.status = "rejected"
            sib.reviewed_by = f"superseded_by_approval:{approved.id}"
            sib.reviewed_at = now

    db.commit()
    db.refresh(approved)
    return approved


def set_approved_pattern_active(
    db: Session,
    *,
    pattern_id: int,
    is_active: bool,
) -> ApprovedPattern:
    """Activate or deactivate an existing Gate 2 ApprovedPattern."""
    pattern = db.get(ApprovedPattern, pattern_id)
    if pattern is None:
        raise LookupError(f"ApprovedPattern {pattern_id} not found.")
    pattern.is_active = bool(is_active)
    db.commit()
    db.refresh(pattern)
    return pattern


def reject_pattern_candidate(
    db: Session,
    *,
    candidate_id: int,
    reviewed_by: str,
) -> PatternCandidate:
    """Reject a pending PatternCandidate without activating it."""
    candidate = db.get(PatternCandidate, candidate_id)
    if candidate is None:
        raise LookupError(f"PatternCandidate {candidate_id} not found.")
    if candidate.status != "pending_approval":
        raise InvalidCandidateStateError(
            f"PatternCandidate {candidate_id} is '{candidate.status}', expected 'pending_approval'."
        )
    candidate.status = "rejected"
    candidate.reviewed_by = reviewed_by
    candidate.reviewed_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(candidate)
    return candidate
