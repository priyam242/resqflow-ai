"""3-Gate Adaptive Intelligence Orchestrator & Confirmation Engine."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import httpx
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..conversation.domain.events import (
    ApprovedKnowledgeHit,
    BrandPolicySnapshot,
    BusinessClock,
    CustomerEvent,
    InterpretationResult,
)
from ..conversation.domain.proposals import canonical_payload_fingerprint
from ..models.conversation import Conversation, Message
from ..conversation.domain.selection import CustomerSelection, SelectionError
from ..models.idempotency import TmsIdempotencyRecord
from ..models.patterns import BrandConfig
from ..models.shipment import Shipment, ShipmentTimelineEvent, utc_now
from ..safety.guardrails import check_guardrails
from ..safety.pii import build_allowlisted_llm_representation, get_safe_logger
from ..schemas.tms import (
    AddressUpdateRequest,
    ReattemptRequest,
    RtoRequest,
    validate_indian_pincode,
    validate_ist_reattempt_date,
)
from ..tms.client import (
    PincodeNotServiceableError,
    TmsClient,
    TmsClientError,
    TmsPermanentError,
    TmsTransientError,
)
from . import templates
from .confirmation import classify_confirmation_reply
from .language import LanguageCode, detect_language, resolve_initial_language
from .llm_fallback import MIN_LLM_CONFIDENCE, call_gemini_fallback
from .pattern_kb import lookup_approved_pattern, record_pattern_candidate
from .rules_engine import RuleMatch, nearest_valid_ist_date, run_rules_engine

logger = get_safe_logger(__name__)
IST_TZ = ZoneInfo("Asia/Kolkata")


class ConversationOrchestrator:
    """Executes Safety Shield -> 3-Gate Intelligence -> Confirmation -> TMS Write-Back."""

    def __init__(
        self,
        db: Session,
        tms_client: TmsClient,
        *,
        today_ist_fn: Callable[[], date] | None = None,
        now_ist_fn: Callable[[], datetime] | None = None,
        llm_transport: httpx.AsyncBaseTransport | None = None,
        llm_api_key: str | None = None,
    ) -> None:
        self.db = db
        self.tms_client = tms_client
        self._now_ist_fn = now_ist_fn
        self._custom_today_only = today_ist_fn is not None and now_ist_fn is None
        self._today_ist_fn = today_ist_fn or (
            (lambda: now_ist_fn().date()) if now_ist_fn is not None else (lambda: datetime.now(IST_TZ).date())
        )
        self._llm_transport = llm_transport
        self._llm_api_key = llm_api_key

    def _current_ist_datetime(self) -> datetime | None:
        if self._now_ist_fn is not None:
            return self._now_ist_fn()
        if not self._custom_today_only:
            return datetime.now(IST_TZ)
        return None

    def _prior_clarify_turns(self, conversation: Conversation) -> int:
        count = 0
        for msg in conversation.messages or ():
            if msg.sender == "agent" and (
                (msg.intent_detected or "").startswith("clarify")
                or msg.intent_detected in {"ask_slot_for_date", "ask_date_for_slot", "invalid_calendar_date"}
            ):
                count += 1
        return count

    def _respond_with_clarify_ladder(
        self,
        conversation: Conversation,
        shipment: Shipment,
        lang: LanguageCode,
        *,
        primary_reply: str | None = None,
        intent_detected: str = "clarify",
        resolution_source: str = "template",
        clear_pending: bool = False,
    ) -> str:
        """Vary clarification responses across repeated turns so the bot never repeats identically."""
        if clear_pending:
            conversation.pending_action = None
            conversation.pending_payload_json = None
            conversation.state = "awaiting_reply"

        agent_msgs = [m.text for m in (conversation.messages or ()) if m.sender == "agent"]
        last_agent_text = agent_msgs[-1] if agent_msgs else ""
        candidates = [
            primary_reply or templates.clarify_delivery(lang),
            templates.clarify_options_step2(lang),
            templates.ask_slot_or_date(lang),
        ]
        if primary_reply and primary_reply != last_agent_text:
            reply = primary_reply
        else:
            reply = next((cand for cand in candidates if cand != last_agent_text), candidates[1])

        self._save_message(
            conversation,
            sender="agent",
            text=reply,
            intent_detected=intent_detected,
            resolution_source=resolution_source,
        )
        self.db.commit()
        return reply

    def _get_brand_config(self, brand: str | None) -> BrandConfig | None:
        cleaned = (brand or "").strip()
        if not cleaned:
            return None
        return self.db.scalar(
            select(BrandConfig).where(func.lower(BrandConfig.brand) == cleaned.lower())
        )

    def _save_message(
        self,
        conversation: Conversation,
        *,
        sender: str,
        text: str,
        intent_detected: str | None = None,
        resolution_source: str | None = None,
        decision_trace: dict[str, Any] | None = None,
    ) -> Message:
        msg = Message(
            conversation_id=conversation.id,
            sender=sender,
            text=text,
            intent_detected=intent_detected,
            resolution_source=resolution_source,
        )
        self.db.add(msg)
        if decision_trace is not None and conversation.shipment is not None:
            self.db.flush()
            self._add_timeline(
                conversation.shipment,
                event_type="ai_decision_trace",
                actor="decision_tracer",
                summary=f"Recorded structured decision trace for message {msg.id}.",
                metadata={"message_id": msg.id, **decision_trace},
            )
        return msg

    def _add_timeline(
        self,
        shipment: Shipment,
        *,
        event_type: str,
        actor: str,
        summary: str,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        self.db.add(
            ShipmentTimelineEvent(
                shipment_id=shipment.id,
                awb=shipment.awb,
                event_type=event_type,
                actor=actor,
                summary=summary,
                metadata_json=metadata,
            )
        )

    def start_outreach(self, shipment: Shipment) -> tuple[Conversation, str]:
        """Create a new conversation and emit the initial multilingual outreach message."""
        brand_cfg = self._get_brand_config(shipment.brand)
        lang = resolve_initial_language(shipment.preferred_language, brand_cfg)
        greeting = templates.initial_outreach(
            reason_code=shipment.reason_code,
            brand=shipment.brand,
            cod_amount=shipment.cod_amount,
            lang=lang,
        )

        conversation = Conversation(
            shipment_id=shipment.id,
            awb=shipment.awb,
            tms_api_key_hash=shipment.tms_api_key_hash,
            language=lang,
            preferred_language=lang,
            last_meaningful_language=lang,
            state="awaiting_reply",
            assigned_mode="ai",
            state_version=1,
            proposal_version=0,
        )
        self.db.add(conversation)
        self.db.flush()

        self._save_message(
            conversation,
            sender="agent",
            text=greeting,
            intent_detected="initial_outreach",
            resolution_source="template",
            decision_trace={
                "language": lang,
                "intent_detected": "initial_outreach",
                "decision_source": "template",
                "confirmation_status": "not_required",
                "human_takeover_active": False,
                "tms_sync_result": "not_executed",
                "duplicate_protection": "not_needed",
            },
        )
        self._add_timeline(
            shipment,
            event_type="outreach_sent",
            actor="agent",
            summary=f"Sent initial {lang} outreach.",
            metadata={"language": lang, "reason_code": shipment.reason_code},
        )
        self.db.commit()
        self.db.refresh(conversation)
        return conversation, greeting

    @staticmethod
    def _resolve_relative_reattempt(
        day_offset: int,
        slot: str | None,
        today_ist: date,
    ) -> tuple[dict[str, Any], str | None, str | None]:
        """Resolve a relative day_offset (0..3) into an IST date with Sunday protection."""
        target = today_ist + timedelta(days=day_offset)
        try:
            valid = validate_ist_reattempt_date(target, today_ist=today_ist)
            return {"date": valid.isoformat(), "slot": slot}, None, None
        except ValueError:
            valid = nearest_valid_ist_date(target, today_ist)
            return (
                {"date": valid.isoformat(), "slot": slot or "morning"},
                "sunday_or_out_of_range",
                valid.isoformat(),
            )

    def _clarify_and_clear_pending(
        self,
        conversation: Conversation,
        lang: LanguageCode,
        *,
        intent_detected: str = "clarify_invalid_slots",
    ) -> str:
        conversation.pending_action = None
        conversation.pending_payload_json = None
        conversation.state = "awaiting_reply"
        reply = templates.clarify_delivery(lang)
        self._save_message(
            conversation,
            sender="agent",
            text=reply,
            intent_detected=intent_detected,
            resolution_source="template",
        )
        self.db.commit()
        return reply

    async def _execute_confirmed_action(
        self,
        conversation: Conversation,
        shipment: Shipment,
        lang: LanguageCode,
    ) -> str:
        """Validate required slots and execute customer-confirmed action via idempotent TmsClient."""
        action = conversation.pending_action or ""
        payload = dict(conversation.pending_payload_json or {})

        # Mark in-flight state before calling TMS so any concurrent turn never re-enters or prematurely claims success.
        conversation.state = "processing_confirmation"
        self.db.flush()

        # Step A: Deterministic slot/field validation before any TMS call.
        try:
            if action == "reattempt":
                raw_date = payload.get("date")
                raw_slot = payload.get("slot")
                if not isinstance(raw_date, str) or not raw_date.strip() or not isinstance(raw_slot, str) or not raw_slot.strip():
                    return self._clarify_and_clear_pending(conversation, lang)
                reattempt_req = ReattemptRequest.model_validate(
                    {
                        "date": raw_date.strip(),
                        "slot": raw_slot.strip().lower(),
                        "note": "Customer confirmed via ResQFlow AI",
                    },
                    context={"today_ist": self._today_ist_fn()},
                )
            elif action == "address_update":
                raw_line1 = str(payload.get("line1") or "").strip()
                raw_city = str(payload.get("city") or shipment.city or "").strip()
                raw_pin = str(payload.get("pincode") or "").strip()
                if not raw_line1 or not raw_city or not raw_pin:
                    return self._clarify_and_clear_pending(conversation, lang)
                address_req = AddressUpdateRequest(
                    line1=raw_line1,
                    landmark=str(payload.get("landmark") or "").strip(),
                    city=raw_city,
                    pincode=raw_pin,
                )
            elif action == "prepaid":
                pass
            elif action == "rto":
                raw_reason = str(payload.get("reason") or "").strip() or "customer_requested_return"
                rto_req = RtoRequest(reason=raw_reason)
            else:
                return self._clarify_and_clear_pending(conversation, lang, intent_detected="clarify")
        except (KeyError, TypeError, ValueError, ValidationError):
            return self._clarify_and_clear_pending(conversation, lang)

        # Step B: Execute TMS write-back with deliberate handling of permanent/transient/unknown errors.
        try:
            if action == "reattempt":
                await self.tms_client.schedule_reattempt(shipment.awb, reattempt_req)
                shipment.status = "reattempt_scheduled"
                detail = f"{reattempt_req.date.isoformat()} {reattempt_req.slot}"
            elif action == "address_update":
                await self.tms_client.update_address(shipment.awb, address_req)
                shipment.address_line1 = address_req.line1
                shipment.city = address_req.city
                shipment.pincode = address_req.pincode
                shipment.status = "address_updated"
                detail = f"pincode {address_req.pincode}"
            elif action == "prepaid":
                await self.tms_client.switch_to_prepaid(shipment.awb)
                shipment.payment_mode = "prepaid"
                shipment.status = "prepaid_link_sent"
                detail = "prepaid link triggered by TMS"
            else:
                await self.tms_client.confirm_rto(shipment.awb, rto_req)
                shipment.status = "rto_confirmed"
                detail = "RTO confirmed"
        except PincodeNotServiceableError:
            bad_pin = str(payload.get("pincode") or "")
            conversation.state = "awaiting_pincode"
            conversation.pending_action = "address_update"
            conversation.pending_payload_json = {
                "line1": str(payload.get("line1") or ""),
                "landmark": str(payload.get("landmark") or ""),
                "city": str(payload.get("city") or shipment.city or ""),
            }
            reply = templates.ask_valid_pincode(bad_pin, lang, not_serviceable=True)
            self._save_message(
                conversation,
                sender="agent",
                text=reply,
                intent_detected="address_pincode_unserviceable",
                resolution_source="template",
                decision_trace={
                    "language": lang,
                    "intent_detected": "address_update",
                    "decision_source": "template",
                    "proposed_action": "address_update",
                    "confirmation_status": "received",
                    "pincode_validation": "valid",
                    "serviceability_result": "unserviceable",
                    "human_takeover_active": False,
                    "tms_sync_result": "not_executed",
                    "duplicate_protection": "not_needed",
                },
            )
            self._add_timeline(
                shipment,
                event_type="address_pincode_unserviceable",
                actor="tms_client",
                summary=f"TMS rejected pincode {bad_pin} as unserviceable.",
            )
            self.db.commit()
            return reply
        except TmsPermanentError as exc:
            # Deterministic non-retryable rejection (4xx): do NOT mark resolved or confirmed.
            conversation.assigned_mode = "human"
            conversation.state = "human_active"
            conversation.resolved_outcome = None
            conversation.resolved_at = None
            conversation.pending_action = action
            conversation.pending_payload_json = payload
            if isinstance(conversation.context_json, dict):
                ctx_copy = dict(conversation.context_json)
                ctx_copy["ownership"] = "human"
                ctx_copy["resolved_outcome"] = None
                conversation.context_json = ctx_copy
            reply = templates.tms_temporary_handoff(lang, uncertain_outcome=False)
            self._save_message(
                conversation,
                sender="agent",
                text=reply,
                intent_detected=f"{action}_tms_permanent_error",
                resolution_source="template",
                decision_trace={
                    "language": lang,
                    "intent_detected": action,
                    "decision_source": "template",
                    "proposed_action": action,
                    "confirmation_status": "received",
                    "human_takeover_active": True,
                    "tms_sync_result": f"failed_permanent_http_{exc.status_code}",
                    "duplicate_protection": "applied",
                },
            )
            self._add_timeline(
                shipment,
                event_type=f"{action}_tms_permanent_error",
                actor="tms_client",
                summary=f"TMS rejected {action} permanently (HTTP {exc.status_code}); escalated to human ops.",
                metadata={"http_status": exc.status_code, "action": action},
            )
            logger.warning(
                "TMS permanent error on confirmed %s for %s (HTTP %s).",
                action,
                shipment.awb,
                exc.status_code,
            )
            self.db.commit()
            return reply
        except (TmsTransientError, TmsClientError) as exc:
            # Ambiguous / unobservable write outcome after bounded retries & GET reconciliation:
            # preserve pending state & IdempotencyRecord for ops without asserting applied or unapplied.
            conversation.assigned_mode = "human"
            conversation.state = "human_active"
            conversation.resolved_outcome = None
            conversation.resolved_at = None
            conversation.pending_action = action
            conversation.pending_payload_json = payload
            if isinstance(conversation.context_json, dict):
                ctx_copy = dict(conversation.context_json)
                ctx_copy["ownership"] = "human"
                ctx_copy["resolved_outcome"] = None
                conversation.context_json = ctx_copy
            reply = templates.tms_temporary_handoff(lang, uncertain_outcome=True)
            latest_rec = self.db.scalar(
                select(TmsIdempotencyRecord)
                .where(TmsIdempotencyRecord.awb == shipment.awb)
                .order_by(TmsIdempotencyRecord.id.desc())
            ) if hasattr(self, "db") else None
            exec_state = getattr(latest_rec, "execution_state", None)
            http_code = getattr(latest_rec, "http_status", None)
            attempt_cnt = getattr(latest_rec, "attempt_count", None)
            self._save_message(
                conversation,
                sender="agent",
                text=reply,
                intent_detected=f"{action}_tms_outcome_unknown",
                resolution_source="template",
                decision_trace={
                    "language": lang,
                    "intent_detected": action,
                    "decision_source": "template",
                    "proposed_action": action,
                    "confirmation_status": "received",
                    "human_takeover_active": True,
                    "tms_sync_result": (
                        f"retryable_http_{http_code}_escalated"
                        if exec_state == "RETRYABLE_FAILURE" and http_code
                        else "outcome_unknown_escalated"
                    ),
                    "duplicate_protection": "applied",
                },
            )
            detail_note = (
                f"upstream HTTP {http_code} across {attempt_cnt} attempts ({exec_state}); escalated to human ops."
                if exec_state == "RETRYABLE_FAILURE" and http_code
                else "outcome could not be verified after retries; escalated to human ops."
            )
            self._add_timeline(
                shipment,
                event_type=f"{action}_tms_outcome_unknown",
                actor="tms_client",
                summary=f"TMS {action} {detail_note}",
                metadata={
                    "error_type": type(exc).__name__,
                    "action": action,
                    "execution_state": exec_state,
                    "http_status": http_code,
                    "attempt_count": attempt_cnt,
                },
            )
            logger.warning(
                "TMS %s outcome unverified for %s (%s); handed off to ops.",
                action,
                shipment.awb,
                type(exc).__name__,
            )
            self.db.commit()
            return reply

        conversation.state = "resolved"
        conversation.resolved_outcome = action
        conversation.resolved_at = utc_now()
        conversation.pending_action = None
        conversation.pending_payload_json = None
        if isinstance(conversation.context_json, dict):
            ctx_copy = dict(conversation.context_json)
            ctx_copy["last_successful_action"] = action
            ctx_copy["resolved_outcome"] = action
            ctx_copy["last_action_fingerprint"] = canonical_payload_fingerprint(action, payload)
            ctx_copy["confirmation_status"] = "confirmed"
            if isinstance(ctx_copy.get("current_proposal"), dict):
                ctx_copy["current_proposal"]["status"] = "executed"
            conversation.context_json = ctx_copy

        reply = templates.action_completed(action, detail, lang)
        self._save_message(
            conversation,
            sender="agent",
            text=reply,
            intent_detected=action,
            resolution_source="rule",
            decision_trace={
                "language": lang,
                "intent_detected": action,
                "decision_source": "rule",
                "proposed_action": action,
                "confirmation_status": "received",
                "validated_date": str(payload.get("date")) if payload.get("date") else None,
                "validated_slot": str(payload.get("slot")) if payload.get("slot") else None,
                "pincode_validation": "valid" if action == "address_update" else "not_applicable",
                "serviceability_result": "serviceable" if action == "address_update" else "not_applicable",
                "human_takeover_active": False,
                "tms_sync_result": "succeeded",
                "duplicate_protection": "applied",
            },
        )
        self._add_timeline(
            shipment,
            event_type=f"{action}_confirmed",
            actor="customer",
            summary=f"Customer confirmed {action} ({detail}).",
            metadata={"outcome": action},
        )
        self.db.commit()
        return reply

    async def handle_customer_message(
        self,
        conversation: Conversation,
        shipment: Shipment,
        customer_text: str,
        *,
        event_id: str | None = None,
        selection: CustomerSelection | None = None,
    ) -> list[str]:
        """Process one customer message end-to-end and return 0 or 1 agent replies."""
        # Serialize concurrent turns for the same conversation row on PostgreSQL and refresh stale ORM cache.
        bind = self.db.get_bind()
        if bind is not None and bind.dialect.name == "postgresql":
            locked_conv = self.db.execute(
                select(Conversation)
                .where(Conversation.id == conversation.id)
                .with_for_update()
                .execution_options(populate_existing=True)
            ).scalar_one_or_none()
            if locked_conv is not None:
                conversation = locked_conv
                self.db.refresh(conversation)
                self.db.refresh(shipment)

        if get_settings().CONVERSATION_ENGINE_VERSION.strip().lower() == "legacy":
            if selection:
                raise SelectionError("Guided choices require engine V2.")
            return await self._handle_customer_message_legacy(conversation, shipment, customer_text)
        return await self._handle_customer_message_v2(
            conversation, shipment, customer_text, event_id=event_id, selection=selection
        )

    async def _handle_customer_message_v2(
        self,
        conversation: Conversation,
        shipment: Shipment,
        customer_text: str,
        *,
        event_id: str | None = None,
        selection: CustomerSelection | None = None,
    ) -> list[str]:
        """Execute customer turn through the single shared pure V2 core engine."""
        from ..conversation.engine.context_manager import hydrate_context, resolve_release_transition
        from ..conversation.engine.interpretation import build_rule_or_kb_interpretation
        from ..conversation.engine.processor import process_turn

        now_dt = self._current_ist_datetime() or datetime.combine(
            self._today_ist_fn(), datetime.min.time(), tzinfo=IST_TZ
        )
        clock = BusinessClock(
            now_ist=now_dt,
            today_ist=self._today_ist_fn(),
            strict_clock=not self._custom_today_only,
        )
        # Only the reminder worker's timeout can reopen on a fresh inbound
        # turn. Explicit takeovers, uncertain writes and opt-outs stay locked.
        memory = conversation.context_json or {}
        if (conversation.state == "escalated_no_reply" and conversation.resolved_outcome == "no_reply"
                and not shipment.opted_out and not memory.get("opted_out")
                and not (event_id and event_id in memory.get("inbound_event_ids", []))
                and not (selection and selection.choice == "stop")):
            if selection:
                # Validate before changing any ORM object, including stale consent.
                selection.interpret(revision=conversation.state_version or 0, state="awaiting_reply",
                                    pending=None, owner="ai", resolved=None,
                                    today=clock.today_ist, language=conversation.language)
            (conversation.state, conversation.pending_action, conversation.pending_payload_json,
             conversation.context_json) = resolve_release_transition(
                opted_out=False, resolved_outcome="no_reply", current_state=conversation.state,
                pending_action=conversation.pending_action, pending_payload=conversation.pending_payload_json,
                context_json=conversation.context_json, now_utc=now_dt)
            conversation.assigned_mode = "ai"
            conversation.resolved_outcome = None
            conversation.resolved_at = None
            self._add_timeline(shipment, event_type="late_reply_received", actor="customer",
                               summary="Late reply received. Previous delivery proposal discarded.")
        stage, ctx = hydrate_context(
            conversation_id=conversation.id,
            tenant_scope=conversation.tms_api_key_hash,
            awb=shipment.awb,
            language=conversation.language,
            legacy_state=conversation.state,
            assigned_mode=conversation.assigned_mode,
            opted_out=bool(shipment.opted_out),
            pending_action=conversation.pending_action,
            pending_payload=conversation.pending_payload_json,
            resolved_outcome=conversation.resolved_outcome,
            persisted_context=conversation.context_json,
            preferred_language_col=conversation.preferred_language,
            last_meaningful_language_col=conversation.last_meaningful_language,
            state_version_col=conversation.state_version,
            proposal_version_col=conversation.proposal_version,
            now_dt=now_dt,
        )

        # Already opted out: silent suppression, zero outbound message or TMS write.
        if ctx.opted_out:
            return []

        selected = None
        if selection:
            if selection.language:
                ctx.preferred_language = ctx.last_meaningful_language = selection.language
            customer_text, selected = selection.interpret(
                revision=conversation.state_version or 0, state=conversation.state,
                pending=conversation.pending_action, owner=conversation.assigned_mode,
                resolved=conversation.resolved_outcome, today=clock.today_ist, language=ctx.preferred_language)
        brand_cfg = self._get_brand_config(shipment.brand)
        brand_policy = BrandPolicySnapshot(
            brand=shipment.brand,
            allow_reattempt=templates.is_action_allowed(brand_cfg, "reattempt"),
            allow_address_update=templates.is_action_allowed(brand_cfg, "address_update"),
            allow_prepaid=templates.is_action_allowed(brand_cfg, "prepaid"),
            allow_rto=templates.is_action_allowed(brand_cfg, "rto"),
        )
        event = CustomerEvent(
            event_id=event_id,
            text=customer_text,
            shipment_city=shipment.city,
            shipment_reason_code=shipment.reason_code or "CUSTOMER_NOT_REACHABLE",
            shipment_brand=shipment.brand,
            shipment_status=shipment.status or "open",
            cod_amount=shipment.cod_amount,
        )
        last_agent_msg = next(
            (m.text for m in reversed(list(conversation.messages or ())) if m.sender == "agent"),
            "",
        )

        # Save incoming customer message first unless duplicate event.
        if not (event_id and event_id in ctx.inbound_event_ids):
            echo = selection.transcript(ctx.preferred_language, customer_text) if selection else customer_text
            self._save_message(conversation, sender="customer", text=echo)

        # Check Safety Guardrails FIRST (preempts human takeover for STOP).
        # Then build Gate 1 -> Gate 2 -> Gate 3 InterpretationResult only when active AI turn needs it.
        interp: InterpretationResult | None = selected
        turn_ai_cost = 0.0
        guard_precheck = check_guardrails(customer_text, ctx.preferred_language)
        if selection is None and guard_precheck is None and ctx.ownership != "human":
            # Gate 2 lookup prepared if Gate 1 returns None.
            interp = build_rule_or_kb_interpretation(
                customer_text,
                stage=stage,
                ctx=ctx,
                clock=clock,
                shipment_city=shipment.city,
                last_agent_text=last_agent_msg,
            )
            if interp is None:
                cur_lang = ctx.preferred_language
                approved_hit = lookup_approved_pattern(
                    self.db,
                    customer_text,
                    language=cur_lang,
                    state=conversation.state,
                    reason_code=shipment.reason_code,
                    customer_name=shipment.customer_name,
                    address_line1=shipment.address_line1,
                )
                if approved_hit is not None:
                    approved_pat, spec = approved_hit
                    interp = build_rule_or_kb_interpretation(
                        customer_text,
                        stage=stage,
                        ctx=ctx,
                        clock=clock,
                        shipment_city=shipment.city,
                        last_agent_text=last_agent_msg,
                        approved_hit=ApprovedKnowledgeHit(
                            pattern_id=approved_pat.id,
                            intent=approved_pat.intent,
                            day_offset=spec.day_offset,
                            slot=spec.slot,
                            rto_reason=spec.rto_reason,
                        ),
                    )
            if interp is None:
                cur_lang = detect_language(customer_text, fallback=ctx.preferred_language)
                allowlisted, block_reason = build_allowlisted_llm_representation(
                    customer_text,
                    language=cur_lang,
                    reason_code=shipment.reason_code,
                    state=conversation.state,
                    customer_name=shipment.customer_name,
                    address_line1=shipment.address_line1,
                )
                if allowlisted is None:
                    event_name = (
                        "insufficient_safe_cues_for_llm"
                        if block_reason == "no_allowlisted_cues"
                        else "privacy_filter_blocked_llm"
                    )
                    self._add_timeline(
                        shipment,
                        event_type=event_name,
                        actor="safety_guardrail",
                        summary=f"Skipped external AI call ({block_reason}).",
                        metadata={"reason": block_reason},
                    )
                    interp = InterpretationResult(
                        intent="clarify_privacy_safe",
                        confidence="low",
                        requires_clarification=True,
                        source="fallback",
                        reason_codes=[str(block_reason)],
                    )
                else:
                    llm_res = await call_gemini_fallback(
                        customer_text,
                        language=cur_lang,
                        reason_code=shipment.reason_code,
                        state=conversation.state,
                        known_name=shipment.customer_name,
                        known_address=shipment.address_line1,
                        allowlisted_override=allowlisted,
                        api_key_override=self._llm_api_key,
                        transport=self._llm_transport,
                        db=self.db,
                    )
                    if llm_res is not None:
                        turn_ai_cost = llm_res.cost_inr
                        conversation.llm_calls_count += 1
                        conversation.estimated_cost_inr = round(
                            conversation.estimated_cost_inr + llm_res.cost_inr, 6
                        )
                        extracted = llm_res.extracted
                        unsafe_polarity = allowlisted.has_negation or allowlisted.has_uncertainty
                        if (
                            extracted.intent != "clarify"
                            and extracted.confidence >= MIN_LLM_CONFIDENCE
                            and not (unsafe_polarity and extracted.intent != "rto")
                        ):
                            g_payload: dict[str, Any] = {}
                            cand_slots: dict[str, Any] = {}
                            val_err: str | None = None
                            suggested: str | None = None
                            if extracted.intent == "reattempt":
                                offset = extracted.day_offset if extracted.day_offset is not None else 1
                                g_payload, val_err, suggested = self._resolve_relative_reattempt(
                                    offset, extracted.slot, clock.today_ist
                                )
                                g_payload["date_explicitly_provided"] = True
                                if extracted.day_offset is not None and extracted.slot is not None:
                                    cand_slots = {"day_offset": extracted.day_offset, "slot": extracted.slot}
                            elif extracted.intent == "rto":
                                rval = extracted.rto_reason or "customer_requested_return"
                                g_payload = {"reason": rval}
                                cand_slots = {"rto_reason": rval}
                            elif extracted.intent == "prepaid":
                                g_payload = {"mode": "prepaid"}
                                cand_slots = {"mode": "prepaid"}

                            if cand_slots:
                                record_pattern_candidate(
                                    self.db,
                                    language=cur_lang,
                                    proposed_intent=extracted.intent,
                                    slots=cand_slots,
                                    allowlisted_payload=llm_res.allowlisted_payload,
                                )
                            interp = InterpretationResult(
                                intent=extracted.intent,
                                entities=g_payload,
                                confidence="medium",
                                requires_clarification=False,
                                source="gemini",
                                reason_codes=["gemini_structured_fallback"],
                                validation_error=val_err,
                                suggested_date=suggested,
                                llm_cost_inr=llm_res.cost_inr,
                            )
                        else:
                            interp = InterpretationResult(
                                intent="clarify",
                                confidence="low",
                                requires_clarification=True,
                                source="gemini",
                                reason_codes=["gemini_low_conf_or_unsafe_polarity"],
                                llm_cost_inr=llm_res.cost_inr,
                            )

        pin_results: dict[str, Any] = {}
        decision = process_turn(
            stage=stage,
            context=ctx,
            event=event,
            brand_policy=brand_policy,
            clock=clock,
            interpretation=interp,
            pincode_serviceability=pin_results,
            last_agent_text=last_agent_msg,
        )
        if decision.pincode_check_needed:
            check_pin = decision.pincode_check_needed
            try:
                pin_resp = await self.tms_client.check_pincode(check_pin)
                pin_results[check_pin] = {
                    "serviceable": bool(pin_resp.serviceable),
                    "city": pin_resp.city,
                }
            except PincodeNotServiceableError:
                pin_results[check_pin] = {"serviceable": False}
            except TmsClientError as exc:
                pin_results[check_pin] = {"error": type(exc).__name__}
            decision = process_turn(
                stage=stage,
                context=ctx,
                event=event,
                brand_policy=brand_policy,
                clock=clock,
                interpretation=interp,
                pincode_serviceability=pin_results,
                last_agent_text=last_agent_msg,
            )

        # Synchronize persisted ORM state from core ConversationDecision.
        upd = decision.updated_context
        conversation.language = upd.last_meaningful_language
        conversation.preferred_language = upd.preferred_language
        conversation.last_meaningful_language = upd.last_meaningful_language
        conversation.assigned_mode = upd.ownership
        conversation.state = decision.legacy_state
        conversation.state_version = upd.state_version
        conversation.proposal_version = upd.proposal_version
        conversation.context_json = upd.model_dump(mode="json")
        if upd.current_proposal is not None and upd.current_proposal.status == "pending":
            conversation.pending_action = upd.current_proposal.action_type
            conversation.pending_payload_json = dict(upd.current_proposal.normalized_payload)
        elif decision.execution_command is not None and decision.execution_command.action_type != "opt_out":
            conversation.pending_action = decision.execution_command.action_type
            conversation.pending_payload_json = dict(decision.execution_command.payload)
        elif decision.legacy_state == "awaiting_slot" and upd.requested_date:
            conversation.pending_action = "reattempt"
            conversation.pending_payload_json = {"date": upd.requested_date}
        elif decision.legacy_state == "awaiting_date" and upd.requested_slot:
            conversation.pending_action = "reattempt"
            conversation.pending_payload_json = {"slot": upd.requested_slot}
        elif decision.detected_intent == "pincode_check_tms_error" or decision.legacy_state == "awaiting_pincode":
            conversation.pending_action = "address_update"
            conversation.pending_payload_json = dict(upd.address_draft)
        elif decision.execution_command is None and decision.legacy_state not in {
            "human_active",
            "escalated_abuse",
        }:
            conversation.pending_action = None
            conversation.pending_payload_json = None

        if upd.opted_out:
            shipment.opted_out = True
            shipment.status = "opted_out_sync_pending"
            conversation.resolved_outcome = "opt_out"
            conversation.resolved_at = utc_now()
            conversation.pending_action = None
            conversation.pending_payload_json = None
        elif decision.detected_intent == "close_politely":
            conversation.resolved_outcome = "close_politely"
            conversation.resolved_at = utc_now()
            self._add_timeline(
                shipment,
                event_type="abuse_escalated",
                actor="safety_guardrail",
                summary="Polite closure triggered on hostile message with zero TMS writes.",
            )
        elif decision.detected_intent == "human_mode_logged":
            self._add_timeline(
                shipment,
                event_type="customer_message_for_ops",
                actor="customer",
                summary="Customer sent message while conversation is under human takeover.",
            )
            self.db.commit()
            return []
        elif decision.is_duplicate_event:
            return []

        if decision.execution_command is not None:
            cmd = decision.execution_command
            if cmd.action_type == "opt_out":
                self._add_timeline(
                    shipment,
                    event_type="opt_out_local_persisted",
                    actor="safety_guardrail",
                    summary="Local STOP opt-out persisted; messaging and reminders suppressed.",
                )
                assert decision.response_text is not None
                self._save_message(
                    conversation,
                    sender="agent",
                    text=decision.response_text,
                    intent_detected="opt_out",
                    resolution_source="rule",
                    decision_trace=decision.audit_metadata or None,
                )
                self.db.commit()
                try:
                    await self.tms_client.record_opt_out(shipment.awb)
                    shipment.status = "opted_out"
                    self._add_timeline(
                        shipment,
                        event_type="opt_out_recorded",
                        actor="safety_guardrail",
                        summary="Customer STOP opt-out synced to TMS.",
                        metadata={"tms_synced": True},
                    )
                except TmsClientError as exc:
                    shipment.opted_out = True
                    shipment.status = "opted_out_sync_pending"
                    self._add_timeline(
                        shipment,
                        event_type="opt_out_tms_sync_pending",
                        actor="safety_guardrail",
                        summary="Local opt-out active; TMS sync failed and requires retry/review.",
                        metadata={"tms_synced": False, "error_type": type(exc).__name__},
                    )
                self.db.commit()
                return [decision.response_text]
            else:
                reply = await self._execute_confirmed_action(
                    conversation, shipment, upd.preferred_language
                )
                return [reply]

        # Non-execution response persistence.
        if decision.detected_intent == "human_request":
            self._add_timeline(
                shipment,
                event_type="human_requested",
                actor="customer",
                summary="Customer requested human operator support.",
            )
        elif decision.detected_intent == "duplicate_confirmation_ignored":
            self._add_timeline(
                shipment,
                event_type="duplicate_confirmation_ignored",
                actor="safety_guardrail",
                summary=f"Duplicate confirmation safely ignored for already resolved {conversation.resolved_outcome}.",
            )
        elif decision.detected_intent == "pincode_check_tms_error":
            self._add_timeline(
                shipment,
                event_type="pincode_check_tms_error",
                actor="tms_client",
                summary="Pincode serviceability check failed due to TMS error; escalated to human ops.",
            )

        trace_payload = dict(decision.audit_metadata) if decision.audit_metadata else None
        if trace_payload is not None and turn_ai_cost:
            trace_payload["estimated_cost_inr"] = turn_ai_cost
        if decision.response_text is not None:
            src_label = (
                "rule"
                if decision.decision_source in {"guardrail", "template"} and decision.detected_intent in {"opt_out", "close_politely", "duplicate_confirmation_ignored", "confirmation_in_progress", "human_request"}
                else decision.decision_source
            )
            self._save_message(
                conversation,
                sender="agent",
                text=decision.response_text,
                intent_detected=decision.response_intent or decision.detected_intent,
                resolution_source=src_label,
                decision_trace=trace_payload,
            )
        self.db.commit()
        return [decision.response_text] if decision.response_text is not None else []

    async def _handle_customer_message_legacy(
        self,
        conversation: Conversation,
        shipment: Shipment,
        customer_text: str,
    ) -> list[str]:
        """Recoverable legacy orchestrator preserved behind CONVERSATION_ENGINE_VERSION=legacy."""

        if shipment.opted_out or conversation.resolved_outcome == "opt_out":
            return []

        if conversation.assigned_mode == "human":
            self._save_message(conversation, sender="customer", text=customer_text)
            self._add_timeline(
                shipment,
                event_type="customer_message_for_ops",
                actor="customer",
                summary="Customer sent message while conversation is under human takeover.",
            )
            self.db.commit()
            return []

        lang = detect_language(customer_text, fallback=conversation.language)
        conversation.language = lang
        self._save_message(conversation, sender="customer", text=customer_text)

        # Step 1: Deterministic Safety & Guardrail Shield (0 LLM cost) takes highest priority.
        guard = check_guardrails(customer_text, lang)
        if guard is not None:
            if guard.outcome == "opt_out":
                # Persist local suppression FIRST so a TMS failure never leaves messaging active.
                shipment.opted_out = True
                shipment.status = "opted_out_sync_pending"
                conversation.state = "resolved"
                conversation.resolved_outcome = "opt_out"
                conversation.resolved_at = utc_now()
                conversation.pending_action = None
                conversation.pending_payload_json = None
                self._add_timeline(
                    shipment,
                    event_type="opt_out_local_persisted",
                    actor="safety_guardrail",
                    summary="Local STOP opt-out persisted; messaging and reminders suppressed.",
                )
                opt_msg = self._save_message(
                    conversation,
                    sender="agent",
                    text=guard.reply_text,
                    intent_detected="opt_out",
                    resolution_source="rule",
                    decision_trace={
                        "language": lang,
                        "intent_detected": "opt_out",
                        "decision_source": "guardrail",
                        "proposed_action": "opt_out",
                        "confirmation_status": "not_required",
                        "human_takeover_active": False,
                        "tms_sync_result": "pending_local_stop_immediate",
                        "duplicate_protection": "applied",
                    },
                )
                self.db.commit()

                try:
                    await self.tms_client.record_opt_out(shipment.awb)
                    shipment.status = "opted_out"
                    self._add_timeline(
                        shipment,
                        event_type="opt_out_recorded",
                        actor="safety_guardrail",
                        summary="Customer STOP opt-out synced to TMS.",
                        metadata={"tms_synced": True},
                    )
                except TmsClientError as exc:
                    shipment.opted_out = True
                    shipment.status = "opted_out_sync_pending"
                    self._add_timeline(
                        shipment,
                        event_type="opt_out_tms_sync_pending",
                        actor="safety_guardrail",
                        summary="Local opt-out active; TMS sync failed and requires retry/review.",
                        metadata={"tms_synced": False, "error_type": type(exc).__name__},
                    )
                    logger.warning(
                        "Local opt-out persisted for %s, but TMS sync failed (%s).",
                        shipment.awb,
                        type(exc).__name__,
                    )
                self.db.commit()
                return [guard.reply_text]
            elif guard.outcome == "close_politely":
                conversation.state = "escalated_abuse"
                conversation.resolved_outcome = "close_politely"
                conversation.assigned_mode = "human"
                conversation.resolved_at = utc_now()
                conversation.pending_action = None
                conversation.pending_payload_json = None
                self._add_timeline(
                    shipment,
                    event_type="abuse_escalated",
                    actor="safety_guardrail",
                    summary="Polite closure triggered on hostile message with zero TMS writes.",
                )
            else:
                self._add_timeline(
                    shipment,
                    event_type=f"guardrail_{guard.outcome}",
                    actor="safety_guardrail",
                    summary=f"Triggered {guard.outcome} policy guardrail.",
                )

            self._save_message(
                conversation,
                sender="agent",
                text=guard.reply_text,
                intent_detected=guard.outcome,
                resolution_source="rule",
                decision_trace={
                    "language": lang,
                    "intent_detected": guard.outcome,
                    "decision_source": "guardrail",
                    "confirmation_status": "not_required",
                    "human_takeover_active": conversation.assigned_mode == "human",
                    "tms_sync_result": "not_executed",
                    "duplicate_protection": "not_needed",
                },
            )
            self.db.commit()
            return [guard.reply_text]

        # Duplicate or concurrent confirmation checks after acquiring lock & running Step 1 guardrails.
        if conversation.state == "processing_confirmation":
            reply = templates.confirmation_in_progress(lang)
            self._save_message(
                conversation,
                sender="agent",
                text=reply,
                intent_detected="confirmation_in_progress",
                resolution_source="rule",
            )
            self._add_timeline(
                shipment,
                event_type="concurrent_confirmation_blocked",
                actor="safety_guardrail",
                summary="Concurrent confirmation arrived while TMS write-back was already in progress.",
            )
            self.db.commit()
            return [reply]

        if conversation.state == "resolved" and conversation.resolved_outcome in {
            "reattempt",
            "address_update",
            "prepaid",
            "rto",
        }:
            dup_decision = classify_confirmation_reply(
                customer_text,
                pending_action=conversation.resolved_outcome,
            )
            if dup_decision.category == "AFFIRMATIVE":
                reply = templates.already_confirmed_reply(conversation.resolved_outcome, lang)
                self._save_message(
                    conversation,
                    sender="agent",
                    text=reply,
                    intent_detected="duplicate_confirmation_ignored",
                    resolution_source="rule",
                    decision_trace={
                        "language": lang,
                        "intent_detected": "duplicate_confirmation_ignored",
                        "decision_source": "guardrail",
                        "proposed_action": conversation.resolved_outcome,
                        "confirmation_status": "duplicate_ignored",
                        "human_takeover_active": False,
                        "tms_sync_result": "skipped_already_confirmed",
                        "duplicate_protection": "applied",
                    },
                )
                self._add_timeline(
                    shipment,
                    event_type="duplicate_confirmation_ignored",
                    actor="safety_guardrail",
                    summary=f"Duplicate confirmation safely ignored for already resolved {conversation.resolved_outcome}.",
                )
                self.db.commit()
                return [reply]

        # Step 2: 3-Gate Adaptive Intelligence Routing.
        today_ist = self._today_ist_fn()
        resolution_source = "rule"
        stripped_choice = customer_text.strip()
        agent_history = [m.text for m in (conversation.messages or ()) if m.sender == "agent"]
        last_agent_msg = agent_history[-1] if agent_history else ""
        match: RuleMatch | None = None
        if "1)" in last_agent_msg and stripped_choice in {"1", "2", "3", "4"}:
            if stripped_choice in {"1", "2"}:
                slot_choice = "morning" if stripped_choice == "1" else "evening"
                target_d = nearest_valid_ist_date(today_ist + timedelta(days=1), today_ist)
                match = RuleMatch(
                    intent="reattempt",
                    payload={"date": target_d.isoformat(), "slot": slot_choice, "date_explicitly_provided": True},
                )
            elif stripped_choice == "3":
                match = RuleMatch(intent="prepaid", payload={"mode": "prepaid"})
            elif stripped_choice == "4":
                match = RuleMatch(intent="human_request")

        if match is None:
            match = run_rules_engine(
                customer_text,
                state=conversation.state,
                pending_action=conversation.pending_action,
                pending_payload=conversation.pending_payload_json,
                default_city=shipment.city,
                today_ist=today_ist,
            )

        if match is None:
            approved_hit = lookup_approved_pattern(
                self.db,
                customer_text,
                language=lang,
                state=conversation.state,
                reason_code=shipment.reason_code,
                customer_name=shipment.customer_name,
                address_line1=shipment.address_line1,
            )
            if approved_hit is not None:
                approved_pat, spec = approved_hit
                resolution_source = "approved_pattern"
                kb_payload: dict[str, Any] = {}
                kb_val_err: str | None = None
                kb_suggested: str | None = None
                if approved_pat.intent == "reattempt" and spec.day_offset is not None:
                    kb_payload, kb_val_err, kb_suggested = self._resolve_relative_reattempt(
                        spec.day_offset, spec.slot, today_ist
                    )
                elif approved_pat.intent == "prepaid":
                    kb_payload = {"mode": "prepaid"}
                elif approved_pat.intent == "rto":
                    kb_payload = {"reason": spec.rto_reason or "customer_requested_return"}
                match = RuleMatch(
                    intent=approved_pat.intent,
                    payload=kb_payload,
                    validation_error=kb_val_err,
                    suggested_date=kb_suggested,
                )

        if match is None:
            allowlisted, block_reason = build_allowlisted_llm_representation(
                customer_text,
                language=lang,
                reason_code=shipment.reason_code,
                state=conversation.state,
                customer_name=shipment.customer_name,
                address_line1=shipment.address_line1,
            )
            if allowlisted is None:
                event_name = (
                    "insufficient_safe_cues_for_llm"
                    if block_reason == "no_allowlisted_cues"
                    else "privacy_filter_blocked_llm"
                )
                self._add_timeline(
                    shipment,
                    event_type=event_name,
                    actor="safety_guardrail",
                    summary=f"Skipped external AI call ({block_reason}).",
                    metadata={"reason": block_reason},
                )
                reply = self._respond_with_clarify_ladder(
                    conversation,
                    shipment,
                    lang,
                    intent_detected="clarify_privacy_safe",
                    resolution_source="template",
                )
                return [reply]

            llm_res = await call_gemini_fallback(
                customer_text,
                language=lang,
                reason_code=shipment.reason_code,
                state=conversation.state,
                known_name=shipment.customer_name,
                known_address=shipment.address_line1,
                allowlisted_override=allowlisted,
                api_key_override=self._llm_api_key,
                transport=self._llm_transport,
                db=self.db,
            )
            turn_ai_cost = llm_res.cost_inr if llm_res is not None else 0.0
            if llm_res is not None:
                conversation.llm_calls_count += 1
                conversation.estimated_cost_inr = round(
                    conversation.estimated_cost_inr + llm_res.cost_inr, 6
                )
                extracted = llm_res.extracted
                unsafe_polarity = allowlisted.has_negation or allowlisted.has_uncertainty
                if (
                    extracted.intent != "clarify"
                    and extracted.confidence >= MIN_LLM_CONFIDENCE
                    and not (unsafe_polarity and extracted.intent != "rto")
                ):
                    resolution_source = "llm"
                    payload: dict[str, Any] = {}
                    candidate_slots: dict[str, Any] = {}
                    val_err: str | None = None
                    suggested: str | None = None
                    if extracted.intent == "reattempt":
                        offset = extracted.day_offset if extracted.day_offset is not None else 1
                        payload, val_err, suggested = self._resolve_relative_reattempt(
                            offset, extracted.slot, today_ist
                        )
                        if extracted.day_offset is not None and extracted.slot is not None:
                            candidate_slots = {
                                "day_offset": extracted.day_offset,
                                "slot": extracted.slot,
                            }
                    elif extracted.intent == "rto":
                        reason_val = extracted.rto_reason or "customer_requested_return"
                        payload = {"reason": reason_val}
                        candidate_slots = {"rto_reason": reason_val}
                    elif extracted.intent == "prepaid":
                        payload = {"mode": "prepaid"}
                        candidate_slots = {"mode": "prepaid"}

                    match = RuleMatch(
                        intent=extracted.intent,
                        payload=payload,
                        validation_error=val_err,
                        suggested_date=suggested,
                    )
                    if candidate_slots:
                        record_pattern_candidate(
                            self.db,
                            language=lang,
                            proposed_intent=extracted.intent,
                            slots=candidate_slots,
                            allowlisted_payload=llm_res.allowlisted_payload,
                        )

        # Step 3: Deterministic Confirmation & Action Execution.
        if match is None or match.intent == "clarify":
            reply = self._respond_with_clarify_ladder(
                conversation,
                shipment,
                lang,
                intent_detected="clarify",
                resolution_source="template" if match is None else resolution_source,
            )
            return [reply]

        if match.intent == "invalid_calendar_date":
            reply = self._respond_with_clarify_ladder(
                conversation,
                shipment,
                lang,
                primary_reply=templates.invalid_calendar_date(lang),
                intent_detected="invalid_calendar_date",
                resolution_source=resolution_source,
            )
            return [reply]

        if match.intent == "unsupported_time":
            target_d = match.payload.get("date")
            exact_time = match.payload.get("exact_time")
            date_explicit = bool(match.payload.get("date_explicitly_provided"))
            if target_d and date_explicit:
                conversation.pending_action = "reattempt"
                conversation.pending_payload_json = {"date": str(target_d)}
                conversation.state = "awaiting_slot"
                date_for_msg: str | None = str(target_d)
            else:
                conversation.pending_action = None
                conversation.pending_payload_json = None
                conversation.state = "awaiting_reply"
                date_for_msg = None
            reply = self._respond_with_clarify_ladder(
                conversation,
                shipment,
                lang,
                primary_reply=templates.unsupported_delivery_time(
                    str(exact_time) if exact_time else None,
                    date_for_msg,
                    lang,
                ),
                intent_detected="unsupported_time",
                resolution_source=resolution_source,
            )
            return [reply]

        if (
            match.intent == "confirm_pending"
            and conversation.state == "awaiting_confirmation"
            and conversation.pending_action
        ):
            reply = await self._execute_confirmed_action(conversation, shipment, lang)
            return [reply]

        if match.intent == "reject_pending":
            conversation.pending_action = None
            conversation.pending_payload_json = None
            conversation.state = "awaiting_reply"
            reply = templates.clarify_delivery(lang)
            self._save_message(
                conversation,
                sender="agent",
                text=reply,
                intent_detected="reject_pending",
                resolution_source=resolution_source,
            )
            self.db.commit()
            return [reply]

        if match.intent == "clarify_pending":
            # Preserve valid pending_action & pending_payload_json instead of discarding context.
            reply = templates.clarify_pending_confirmation(
                conversation.pending_action,
                conversation.pending_payload_json,
                lang,
            )
            self._save_message(
                conversation,
                sender="agent",
                text=reply,
                intent_detected="clarify_pending_confirmation",
                resolution_source=resolution_source,
            )
            self.db.commit()
            return [reply]

        if match.intent == "request_new_schedule":
            conversation.pending_action = None
            conversation.pending_payload_json = None
            conversation.state = "awaiting_reply"
            reply = templates.ask_new_schedule_after_rejection(lang)
            self._save_message(
                conversation,
                sender="agent",
                text=reply,
                intent_detected="request_new_schedule",
                resolution_source=resolution_source,
            )
            self.db.commit()
            return [reply]

        if match.intent == "request_new_address":
            conversation.pending_action = "address_update"
            conversation.pending_payload_json = None
            conversation.state = "awaiting_reply"
            reply = templates.initial_outreach(
                reason_code="ADDRESS_ISSUE",
                brand=shipment.brand,
                cod_amount=None,
                lang=lang,
            )
            self._save_message(
                conversation,
                sender="agent",
                text=reply,
                intent_detected="request_new_address",
                resolution_source=resolution_source,
            )
            self.db.commit()
            return [reply]

        if match.intent == "human_request":
            conversation.assigned_mode = "human"
            conversation.state = "human_active"
            reply = templates.human_handoff_requested(lang)
            self._add_timeline(
                shipment,
                event_type="human_requested",
                actor="customer",
                summary="Customer requested human operator support.",
            )
            self._save_message(
                conversation,
                sender="agent",
                text=reply,
                intent_detected="human_request",
                resolution_source="rule",
            )
            self.db.commit()
            return [reply]

        brand_cfg = self._get_brand_config(shipment.brand)
        if not templates.is_action_allowed(brand_cfg, match.intent):
            reply = templates.clarify_delivery(lang)
            self._save_message(
                conversation,
                sender="agent",
                text=reply,
                intent_detected="action_restricted",
                resolution_source="template",
            )
            self.db.commit()
            return [reply]

        if match.intent == "reattempt":
            chosen_date = str(match.payload.get("date") or "").strip()
            chosen_slot = match.payload.get("slot")
            exact_time = match.payload.get("exact_time")
            explicit_hour_24 = match.payload.get("explicit_hour_24")
            ambiguous_hour = bool(match.payload.get("ambiguous_hour"))
            date_explicitly_provided = bool(match.payload.get("date_explicitly_provided", True))

            if not chosen_date:
                return [self._clarify_and_clear_pending(conversation, lang)]

            # Check if requested time on today's IST date has already elapsed (minute-level precision).
            now_ist_dt = self._current_ist_datetime()
            explicit_minute = int(match.payload.get("explicit_minute") or 0)
            if (
                not match.validation_error
                and chosen_date == today_ist.isoformat()
                and explicit_hour_24 is not None
                and now_ist_dt is not None
                and (now_ist_dt.hour, now_ist_dt.minute) >= (int(explicit_hour_24), explicit_minute)
            ):
                conversation.pending_action = "reattempt"
                conversation.pending_payload_json = {"date": chosen_date}
                conversation.state = "awaiting_slot"
                reply = self._respond_with_clarify_ladder(
                    conversation,
                    shipment,
                    lang,
                    primary_reply=templates.elapsed_slot_today(
                        chosen_date,
                        str(chosen_slot or (f"{exact_time}" if exact_time else "selected")),
                        lang,
                        exact_time=str(exact_time) if exact_time else None,
                    ),
                    intent_detected="elapsed_slot_today",
                    resolution_source=resolution_source,
                )
                return [reply]

            if match.validation_error:
                conversation.pending_action = "reattempt"
                conversation.pending_payload_json = {
                    "date": chosen_date,
                    "slot": chosen_slot or "morning",
                }
                conversation.state = "awaiting_confirmation"
                reply = templates.sunday_or_range_rejection(
                    chosen_date, chosen_slot or "morning", lang
                )
            elif not chosen_slot:
                if date_explicitly_provided or conversation.state == "awaiting_slot":
                    conversation.pending_action = "reattempt"
                    conversation.pending_payload_json = {"date": chosen_date}
                    conversation.state = "awaiting_slot"
                    slot_prompt = templates.ask_slot_for_date(
                        chosen_date,
                        lang,
                        exact_time=str(exact_time) if exact_time else None,
                        ambiguous_hour=ambiguous_hour,
                    )
                    reply = self._respond_with_clarify_ladder(
                        conversation,
                        shipment,
                        lang,
                        primary_reply=slot_prompt,
                        intent_detected="ask_slot_for_date",
                        resolution_source=resolution_source,
                    )
                    return [reply]
                reply = self._respond_with_clarify_ladder(
                    conversation,
                    shipment,
                    lang,
                    primary_reply=templates.ask_slot_or_date(lang),
                    intent_detected="clarify",
                    resolution_source=resolution_source,
                )
                return [reply]
            elif not date_explicitly_provided and conversation.state != "awaiting_slot":
                conversation.pending_action = "reattempt"
                conversation.pending_payload_json = {"slot": str(chosen_slot)}
                conversation.state = "awaiting_date"
                reply = self._respond_with_clarify_ladder(
                    conversation,
                    shipment,
                    lang,
                    primary_reply=templates.ask_date_for_slot(str(chosen_slot), lang),
                    intent_detected="ask_date_for_slot",
                    resolution_source=resolution_source,
                )
                return [reply]
            else:
                conversation.pending_action = "reattempt"
                conversation.pending_payload_json = {
                    "date": chosen_date,
                    "slot": chosen_slot,
                }
                conversation.state = "awaiting_confirmation"
                if exact_time:
                    reply = templates.confirm_reattempt_with_time_disclaimer(
                        chosen_date,
                        str(chosen_slot),
                        str(exact_time),
                        lang,
                    )
                else:
                    reply = templates.confirm_reattempt(chosen_date, str(chosen_slot), lang)

        elif match.intent == "address_update":
            pincode = str(match.payload.get("pincode", "")).strip()
            draft = {
                "line1": str(match.payload.get("line1", "")),
                "landmark": str(match.payload.get("landmark", "")),
                "city": str(match.payload.get("city") or shipment.city or ""),
            }
            try:
                valid_pin = validate_indian_pincode(pincode)
            except ValueError:
                conversation.pending_action = "address_update"
                conversation.pending_payload_json = draft
                conversation.state = "awaiting_pincode"
                reply = templates.ask_valid_pincode(pincode, lang, not_serviceable=False)
                self._save_message(
                    conversation,
                    sender="agent",
                    text=reply,
                    intent_detected="address_pincode_rejected",
                    resolution_source=resolution_source,
                )
                self.db.commit()
                return [reply]

            try:
                pin_resp = await self.tms_client.check_pincode(valid_pin)
            except PincodeNotServiceableError:
                pin_resp = None
            except TmsClientError as exc:
                conversation.pending_action = "address_update"
                conversation.pending_payload_json = {**draft, "pincode": valid_pin}
                conversation.assigned_mode = "human"
                conversation.state = "human_active"
                conversation.resolved_outcome = None
                conversation.resolved_at = None
                reply = templates.tms_temporary_handoff(lang, uncertain_outcome=False)
                self._save_message(
                    conversation,
                    sender="agent",
                    text=reply,
                    intent_detected="pincode_check_tms_error",
                    resolution_source="template",
                )
                self._add_timeline(
                    shipment,
                    event_type="pincode_check_tms_error",
                    actor="tms_client",
                    summary="Pincode serviceability check failed due to TMS error; escalated to human ops.",
                    metadata={"error_type": type(exc).__name__, "pincode": valid_pin},
                )
                logger.warning(
                    "TMS pincode check error for %s (%s); handed off to ops.",
                    shipment.awb,
                    type(exc).__name__,
                )
                self.db.commit()
                return [reply]

            if pin_resp is None or not pin_resp.serviceable:
                conversation.pending_action = "address_update"
                conversation.pending_payload_json = draft
                conversation.state = "awaiting_pincode"
                reply = templates.ask_valid_pincode(valid_pin, lang, not_serviceable=True)
                self._save_message(
                    conversation,
                    sender="agent",
                    text=reply,
                    intent_detected="address_pincode_unserviceable",
                    resolution_source=resolution_source,
                )
                self.db.commit()
                return [reply]

            final_city = draft["city"] or pin_resp.city or shipment.city or "Unknown"
            conversation.pending_action = "address_update"
            conversation.pending_payload_json = {
                "line1": draft["line1"],
                "landmark": draft["landmark"],
                "city": final_city,
                "pincode": valid_pin,
            }
            conversation.state = "awaiting_confirmation"
            reply = templates.confirm_address(
                draft["line1"], draft["landmark"], final_city, valid_pin, lang
            )

        elif match.intent == "prepaid":
            conversation.pending_action = "prepaid"
            conversation.pending_payload_json = {"mode": "prepaid"}
            conversation.state = "awaiting_confirmation"
            reply = templates.confirm_prepaid(lang)

        elif match.intent == "rto":
            conversation.pending_action = "rto"
            conversation.pending_payload_json = {
                "reason": str(match.payload.get("reason") or "customer_requested_return")
            }
            conversation.state = "awaiting_confirmation"
            reply = templates.confirm_rto(lang)
        else:
            reply = templates.clarify_delivery(lang)

        turn_trace: dict[str, Any] = {
            "language": lang,
            "intent_detected": match.intent,
            "decision_source": resolution_source,
            "proposed_action": match.intent if match.intent in {"reattempt", "address_update", "prepaid", "rto"} else None,
            "confirmation_status": "required_pending" if conversation.state == "awaiting_confirmation" else "not_applicable",
            "validated_date": str(conversation.pending_payload_json.get("date"))
            if isinstance(conversation.pending_payload_json, dict) and conversation.pending_payload_json.get("date")
            else None,
            "validated_slot": str(conversation.pending_payload_json.get("slot"))
            if isinstance(conversation.pending_payload_json, dict) and conversation.pending_payload_json.get("slot")
            else None,
            "pincode_validation": "valid" if match.intent == "address_update" else "not_applicable",
            "serviceability_result": "serviceable" if match.intent == "address_update" else "not_applicable",
            "brand_policy_restriction": "allowed",
            "human_takeover_active": conversation.assigned_mode == "human",
            "tms_sync_result": "awaiting_customer_confirmation" if conversation.state == "awaiting_confirmation" else "not_executed",
            "duplicate_protection": "not_needed",
            "estimated_cost_inr": locals().get("turn_ai_cost", 0.0),
        }
        self._save_message(
            conversation,
            sender="agent",
            text=reply,
            intent_detected=match.intent,
            resolution_source=resolution_source,
            decision_trace=turn_trace,
        )
        self.db.commit()
        return [reply]
