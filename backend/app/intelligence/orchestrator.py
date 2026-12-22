"""3-Gate Adaptive Intelligence Orchestrator & Confirmation Engine."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models.conversation import Conversation, Message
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
from ..tms.client import PincodeNotServiceableError, TmsClient, TmsClientError
from . import templates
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
        llm_transport: httpx.AsyncBaseTransport | None = None,
        llm_api_key: str | None = None,
    ) -> None:
        self.db = db
        self.tms_client = tms_client
        self._today_ist_fn = today_ist_fn or (lambda: datetime.now(IST_TZ).date())
        self._llm_transport = llm_transport
        self._llm_api_key = llm_api_key

    def _get_brand_config(self, brand: str | None) -> BrandConfig | None:
        if not brand:
            return None
        return self.db.scalar(select(BrandConfig).where(BrandConfig.brand == brand))

    def _save_message(
        self,
        conversation: Conversation,
        *,
        sender: str,
        text: str,
        intent_detected: str | None = None,
        resolution_source: str | None = None,
    ) -> None:
        self.db.add(
            Message(
                conversation_id=conversation.id,
                sender=sender,
                text=text,
                intent_detected=intent_detected,
                resolution_source=resolution_source,
            )
        )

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
            state="awaiting_reply",
            assigned_mode="ai",
        )
        self.db.add(conversation)
        self.db.flush()

        self._save_message(
            conversation,
            sender="agent",
            text=greeting,
            intent_detected="initial_outreach",
            resolution_source="template",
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

    async def _execute_confirmed_action(
        self,
        conversation: Conversation,
        shipment: Shipment,
        lang: LanguageCode,
    ) -> str:
        """Execute the customer-confirmed action via idempotent TmsClient."""
        action = conversation.pending_action or ""
        payload = dict(conversation.pending_payload_json or {})

        if action == "reattempt":
            req = ReattemptRequest.model_validate(
                {
                    "date": str(payload["date"]),
                    "slot": payload["slot"],
                    "note": "Customer confirmed via ResQFlow AI",
                },
                context={"today_ist": self._today_ist_fn()},
            )
            await self.tms_client.schedule_reattempt(shipment.awb, req)
            shipment.status = "reattempt_scheduled"
            detail = f"{req.date.isoformat()} {req.slot}"
        elif action == "address_update":
            req = AddressUpdateRequest(
                line1=str(payload.get("line1", "")),
                landmark=str(payload.get("landmark", "")),
                city=str(payload.get("city") or shipment.city or "Unknown"),
                pincode=str(payload.get("pincode", "")),
            )
            await self.tms_client.update_address(shipment.awb, req)
            shipment.address_line1 = req.line1
            shipment.city = req.city
            shipment.pincode = req.pincode
            shipment.status = "address_updated"
            detail = f"pincode {req.pincode}"
        elif action == "prepaid":
            await self.tms_client.switch_to_prepaid(shipment.awb)
            shipment.payment_mode = "prepaid"
            shipment.status = "prepaid_link_sent"
            detail = "prepaid link triggered by TMS"
        elif action == "rto":
            reason = str(payload.get("reason") or "customer_requested_return")
            await self.tms_client.confirm_rto(shipment.awb, RtoRequest(reason=reason))
            shipment.status = "rto_confirmed"
            detail = "RTO confirmed"
        else:
            return templates.clarify_delivery(lang)

        conversation.state = "resolved"
        conversation.resolved_outcome = action
        conversation.resolved_at = utc_now()
        conversation.pending_action = None
        conversation.pending_payload_json = None

        reply = templates.action_completed(action, detail, lang)
        self._save_message(
            conversation,
            sender="agent",
            text=reply,
            intent_detected=action,
            resolution_source="rule",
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
    ) -> list[str]:
        """Process one customer message end-to-end and return 0 or 1 agent replies."""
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

        # Step 1: Deterministic Safety & Guardrail Shield (0 LLM cost).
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
                self._save_message(
                    conversation,
                    sender="agent",
                    text=guard.reply_text,
                    intent_detected="opt_out",
                    resolution_source="rule",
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
            )
            self.db.commit()
            return [guard.reply_text]

        # Step 2: 3-Gate Adaptive Intelligence Routing.
        today_ist = self._today_ist_fn()
        resolution_source = "rule"
        match = run_rules_engine(
            customer_text,
            state=conversation.state,
            pending_action=conversation.pending_action,
            pending_payload=conversation.pending_payload_json,
            default_city=shipment.city,
            today_ist=today_ist,
        )

        if match is None:
            approved = lookup_approved_pattern(self.db, customer_text, language=lang)
            if approved is not None:
                resolution_source = "approved_pattern"
                match = RuleMatch(
                    intent=approved.intent,
                    payload=dict(approved.slots_json or {}),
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
                reply = templates.clarify_delivery(lang)
                self._save_message(
                    conversation,
                    sender="agent",
                    text=reply,
                    intent_detected="clarify_privacy_safe",
                    resolution_source="template",
                )
                self.db.commit()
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
            )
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
                    val_err: str | None = None
                    suggested: str | None = None
                    if extracted.intent == "reattempt":
                        offset = extracted.day_offset if extracted.day_offset is not None else 1
                        target = today_ist + timedelta(days=offset)
                        try:
                            valid = validate_ist_reattempt_date(target, today_ist=today_ist)
                            payload = {"date": valid.isoformat(), "slot": extracted.slot}
                        except ValueError:
                            valid = nearest_valid_ist_date(target, today_ist)
                            payload = {
                                "date": valid.isoformat(),
                                "slot": extracted.slot or "morning",
                            }
                            val_err = "sunday_or_out_of_range"
                            suggested = valid.isoformat()
                    elif extracted.intent == "rto":
                        payload = {"reason": extracted.rto_reason or "customer_requested_return"}
                    elif extracted.intent == "prepaid":
                        payload = {"mode": "prepaid"}

                    match = RuleMatch(
                        intent=extracted.intent,
                        payload=payload,
                        validation_error=val_err,
                        suggested_date=suggested,
                    )
                    record_pattern_candidate(
                        self.db,
                        language=lang,
                        proposed_intent=extracted.intent,
                        slots=payload,
                        allowlisted_payload=llm_res.allowlisted_payload,
                    )

        # Step 3: Deterministic Confirmation & Action Execution.
        if match is None:
            reply = templates.clarify_delivery(lang)
            self._save_message(
                conversation,
                sender="agent",
                text=reply,
                intent_detected="clarify",
                resolution_source="template",
            )
            self.db.commit()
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
            chosen_date = str(match.payload["date"])
            chosen_slot = match.payload.get("slot")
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
                conversation.pending_action = "reattempt"
                conversation.pending_payload_json = {"date": chosen_date}
                conversation.state = "awaiting_slot"
                reply = templates.ask_slot_or_date(lang)
            else:
                conversation.pending_action = "reattempt"
                conversation.pending_payload_json = {
                    "date": chosen_date,
                    "slot": chosen_slot,
                }
                conversation.state = "awaiting_confirmation"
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

        self._save_message(
            conversation,
            sender="agent",
            text=reply,
            intent_detected=match.intent,
            resolution_source=resolution_source,
        )
        self.db.commit()
        return [reply]
