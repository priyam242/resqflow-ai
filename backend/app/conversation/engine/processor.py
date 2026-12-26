"""Single shared pure deterministic conversation decision engine (Phase 8B-E).

Zero network calls, zero DB transactions, zero implicit clock access.
Used uniformly by:
- Authenticated Ops / Chat
- Automated Judge Eval Endpoints (/api/eval/*)
- Isolated Public Sandbox Demo (/api/demo/*)
- Replay, Differential, and 1,000+ Sequence Stateful Property Tests
"""

from __future__ import annotations

import re
from typing import Any

from ..domain.decisions import ConversationDecision
from ..domain.events import (
    BrandPolicySnapshot,
    BusinessClock,
    CustomerEvent,
    ExecutionCommand,
    InterpretationResult,
)
from ..domain.proposals import ActionProposal, canonical_payload_fingerprint
from ..domain.state import (
    ConversationContextModel,
    ConversationStage,
    LanguageCode,
    to_legacy_state,
)
from .context_manager import (
    apply_proposal_invalidation,
    record_event_dedup,
    resolve_turn_language,
)
from .state_machine import authorize_transition
from ...intelligence import templates
from ...intelligence.confirmation import classify_confirmation_reply
from ...intelligence.semantic_interpreter import rto_conflict
from ...safety.guardrails import check_guardrails
from ...schemas.tms import validate_indian_pincode


def _brand_allows(policy: BrandPolicySnapshot, intent: str) -> bool:
    if intent == "reattempt":
        return policy.allow_reattempt
    if intent == "address_update":
        return policy.allow_address_update
    if intent == "prepaid":
        return policy.allow_prepaid
    if intent == "rto":
        return policy.allow_rto
    return True


def _pick_clarify_ladder(
    lang: LanguageCode,
    *,
    last_agent_text: str,
    primary_reply: str | None = None,
) -> str:
    candidates = [
        primary_reply or templates.clarify_delivery(lang),
        templates.clarify_options_step2(lang),
        templates.ask_slot_or_date(lang),
    ]
    if primary_reply and primary_reply != last_agent_text:
        return primary_reply
    return next((cand for cand in candidates if cand != last_agent_text), candidates[1])


def process_turn(
    *,
    stage: ConversationStage,
    context: ConversationContextModel,
    event: CustomerEvent,
    brand_policy: BrandPolicySnapshot,
    clock: BusinessClock,
    interpretation: InterpretationResult | None = None,
    pincode_serviceability: dict[str, Any] | None = None,
    last_agent_text: str = "",
) -> ConversationDecision:
    """Execute one deterministic conversation turn strictly honoring safety priority and versioning."""
    ctx = context.model_copy(deep=True)
    ctx.last_updated_iso = clock.now_ist.isoformat()
    guided = bool(interpretation and "structured_customer_selection" in interpretation.reason_codes)
    lang: LanguageCode = ctx.preferred_language if guided else resolve_turn_language(event.text, ctx)
    ctx.last_meaningful_language = lang
    if lang != "en" or ctx.preferred_language == "en":
        ctx.preferred_language = lang

    # 1. Existing suppression / opt-out invariant (blocks all automated outreach and writes).
    if ctx.opted_out or stage == ConversationStage.OPTED_OUT:
        final_stage = authorize_transition(stage, ConversationStage.OPTED_OUT, opted_out=True)
        ctx.opted_out = True
        ctx.ownership = context.ownership
        return ConversationDecision(
            next_stage=final_stage,
            legacy_state="resolved",
            updated_context=ctx,
            detected_intent="opted_out_suppressed",
            response_text=None,
            suppress_reply=True,
            reason_codes=["already_opted_out"],
            decision_source="guardrail",
        )

    # 2. Inbound event deduplication (network retry / duplicate webhook/message event_id).
    if record_event_dedup(ctx, event):
        return ConversationDecision(
            next_stage=stage,
            legacy_state=to_legacy_state(stage, resolved_outcome=ctx.resolved_outcome),
            updated_context=ctx,
            detected_intent="duplicate_event_ignored",
            response_text=None,
            suppress_reply=True,
            is_duplicate_event=True,
            reason_codes=["inbound_event_dedup"],
            decision_source="guardrail",
        )

    # 3. Safety & STOP / withdrawal of consent MUST preempt human ownership & everything else!
    guard = check_guardrails(event.text, lang)
    if guard is not None and guard.outcome == "opt_out":
        final_stage = authorize_transition(stage, ConversationStage.OPTED_OUT)
        ctx.opted_out = True
        ctx.resolved_outcome = "opt_out"
        apply_proposal_invalidation(ctx, reason="cancelled")
        ctx.state_version += 1
        opt_fp = canonical_payload_fingerprint("opt_out", {"awb": ctx.shipment_identity})
        logical_key = f"{ctx.tenant_scope}:{ctx.shipment_identity}:opt_out:{opt_fp}"
        return ConversationDecision(
            next_stage=final_stage,
            legacy_state="resolved",
            updated_context=ctx,
            detected_intent="opt_out",
            proposed_action=None,
            confirmation_status="not_required",
            response_text=guard.reply_text,
            response_intent="opt_out",
            execution_command=ExecutionCommand(
                action_type="opt_out",
                awb=ctx.shipment_identity,
                tenant_scope=ctx.tenant_scope,
                payload={"awb": ctx.shipment_identity},
                payload_fingerprint=opt_fp,
                logical_action_key=logical_key,
            ),
            reason_codes=["stop_preempted_workflow", f"was_human={ctx.ownership == 'human'}"],
            decision_source="guardrail",
            audit_metadata={
                "language": lang,
                "intent_detected": "opt_out",
                "decision_source": "guardrail",
                "proposed_action": "opt_out",
                "confirmation_status": "not_required",
                "human_takeover_active": ctx.ownership == "human",
                "tms_sync_result": "pending_local_stop_immediate",
                "duplicate_protection": "applied",
            },
        )

    # 4. Remaining safety restrictions BEFORE human-mode skip?
    # Note: abuse / close_politely escalates cleanly even if not yet human; non-STOP messages
    # in human takeover should pass to operator without automated bot reply (unless abuse needs audit tag).
    if ctx.ownership == "human" or stage in {
        ConversationStage.HUMAN_ACTIVE,
        ConversationStage.FAILED_REVIEW,
    }:
        return ConversationDecision(
            next_stage=stage if stage == ConversationStage.FAILED_REVIEW else authorize_transition(stage, ConversationStage.HUMAN_ACTIVE),
            legacy_state="escalated_abuse" if ctx.resolved_outcome == "close_politely" else ("escalated_no_reply" if ctx.resolved_outcome == "no_reply" else "human_active"),
            updated_context=ctx,
            detected_intent="human_mode_logged",
            response_text=None,
            suppress_reply=True,
            reason_codes=["human_ownership_active"],
            decision_source="guardrail",
        )

    if guard is not None:
        if guard.outcome == "close_politely":
            if stage == ConversationStage.RESOLVED:
                ctx.ownership = "human"
                ctx.state_version += 1
                return ConversationDecision(
                    next_stage=ConversationStage.RESOLVED,
                    legacy_state="resolved",
                    updated_context=ctx,
                    detected_intent="close_politely",
                    response_text=guard.reply_text,
                    response_intent="close_politely",
                    reason_codes=["abuse_post_resolution_flagged_human"],
                    decision_source="guardrail",
                )
            final_stage = authorize_transition(stage, ConversationStage.FAILED_REVIEW)
            ctx.ownership = "human"
            ctx.resolved_outcome = "close_politely"
            apply_proposal_invalidation(ctx, reason="cancelled")
            ctx.state_version += 1
            return ConversationDecision(
                next_stage=final_stage,
                legacy_state="escalated_abuse",
                updated_context=ctx,
                detected_intent="close_politely",
                response_text=guard.reply_text,
                response_intent="close_politely",
                reason_codes=["abuse_guardrail"],
                decision_source="guardrail",
                audit_metadata={
                    "language": lang,
                    "intent_detected": "close_politely",
                    "decision_source": "guardrail",
                    "human_takeover_active": True,
                    "tms_sync_result": "not_executed",
                },
            )
        if guard.preference_question and stage == ConversationStage.AWAITING_CONFIRMATION and ctx.current_proposal:
            if ctx.current_proposal.action_type == "reattempt":
                ctx.deferred_proposal_version = ctx.current_proposal.proposal_version
            else:
                apply_proposal_invalidation(ctx, reason="superseded")
                ctx.current_intent = None
                stage = authorize_transition(stage, ConversationStage.AWAITING_REPLY)
        ctx.state_version += 1
        return ConversationDecision(
            next_stage=stage,
            legacy_state=to_legacy_state(stage, resolved_outcome=ctx.resolved_outcome),
            updated_context=ctx,
            detected_intent=guard.outcome,
            response_text=guard.reply_text,
            response_intent=guard.outcome,
            reason_codes=[f"guardrail_{guard.outcome}"],
            decision_source="guardrail",
            audit_metadata={
                "language": lang,
                "intent_detected": guard.outcome,
                "decision_source": "guardrail",
                "human_takeover_active": False,
                "tms_sync_result": "not_executed",
            },
        )

    # 5. Concurrent in-flight execution protection.
    if stage in {ConversationStage.EXECUTION_PENDING, ConversationStage.EXECUTING, ConversationStage.RECONCILING}:
        return ConversationDecision(
            next_stage=stage,
            legacy_state="processing_confirmation",
            updated_context=ctx,
            detected_intent="confirmation_in_progress",
            response_text=templates.confirmation_in_progress(lang),
            response_intent="confirmation_in_progress",
            reason_codes=["execution_already_in_flight"],
            decision_source="guardrail",
        )

    # 6. Resolved thread protection: only STOP (handled above) or explicit human takeover
    # may transition out of RESOLVED; any other non-STOP follow-up stays cleanly RESOLVED
    # with an already-confirmed response and ZERO duplicate bookings or invalid transitions.
    if stage == ConversationStage.RESOLVED and ctx.resolved_outcome in {
        "reattempt",
        "address_update",
        "prepaid",
        "rto",
    }:
        if interpretation and interpretation.intent == "human_request":
            ctx.ownership = "human"
            next_st = authorize_transition(stage, ConversationStage.HUMAN_ACTIVE)
            ctx.state_version += 1
            return ConversationDecision(
                next_stage=next_st,
                legacy_state="human_active",
                updated_context=ctx,
                detected_intent="human_request",
                response_text=templates.human_handoff_requested(lang),
                response_intent="human_request",
                reason_codes=["human_handoff_after_resolved"],
                decision_source="rule",
            )
        ctx.confirmation_status = "duplicate_ignored"
        ctx.state_version += 1
        return ConversationDecision(
            next_stage=ConversationStage.RESOLVED,
            legacy_state="resolved",
            updated_context=ctx,
            detected_intent="duplicate_confirmation_ignored",
            confirmation_status="duplicate_ignored",
            response_text=templates.already_confirmed_reply(ctx.resolved_outcome, lang),
            response_intent="duplicate_confirmation_ignored",
            reason_codes=["already_resolved_no_double_booking"],
            decision_source="guardrail",
            audit_metadata={
                "language": lang,
                "intent_detected": "duplicate_confirmation_ignored",
                "decision_source": "guardrail",
                "proposed_action": ctx.resolved_outcome,
                "confirmation_status": "duplicate_ignored",
                "tms_sync_result": "skipped_already_confirmed",
                "duplicate_protection": "applied",
            },
        )

    # 7. Evaluate unified InterpretationResult.
    interp = interpretation or InterpretationResult(intent="clarify", source="fallback", requires_clarification=True)
    res_source = interp.source

    defer_for_restatement = interp.intent == "clarify_pending" and re.search(
        r"\b(?:(?:maybe|perhaps|decide|confirm|choose)\s+later|hold\s+on|let\s+me\s+(?:check|think|ask)|wait\b[^,।]{0,20}\b(?:check|think|hold))\b",
        event.text,
        re.IGNORECASE,
    )
    pending_rto = bool(ctx.current_proposal and ctx.current_proposal.action_type == "rto"
                       and stage == ConversationStage.AWAITING_CONFIRMATION)
    if (interp.intent == "rto" or (pending_rto and interp.intent not in {
        "human_request", "reattempt", "address_update", "prepaid", "reject_pending"
    })) and rto_conflict(event.text, pending=pending_rto and not defer_for_restatement):
        apply_proposal_invalidation(ctx, reason="cancelled")
        ctx.current_intent = None
        ctx.requested_date = ctx.requested_slot = None
        ctx.confirmation_status = "rejected"
        ctx.state_version += 1
        reply = {
            "hi": "मैंने ऑर्डर रद्द नहीं किया है। आप डिलीवरी या मैसेज में क्या बदलना चाहते हैं?",
            "hinglish": "Maine order cancel nahi kiya. Delivery ya messages mein kya badalna hai?",
            "ta": "ஆர்டரை ரத்து செய்யவில்லை. டெலிவரி அல்லது செய்திகளில் என்ன மாற்ற வேண்டும்?",
        }.get(lang, "I haven't cancelled your order. What would you like to change about delivery or notifications?")
        return ConversationDecision(
            next_stage=authorize_transition(stage, ConversationStage.AWAITING_REPLY),
            legacy_state="awaiting_reply", updated_context=ctx, detected_intent="clarify",
            response_text=reply, response_intent="clarify", decision_source="guardrail",
            reason_codes=["conflicting_return_intent"],
        )

    if interp.intent in {"clarify", "clarify_privacy_safe"}:
        ctx.clarification_count += 1
        next_st = (
            stage
            if stage in {ConversationStage.AWAITING_SLOT, ConversationStage.AWAITING_DATE, ConversationStage.AWAITING_PINCODE}
            else authorize_transition(stage, ConversationStage.AWAITING_REPLY)
        )
        clarify_type = str(interp.entities.get("clarify_type") or "")
        targeted_primary = templates.clarify_targeted(clarify_type, lang) if clarify_type else None
        reply = _pick_clarify_ladder(lang, last_agent_text=last_agent_text, primary_reply=targeted_primary)
        ctx.state_version += 1
        return ConversationDecision(
            next_stage=next_st,
            legacy_state=to_legacy_state(next_st),
            updated_context=ctx,
            detected_intent=interp.intent,
            missing_information=interp.missing_fields,
            response_text=reply,
            response_intent=interp.intent,
            reason_codes=interp.reason_codes or ["clarify_requested"],
            decision_source=res_source,
        )

    if interp.intent == "invalid_calendar_date":
        ctx.clarification_count += 1
        next_st = authorize_transition(stage, ConversationStage.AWAITING_REPLY) if stage != ConversationStage.RESOLVED else stage
        reply = _pick_clarify_ladder(
            lang, last_agent_text=last_agent_text, primary_reply=templates.invalid_calendar_date(lang)
        )
        ctx.state_version += 1
        return ConversationDecision(
            next_stage=next_st,
            legacy_state=to_legacy_state(next_st),
            updated_context=ctx,
            detected_intent="invalid_calendar_date",
            response_text=reply,
            response_intent="invalid_calendar_date",
            reason_codes=["invalid_calendar_date"],
            decision_source=res_source,
        )

    if interp.intent == "unsupported_time":
        target_d = interp.entities.get("date")
        exact_t = interp.entities.get("exact_time")
        date_explicit = bool(interp.entities.get("date_explicitly_provided"))
        apply_proposal_invalidation(ctx, reason="superseded")
        if target_d and date_explicit:
            ctx.current_intent = "reattempt"
            ctx.requested_date = str(target_d)
            ctx.requested_slot = None
            next_st = authorize_transition(stage, ConversationStage.AWAITING_SLOT)
            date_msg: str | None = str(target_d)
        else:
            ctx.current_intent = None
            ctx.requested_date = None
            ctx.requested_slot = None
            next_st = authorize_transition(stage, ConversationStage.AWAITING_REPLY)
            date_msg = None
        reply = _pick_clarify_ladder(
            lang,
            last_agent_text=last_agent_text,
            primary_reply=templates.unsupported_delivery_time(str(exact_t) if exact_t else None, date_msg, lang),
        )
        ctx.state_version += 1
        return ConversationDecision(
            next_stage=next_st,
            legacy_state=to_legacy_state(next_st),
            updated_context=ctx,
            detected_intent="unsupported_time",
            extracted_entities=interp.entities,
            missing_information=["slot"],
            response_text=reply,
            response_intent="unsupported_time",
            reason_codes=["unsupported_delivery_hour"],
            decision_source=res_source,
        )

    # After an explicit deferral or preference question, require restating details/consent across ALL action types.
    prop = ctx.current_proposal
    if stage == ConversationStage.AWAITING_CONFIRMATION and prop is not None:
        if defer_for_restatement:
            ctx.deferred_proposal_version = prop.proposal_version
        if ctx.deferred_proposal_version == prop.proposal_version and interp.intent in {"confirm_pending", "clarify_pending"}:
            ctx.state_version += 1
            defer_msg = (
                "Nothing booked. Please tell me the day and slot again when you are ready."
                if prop.action_type == "reattempt"
                else "No changes made yet. Please restate what action you would like when you are ready."
            )
            return ConversationDecision(
                next_stage=stage, legacy_state=to_legacy_state(stage), updated_context=ctx,
                detected_intent="clarify_pending_confirmation", confirmation_status="required_pending",
                response_text=defer_msg,
                response_intent="clarify_pending_confirmation", reason_codes=["schedule_deferred"],
                decision_source="guardrail",
            )

    # Confirm pending versioned proposal!
    if interp.intent == "confirm_pending":
        prop = ctx.current_proposal
        if stage != ConversationStage.AWAITING_CONFIRMATION or prop is None or prop.status != "pending":
            next_st = authorize_transition(stage, ConversationStage.AWAITING_REPLY)
            ctx.state_version += 1
            return ConversationDecision(
                next_stage=next_st,
                legacy_state=to_legacy_state(next_st),
                updated_context=ctx,
                detected_intent="clarify_no_pending_proposal",
                confirmation_status="rejected",
                response_text=_pick_clarify_ladder(lang, last_agent_text=last_agent_text),
                response_intent="clarify",
                reason_codes=["no_active_pending_proposal"],
                decision_source="guardrail",
            )
        if prop.is_expired(clock.now_ist):
            prop.status = "expired"
            ctx.current_proposal = None
            ctx.confirmation_status = "rejected"
            next_st = authorize_transition(stage, ConversationStage.AWAITING_REPLY)
            ctx.state_version += 1
            return ConversationDecision(
                next_stage=next_st,
                legacy_state=to_legacy_state(next_st),
                updated_context=ctx,
                detected_intent="expired_proposal_rejected",
                confirmation_status="rejected",
                response_text=templates.ask_new_schedule_after_rejection(lang),
                response_intent="clarify",
                reason_codes=["proposal_expired"],
                decision_source="guardrail",
            )
        if prop.action_type == "reattempt":
            d_str = str(prop.normalized_payload.get("date") or "")
            s_str = str(prop.normalized_payload.get("slot") or "")
            if not d_str or not s_str:
                apply_proposal_invalidation(ctx, reason="cancelled")
                next_st = authorize_transition(stage, ConversationStage.AWAITING_REPLY)
                ctx.state_version += 1
                return ConversationDecision(
                    next_stage=next_st,
                    legacy_state="awaiting_reply",
                    updated_context=ctx,
                    detected_intent="clarify_invalid_slots",
                    response_text=templates.clarify_delivery(lang),
                    response_intent="clarify_invalid_slots",
                    reason_codes=["missing_proposal_slots"],
                    decision_source="guardrail",
                )

        if not _brand_allows(brand_policy, prop.action_type):
            apply_proposal_invalidation(ctx, reason="rejected")
            next_st = authorize_transition(stage, ConversationStage.AWAITING_REPLY)
            ctx.state_version += 1
            return ConversationDecision(
                next_stage=next_st,
                legacy_state=to_legacy_state(next_st),
                updated_context=ctx,
                detected_intent="action_restricted",
                confirmation_status="rejected",
                response_text=templates.action_restricted_by_policy(
                    lang,
                    allow_reattempt=brand_policy.allow_reattempt,
                    allow_address_update=brand_policy.allow_address_update,
                    allow_prepaid=brand_policy.allow_prepaid,
                    allow_rto=brand_policy.allow_rto,
                    guided=guided,
                ),
                response_intent="action_restricted",
                reason_codes=["brand_policy_restricted"],
                decision_source="guardrail",
            )

        prop.status = "confirmed"
        prop.confirmation_ref = event.confirmation_ref or event.event_id
        ctx.confirmation_status = "confirmed"
        next_st = authorize_transition(stage, ConversationStage.EXECUTION_PENDING)
        ctx.state_version += 1
        exec_payload = dict(prop.normalized_payload)
        fp = prop.payload_fingerprint or canonical_payload_fingerprint(prop.action_type, exec_payload)
        logical_key = f"{ctx.tenant_scope}:{ctx.shipment_identity}:{prop.action_type}:{fp}"
        return ConversationDecision(
            next_stage=next_st,
            legacy_state="processing_confirmation",
            updated_context=ctx,
            detected_intent="confirm_pending",
            proposed_action=prop,
            confirmation_status="confirmed",
            execution_command=ExecutionCommand(
                action_type=prop.action_type,
                awb=ctx.shipment_identity,
                tenant_scope=ctx.tenant_scope,
                proposal_id=prop.proposal_id,
                proposal_version=prop.proposal_version,
                payload=exec_payload,
                payload_fingerprint=fp,
                logical_action_key=logical_key,
            ),
            reason_codes=["explicit_confirmation_accepted", f"proposal_v={prop.proposal_version}"],
            decision_source=res_source,
        )

    if interp.intent == "reject_pending":
        apply_proposal_invalidation(ctx, reason="cancelled")
        ctx.confirmation_status = "rejected"
        ctx.requested_date = None
        ctx.requested_slot = None
        next_st = authorize_transition(stage, ConversationStage.AWAITING_REPLY)
        ctx.state_version += 1
        return ConversationDecision(
            next_stage=next_st,
            legacy_state="awaiting_reply",
            updated_context=ctx,
            detected_intent="reject_pending",
            confirmation_status="rejected",
            response_text=({
                "en": "No change made. Choose another option below.",
                "hi": "कोई बदलाव नहीं किया गया। नीचे दूसरा विकल्प चुनें।",
                "hinglish": "Koi change nahi hua. Neeche doosra option chunein.",
                "ta": "மாற்றம் செய்யப்படவில்லை. வேறு விருப்பத்தைத் தேர்வு செய்யவும்.",
            }[lang] if guided else templates.clarify_delivery(lang)),
            response_intent="reject_pending",
            reason_codes=["customer_rejected_pending_proposal"],
            decision_source=res_source,
        )

    if interp.intent == "clarify_pending":
        ctx.clarification_count += 1
        prop = ctx.current_proposal
        reply = templates.clarify_pending_confirmation(
            prop.action_type if prop else ctx.current_intent,
            prop.normalized_payload if prop else None,
            lang,
        )
        ctx.state_version += 1
        return ConversationDecision(
            next_stage=stage,
            legacy_state=to_legacy_state(stage),
            updated_context=ctx,
            detected_intent="clarify_pending_confirmation",
            proposed_action=prop,
            confirmation_status="required_pending" if prop else "not_required",
            response_text=reply,
            response_intent="clarify_pending_confirmation",
            reason_codes=["ambiguous_reply_preserved_pending_proposal"],
            decision_source=res_source,
        )

    if interp.intent == "request_new_schedule":
        apply_proposal_invalidation(ctx, reason="superseded")
        ctx.requested_date = None
        ctx.requested_slot = None
        next_st = authorize_transition(stage, ConversationStage.AWAITING_REPLY)
        ctx.state_version += 1
        return ConversationDecision(
            next_stage=next_st,
            legacy_state="awaiting_reply",
            updated_context=ctx,
            detected_intent="request_new_schedule",
            confirmation_status="superseded",
            response_text=templates.ask_new_schedule_after_rejection(lang),
            response_intent="request_new_schedule",
            reason_codes=["rejected_proposal_requested_new_schedule"],
            decision_source=res_source,
        )

    if interp.intent == "request_new_address":
        apply_proposal_invalidation(ctx, reason="superseded")
        ctx.current_intent = "address_update"
        ctx.address_draft = {}
        ctx.pincode = None
        next_st = authorize_transition(stage, ConversationStage.AWAITING_REPLY)
        ctx.state_version += 1
        return ConversationDecision(
            next_stage=next_st,
            legacy_state="awaiting_reply",
            updated_context=ctx,
            detected_intent="request_new_address",
            missing_information=["line1", "pincode"],
            response_text=templates.initial_outreach(
                reason_code="ADDRESS_ISSUE", brand=event.shipment_brand, cod_amount=None, lang=lang
            ),
            response_intent="request_new_address",
            reason_codes=["address_requested"],
            decision_source=res_source,
        )

    if interp.intent == "human_request":
        ctx.ownership = "human"
        next_st = authorize_transition(stage, ConversationStage.HUMAN_ACTIVE)
        ctx.state_version += 1
        return ConversationDecision(
            next_stage=next_st,
            legacy_state="human_active",
            updated_context=ctx,
            detected_intent="human_request",
            response_text=templates.human_handoff_requested(lang),
            response_intent="human_request",
            reason_codes=["explicit_human_handoff"],
            decision_source=res_source,
        )

    if not _brand_allows(brand_policy, interp.intent):
        next_st = authorize_transition(stage, ConversationStage.AWAITING_REPLY)
        ctx.state_version += 1
        return ConversationDecision(
            next_stage=next_st,
            legacy_state="awaiting_reply",
            updated_context=ctx,
            detected_intent="action_restricted",
            response_text=templates.action_restricted_by_policy(
                lang,
                allow_reattempt=brand_policy.allow_reattempt,
                allow_address_update=brand_policy.allow_address_update,
                allow_prepaid=brand_policy.allow_prepaid,
                allow_rto=brand_policy.allow_rto,
                guided=guided,
            ),
            response_intent="action_restricted",
            reason_codes=["brand_policy_restricted"],
            decision_source="guardrail",
        )

    # Intent-specific actionable proposal staging (reattempt / address_update / prepaid / rto)
    if interp.intent == "reattempt":
        entities = interp.entities
        chosen_date = str(entities.get("date") or "").strip()
        chosen_slot = entities.get("slot")
        exact_time = entities.get("exact_time")
        explicit_hour_24 = entities.get("explicit_hour_24")
        explicit_minute = int(entities.get("explicit_minute") or 0)
        ambiguous_hour = bool(entities.get("ambiguous_hour"))
        date_explicit = bool(entities.get("date_explicitly_provided", True))

        if not chosen_date:
            apply_proposal_invalidation(ctx, reason="cancelled")
            next_st = authorize_transition(stage, ConversationStage.AWAITING_REPLY)
            ctx.state_version += 1
            return ConversationDecision(
                next_stage=next_st,
                legacy_state="awaiting_reply",
                updated_context=ctx,
                detected_intent="clarify_invalid_slots",
                response_text=templates.clarify_delivery(lang),
                response_intent="clarify_invalid_slots",
                reason_codes=["missing_reattempt_date"],
                decision_source=res_source,
            )

        # Elapsed time check on today's IST date (minute-level precision).
        if (
            not interp.validation_error
            and chosen_date == clock.today_ist.isoformat()
            and explicit_hour_24 is not None
            and clock.strict_clock
            and (clock.now_ist.hour, clock.now_ist.minute) >= (int(explicit_hour_24), explicit_minute)
        ):
            apply_proposal_invalidation(ctx, reason="superseded")
            ctx.current_intent = "reattempt"
            ctx.requested_date = chosen_date
            ctx.requested_slot = None
            ctx.clarification_count += 1
            next_st = authorize_transition(stage, ConversationStage.AWAITING_SLOT)
            ctx.state_version += 1
            reply = _pick_clarify_ladder(
                lang,
                last_agent_text=last_agent_text,
                primary_reply=templates.elapsed_slot_today(
                    chosen_date,
                    str(chosen_slot or (f"{exact_time}" if exact_time else "selected")),
                    lang,
                    exact_time=str(exact_time) if exact_time else None,
                ),
            )
            return ConversationDecision(
                next_stage=next_st,
                legacy_state="awaiting_slot",
                updated_context=ctx,
                detected_intent="elapsed_slot_today",
                extracted_entities=entities,
                missing_information=["slot"],
                response_text=reply,
                response_intent="elapsed_slot_today",
                reason_codes=["elapsed_today_window"],
                decision_source=res_source,
            )

        if interp.validation_error:
            ctx.clarification_count = 0
            ctx.current_intent = "reattempt"
            ctx.requested_date = chosen_date
            ctx.requested_slot = str(chosen_slot or "morning")
            apply_proposal_invalidation(ctx, reason="superseded")
            ctx.proposal_version += 1
            prop = ActionProposal.create_new(
                conversation_id=ctx.conversation_id,
                tenant_scope=ctx.tenant_scope,
                action_type="reattempt",
                normalized_payload={"date": chosen_date, "slot": str(chosen_slot or "morning")},
                version=ctx.proposal_version,
                now_dt=clock.now_ist,
            )
            ctx.current_proposal = prop
            ctx.confirmation_status = "required_pending"
            next_st = authorize_transition(stage, ConversationStage.AWAITING_CONFIRMATION)
            ctx.state_version += 1
            reply = templates.sunday_or_range_rejection(chosen_date, str(chosen_slot or "morning"), lang)
            return ConversationDecision(
                next_stage=next_st,
                legacy_state="awaiting_confirmation",
                updated_context=ctx,
                detected_intent="reattempt",
                extracted_entities=entities,
                conflicts_and_corrections=["sunday_or_out_of_range"],
                proposed_action=prop,
                confirmation_status="required_pending",
                response_text=reply,
                response_intent="reattempt",
                reason_codes=["sunday_or_oob_alternative_proposed", f"proposal_v{ctx.proposal_version}_staged"],
                decision_source=res_source,
                audit_metadata={
                    "language": lang,
                    "intent_detected": "reattempt",
                    "decision_source": res_source,
                    "proposed_action": "reattempt",
                    "confirmation_status": "required_pending",
                    "validated_date": chosen_date,
                    "validated_slot": str(chosen_slot or "morning"),
                    "proposal_version": ctx.proposal_version,
                    "human_takeover_active": False,
                    "tms_sync_result": "awaiting_customer_confirmation",
                },
            )

        if not chosen_slot:
            if date_explicit or stage == ConversationStage.AWAITING_SLOT:
                apply_proposal_invalidation(ctx, reason="superseded")
                ctx.current_intent = "reattempt"
                ctx.requested_date = chosen_date
                ctx.requested_slot = None
                next_st = authorize_transition(stage, ConversationStage.AWAITING_SLOT)
                ctx.state_version += 1
                reply = _pick_clarify_ladder(
                    lang,
                    last_agent_text=last_agent_text,
                    primary_reply=templates.ask_slot_for_date(
                        chosen_date,
                        lang,
                        exact_time=str(exact_time) if exact_time else None,
                        ambiguous_hour=ambiguous_hour,
                    ),
                )
                return ConversationDecision(
                    next_stage=next_st,
                    legacy_state="awaiting_slot",
                    updated_context=ctx,
                    detected_intent="ask_slot_for_date",
                    extracted_entities=entities,
                    missing_information=["slot"],
                    response_text=reply,
                    response_intent="ask_slot_for_date",
                    reason_codes=["date_captured_awaiting_slot"],
                    decision_source=res_source,
                )
            next_st = authorize_transition(stage, ConversationStage.AWAITING_REPLY)
            ctx.state_version += 1
            return ConversationDecision(
                next_stage=next_st,
                legacy_state="awaiting_reply",
                updated_context=ctx,
                detected_intent="clarify",
                response_text=_pick_clarify_ladder(lang, last_agent_text=last_agent_text, primary_reply=templates.ask_slot_or_date(lang)),
                response_intent="clarify",
                reason_codes=["missing_date_and_slot"],
                decision_source=res_source,
            )

        if not date_explicit and stage != ConversationStage.AWAITING_SLOT:
            apply_proposal_invalidation(ctx, reason="superseded")
            ctx.current_intent = "reattempt"
            ctx.requested_slot = str(chosen_slot)
            ctx.requested_date = None
            next_st = authorize_transition(stage, ConversationStage.AWAITING_DATE)
            ctx.state_version += 1
            reply = _pick_clarify_ladder(
                lang,
                last_agent_text=last_agent_text,
                primary_reply=templates.ask_date_for_slot(str(chosen_slot), lang),
            )
            return ConversationDecision(
                next_stage=next_st,
                legacy_state="awaiting_date",
                updated_context=ctx,
                detected_intent="ask_date_for_slot",
                extracted_entities=entities,
                missing_information=["date"],
                response_text=reply,
                response_intent="ask_date_for_slot",
                reason_codes=["slot_captured_awaiting_date"],
                decision_source=res_source,
            )

        # Complete reattempt proposal ready for explicit customer confirmation!
        ctx.clarification_count = 0
        ctx.current_intent = "reattempt"
        ctx.requested_date = chosen_date
        ctx.requested_slot = str(chosen_slot)
        ctx.requested_hour = int(explicit_hour_24) if explicit_hour_24 is not None else None
        ctx.requested_minute = explicit_minute
        apply_proposal_invalidation(ctx, reason="superseded")
        ctx.proposal_version += 1
        prop = ActionProposal.create_new(
            conversation_id=ctx.conversation_id,
            tenant_scope=ctx.tenant_scope,
            action_type="reattempt",
            normalized_payload={"date": chosen_date, "slot": str(chosen_slot)},
            version=ctx.proposal_version,
            now_dt=clock.now_ist,
        )
        ctx.current_proposal = prop
        ctx.confirmation_status = "required_pending"
        next_st = authorize_transition(stage, ConversationStage.AWAITING_CONFIRMATION)
        ctx.state_version += 1
        reply = (
            templates.confirm_reattempt_with_time_disclaimer(chosen_date, str(chosen_slot), str(exact_time), lang)
            if exact_time
            else templates.confirm_reattempt(chosen_date, str(chosen_slot), lang)
        )
        if guided and not exact_time:
            reply = {
                "en": f"Confirm delivery on {chosen_date} ({chosen_slot})?",
                "hi": f"क्या {chosen_date} ({chosen_slot}) को डिलीवरी की पुष्टि करें?",
                "hinglish": f"{chosen_date} ({chosen_slot}) ki delivery confirm karein?",
                "ta": f"{chosen_date} ({chosen_slot}) அன்று விநியோகத்தை உறுதி செய்யவா?",
            }[lang]
        return ConversationDecision(
            next_stage=next_st,
            legacy_state="awaiting_confirmation",
            updated_context=ctx,
            detected_intent="reattempt",
            extracted_entities=entities,
            proposed_action=prop,
            confirmation_status="required_pending",
            response_text=reply,
            response_intent="reattempt",
            reason_codes=[f"proposal_v{ctx.proposal_version}_staged"],
            decision_source=res_source,
            audit_metadata={
                "language": lang,
                "intent_detected": "reattempt",
                "decision_source": res_source,
                "proposed_action": "reattempt",
                "confirmation_status": "required_pending",
                "validated_date": chosen_date,
                "validated_slot": str(chosen_slot),
                "proposal_version": ctx.proposal_version,
                "human_takeover_active": False,
                "tms_sync_result": "awaiting_customer_confirmation",
            },
        )

    if interp.intent == "address_update":
        raw_pin = str(interp.entities.get("pincode") or "").strip()
        draft = {
            "line1": str(interp.entities.get("line1") or ctx.address_draft.get("line1") or ""),
            "landmark": str(interp.entities.get("landmark") or ctx.address_draft.get("landmark") or ""),
            "city": str(interp.entities.get("city") or ctx.address_draft.get("city") or event.shipment_city or ""),
        }
        try:
            valid_pin = validate_indian_pincode(raw_pin)
        except ValueError:
            apply_proposal_invalidation(ctx, reason="superseded")
            ctx.current_intent = "address_update"
            ctx.address_draft = draft
            ctx.pincode = None
            next_st = authorize_transition(stage, ConversationStage.AWAITING_PINCODE)
            ctx.state_version += 1
            return ConversationDecision(
                next_stage=next_st,
                legacy_state="awaiting_pincode",
                updated_context=ctx,
                detected_intent="address_pincode_rejected",
                extracted_entities=interp.entities,
                missing_information=["pincode"],
                response_text=templates.ask_valid_pincode(raw_pin, lang, not_serviceable=False),
                response_intent="address_pincode_rejected",
                reason_codes=["invalid_6_digit_pincode"],
                decision_source=res_source,
            )

        precheck = (pincode_serviceability or {}).get(valid_pin)
        if precheck is None:
            # Adapter must perform TMS pincode check before staging confirmation.
            return ConversationDecision(
                next_stage=stage,
                legacy_state=to_legacy_state(stage),
                updated_context=ctx,
                detected_intent="address_update",
                pincode_check_needed=valid_pin,
                reason_codes=["pincode_serviceability_lookup_required"],
                decision_source=res_source,
            )

        if precheck.get("error"):
            ctx.current_intent = "address_update"
            ctx.address_draft = {**draft, "pincode": valid_pin}
            ctx.pincode = valid_pin
            ctx.ownership = "human"
            next_st = authorize_transition(stage, ConversationStage.HUMAN_ACTIVE)
            ctx.state_version += 1
            return ConversationDecision(
                next_stage=next_st,
                legacy_state="human_active",
                updated_context=ctx,
                detected_intent="pincode_check_tms_error",
                response_text=templates.tms_temporary_handoff(lang, uncertain_outcome=False),
                response_intent="pincode_check_tms_error",
                reason_codes=["pincode_lookup_tms_error"],
                decision_source="template",
            )

        if not precheck.get("serviceable"):
            apply_proposal_invalidation(ctx, reason="superseded")
            ctx.current_intent = "address_update"
            ctx.address_draft = draft
            ctx.pincode = None
            next_st = authorize_transition(stage, ConversationStage.AWAITING_PINCODE)
            ctx.state_version += 1
            return ConversationDecision(
                next_stage=next_st,
                legacy_state="awaiting_pincode",
                updated_context=ctx,
                detected_intent="address_pincode_unserviceable",
                missing_information=["pincode"],
                response_text=templates.ask_valid_pincode(valid_pin, lang, not_serviceable=True),
                response_intent="address_pincode_unserviceable",
                reason_codes=["pincode_not_serviceable"],
                decision_source=res_source,
            )

        final_city = draft["city"] or str(precheck.get("city") or "") or event.shipment_city or "Unknown"
        final_payload = {
            "line1": draft["line1"],
            "landmark": draft["landmark"],
            "city": final_city,
            "pincode": valid_pin,
        }
        ctx.clarification_count = 0
        ctx.current_intent = "address_update"
        ctx.address_draft = final_payload
        ctx.pincode = valid_pin
        apply_proposal_invalidation(ctx, reason="superseded")
        ctx.proposal_version += 1
        prop = ActionProposal.create_new(
            conversation_id=ctx.conversation_id,
            tenant_scope=ctx.tenant_scope,
            action_type="address_update",
            normalized_payload=final_payload,
            version=ctx.proposal_version,
            now_dt=clock.now_ist,
        )
        ctx.current_proposal = prop
        ctx.confirmation_status = "required_pending"
        next_st = authorize_transition(stage, ConversationStage.AWAITING_CONFIRMATION)
        ctx.state_version += 1
        if guided:
            prompt = {"en": "Confirm this delivery address?", "hi": "इस पते पर डिलीवरी की पुष्टि करें?",
                      "hinglish": "Is address par delivery confirm karein?",
                      "ta": "இந்த முகவரிக்கு விநியோகத்தை உறுதிப்படுத்தவா?"}[lang]
            reply = f"{prompt} {draft['line1']}, {draft['landmark']}, {final_city} – {valid_pin}"
        else:
            reply = templates.confirm_address(draft["line1"], draft["landmark"], final_city, valid_pin, lang)
        return ConversationDecision(
            next_stage=next_st,
            legacy_state="awaiting_confirmation",
            updated_context=ctx,
            detected_intent="address_update",
            extracted_entities=final_payload,
            proposed_action=prop,
            confirmation_status="required_pending",
            response_text=reply,
            response_intent="address_update",
            reason_codes=[f"proposal_v{ctx.proposal_version}_staged"],
            decision_source=res_source,
            audit_metadata={
                "language": lang,
                "intent_detected": "address_update",
                "decision_source": res_source,
                "proposed_action": "address_update",
                "confirmation_status": "required_pending",
                "pincode_validation": "valid",
                "serviceability_result": "serviceable",
                "proposal_version": ctx.proposal_version,
                "tms_sync_result": "awaiting_customer_confirmation",
            },
        )

    if interp.intent == "prepaid":
        ctx.clarification_count = 0
        ctx.current_intent = "prepaid"
        apply_proposal_invalidation(ctx, reason="superseded")
        ctx.proposal_version += 1
        prop = ActionProposal.create_new(
            conversation_id=ctx.conversation_id,
            tenant_scope=ctx.tenant_scope,
            action_type="prepaid",
            normalized_payload={"mode": "prepaid"},
            version=ctx.proposal_version,
            now_dt=clock.now_ist,
        )
        ctx.current_proposal = prop
        ctx.confirmation_status = "required_pending"
        next_st = authorize_transition(stage, ConversationStage.AWAITING_CONFIRMATION)
        ctx.state_version += 1
        return ConversationDecision(
            next_stage=next_st,
            legacy_state="awaiting_confirmation",
            updated_context=ctx,
            detected_intent="prepaid",
            proposed_action=prop,
            confirmation_status="required_pending",
            response_text=templates.confirm_prepaid(lang),
            response_intent="prepaid",
            reason_codes=[f"proposal_v{ctx.proposal_version}_staged"],
            decision_source=res_source,
            audit_metadata={
                "language": lang,
                "intent_detected": "prepaid",
                "decision_source": res_source,
                "proposed_action": "prepaid",
                "confirmation_status": "required_pending",
                "proposal_version": ctx.proposal_version,
                "tms_sync_result": "awaiting_customer_confirmation",
            },
        )

    if interp.intent == "rto":
        reason_val = str(interp.entities.get("reason") or "customer_requested_return")
        ctx.clarification_count = 0
        ctx.current_intent = "rto"
        apply_proposal_invalidation(ctx, reason="superseded")
        ctx.proposal_version += 1
        prop = ActionProposal.create_new(
            conversation_id=ctx.conversation_id,
            tenant_scope=ctx.tenant_scope,
            action_type="rto",
            normalized_payload={"reason": reason_val},
            version=ctx.proposal_version,
            now_dt=clock.now_ist,
        )
        ctx.current_proposal = prop
        ctx.confirmation_status = "required_pending"
        next_st = authorize_transition(stage, ConversationStage.AWAITING_CONFIRMATION)
        ctx.state_version += 1
        return ConversationDecision(
            next_stage=next_st,
            legacy_state="awaiting_confirmation",
            updated_context=ctx,
            detected_intent="rto",
            proposed_action=prop,
            confirmation_status="required_pending",
            response_text=({
                "en": "Cancel this order and return it to the seller? Select Confirm or Go back.",
                "hi": "क्या ऑर्डर रद्द करके विक्रेता को वापस भेजें? पुष्टि करें या वापस जाएँ।",
                "hinglish": "Order cancel karke seller ko wapas bhejein? Confirm karein ya wapas jaayein.",
                "ta": "ஆர்டரை ரத்து செய்து விற்பனையாளருக்குத் திருப்பி அனுப்பவா? உறுதி செய்யவும் அல்லது பின்செல்லவும்.",
            }[lang] if guided else templates.confirm_rto(lang)),
            response_intent="rto",
            reason_codes=[f"proposal_v{ctx.proposal_version}_staged"],
            decision_source=res_source,
            audit_metadata={
                "language": lang,
                "intent_detected": "rto",
                "decision_source": res_source,
                "proposed_action": "rto",
                "confirmation_status": "required_pending",
                "proposal_version": ctx.proposal_version,
                "tms_sync_result": "awaiting_customer_confirmation",
            },
        )

    ctx.clarification_count += 1
    next_st = authorize_transition(stage, ConversationStage.AWAITING_REPLY)
    ctx.state_version += 1
    return ConversationDecision(
        next_stage=next_st,
        legacy_state="awaiting_reply",
        updated_context=ctx,
        detected_intent="clarify",
        response_text=_pick_clarify_ladder(lang, last_agent_text=last_agent_text),
        response_intent="clarify",
        reason_codes=["unmatched_intent_fallback"],
        decision_source=res_source,
    )
