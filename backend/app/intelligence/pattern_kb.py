"""Gate 2: Human-approved reusable pattern Knowledge Base lookup and candidate queue."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models.patterns import ApprovedPattern, PatternCandidate
from ..safety.pii import assess_external_ai_privacy, scrub_text


def normalize_pattern_text(text: str) -> str:
    """Normalize customer text into a deterministic lookup signature."""
    cleaned = re.sub(r"[^\w\s\u0900-\u097F\u0B80-\u0BFF]", " ", text.lower())
    return re.sub(r"\s+", " ", cleaned).strip()


def lookup_approved_pattern(
    db: Session,
    text: str,
    *,
    language: str,
) -> ApprovedPattern | None:
    """Match incoming text against active, human-approved Gate 2 patterns."""
    norm_input = normalize_pattern_text(text)
    if not norm_input:
        return None

    candidates = db.scalars(
        select(ApprovedPattern).where(
            ApprovedPattern.is_active.is_(True),
            ApprovedPattern.language.in_([language, "any"]),
        )
    ).all()

    for pattern in candidates:
        pat_norm = normalize_pattern_text(pattern.normalized_pattern or pattern.pattern_text)
        if not pat_norm:
            continue
        if norm_input == pat_norm or pat_norm in norm_input:
            pattern.usage_count += 1
            db.commit()
            return pattern
    return None


def record_pattern_candidate(
    db: Session,
    *,
    raw_text: str,
    language: str,
    proposed_intent: str,
    slots: dict[str, Any] | None = None,
    known_name: str | None = None,
    known_address: str | None = None,
) -> PatternCandidate | None:
    """Queue a PII-safe pattern candidate for human operator approval (fail closed)."""
    if proposed_intent == "address_update":
        return None
    allowed, _ = assess_external_ai_privacy(
        raw_text,
        customer_name=known_name,
        address_line1=known_address,
    )
    if not allowed:
        return None

    scrubbed = scrub_text(raw_text).strip()
    candidate = PatternCandidate(
        scrubbed_sample=scrubbed,
        proposed_pattern=normalize_pattern_text(scrubbed)[:512],
        language=language,
        proposed_intent=proposed_intent,
        slots_json=slots,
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
    """Promote a human-reviewed PatternCandidate into the active Gate 2 knowledge base."""
    candidate = db.get(PatternCandidate, candidate_id)
    if candidate is None:
        raise ValueError(f"PatternCandidate {candidate_id} not found.")

    candidate.status = "approved"
    candidate.reviewed_by = approved_by
    candidate.reviewed_at = datetime.now(timezone.utc)

    approved = ApprovedPattern(
        pattern_text=candidate.scrubbed_sample,
        normalized_pattern=candidate.proposed_pattern,
        language=candidate.language,
        intent=candidate.proposed_intent,
        slots_json=candidate.slots_json,
        approved_by=approved_by,
        is_active=True,
    )
    db.add(approved)
    db.commit()
    db.refresh(approved)
    return approved
