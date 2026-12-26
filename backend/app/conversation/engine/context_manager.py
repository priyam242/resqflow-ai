"""Conversation memory hydration, language continuity, and context merge helpers."""

from __future__ import annotations

from datetime import datetime, timezone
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


def resolve_release_transition(
    *,
    opted_out: bool,
    resolved_outcome: str | None,
    current_state: str,
    pending_action: str | None,
    pending_payload: dict[str, Any] | None,
    context_json: dict[str, Any] | None,
    now_utc: datetime,
) -> tuple[str, str | None, dict[str, Any] | None, dict[str, Any] | None]:
    """Single authoritative release-to-AI transition used across Ops and Demo adapters.

    Guarantees terminal opt-out stays locked and expired/superseded proposals are never revived.
    Returns (next_state, next_pending_action, next_pending_payload, next_context_json).
    """
    ctx_copy = dict(context_json) if isinstance(context_json, dict) else None
    if ctx_copy is not None:
        ctx_copy["ownership"] = "ai"

    if opted_out or resolved_outcome == "opt_out":
        if ctx_copy is not None:
            ctx_copy["opted_out"] = True
        return "resolved", None, None, ctx_copy

    # A timeout is recoverable. The old proposal and all draft values must
    # expire together. Retain revision counters and replay history.
    if resolved_outcome == "no_reply" and current_state in {"escalated_no_reply", "human_active"}:
        if ctx_copy is not None:
            if ctx_copy.get("opted_out"):
                return "resolved", None, None, ctx_copy
            ctx_copy = {k: v for k, v in ctx_copy.items() if k in {
                "conversation_id", "tenant_scope", "shipment_identity", "preferred_language",
                "last_meaningful_language", "state_version", "proposal_version", "inbound_event_ids",
                "last_action_fingerprint", "last_successful_action", "ownership",
            }}
            ctx_copy["last_updated_iso"] = now_utc.isoformat()
        return "awaiting_reply", None, None, ctx_copy

    if current_state != "human_active":
        return current_state, pending_action, pending_payload, ctx_copy

    proposal_stale = False
    if ctx_copy is not None:
        prop = ctx_copy.get("current_proposal") or ctx_copy.get("active_proposal")
        if isinstance(prop, dict):
            if prop.get("status") in {"expired", "invalidated", "superseded", "executed"}:
                proposal_stale = True
            exp_raw = prop.get("expires_at_iso")
            if isinstance(exp_raw, str) and exp_raw:
                try:
                    exp_dt = datetime.fromisoformat(exp_raw)
                    if exp_dt.tzinfo is None:
                        exp_dt = exp_dt.replace(tzinfo=timezone.utc)
                    if exp_dt <= now_utc:
                        proposal_stale = True
                except ValueError:
                    proposal_stale = True
            if proposal_stale:
                ctx_copy["current_proposal"] = {**prop, "status": "expired"}

    if proposal_stale:
        if ctx_copy is not None:
            ctx_copy["confirmation_status"] = "not_required"
        return "awaiting_reply", None, None, ctx_copy

    pp = pending_payload or {}
    if pending_action and isinstance(pp, dict) and (
        pending_action in {"prepaid", "rto"}
        or (pending_action == "reattempt" and pp.get("date") and pp.get("slot"))
        or (pending_action == "address_update" and pp.get("pincode"))
    ):
        return "awaiting_confirmation", pending_action, pp, ctx_copy
    if pending_action == "reattempt" and isinstance(pp, dict) and pp.get("date"):
        return "awaiting_slot", pending_action, pp, ctx_copy
    if pending_action == "address_update":
        return "awaiting_pincode", pending_action, pp, ctx_copy
    return "awaiting_reply", None, None, ctx_copy
