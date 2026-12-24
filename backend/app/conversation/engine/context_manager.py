"""Conversation memory hydration, language continuity, and context merge helpers."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from ..domain.events import CustomerEvent
from ..domain.proposals import ActionProposal
from ..domain.state import (
    ConversationContextModel,
    ConversationStage,
    LanguageCode,
    from_legacy_state,
)
from ...intelligence.language import detect_language


def hydrate_context(
    *,
    conversation_id: str,
    tenant_scope: str,
    awb: str,
    language: str | None,
    legacy_state: str | None,
    assigned_mode: str,
    opted_out: bool,
    pending_action: str | None,
    pending_payload: dict[str, Any] | None,
    resolved_outcome: str | None,
    persisted_context: dict[str, Any] | None = None,
    preferred_language_col: str | None = None,
    last_meaningful_language_col: str | None = None,
    state_version_col: int | None = None,
    proposal_version_col: int | None = None,
    now_dt: datetime | None = None,
) -> tuple[ConversationStage, ConversationContextModel]:
    """Hydrate canonical ConversationStage and ConversationContextModel from persisted state."""
    stage = from_legacy_state(
        legacy_state,
        opted_out=opted_out,
        assigned_mode=assigned_mode,
        pending_action=pending_action,
        resolved_outcome=resolved_outcome,
    )
    if isinstance(persisted_context, dict) and persisted_context.get("conversation_id") == conversation_id:
        ctx = ConversationContextModel.model_validate(persisted_context)
        # Keep authoritative ORM columns synced if ops actions modified ownership or opt-out outside V2.
        ctx.opted_out = bool(opted_out or ctx.opted_out or resolved_outcome == "opt_out")
        if assigned_mode in {"ai", "human"}:
            ctx.ownership = assigned_mode  # type: ignore[assignment]
        if ctx.opted_out:
            stage = ConversationStage.OPTED_OUT
        if resolved_outcome and not ctx.resolved_outcome:
            ctx.resolved_outcome = resolved_outcome
        if preferred_language_col in {"en", "hi", "hinglish", "ta"}:
            ctx.preferred_language = preferred_language_col  # type: ignore[assignment]
        if state_version_col and state_version_col > ctx.state_version:
            ctx.state_version = state_version_col
        if proposal_version_col and proposal_version_col > ctx.proposal_version:
            ctx.proposal_version = proposal_version_col
        return stage, ctx

    base_lang: LanguageCode = (
        preferred_language_col
        if preferred_language_col in {"en", "hi", "hinglish", "ta"}
        else (language if language in {"en", "hi", "hinglish", "ta"} else "en")
    )  # type: ignore[assignment]
    last_lang: LanguageCode = (
        last_meaningful_language_col
        if last_meaningful_language_col in {"en", "hi", "hinglish", "ta"}
        else base_lang
    )  # type: ignore[assignment]

    proposal: ActionProposal | None = None
    prop_ver = proposal_version_col or 0
    if (
        stage == ConversationStage.AWAITING_CONFIRMATION
        and pending_action in {"reattempt", "address_update", "prepaid", "rto"}
    ):
        prop_ver = max(prop_ver, 1)
        payload = dict(pending_payload or {})
        ref_dt = now_dt or datetime.now().astimezone()
        proposal = ActionProposal.create_new(
            conversation_id=conversation_id,
            tenant_scope=tenant_scope,
            action_type=pending_action,  # type: ignore[arg-type]
            normalized_payload=payload,
            version=prop_ver,
            now_dt=ref_dt,
        )

    payload_dict = dict(pending_payload or {})
    ctx = ConversationContextModel(
        conversation_id=conversation_id,
        tenant_scope=tenant_scope,
        shipment_identity=awb,
        preferred_language=base_lang,
        last_meaningful_language=last_lang,
        current_intent=pending_action or resolved_outcome,
        requested_date=str(payload_dict["date"]) if payload_dict.get("date") else None,
        requested_slot=str(payload_dict["slot"]) if payload_dict.get("slot") else None,
        pincode=str(payload_dict["pincode"]) if payload_dict.get("pincode") else None,
        address_draft={
            k: str(payload_dict[k])
            for k in ("line1", "landmark", "city", "pincode")
            if payload_dict.get(k)
        },
        current_proposal=proposal,
        proposal_version=prop_ver,
        confirmation_status="required_pending" if proposal is not None else "not_required",
        ownership="human" if assigned_mode == "human" else "ai",
        opted_out=bool(opted_out or resolved_outcome == "opt_out"),
        resolved_outcome=resolved_outcome,
        last_successful_action=resolved_outcome if stage == ConversationStage.RESOLVED else None,
        state_version=state_version_col or 1,
        last_updated_iso=now_dt.isoformat() if now_dt else None,
    )
    return stage, ctx


def resolve_turn_language(text: str, ctx: ConversationContextModel) -> LanguageCode:
    """Detect turn language while preserving preferred_language continuity on short/neutral replies."""
    detected = detect_language(text, fallback=ctx.preferred_language)
    stripped = (text or "").strip()
    tokens = [t for t in stripped.split() if t]
    # Short single/two-word Latin tokens without strong language shift keep established preferred_language
    # when the customer is already chatting in Hindi/Hinglish/Tamil, unless explicit language switch.
    if len(tokens) <= 2 and ctx.preferred_language in {"hi", "hinglish", "ta"}:
        if detected == "en" and not any(w in stripped.lower() for w in ("english", "speak in english")):
            return ctx.preferred_language
    return detected


def apply_proposal_invalidation(ctx: ConversationContextModel, *, reason: str) -> None:
    """Supersede any active unconfirmed proposal when intent or entities change."""
    if ctx.current_proposal is not None and ctx.current_proposal.status == "pending":
        ctx.current_proposal.status = "superseded"
    ctx.current_proposal = None
    ctx.confirmation_status = "superseded" if reason == "superseded" else "not_required"


def record_event_dedup(ctx: ConversationContextModel, event: CustomerEvent) -> bool:
    """Return True if event_id was already processed; otherwise append bounded ID."""
    if not event.event_id:
        return False
    if event.event_id in ctx.inbound_event_ids:
        return True
    ctx.inbound_event_ids.append(event.event_id)
    if len(ctx.inbound_event_ids) > 50:
        ctx.inbound_event_ids = ctx.inbound_event_ids[-50:]
    return False
