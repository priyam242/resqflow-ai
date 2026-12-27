"""Isolated public sandbox demo adapter & execution repository (Phase 8F)."""

from __future__ import annotations

from collections import OrderedDict
from datetime import datetime, timedelta, timezone
from threading import Lock
from typing import Any
import secrets
import uuid
from zoneinfo import ZoneInfo

from ..domain.events import (
    BrandPolicySnapshot,
    BusinessClock,
    CustomerEvent,
    ExecutionCommand,
    InterpretationResult,
)
from ..domain.proposals import canonical_payload_fingerprint
from ..domain.state import ConversationContextModel, ConversationStage
from ..engine.context_manager import hydrate_context, resolve_release_transition
from ..engine.interpretation import build_rule_or_kb_interpretation
from ..domain.selection import CustomerSelection
from ..engine.processor import process_turn
from ...intelligence import templates
from ...schemas.tms import validate_indian_pincode

IST_TZ = ZoneInfo("Asia/Kolkata")
MAX_DEMO_SESSIONS = 250
SESSION_TTL_SECONDS = 3600


def _iso_mins_ago(now_dt: datetime, mins: int) -> str:
    return (now_dt - timedelta(minutes=mins)).astimezone(timezone.utc).isoformat()


def _mock_demo_pincode_check(pincode: str) -> dict[str, Any]:
    """Deterministic isolated pincode serviceability adapter (zero live TMS calls)."""
    try:
        valid = validate_indian_pincode(pincode)
    except ValueError:
        return {"serviceable": False, "city": ""}
    if valid in {"000000", "999999"}:
        return {"serviceable": False, "city": ""}
    city_map = {
        "411": "Pune",
        "400": "Mumbai",
        "302": "Jaipur",
        "600": "Chennai",
        "560": "Bengaluru",
        "110": "New Delhi",
    }
    return {"serviceable": True, "city": city_map.get(valid[:3], "")}


def _seed_demo_conversations(now_utc: datetime) -> dict[str, dict[str, Any]]:
    """Build fresh isolated DEMOAWB00001-06 conversation & shipment snapshots."""
    candidate = now_utc.astimezone(IST_TZ).date() + timedelta(days=1)
    if candidate.weekday() == 6:
        candidate += timedelta(days=1)
    delivery_day = candidate.isoformat()

    def make_conv(
        cid: str,
        awb: str,
        brand: str,
        reason_code: str,
        lang: str,
        state: str,
        assigned_mode: str,
        reminder_sent: bool,
        pending_action: str | None,
        pending_payload: dict[str, Any] | None,
        resolved_outcome: str | None,
        shipment_status: str,
        cod_amount: int,
        city: str,
        pincode: str,
        phone_masked: str,
        name_masked: str,
        addr_masked: str,
        messages: list[dict[str, Any]],
        timeline: list[dict[str, Any]],
        ledger: list[dict[str, Any]],
        started_mins_ago: int,
        resolved_mins_ago: int | None = None,
        llm_calls: int = 0,
        cost_inr: float = 0.0,
    ) -> dict[str, Any]:
        return {
            "conversation": {
                "id": cid,
                "awb": awb,
                "language": lang,
                "preferred_language": lang,
                "last_meaningful_language": lang,
                "state": state,
                "assigned_mode": assigned_mode,
                "reminder_sent": reminder_sent,
                "pending_action": pending_action,
                "pending_payload_json": pending_payload,
                "resolved_outcome": resolved_outcome,
                "llm_calls_count": llm_calls,
                "estimated_cost_inr": cost_inr,
                "started_at": _iso_mins_ago(now_utc, started_mins_ago),
                "resolved_at": _iso_mins_ago(now_utc, resolved_mins_ago) if resolved_mins_ago is not None else None,
                "updated_at": messages[-1]["created_at"],
                "state_version": 1,
                "proposal_version": 1 if pending_action else 0,
                "context_json": None,
            },
            "shipment": {
                "id": 9000 + int(awb[-1]),
                "awb": awb,
                "ndr_id": f"DEMONDR000{awb[-1]}",
                "brand": brand,
                "reason_code": reason_code,
                "courier_remark": f"Synthetic demo NDR ({reason_code.lower()})",
                "attempt_no": 1,
                "payment_mode": "prepaid_pending" if resolved_outcome == "prepaid" else "cod",
                "cod_amount": cod_amount,
                "customer_name_masked": name_masked,
                "customer_phone_masked": phone_masked,
                "preferred_language": lang,
                "address_masked": addr_masked,
                "city": city,
                "pincode": pincode,
                "status": shipment_status,
                "opted_out": False,
            },
            "messages": messages,
            "timeline": timeline,
            "idempotency_records": ledger,
        }

    return {
        "demo-hi-1": make_conv(
            cid="demo-hi-1",
            awb="DEMOAWB00001",
            brand="VastraKart",
            reason_code="COD_NOT_READY",
            lang="hi",
            state="awaiting_confirmation",
            assigned_mode="ai",
            reminder_sent=False,
            pending_action="reattempt",
            pending_payload={"date": delivery_day, "slot": "evening"},
            resolved_outcome=None,
            shipment_status="open",
            cod_amount=1499,
            city="Pune",
            pincode="411021",
            phone_masked="******0101",
            name_masked="R***n D.",
            addr_masked="24 *** Road",
            started_mins_ago=25,
            messages=[
                {
                    "id": 101,
                    "sender": "agent",
                    "text": "नमस्ते, VastraKart की तरफ से आपका ₹1,499 COD ऑर्डर (DEMOAWB00001) डिलीवर नहीं हो सका। आप दोबारा डिलीवरी कब चाहेंगे?",
                    "intent_detected": "outreach",
                    "resolution_source": "template",
                    "created_at": _iso_mins_ago(now_utc, 25),
                },
                {
                    "id": 102,
                    "sender": "customer",
                    "text": f"{delivery_day} शाम",
                    "intent_detected": "reattempt",
                    "resolution_source": None,
                    "created_at": _iso_mins_ago(now_utc, 15),
                },
                {
                    "id": 103,
                    "sender": "agent",
                    "text": f"कृपया पुष्टि करें: क्या हम {delivery_day} शाम के लिए दोबारा डिलीवरी शेड्यूल करें? नीचे पुष्टि करें या वापस जाएँ।",
                    "intent_detected": "reattempt",
                    "resolution_source": "rule",
                    "created_at": _iso_mins_ago(now_utc, 6),
                    "decision_explanation": {
                        "language": "hi",
                        "intent_detected": "reattempt",
                        "decision_source": "rule",
                        "proposed_action": "reattempt",
                        "confirmation_status": "required_pending",
                        "validated_date": delivery_day,
                        "validated_slot": "evening",
                        "brand_policy_restriction": "allowed",
                        "human_takeover_active": False,
                        "tms_sync_result": "awaiting_customer_confirmation",
                        "duplicate_protection": "not_needed",
                        "estimated_cost_inr": 0,
                    },
                },
            ],
            timeline=[
                {
                    "id": 2,
                    "event_type": "outreach_sent",
                    "actor": "resqflow_ai",
                    "summary": "Initial localized Hindi prompt sent (simulated).",
                    "metadata": {"language": "hi"},
                    "created_at": _iso_mins_ago(now_utc, 25),
                },
                {
                    "id": 1,
                    "event_type": "ndr_ingested",
                    "actor": "demo_seed",
                    "summary": "Synthetic demo NDR created (isolated from live DB).",
                    "metadata": {"reason_code": "COD_NOT_READY", "pincode": "411021"},
                    "created_at": _iso_mins_ago(now_utc, 26),
                },
            ],
            ledger=[],
        ),
        "demo-hinglish-2": make_conv(
            cid="demo-hinglish-2",
            awb="DEMOAWB00002",
            brand="PureGlow",
            reason_code="ADDRESS_ISSUE",
            lang="hinglish",
            state="resolved",
            assigned_mode="ai",
            reminder_sent=False,
            pending_action=None,
            pending_payload=None,
            resolved_outcome="address_update",
            shipment_status="address_updated",
            cod_amount=899,
            city="Jaipur",
            pincode="302001",
            phone_masked="******0102",
            name_masked="A***a S.",
            addr_masked="42 *** Avenue",
            started_mins_ago=45,
            resolved_mins_ago=24,
            llm_calls=1,
            cost_inr=0.0028,
            messages=[
                {
                    "id": 201,
                    "sender": "agent",
                    "text": "Hi, PureGlow order DEMOAWB00002 address issue ki wajah se deliver nahi ho paaya. Please complete address, landmark aur 6-digit pincode bhejein.",
                    "intent_detected": "outreach",
                    "resolution_source": "template",
                    "created_at": _iso_mins_ago(now_utc, 45),
                },
                {
                    "id": 202,
                    "sender": "customer",
                    "text": "42 Lotus Avenue, Near City Mall, Jaipur 302001",
                    "intent_detected": "address_update",
                    "resolution_source": None,
                    "created_at": _iso_mins_ago(now_utc, 35),
                },
                {
                    "id": 203,
                    "sender": "customer",
                    "text": "Haan sahi hai",
                    "intent_detected": "confirm_pending",
                    "resolution_source": None,
                    "created_at": _iso_mins_ago(now_utc, 25),
                },
                {
                    "id": 204,
                    "sender": "agent",
                    "text": "Done! Aapka address update confirm ho gaya hai (pincode 302001).",
                    "intent_detected": "address_update",
                    "resolution_source": "rule",
                    "created_at": _iso_mins_ago(now_utc, 24),
                    "decision_explanation": {
                        "language": "hinglish",
                        "intent_detected": "address_update",
                        "decision_source": "rule",
                        "proposed_action": "address_update",
                        "confirmation_status": "received",
                        "pincode_validation": "valid",
                        "serviceability_result": "serviceable",
                        "brand_policy_restriction": "allowed",
                        "human_takeover_active": False,
                        "tms_sync_result": "succeeded_demo",
                        "duplicate_protection": "applied",
                        "estimated_cost_inr": 0,
                    },
                },
            ],
            timeline=[
                {
                    "id": 21,
                    "event_type": "address_update_confirmed",
                    "actor": "demo_engine",
                    "summary": "Customer confirmed address update (pincode 302001).",
                    "metadata": {"pincode": "302001"},
                    "created_at": _iso_mins_ago(now_utc, 24),
                },
            ],
            ledger=[
                {
                    "id": 1,
                    "idempotency_key": "DEMO-SEED-DEMOAWB00002-address",
                    "action_type": "address_update",
                    "endpoint": "/v1/shipments/DEMOAWB00002/address (demo)",
                    "status": "succeeded_demo",
                    "http_status": 200,
                    "attempt_count": 1,
                    "created_at": _iso_mins_ago(now_utc, 24),
                }
            ],
        ),
        "demo-ta-3": make_conv(
            cid="demo-ta-3",
            awb="DEMOAWB00003",
            brand="VastraKart",
            reason_code="COD_NOT_READY",
            lang="ta",
            state="resolved",
            assigned_mode="ai",
            reminder_sent=False,
            pending_action=None,
            pending_payload=None,
            resolved_outcome="prepaid",
            shipment_status="prepaid_pending",
            cod_amount=1150,
            city="Chennai",
            pincode="600001",
            phone_masked="******0103",
            name_masked="K***n M.",
            addr_masked="18 *** Street",
            started_mins_ago=60,
            resolved_mins_ago=38,
            messages=[
                {
                    "id": 301,
                    "sender": "agent",
                    "text": "வணக்கம், VastraKart COD ஆர்டர் (DEMOAWB00003) டெலிவரி தவறியது. மறுமுயற்சி அல்லது ஆன்லைன் கட்டணம் வேண்டுமா?",
                    "intent_detected": "outreach",
                    "resolution_source": "template",
                    "created_at": _iso_mins_ago(now_utc, 60),
                },
                {
                    "id": 302,
                    "sender": "customer",
                    "text": "ஆன்லைன் பேமெண்ட் லிங்க் அனுப்புங்கள், சரி.",
                    "intent_detected": "prepaid",
                    "resolution_source": None,
                    "created_at": _iso_mins_ago(now_utc, 39),
                },
                {
                    "id": 303,
                    "sender": "agent",
                    "text": "ஆன்லைன் கட்டண இணைப்பு (prepaid link) அனுப்பப்பட்டுள்ளது.",
                    "intent_detected": "prepaid",
                    "resolution_source": "rule",
                    "created_at": _iso_mins_ago(now_utc, 38),
                },
            ],
            timeline=[
                {
                    "id": 31,
                    "event_type": "prepaid_confirmed",
                    "actor": "demo_engine",
                    "summary": "Switched shipment to prepaid link (demo).",
                    "metadata": {"outcome": "prepaid"},
                    "created_at": _iso_mins_ago(now_utc, 38),
                },
            ],
            ledger=[
                {
                    "id": 2,
                    "idempotency_key": "DEMO-SEED-DEMOAWB00003-prepaid",
                    "action_type": "prepaid",
                    "endpoint": "/v1/shipments/DEMOAWB00003/payment-mode (demo)",
                    "status": "succeeded_demo",
                    "http_status": 200,
                    "attempt_count": 1,
                    "created_at": _iso_mins_ago(now_utc, 38),
                }
            ],
        ),
        "demo-en-4": make_conv(
            cid="demo-en-4",
            awb="DEMOAWB00004",
            brand="VoltEdge",
            reason_code="CUSTOMER_NOT_REACHABLE",
            lang="en",
            state="human_active",
            assigned_mode="human",
            reminder_sent=True,
            pending_action=None,
            pending_payload=None,
            resolved_outcome=None,
            shipment_status="open",
            cod_amount=2199,
            city="Bengaluru",
            pincode="560038",
            phone_masked="******0104",
            name_masked="P***a R.",
            addr_masked="9 *** Layout",
            started_mins_ago=90,
            messages=[
                {
                    "id": 401,
                    "sender": "agent",
                    "text": "Hi! Delivery for VoltEdge (COD INR 2199) missed. When should we re-attempt?",
                    "intent_detected": "outreach",
                    "resolution_source": "template",
                    "created_at": _iso_mins_ago(now_utc, 90),
                },
                {
                    "id": 402,
                    "sender": "agent",
                    "text": "Routed to Human Operations desk after no reply to reminder.",
                    "intent_detected": "escalated_no_reply",
                    "resolution_source": "template",
                    "created_at": _iso_mins_ago(now_utc, 52),
                },
            ],
            timeline=[
                {
                    "id": 41,
                    "event_type": "human_takeover",
                    "actor": "reminder_worker",
                    "summary": "Escalated to Human Ops desk after reminder.",
                    "metadata": None,
                    "created_at": _iso_mins_ago(now_utc, 52),
                },
            ],
            ledger=[],
        ),
        "demo-hinglish-5": make_conv(
            cid="demo-hinglish-5",
            awb="DEMOAWB00005",
            brand="ShopFast",
            reason_code="CUSTOMER_NOT_REACHABLE",
            lang="hinglish",
            state="awaiting_reply",
            assigned_mode="ai",
            reminder_sent=False,
            pending_action=None,
            pending_payload=None,
            resolved_outcome=None,
            shipment_status="open",
            cod_amount=699,
            city="Pune",
            pincode="411021",
            phone_masked="******0105",
            name_masked="S***h P.",
            addr_masked="12 *** Enclave",
            started_mins_ago=4,
            messages=[
                {
                    "id": 501,
                    "sender": "agent",
                    "text": "Namaste! ShopFast order DEMOAWB00005 deliver nahi ho paaya. Neeche delivery option chunein.",
                    "intent_detected": "outreach",
                    "resolution_source": "template",
                    "created_at": _iso_mins_ago(now_utc, 4),
                },
            ],
            timeline=[
                {
                    "id": 51,
                    "event_type": "ndr_ingested",
                    "actor": "demo_seed",
                    "summary": "Synthetic demo NDR created (isolated from live DB).",
                    "metadata": {"reason_code": "CUSTOMER_NOT_REACHABLE", "pincode": "411021"},
                    "created_at": _iso_mins_ago(now_utc, 5),
                },
            ],
            ledger=[],
        ),
        "demo-en-6": make_conv(
            cid="demo-en-6",
            awb="DEMOAWB00006",
            brand="PureGlow",
            reason_code="COD_NOT_READY",
            lang="en",
            state="awaiting_reply",
            assigned_mode="ai",
            reminder_sent=False,
            pending_action=None,
            pending_payload=None,
            resolved_outcome=None,
            shipment_status="open",
            cod_amount=999,
            city="Mumbai",
            pincode="400001",
            phone_masked="******0106",
            name_masked="N***a K.",
            addr_masked="7 *** Terrace",
            started_mins_ago=2,
            messages=[
                {
                    "id": 601,
                    "sender": "agent",
                    "text": "Hi, PureGlow COD order DEMOAWB00006 delivery missed. Choose a delivery option below.",
                    "intent_detected": "outreach",
                    "resolution_source": "template",
                    "created_at": _iso_mins_ago(now_utc, 2),
                },
            ],
            timeline=[
                {
                    "id": 61,
                    "event_type": "ndr_ingested",
                    "actor": "demo_seed",
                    "summary": "Synthetic demo NDR created (isolated from live DB).",
                    "metadata": {"reason_code": "COD_NOT_READY", "pincode": "400001"},
                    "created_at": _iso_mins_ago(now_utc, 3),
                },
            ],
            ledger=[],
        ),
    }


class DemoSessionStore:
    """Thread-safe bounded in-memory repository for isolated Explore Demo sessions."""

    def __init__(self, *, max_sessions: int = MAX_DEMO_SESSIONS, ttl_seconds: int = SESSION_TTL_SECONDS) -> None:
        self._lock = Lock()
        self._sessions: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self._max_sessions = max_sessions
        self._ttl_seconds = ttl_seconds

    def _evict_expired(self, now_ts: float) -> None:
        expired_ids = [
            sid for sid, sess in self._sessions.items()
            if (now_ts - float(sess["last_access_ts"])) > self._ttl_seconds
        ]
        for sid in expired_ids:
            self._sessions.pop(sid, None)
        while len(self._sessions) > self._max_sessions:
            self._sessions.popitem(last=False)

    def create_session(self) -> dict[str, Any]:
        now_utc = datetime.now(timezone.utc)
        now_ts = now_utc.timestamp()
        sid = secrets.token_urlsafe(24)
        with self._lock:
            self._evict_expired(now_ts)
            self._sessions[sid] = {
                "session_id": sid,
                "created_at": now_utc.isoformat(),
                "last_access_ts": now_ts,
                "details": _seed_demo_conversations(now_utc),
                "logical_ledger": {},
            }
            return self.get_session_snapshot_locked(sid)

    def reset_session(self, session_id: str) -> dict[str, Any] | None:
        now_utc = datetime.now(timezone.utc)
        with self._lock:
            sess = self._sessions.get(session_id)
            if sess is None:
                return None
            sess["last_access_ts"] = now_utc.timestamp()
            fresh = _seed_demo_conversations(now_utc)
            for key, item in fresh.items():
                item["conversation"]["state_version"] = sess["details"][key]["conversation"]["state_version"] + 1
            sess["details"] = fresh
            sess["logical_ledger"] = {}
            self._sessions.move_to_end(session_id)
            return self.get_session_snapshot_locked(session_id)

    def get_session(self, session_id: str) -> dict[str, Any] | None:
        now_ts = datetime.now(timezone.utc).timestamp()
        with self._lock:
            self._evict_expired(now_ts)
            sess = self._sessions.get(session_id)
            if sess is None:
                return None
            sess["last_access_ts"] = now_ts
            self._sessions.move_to_end(session_id)
            return self.get_session_snapshot_locked(session_id)

    def get_session_snapshot_locked(self, session_id: str) -> dict[str, Any]:
        sess = self._sessions[session_id]
        details: dict[str, dict[str, Any]] = sess["details"]
        summaries: list[dict[str, Any]] = []
        actioned = 0
        reattempts = 0
        addresses = 0
        prepaids = 0
        rtos = 0
        opts = 0
        escalations = 0
        total_cost = 0.0

        for cid, entry in details.items():
            c = entry["conversation"]
            s = entry["shipment"]
            msgs = entry["messages"]
            last_text = msgs[-1]["text"] if msgs else ""
            out = c.get("resolved_outcome")
            if out in {"reattempt", "address_update", "prepaid"}:
                actioned += 1
            if out == "reattempt":
                reattempts += 1
            elif out == "address_update":
                addresses += 1
            elif out == "prepaid":
                prepaids += 1
            elif out == "rto":
                rtos += 1
            elif out == "opt_out":
                opts += 1
            if c.get("state") in {"escalated_no_reply", "escalated_abuse", "human_active"}:
                escalations += 1
            total_cost += float(c.get("estimated_cost_inr") or 0.0)
            summaries.append({
                "id": cid,
                "awb": c["awb"],
                "brand": s["brand"],
                "reason_code": s["reason_code"],
                "language": c["language"],
                "state": c["state"],
                "assigned_mode": c["assigned_mode"],
                "resolved_outcome": c["resolved_outcome"],
                "reminder_sent": c["reminder_sent"],
                "llm_calls_count": c["llm_calls_count"],
                "estimated_cost_inr": c["estimated_cost_inr"],
                "shipment_status": s["status"],
                "opted_out": s["opted_out"],
                "cod_amount": s["cod_amount"],
                "city": s["city"],
                "pincode": s["pincode"],
                "customer_phone_masked": s["customer_phone_masked"],
                "last_message_preview": last_text,
                "updated_at": c.get("updated_at") or msgs[-1]["created_at"],
            })

        status_breakdown: dict[str, int] = {}
        reason_breakdown: dict[str, int] = {}
        language_breakdown: dict[str, int] = {}
        total_llm = 0
        at_risk = 0
        resolved_count = 0

        for s_item in summaries:
            st_key = s_item["shipment_status"] or "open"
            status_breakdown[st_key] = status_breakdown.get(st_key, 0) + 1
            rc_key = s_item["reason_code"] or "UNKNOWN"
            reason_breakdown[rc_key] = reason_breakdown.get(rc_key, 0) + 1
            lg_key = s_item["language"] or "en"
            language_breakdown[lg_key] = language_breakdown.get(lg_key, 0) + 1
            total_llm += int(s_item.get("llm_calls_count") or 0)
            if not s_item["opted_out"] and st_key not in {"rto_confirmed", "reattempt_scheduled", "address_updated", "prepaid_link_sent"}:
                at_risk += 1
            if s_item["state"] == "resolved" and s_item["resolved_outcome"] != "no_reply":
                resolved_count += 1

        total = len(summaries)
        today_str = datetime.now(IST_TZ).date().isoformat()

        return {
            "session_id": session_id,
            "engine_mode": "shared_core_v2_isolated_demo",
            "conversations": summaries,
            "details": details,
            "metrics": {
                "total_shipments": total,
                "contacted_count": total,
                "customer_responded_count": max(total - 1, 0) if total else 0,
                "resolved_count": resolved_count,
                "actioned_count": actioned,
                "actioned_pct": round((actioned / total) * 100, 2) if total else None,
                "scheduled_reattempts_count": reattempts,
                "address_updates_count": addresses,
                "prepaid_conversions_count": prepaids,
                "tms_write_success_count": actioned,
                "confirmed_deliveries_count": None,
                "confirmed_delivery_rate_pct": None,
                "rescued_count": None,
                "rescued_pct": None,
                "rto_count": rtos,
                "opted_out_count": opts,
                "human_escalated_count": escalations,
                "no_reply_waiting_count": sum(d["conversation"]["state"] == "escalated_no_reply" for d in sess["details"].values()),
                "operator_replied_count": sum(any(m["sender"] == "ops" for m in d["messages"]) for d in sess["details"].values()),
                "human_intervention_rate_pct": round((escalations / total) * 100, 2) if total else None,
                "contact_rate_pct": 100 if total else None,
                "median_time_to_resolve_minutes": 21.5 if resolved_count else None,
                "total_llm_calls": total_llm,
                "successful_llm_replies_count": total_llm,
                "total_estimated_cost_inr": round(total_cost, 6),
                "cost_per_actioned_shipment_inr": round(total_cost / actioned, 4) if actioned else None,
                "cost_per_rescued_shipment_inr": None,
                "cost_per_confirmed_rescued_shipment_inr": None,
                "rto_exposure_eligible_count": at_risk,
                "rto_exposure_inr_low": at_risk * 150 if total else None,
                "rto_exposure_inr_high": at_risk * 200 if total else None,
                "rto_exposure_note": "Demo assumption (INR 150-200/shipment) on synthetic unresolved NDRs; not realized savings.",
                "under_inr_10_threshold": None,
                "gate_breakdown": {
                    "rule": max(actioned, 3),
                    "approved_pattern": 0,
                    "llm": total_llm,
                    "human": escalations,
                    "template": total,
                },
                "status_breakdown": status_breakdown,
                "reason_breakdown": reason_breakdown,
                "language_breakdown": language_breakdown,
                "activity_trend": [{"date": today_str, "received": total, "actioned": actioned, "rto": rtos}] if total else [],
                "recovery_milestones": {
                    "ndr_received": total,
                    "customer_contacted": total,
                    "customer_responded": max(total - 1, 0) if total else 0,
                    "recovery_action_confirmed": actioned,
                    "tms_write_successful": actioned,
                    "physical_delivery_confirmed": None,
                },
            },
        }

    def handle_customer_message(
        self,
        session_id: str,
        conversation_id: str,
        text: str,
        *,
        event_id: str | None = None,
        selection: CustomerSelection | None = None,
        now_ist_override: datetime | None = None,
    ) -> dict[str, Any] | None:
        """Process one customer message strictly through the shared Python core process_turn."""
        now_utc = datetime.now(timezone.utc)
        now_ist = now_ist_override or now_utc.astimezone(IST_TZ)
        clock = BusinessClock(now_ist=now_ist, today_ist=now_ist.date(), strict_clock=True)

        with self._lock:
            self._evict_expired(now_utc.timestamp())
            sess = self._sessions.get(session_id)
            if sess is None or conversation_id not in sess["details"]:
                return None
            sess["last_access_ts"] = now_utc.timestamp()
            entry = sess["details"][conversation_id]
            conv = entry["conversation"]
            ship = entry["shipment"]
            msgs = entry["messages"]
            timeline = entry["timeline"]
            ledger = entry["idempotency_records"]
            logical_ledger: dict[str, dict[str, Any]] = sess["logical_ledger"]

            stage, ctx = hydrate_context(
                conversation_id=conv["id"],
                tenant_scope=f"demo:{session_id[:12]}",
                awb=ship["awb"],
                language=conv["language"],
                legacy_state=conv["state"],
                assigned_mode=conv["assigned_mode"],
                opted_out=bool(ship["opted_out"]),
                pending_action=conv.get("pending_action"),
                pending_payload=conv.get("pending_payload_json"),
                resolved_outcome=conv.get("resolved_outcome"),
                persisted_context=conv.get("context_json"),
                preferred_language_col=conv.get("preferred_language"),
                last_meaningful_language_col=conv.get("last_meaningful_language"),
                state_version_col=conv.get("state_version"),
                proposal_version_col=conv.get("proposal_version"),
                now_dt=now_ist,
            )
            if ctx.opted_out:
                return {"snapshot": self.get_session_snapshot_locked(session_id), "replies": [], "decision_intent": "opted_out_suppressed"}

            selected = None
            if selection:
                if selection.language:
                    ctx.preferred_language = ctx.last_meaningful_language = selection.language
                text, selected = selection.interpret(
                    revision=conv["state_version"], state=conv["state"], pending=conv["pending_action"],
                    owner=conv["assigned_mode"], resolved=conv["resolved_outcome"],
                    today=clock.today_ist, language=ctx.preferred_language)
            event = CustomerEvent(
                event_id=event_id,
                text=text,
                shipment_city=ship.get("city"),
                shipment_reason_code=ship.get("reason_code", "CUSTOMER_NOT_REACHABLE"),
                shipment_brand=ship.get("brand"),
                shipment_status=ship.get("status", "open"),
                cod_amount=ship.get("cod_amount"),
            )
            last_agent_msg = next((m["text"] for m in reversed(msgs) if m["sender"] == "agent"), "")

            if not (event_id and event_id in ctx.inbound_event_ids):
                next_id = max((m["id"] for m in msgs), default=100) + 1
                msgs.append({
                    "id": next_id,
                    "sender": "customer",
                    "text": selection.transcript(ctx.preferred_language, text) if selection else text,
                    "intent_detected": None,
                    "resolution_source": None,
                    "created_at": now_utc.isoformat(),
                })

            interp = selected
            if selection is None and ctx.ownership != "human":
                interp = build_rule_or_kb_interpretation(
                    text,
                    stage=stage,
                    ctx=ctx,
                    clock=clock,
                    shipment_city=ship.get("city"),
                    last_agent_text=last_agent_msg,
                )

            pin_results: dict[str, Any] = {}
            decision = process_turn(
                stage=stage,
                context=ctx,
                event=event,
                brand_policy=BrandPolicySnapshot(brand=ship.get("brand")),
                clock=clock,
                interpretation=interp,
                pincode_serviceability=pin_results,
                last_agent_text=last_agent_msg,
            )
            if decision.pincode_check_needed:
                pin = decision.pincode_check_needed
                pin_results[pin] = _mock_demo_pincode_check(pin)
                decision = process_turn(
                    stage=stage,
                    context=ctx,
                    event=event,
                    brand_policy=BrandPolicySnapshot(brand=ship.get("brand")),
                    clock=clock,
                    interpretation=interp,
                    pincode_serviceability=pin_results,
                    last_agent_text=last_agent_msg,
                )

            upd = decision.updated_context
            conv["language"] = upd.last_meaningful_language
            conv["preferred_language"] = upd.preferred_language
            conv["last_meaningful_language"] = upd.last_meaningful_language
            conv["assigned_mode"] = upd.ownership
            conv["state"] = decision.legacy_state
            conv["state_version"] = upd.state_version
            conv["proposal_version"] = upd.proposal_version
            conv["context_json"] = upd.model_dump(mode="json")
            conv["updated_at"] = now_utc.isoformat()

            if upd.current_proposal is not None and upd.current_proposal.status == "pending":
                conv["pending_action"] = upd.current_proposal.action_type
                conv["pending_payload_json"] = dict(upd.current_proposal.normalized_payload)
            elif decision.execution_command is not None and decision.execution_command.action_type != "opt_out":
                conv["pending_action"] = decision.execution_command.action_type
                conv["pending_payload_json"] = dict(decision.execution_command.payload)
            elif decision.legacy_state == "awaiting_slot" and upd.requested_date:
                conv["pending_action"] = "reattempt"
                conv["pending_payload_json"] = {"date": upd.requested_date}
            elif decision.legacy_state == "awaiting_date" and upd.requested_slot:
                conv["pending_action"] = "reattempt"
                conv["pending_payload_json"] = {"slot": upd.requested_slot}
            elif decision.legacy_state == "awaiting_pincode":
                conv["pending_action"] = "address_update"
                conv["pending_payload_json"] = dict(upd.address_draft)
            elif decision.execution_command is None and decision.legacy_state not in {"human_active", "escalated_abuse"}:
                conv["pending_action"] = None
                conv["pending_payload_json"] = None

            if decision.is_duplicate_event or decision.detected_intent == "human_mode_logged":
                return {"snapshot": self.get_session_snapshot_locked(session_id), "replies": [], "decision_intent": decision.detected_intent}

            replies: list[str] = []
            if decision.execution_command is not None:
                cmd: ExecutionCommand = decision.execution_command
                # Isolated idempotent synthetic write execution using exact logical_action_key!
                if cmd.logical_action_key not in logical_ledger:
                    rec = {
                        "id": len(ledger) + 1,
                        "idempotency_key": f"DEMO-KEY-{uuid.uuid5(uuid.NAMESPACE_DNS, cmd.logical_action_key).hex[:12].upper()}",
                        "logical_action_key": cmd.logical_action_key,
                        "action_type": cmd.action_type,
                        "endpoint": f"/v1/shipments/{ship['awb']}/{cmd.action_type} (demo)",
                        "status": "succeeded_demo",
                        "http_status": 200,
                        "attempt_count": 1,
                        "created_at": now_utc.isoformat(),
                    }
                    ledger.append(rec)
                    logical_ledger[cmd.logical_action_key] = rec

                if cmd.action_type == "opt_out":
                    ship["opted_out"] = True
                    ship["status"] = "opted_out"
                    conv["resolved_outcome"] = "opt_out"
                    conv["resolved_at"] = now_utc.isoformat()
                    conv["pending_action"] = None
                    conv["pending_payload_json"] = None
                    timeline.insert(0, {
                        "id": len(timeline) + 100,
                        "event_type": "opt_out_recorded",
                        "actor": "safety_guardrail",
                        "summary": "Demo STOP opt-out persisted immediately (isolated).",
                        "metadata": {"demo": True},
                        "created_at": now_utc.isoformat(),
                    })
                    reply_txt = decision.response_text or templates.opt_out_confirmation(upd.preferred_language)
                else:
                    detail_txt = ""
                    if cmd.action_type == "reattempt":
                        ship["status"] = "reattempt_scheduled"
                        detail_txt = f"{cmd.payload.get('date')} {cmd.payload.get('slot')}"
                    elif cmd.action_type == "address_update":
                        ship["status"] = "address_updated"
                        ship["city"] = cmd.payload.get("city") or ship["city"]
                        ship["pincode"] = cmd.payload.get("pincode") or ship["pincode"]
                        detail_txt = f"pincode {ship['pincode']}"
                    elif cmd.action_type == "prepaid":
                        ship["payment_mode"] = "prepaid"
                        ship["status"] = "prepaid_link_sent"
                        detail_txt = "prepaid link triggered (demo)"
                    else:
                        ship["status"] = "rto_confirmed"
                        detail_txt = "RTO confirmed (demo)"

                    conv["state"] = "resolved"
                    conv["resolved_outcome"] = cmd.action_type
                    conv["resolved_at"] = now_utc.isoformat()
                    conv["pending_action"] = None
                    conv["pending_payload_json"] = None
                    ctx_u = dict(conv["context_json"])
                    ctx_u["last_successful_action"] = cmd.action_type
                    ctx_u["resolved_outcome"] = cmd.action_type
                    ctx_u["last_action_fingerprint"] = cmd.payload_fingerprint
                    ctx_u["confirmation_status"] = "confirmed"
                    if isinstance(ctx_u.get("current_proposal"), dict):
                        ctx_u["current_proposal"]["status"] = "executed"
                    conv["context_json"] = ctx_u

                    reply_txt = templates.action_completed(cmd.action_type, detail_txt, upd.preferred_language)
                    timeline.insert(0, {
                        "id": len(timeline) + 100,
                        "event_type": f"{cmd.action_type}_confirmed",
                        "actor": "demo_tms_simulator",
                        "summary": f"Simulated idempotent {cmd.action_type} write ({detail_txt}).",
                        "metadata": {"action": cmd.action_type, "proposal_version": cmd.proposal_version},
                        "created_at": now_utc.isoformat(),
                    })
                replies.append(reply_txt)
                next_id = max((m["id"] for m in msgs), default=100) + 1
                msgs.append({
                    "id": next_id,
                    "sender": "agent",
                    "text": reply_txt,
                    "intent_detected": cmd.action_type,
                    "resolution_source": decision.decision_source if decision.decision_source != "guardrail" else "rule",
                    "created_at": now_utc.isoformat(),
                    "decision_explanation": {
                        "language": upd.preferred_language,
                        "intent_detected": cmd.action_type,
                        "decision_source": decision.decision_source,
                        "proposed_action": cmd.action_type,
                        "confirmation_status": "received" if cmd.action_type != "opt_out" else "not_required",
                        "validated_date": cmd.payload.get("date"),
                        "validated_slot": cmd.payload.get("slot"),
                        "pincode_validation": "valid" if cmd.action_type == "address_update" else "not_applicable",
                        "serviceability_result": "serviceable" if cmd.action_type == "address_update" else "not_applicable",
                        "brand_policy_restriction": "allowed",
                        "human_takeover_active": upd.ownership == "human",
                        "tms_sync_result": "succeeded_demo",
                        "duplicate_protection": "applied",
                        "estimated_cost_inr": 0,
                    },
                })
            elif decision.response_text is not None:
                replies.append(decision.response_text)
                next_id = max((m["id"] for m in msgs), default=100) + 1
                msgs.append({
                    "id": next_id,
                    "sender": "agent",
                    "text": decision.response_text,
                    "intent_detected": decision.response_intent or decision.detected_intent,
                    "resolution_source": "rule" if decision.decision_source == "guardrail" else decision.decision_source,
                    "created_at": now_utc.isoformat(),
                    "decision_explanation": decision.audit_metadata or {
                        "language": upd.preferred_language,
                        "intent_detected": decision.detected_intent,
                        "decision_source": decision.decision_source,
                        "confirmation_status": decision.confirmation_status,
                        "human_takeover_active": upd.ownership == "human",
                        "tms_sync_result": "not_executed",
                        "duplicate_protection": "applied" if decision.detected_intent == "duplicate_confirmation_ignored" else "not_needed",
                        "estimated_cost_inr": 0,
                    },
                })
                if decision.detected_intent == "close_politely":
                    conv["resolved_outcome"] = "close_politely"
                    conv["resolved_at"] = now_utc.isoformat()

            return {"snapshot": self.get_session_snapshot_locked(session_id), "replies": replies, "decision_intent": decision.detected_intent}

    def takeover(self, session_id: str, conversation_id: str) -> dict[str, Any] | None:
        now_utc = datetime.now(timezone.utc)
        with self._lock:
            sess = self._sessions.get(session_id)
            if sess is None or conversation_id not in sess["details"]:
                return None
            entry = sess["details"][conversation_id]
            conv = entry["conversation"]
            ship = entry["shipment"]
            conv["assigned_mode"] = "human"
            if ship.get("opted_out") or conv.get("resolved_outcome") == "opt_out":
                conv["state"] = "resolved"
            elif conv["state"] != "resolved":
                conv["state"] = "human_active"
            if isinstance(conv.get("context_json"), dict):
                conv["context_json"]["ownership"] = "human"
            conv["state_version"] = int(conv.get("state_version") or 1) + 1
            entry["timeline"].insert(0, {
                "id": len(entry["timeline"]) + 100,
                "event_type": "human_takeover",
                "actor": "ops_operator",
                "summary": "Operator took over conversation in isolated demo.",
                "metadata": None,
                "created_at": now_utc.isoformat(),
            })
            return self.get_session_snapshot_locked(session_id)

    def release(self, session_id: str, conversation_id: str) -> dict[str, Any] | None:
        now_utc = datetime.now(timezone.utc)
        with self._lock:
            sess = self._sessions.get(session_id)
            if sess is None or conversation_id not in sess["details"]:
                return None
            entry = sess["details"][conversation_id]
            conv = entry["conversation"]
            ship = entry["shipment"]
            next_state, next_pa, next_pp, next_ctx = resolve_release_transition(
                opted_out=bool(ship.get("opted_out")),
                resolved_outcome=conv.get("resolved_outcome"),
                current_state=conv["state"],
                pending_action=conv.get("pending_action"),
                pending_payload=conv.get("pending_payload_json"),
                context_json=conv.get("context_json"),
                now_utc=now_utc,
            )
            conv["assigned_mode"] = "ai"
            if next_state == "awaiting_reply" and conv.get("resolved_outcome") == "no_reply":
                conv["resolved_outcome"] = None
            conv["state"] = next_state
            conv["pending_action"] = next_pa
            conv["pending_payload_json"] = next_pp
            if next_ctx is not None:
                conv["context_json"] = next_ctx
            conv["state_version"] = int(conv.get("state_version") or 1) + 1
            entry["timeline"].insert(0, {
                "id": len(entry["timeline"]) + 100,
                "event_type": "human_released",
                "actor": "ops_operator",
                "summary": "Operator released conversation back to AI.",
                "metadata": None,
                "created_at": now_utc.isoformat(),
            })
            return self.get_session_snapshot_locked(session_id)

    def operator_message(
        self,
        session_id: str,
        conversation_id: str,
        *,
        text: str,
        action: str | None = None,
        action_payload: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None | str:
        now_utc = datetime.now(timezone.utc)
        with self._lock:
            sess = self._sessions.get(session_id)
            if sess is None or conversation_id not in sess["details"]:
                return None
            entry = sess["details"][conversation_id]
            conv = entry["conversation"]
            ship = entry["shipment"]
            msgs = entry["messages"]
            if action and (ship.get("opted_out") or conv.get("resolved_outcome") == "opt_out"):
                return "OPTED_OUT_BLOCKED"

            next_id = max((m["id"] for m in msgs), default=100) + 1
            msgs.append({
                "id": next_id,
                "sender": "ops",
                "text": text,
                "intent_detected": action or "operator_note",
                "resolution_source": "human",
                "created_at": now_utc.isoformat(),
            })
            conv["updated_at"] = now_utc.isoformat()
            if action in {"reattempt", "address_update", "prepaid", "rto"}:
                payload = dict(action_payload or {})
                fp = canonical_payload_fingerprint(action, payload)
                lkey = f"demo:{session_id[:12]}:{ship['awb']}:{action}:{fp}"
                if lkey not in sess["logical_ledger"]:
                    rec = {
                        "id": len(entry["idempotency_records"]) + 1,
                        "idempotency_key": f"DEMO-KEY-{uuid.uuid5(uuid.NAMESPACE_DNS, lkey).hex[:12].upper()}",
                        "logical_action_key": lkey,
                        "action_type": action,
                        "endpoint": f"/v1/shipments/{ship['awb']}/{action} (demo)",
                        "status": "succeeded_demo",
                        "http_status": 200,
                        "attempt_count": 1,
                        "created_at": now_utc.isoformat(),
                    }
                    entry["idempotency_records"].append(rec)
                    sess["logical_ledger"][lkey] = rec
                conv["state"] = "resolved"
                conv["resolved_outcome"] = action
                conv["resolved_at"] = now_utc.isoformat()
                conv["pending_action"] = None
                conv["pending_payload_json"] = None
            return self.get_session_snapshot_locked(session_id)


_GLOBAL_DEMO_STORE = DemoSessionStore()


def get_demo_store() -> DemoSessionStore:
    """Return process-local isolated demo session store."""
    return _GLOBAL_DEMO_STORE
