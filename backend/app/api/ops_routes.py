"""Operations Console, Sandbox Bootstrap, Pattern Governance, and Voice Fallback APIs."""

from __future__ import annotations

import json
from datetime import date, datetime, timezone
from pathlib import Path
from statistics import median
from typing import Any, Literal
from zoneinfo import ZoneInfo

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ..config import get_gemini_runtime_status, get_settings
from ..conversation.engine.context_manager import resolve_release_transition
from ..database import get_db_session
from ..intelligence.orchestrator import ConversationOrchestrator
from ..intelligence.pattern_kb import (
    InvalidCandidateStateError,
    approve_pattern_candidate,
    build_cue_pattern_spec,
    normalize_pattern_text,
    reject_pattern_candidate,
    set_approved_pattern_active,
)
from ..models.conversation import Conversation, Message
from ..models.idempotency import TmsIdempotencyRecord
from ..models.patterns import ApprovedPattern, BrandConfig, PatternCandidate
from ..models.shipment import Shipment, ShipmentTimelineEvent, utc_now
from ..safety.auth import require_ops_auth
from ..safety.crypto import decrypt_secret, encrypt_secret
from ..safety.pii import (
    MEANINGFUL_CUE_TAGS,
    get_safe_logger,
    mask_address_line1,
    mask_name,
    mask_phone,
    scrub_text,
)
from ..schemas.tms import (
    AddressUpdateRequest,
    NdrEventPayload,
    ReattemptRequest,
    RtoRequest,
)
from ..services.ndr_ingestion import upsert_ndr_event
from ..services.reminders import process_no_reply_reminders
from ..services.scheduler import run_maintenance_cycle
from ..services.telemetry import build_integrations_health_report
from ..tms.client import PincodeNotServiceableError, TmsClient, TmsClientError

logger = get_safe_logger(__name__)
router = APIRouter(
    prefix="/ops",
    tags=["operations"],
    dependencies=[Depends(require_ops_auth)],
)

_REPO_ROOT = Path(__file__).resolve().parents[3]
_OPS_TMS_TRANSPORT: httpx.AsyncBaseTransport | None = None


def set_ops_tms_transport(transport: httpx.AsyncBaseTransport | None) -> None:
    """Allow deterministic test injection of httpx.MockTransport for ops routes."""
    global _OPS_TMS_TRANSPORT
    _OPS_TMS_TRANSPORT = transport


class OperatorMessageRequest(BaseModel):
    text: str = Field(min_length=1)
    action: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)


class CreatePatternRequest(BaseModel):
    """Strict allowlisted cue-pattern creation schema (rejects raw customer text)."""

    model_config = ConfigDict(extra="forbid")

    cue_tags: list[str] = Field(min_length=1, max_length=8)
    language: Literal["en", "hi", "hinglish", "ta"] = "en"
    intent: Literal["reattempt", "prepaid", "rto"]
    day_offset: int | None = Field(default=None, ge=0, le=3)
    slot: Literal["morning", "afternoon", "evening"] | None = None
    rto_reason: (
        Literal[
            "customer_requested_return",
            "refused_delivery",
            "not_ordered",
            "price_or_payment_issue",
            "other",
        ]
        | None
    ) = None
    has_negation: bool = False
    allowed_states: list[Literal["awaiting_reply", "awaiting_slot"]] = Field(
        default_factory=lambda: ["awaiting_reply"], min_length=1, max_length=2
    )
    approved_by: str = Field(default="ops_admin", min_length=1, max_length=128)


AllowedBrandAction = Literal["reattempt", "address_update", "prepaid", "rto"]
AllowedBrandLanguage = Literal["en", "hi", "hinglish", "ta"]
AllowedBrandTone = Literal["helpful_concise", "formal_polite", "warm_empathetic", "formal"]


class BrandConfigRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tone: AllowedBrandTone = "helpful_concise"
    allowed_actions: list[AllowedBrandAction] = Field(
        default_factory=lambda: ["reattempt", "address_update", "prepaid", "rto"],
        min_length=1,
    )
    languages: list[AllowedBrandLanguage] = Field(
        default_factory=lambda: ["en", "hi", "hinglish", "ta"],
        min_length=1,
    )

    @field_validator("allowed_actions", "languages")
    @classmethod
    def _dedupe_preserve_order(cls, values: list[str]) -> list[str]:
        return list(dict.fromkeys(values))


def _resolve_tms_client(db: Session, conversation: Conversation) -> TmsClient | None:
    settings = get_settings()
    base_url = settings.TMS_BASE_URL.strip()
    if not base_url:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="TMS_BASE_URL is not configured.",
        )
    api_key = ""
    if conversation.encrypted_tms_key:
        try:
            api_key = decrypt_secret(conversation.encrypted_tms_key)
        except ValueError:
            api_key = ""
    if not api_key:
        api_key = settings.TMS_API_KEY.strip()
    if not api_key:
        return None
    return TmsClient(
        api_key=api_key,
        base_url=base_url,
        db=db,
        transport=_OPS_TMS_TRANSPORT,
    )


def _serialize_shipment_safe(shipment: Shipment) -> dict[str, Any]:
    return {
        "id": shipment.id,
        "awb": shipment.awb,
        "ndr_id": shipment.ndr_id,
        "brand": shipment.brand,
        "reason_code": shipment.reason_code,
        "courier_remark": scrub_text(shipment.courier_remark or ""),
        "attempt_no": shipment.attempt_no,
        "payment_mode": shipment.payment_mode,
        "cod_amount": shipment.cod_amount,
        "customer_name_masked": mask_name(shipment.customer_name),
        "customer_phone_masked": mask_phone(shipment.customer_phone),
        "preferred_language": shipment.preferred_language,
        "address_masked": mask_address_line1(shipment.address_line1),
        "city": shipment.city,
        "pincode": shipment.pincode,
        "status": shipment.status,
        "opted_out": shipment.opted_out,
        "created_at": shipment.created_at.isoformat() if shipment.created_at else None,
        "updated_at": shipment.updated_at.isoformat() if shipment.updated_at else None,
    }


@router.get("/metrics")
def get_ops_metrics(
    tenant_key_hash: str | None = Query(default=None),
    db: Session = Depends(get_db_session),
) -> dict[str, Any]:
    """Compute 100% real SQL-derived operational, recovery, and INR cost metrics."""
    ship_stmt = select(Shipment)
    conv_stmt = select(Conversation)
    if tenant_key_hash:
        ship_stmt = ship_stmt.where(Shipment.tms_api_key_hash == tenant_key_hash)
        conv_stmt = conv_stmt.where(Conversation.tms_api_key_hash == tenant_key_hash)

    shipments = db.scalars(ship_stmt).all()
    conversations = db.scalars(conv_stmt).all()
    conv_ids = [c.id for c in conversations]
    messages = (
        db.scalars(select(Message).where(Message.conversation_id.in_(conv_ids))).all()
        if conv_ids
        else []
    )

    total_shipments = len(shipments)
    contacted_shipment_ids = {c.shipment_id for c in conversations}
    contacted_count = len(contacted_shipment_ids)

    resolved_convs = [
        c
        for c in conversations
        if c.state == "resolved" and c.resolved_outcome != "no_reply"
    ]
    resolved_count = len(resolved_convs)

    actioned_outcomes = {"reattempt", "address_update", "prepaid"}
    scheduled_reattempts_count = sum(
        1 for c in conversations if c.resolved_outcome == "reattempt"
    )
    address_updates_count = sum(
        1 for c in conversations if c.resolved_outcome == "address_update"
    )
    prepaid_conversions_count = sum(
        1 for c in conversations if c.resolved_outcome == "prepaid"
    )
    actioned_count = (
        scheduled_reattempts_count + address_updates_count + prepaid_conversions_count
    )
    rto_count = sum(1 for c in conversations if c.resolved_outcome == "rto")
    opted_out_count = sum(1 for s in shipments if s.opted_out)
    human_escalated_count = sum(1 for c in conversations if c.assigned_mode == "human")

    durations_min: list[float] = []
    for c in resolved_convs:
        if c.resolved_at and c.started_at:
            start = c.started_at if c.started_at.tzinfo else c.started_at.replace(tzinfo=timezone.utc)
            end = c.resolved_at if c.resolved_at.tzinfo else c.resolved_at.replace(tzinfo=timezone.utc)
            durations_min.append(max((end - start).total_seconds() / 60.0, 0.0))

    median_resolve_min = round(median(durations_min), 2) if durations_min else None
    total_llm_calls = sum(int(c.llm_calls_count or 0) for c in conversations)
    total_cost_inr = round(sum(float(c.estimated_cost_inr or 0.0) for c in conversations), 4)
    cost_per_actioned = (
        round(total_cost_inr / actioned_count, 4) if actioned_count > 0 else None
    )

    gate_breakdown = {
        "rule": 0,
        "approved_pattern": 0,
        "llm": 0,
        "human": 0,
        "template": 0,
    }
    responded_conv_ids: set[str] = set()
    for m in messages:
        if m.sender == "customer":
            responded_conv_ids.add(m.conversation_id)
        if m.sender in {"agent", "ops"} and m.resolution_source in gate_breakdown:
            gate_breakdown[m.resolution_source] += 1

    customer_responded_count = len(responded_conv_ids)
    successful_llm_replies_count = gate_breakdown["llm"]
    human_intervention_rate_pct = (
        round((human_escalated_count / total_shipments) * 100.0, 2) if total_shipments else None
    )

    idem_stmt = select(TmsIdempotencyRecord).where(
        TmsIdempotencyRecord.status.in_(["succeeded", "reconciled"])
    )
    if tenant_key_hash:
        idem_stmt = idem_stmt.where(
            TmsIdempotencyRecord.logical_action_key.like(f"{tenant_key_hash}:%")
        )
    succeeded_idem_rows = db.scalars(idem_stmt).all()
    tms_write_success_shipments = len(
        {
            (r.logical_action_key.split(":", 2)[0], r.awb)
            for r in succeeded_idem_rows
            if r.action_type != "opt_out"
        }
    )

    # Eligible at-risk cohort: shipments not already resolved/opted-out/rto OR all open/escalated
    at_risk_shipments = sum(
        1
        for s in shipments
        if not s.opted_out
        and s.status not in {"rto_confirmed", "reattempt_scheduled", "address_updated", "prepaid_link_sent"}
    )
    rto_exposure_inr_low = at_risk_shipments * 150 if total_shipments > 0 else None
    rto_exposure_inr_high = at_risk_shipments * 200 if total_shipments > 0 else None

    # Breakdowns computed across full dataset (independent of UI pagination/slice)
    ist_tz = ZoneInfo("Asia/Kolkata")
    status_breakdown: dict[str, int] = {}
    reason_breakdown: dict[str, int] = {}
    language_breakdown: dict[str, int] = {}
    trend_buckets: dict[str, dict[str, int]] = {}

    ship_by_id = {s.id: s for s in shipments}
    for s in shipments:
        st_key = s.status or "open"
        status_breakdown[st_key] = status_breakdown.get(st_key, 0) + 1
        rs_key = s.reason_code or "UNKNOWN"
        reason_breakdown[rs_key] = reason_breakdown.get(rs_key, 0) + 1

    for c in conversations:
        lg_key = c.language or "en"
        language_breakdown[lg_key] = language_breakdown.get(lg_key, 0) + 1
        if c.started_at:
            dt = c.started_at if c.started_at.tzinfo else c.started_at.replace(tzinfo=timezone.utc)
            day_str = dt.astimezone(ist_tz).date().isoformat()
            bucket = trend_buckets.setdefault(day_str, {"received": 0, "actioned": 0, "rto": 0})
            bucket["received"] += 1
            if c.resolved_outcome in actioned_outcomes:
                bucket["actioned"] += 1
            elif c.resolved_outcome == "rto":
                bucket["rto"] += 1

    activity_trend = [
        {"date": d, **trend_buckets[d]}
        for d in sorted(trend_buckets.keys())
    ]

    actioned_pct = (
        round((actioned_count / total_shipments) * 100.0, 2) if total_shipments else None
    )
    contact_rate_pct = (
        round((contacted_count / total_shipments) * 100.0, 2) if total_shipments else None
    )

    return {
        "total_shipments": total_shipments,
        "contacted_count": contacted_count,
        "customer_responded_count": customer_responded_count,
        "resolved_count": resolved_count,
        "actioned_count": actioned_count,
        "actioned_pct": actioned_pct,
        "scheduled_reattempts_count": scheduled_reattempts_count,
        "address_updates_count": address_updates_count,
        "prepaid_conversions_count": prepaid_conversions_count,
        "tms_write_success_count": tms_write_success_shipments,
        # Confirmed physical delivery / rescued shipment data requires downstream delivery evidence.
        "confirmed_deliveries_count": None,
        "confirmed_delivery_rate_pct": None,
        "rescued_count": None,
        "rescued_pct": None,
        "rto_count": rto_count,
        "opted_out_count": opted_out_count,
        "human_escalated_count": human_escalated_count,
        "no_reply_waiting_count": sum(c.state == "escalated_no_reply" for c in conversations),
        "operator_replied_count": len({m.conversation_id for m in messages if m.sender == "ops"}),
        "human_intervention_rate_pct": human_intervention_rate_pct,
        "contact_rate_pct": contact_rate_pct,
        "median_time_to_resolve_minutes": median_resolve_min,
        "total_llm_calls": total_llm_calls,
        "successful_llm_replies_count": successful_llm_replies_count,
        "total_estimated_cost_inr": total_cost_inr,
        "cost_per_actioned_shipment_inr": cost_per_actioned,
        "cost_per_confirmed_rescued_shipment_inr": None,
        "cost_per_rescued_shipment_inr": None,
        "estimated_ai_cost_note": "Estimated Gemini API token cost per actioned intent only; excludes messaging, compute, and ops desk cost.",
        "rto_exposure_eligible_count": at_risk_shipments,
        "rto_exposure_inr_low": rto_exposure_inr_low,
        "rto_exposure_inr_high": rto_exposure_inr_high,
        "rto_exposure_note": "Hypothetical at-risk RTO cost exposure (INR 150-200/shipment assumption for unresolved eligible NDRs); not realized savings.",
        "under_inr_10_threshold": None,
        "inr_10_target_status": "UNVERIFIED_NO_CONFIRMED_DELIVERY_OR_OPS_COST",
        "gate_breakdown": gate_breakdown,
        "status_breakdown": status_breakdown,
        "reason_breakdown": reason_breakdown,
        "language_breakdown": language_breakdown,
        "activity_trend": activity_trend,
        "recovery_milestones": {
            "ndr_received": total_shipments,
            "customer_contacted": contacted_count,
            "customer_responded": customer_responded_count,
            "recovery_action_confirmed": actioned_count,
            "tms_write_successful": tms_write_success_shipments,
            "physical_delivery_confirmed": None,
        },
    }


@router.get("/conversations")
def list_ops_conversations(
    status_filter: str | None = Query(default=None, alias="status"),
    reason_code: str | None = Query(default=None),
    language: str | None = Query(default=None),
    brand: str | None = Query(default=None),
    assigned_mode: str | None = Query(default=None),
    search: str | None = Query(default=None),
    tenant_key_hash: str | None = Query(default=None),
    db: Session = Depends(get_db_session),
) -> list[dict[str, Any]]:
    """List conversations with filters and strictly masked customer phone numbers."""
    stmt = (
        select(Conversation, Shipment)
        .join(Shipment, Conversation.shipment_id == Shipment.id)
        .where(Conversation.tms_api_key_hash == Shipment.tms_api_key_hash)
    )

    if tenant_key_hash:
        stmt = stmt.where(Shipment.tms_api_key_hash == tenant_key_hash)

    if status_filter:
        stmt = stmt.where(
            or_(Conversation.state == status_filter, Shipment.status == status_filter)
        )
    if reason_code:
        stmt = stmt.where(Shipment.reason_code == reason_code)
    if language:
        stmt = stmt.where(Conversation.language == language)
    if brand:
        stmt = stmt.where(Shipment.brand == brand)
    if assigned_mode:
        stmt = stmt.where(Conversation.assigned_mode == assigned_mode)
    if search:
        term = f"%{search.strip()}%"
        stmt = stmt.where(
            or_(
                Shipment.awb.ilike(term),
                Shipment.city.ilike(term),
                Shipment.pincode.ilike(term),
            )
        )

    stmt = stmt.order_by(Conversation.updated_at.desc())
    rows = db.execute(stmt).all()

    conv_ids = [conv.id for conv, _ in rows]
    last_msg_by_conv: dict[str, Message] = {}
    if conv_ids:
        # Batch query latest message per conversation (eliminates N+1 query overhead at 2,000+ rows).
        chunk_size = 500
        for i in range(0, len(conv_ids), chunk_size):
            chunk = conv_ids[i : i + chunk_size]
            latest_id_rows = db.scalars(
                select(func.max(Message.id))
                .where(Message.conversation_id.in_(chunk))
                .group_by(Message.conversation_id)
            ).all()
            if latest_id_rows:
                msgs = db.scalars(select(Message).where(Message.id.in_(latest_id_rows))).all()
                for m in msgs:
                    last_msg_by_conv[m.conversation_id] = m

    results: list[dict[str, Any]] = []
    for conv, ship in rows:
        last_msg = last_msg_by_conv.get(conv.id)
        results.append(
            {
                "id": conv.id,
                "awb": ship.awb,
                "brand": ship.brand,
                "reason_code": ship.reason_code,
                "language": conv.language,
                "state": conv.state,
                "assigned_mode": conv.assigned_mode,
                "resolved_outcome": conv.resolved_outcome,
                "reminder_sent": conv.reminder_sent,
                "llm_calls_count": conv.llm_calls_count,
                "estimated_cost_inr": conv.estimated_cost_inr,
                "shipment_status": ship.status,
                "opted_out": ship.opted_out,
                "cod_amount": ship.cod_amount,
                "city": ship.city,
                "pincode": ship.pincode,
                "customer_phone_masked": mask_phone(ship.customer_phone),
                "last_message_preview": scrub_text(last_msg.text[:100]) if last_msg else "",
                "updated_at": conv.updated_at.isoformat() if conv.updated_at else None,
            }
        )
    return results


def _pending_reattempt(conv: Conversation) -> dict[str, str] | None:
    if conv.state != "human_active" or conv.pending_action != "reattempt":
        return None
    data = conv.pending_payload_json or {}
    day, slot = data.get("date"), data.get("slot")
    if isinstance(day, str) and slot in ("morning", "afternoon", "evening"):
        return {"date": day, "slot": slot}
    return None


@router.get("/conversations/{conversation_id}")
def get_ops_conversation_detail(
    conversation_id: str,
    db: Session = Depends(get_db_session),
) -> dict[str, Any]:
    """Return full conversation thread, masked shipment, timeline events, and idempotency ledger."""
    conv = db.get(Conversation, conversation_id)
    if conv is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found.")

    ship = db.get(Shipment, conv.shipment_id)
    if ship is None or ship.tms_api_key_hash != conv.tms_api_key_hash:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Shipment not found.")

    messages = db.scalars(
        select(Message).where(Message.conversation_id == conv.id).order_by(Message.id.asc())
    ).all()
    timeline = db.scalars(
        select(ShipmentTimelineEvent)
        .where(ShipmentTimelineEvent.shipment_id == ship.id)
        .order_by(ShipmentTimelineEvent.id.asc())
    ).all()
    tenant_prefix = f"{ship.tms_api_key_hash}:{ship.awb}:"
    idempotency = db.scalars(
        select(TmsIdempotencyRecord)
        .where(TmsIdempotencyRecord.logical_action_key.like(f"{tenant_prefix}%"))
        .order_by(TmsIdempotencyRecord.id.asc())
    ).all()

    retry_slot = _pending_reattempt(conv)

    trace_by_msg_id: dict[int, dict[str, Any]] = {}
    visible_timeline: list[ShipmentTimelineEvent] = []
    for ev in timeline:
        if ev.event_type == "ai_decision_trace" and isinstance(ev.metadata_json, dict):
            mid = ev.metadata_json.get("message_id")
            if isinstance(mid, int):
                trace_by_msg_id[mid] = {
                    k: v
                    for k, v in ev.metadata_json.items()
                    if k != "message_id" and v is not None
                }
            continue
        visible_timeline.append(ev)

    return {
        "conversation": {
            "id": conv.id,
            "awb": conv.awb,
            "language": conv.language,
            "state": conv.state,
            "assigned_mode": conv.assigned_mode,
            "reminder_sent": conv.reminder_sent,
            "pending_action": conv.pending_action,
            "retry_slot": retry_slot,
            "state_version": conv.state_version or 0,
            "resolved_outcome": conv.resolved_outcome,
            "llm_calls_count": conv.llm_calls_count,
            "estimated_cost_inr": conv.estimated_cost_inr,
            "started_at": conv.started_at.isoformat() if conv.started_at else None,
            "resolved_at": conv.resolved_at.isoformat() if conv.resolved_at else None,
        },
        "shipment": _serialize_shipment_safe(ship),
        "messages": [
            {
                "id": m.id,
                "sender": m.sender,
                "text": m.text,
                "intent_detected": m.intent_detected,
                "resolution_source": m.resolution_source,
                "created_at": m.created_at.isoformat() if m.created_at else None,
                "decision_explanation": trace_by_msg_id.get(m.id),
            }
            for m in messages
        ],
        "timeline": [
            {
                "id": ev.id,
                "event_type": ev.event_type,
                "actor": ev.actor,
                "summary": ev.summary,
                "metadata": ev.metadata_json,
                "created_at": ev.created_at.isoformat() if ev.created_at else None,
            }
            for ev in visible_timeline
        ],
        "idempotency_records": [
            {
                "id": rec.id,
                "idempotency_key": rec.idempotency_key,
                "action_type": rec.action_type,
                "endpoint": rec.endpoint,
                "status": rec.status,
                "execution_state": rec.execution_state,
                "http_status": rec.http_status,
                "attempt_count": rec.attempt_count,
                "created_at": rec.created_at.isoformat() if rec.created_at else None,
            }
            for rec in idempotency
        ],
    }


@router.post("/conversations/{conversation_id}/takeover")
def takeover_conversation(
    conversation_id: str,
    db: Session = Depends(get_db_session),
) -> dict[str, str]:
    """Transfer conversation control from AI to human operations desk."""
    conv = db.get(Conversation, conversation_id, with_for_update=True)
    if conv is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found.")
    ship = db.get(Shipment, conv.shipment_id)
    if ship is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Shipment not found.")

    conv.assigned_mode = "human"
    if ship.opted_out or conv.resolved_outcome == "opt_out":
        conv.state = "resolved"
    elif conv.state != "resolved":
        conv.state = "human_active"
    if isinstance(conv.context_json, dict):
        ctx_copy = dict(conv.context_json)
        ctx_copy["ownership"] = "human"
        conv.context_json = ctx_copy
    conv.state_version = (conv.state_version or 1) + 1
    db.add(
        ShipmentTimelineEvent(
            shipment_id=ship.id,
            awb=ship.awb,
            event_type="human_takeover",
            actor="ops_operator",
            summary="Human operator took over conversation; AI auto-replies paused.",
        )
    )
    db.commit()
    return {"status": "ok", "assigned_mode": conv.assigned_mode, "state": conv.state}


@router.post("/conversations/{conversation_id}/release")
def release_conversation(
    conversation_id: str,
    db: Session = Depends(get_db_session),
) -> dict[str, str]:
    """Return conversation control from human operator back to AI without losing opt-out or pending state."""
    conv = db.get(Conversation, conversation_id, with_for_update=True)
    if conv is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found.")
    ship = db.get(Shipment, conv.shipment_id)
    if ship is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Shipment not found.")

    next_state, next_pa, next_pp, next_ctx = resolve_release_transition(
        opted_out=bool(ship.opted_out),
        resolved_outcome=conv.resolved_outcome,
        current_state=conv.state,
        pending_action=conv.pending_action,
        pending_payload=conv.pending_payload_json,
        context_json=conv.context_json,
        now_utc=utc_now(),
    )
    conv.assigned_mode = "ai"
    if next_state == "awaiting_reply" and conv.resolved_outcome == "no_reply":
        conv.resolved_outcome = None
        conv.resolved_at = None
    conv.state = next_state
    conv.pending_action = next_pa
    conv.pending_payload_json = next_pp
    if next_ctx is not None:
        conv.context_json = next_ctx
    conv.state_version = (conv.state_version or 1) + 1
    db.add(
        ShipmentTimelineEvent(
            shipment_id=ship.id,
            awb=ship.awb,
            event_type="human_released",
            actor="ops_operator",
            summary="Human operator released conversation back to AI.",
        )
    )
    db.commit()
    return {"status": "ok", "assigned_mode": conv.assigned_mode, "state": conv.state}


@router.post("/conversations/{conversation_id}/operator-message")
async def send_operator_message(
    conversation_id: str,
    body: OperatorMessageRequest,
    db: Session = Depends(get_db_session),
) -> dict[str, Any]:
    """Post a human operator message and optionally execute an idempotent manual TMS write."""
    conv = db.get(Conversation, conversation_id, with_for_update=True)
    if conv is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found.")
    ship = db.get(Shipment, conv.shipment_id)
    if ship is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Shipment not found.")

    retry_slot = _pending_reattempt(conv)
    if body.action == "reattempt" and retry_slot and any(
        body.payload.get(k) != v for k, v in retry_slot.items()
    ):
        raise HTTPException(status_code=409, detail="Retry the original delivery slot or obtain fresh consent.")

    # A real operator reply claims a timed-out thread until explicit release.
    if conv.state == "escalated_no_reply" and conv.resolved_outcome == "no_reply":
        conv.state = "human_active"
        conv.assigned_mode = "human"
        conv.state_version = (conv.state_version or 1) + 1
    executed_action = None
    if body.action:
        if ship.opted_out or conv.resolved_outcome == "opt_out":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Cannot execute recovery action: customer has opted out (STOP).",
            )
        tms_client = _resolve_tms_client(db, conv)
        if tms_client is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="TMS API key is required to execute manual write-back.",
            )
        try:
            if body.action == "reattempt":
                today_ist = datetime.now(ZoneInfo("Asia/Kolkata")).date()
                req = ReattemptRequest.model_validate(
                    {
                        "date": str(body.payload["date"]),
                        "slot": body.payload["slot"],
                        "note": str(body.payload.get("note") or "Manual Ops Reattempt"),
                    },
                    context={"today_ist": today_ist},
                )
                await tms_client.schedule_reattempt(ship.awb, req)
                ship.status = "reattempt_scheduled"
            elif body.action == "address_update":
                req = AddressUpdateRequest(**body.payload)
                await tms_client.update_address(ship.awb, req)
                ship.address_line1 = req.line1
                ship.city = req.city
                ship.pincode = req.pincode
                ship.status = "address_updated"
            elif body.action == "prepaid":
                await tms_client.switch_to_prepaid(ship.awb)
                ship.payment_mode = "prepaid"
                ship.status = "prepaid_link_sent"
            elif body.action == "rto":
                req = RtoRequest(reason=str(body.payload.get("reason") or "ops_confirmed_rto"))
                await tms_client.confirm_rto(ship.awb, req)
                ship.status = "rto_confirmed"
            else:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="Unsupported manual action.",
                )
        except (ValueError, KeyError, ValidationError, PincodeNotServiceableError) as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=str(exc),
            ) from exc
        except TmsClientError as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"TMS manual write-back failed: {exc}",
            ) from exc

        conv.state = "resolved"
        conv.resolved_outcome = body.action
        conv.resolved_at = utc_now()
        conv.pending_action = None
        conv.pending_payload_json = None
        executed_action = body.action

    # TMS checkpoints commit independently. Do not publish a success message
    # while the upstream write is still unverified.
    db.add(
        Message(
            conversation_id=conv.id,
            sender="ops",
            text=body.text,
            intent_detected=body.action,
            resolution_source="human",
        )
    )

    db.commit()
    return {"status": "sent", "executed_action": executed_action}


@router.post("/reminders/run")
def trigger_reminders(
    delay_minutes: int | None = Query(default=None, ge=0),
    db: Session = Depends(get_db_session),
) -> dict[str, int]:
    """Run 1-reminder -> ops-escalation worker on demand."""
    return process_no_reply_reminders(db, reminder_delay_minutes=delay_minutes)


@router.post("/maintenance/run")
async def trigger_maintenance(
    delay_minutes: int | None = Query(default=None, ge=0),
    db: Session = Depends(get_db_session),
) -> dict[str, Any]:
    """Run one guarded maintenance cycle (reminders, NDR polling, and pending STOP retries)."""
    return await run_maintenance_cycle(
        db,
        reminder_delay_minutes=delay_minutes,
        trigger_source="manual_ops_trigger",
    )


@router.post("/conversations/{conversation_id}/voice-call")
def trigger_outbound_voice_call(
    conversation_id: str,
    db: Session = Depends(get_db_session),
) -> dict[str, Any]:
    """Generate a localized IVR voice fallback script; blocked (409) if customer opted out."""
    conv = db.get(Conversation, conversation_id)
    if conv is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found.")
    ship = db.get(Shipment, conv.shipment_id)
    if ship is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Shipment not found.")

    if ship.opted_out or conv.resolved_outcome == "opt_out":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot initiate outbound voice call for opted-out shipment.",
        )

    voice_lang = "hi" if conv.language in {"hi", "hinglish"} else (conv.language or "en")
    brand_label = ship.brand or "ResQFlow"

    scripts = {
        "en": f"Hello, this is automated delivery support for {brand_label}. Press 1 to schedule re-attempt tomorrow morning, Press 2 for tomorrow evening, Press 3 to receive an online payment link, or Press 9 to speak with our operations desk.",
        "hi": f"नमस्ते, यह {brand_label} डिलीवरी सहायता कॉल है। कल सुबह री-अटेम्प्ट के लिए 1 दबाएं, कल शाम के लिए 2 दबाएं, ऑनलाइन पेमेंट लिंक के लिए 3 दबाएं, या सहायता टीम से बात करने के लिए 9 दबाएं।",
        "ta": f"வணக்கம், இது {brand_label} டெலிவரி உதவி அழைப்பு. நாளை காலை மறு டெலிவரிக்கு 1 அழுத்தவும், நாளை மாலைக்கு 2 அழுத்தவும், ஆன்லைன் கட்டண இணைப்பிற்கு 3 அழுத்தவும், அல்லது உதவிக்கு 9 அழுத்தவும்.",
    }
    ivr_script = scripts.get(voice_lang, scripts["en"])

    db.add(
        ShipmentTimelineEvent(
            shipment_id=ship.id,
            awb=ship.awb,
            event_type="outbound_voice_call_initiated",
            actor="voice_ivr",
            summary=f"Initiated localized IVR voice fallback call ({voice_lang}).",
            metadata_json={"voice_language": voice_lang},
        )
    )
    db.commit()

    return {
        "status": "initiated",
        "awb": ship.awb,
        "language": voice_lang,
        "ivr_script": ivr_script,
        "dtmf_options": [
            {"key": "1", "action": "reattempt_morning"},
            {"key": "2", "action": "reattempt_evening"},
            {"key": "3", "action": "prepaid_link"},
            {"key": "9", "action": "human_ops"},
        ],
    }


@router.post("/sandbox/bootstrap")
async def bootstrap_live_sandbox(db: Session = Depends(get_db_session)) -> dict[str, Any]:
    """Connect to live TMS sandbox, create tenant + diverse NDRs, ingest, and start outreach."""
    settings = get_settings()
    base_url = settings.TMS_BASE_URL.strip().rstrip("/")
    if not base_url:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="TMS_BASE_URL is not configured.",
        )

    async with httpx.AsyncClient(
        base_url=base_url, transport=_OPS_TMS_TRANSPORT, timeout=15.0
    ) as http:
        tenant_resp = await http.post("/v1/sandbox/tenants", json={"name": "resqflow-console"})
        if tenant_resp.status_code >= 400:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"Sandbox tenant creation failed ({tenant_resp.status_code}).",
            )
        tenant_data = tenant_resp.json()
        api_key = str(tenant_data.get("api_key") or "")
        if not api_key:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Sandbox tenant response missing api_key.",
            )

        seeds = [
            {"reason_code": "CUSTOMER_NOT_REACHABLE", "language": "hi", "customer_name": "Sandbox Customer HI"},
            {"reason_code": "ADDRESS_ISSUE", "language": "en", "customer_name": "Sandbox Customer EN"},
            {"reason_code": "COD_NOT_READY", "language": "ta", "customer_name": "Sandbox Customer TA"},
            {"reason_code": "CUSTOMER_REFUSED", "language": "en", "customer_name": "Sandbox Customer Refused"},
        ]
        headers = {"Authorization": f"Bearer {api_key}"}
        for seed in seeds:
            await http.post("/v1/sandbox/ndr", json=seed, headers=headers)

    tms_client = TmsClient(
        api_key=api_key,
        base_url=base_url,
        db=db,
        transport=_OPS_TMS_TRANSPORT,
    )
    events = await tms_client.fetch_all_open_ndrs(per_page=10, max_pages=1)
    orch = ConversationOrchestrator(db, tms_client)
    encrypted_key = encrypt_secret(api_key)

    created_count = 0
    for ev in events[:6]:
        shipment, created = upsert_ndr_event(
            db, ev, tenant_key_hash=tms_client.key_hash, source="sandbox_bootstrap"
        )
        if created:
            created_count += 1
        existing_conv = db.scalar(
            select(Conversation).where(Conversation.shipment_id == shipment.id)
        )
        if existing_conv is None:
            conv, _ = orch.start_outreach(shipment)
            conv.encrypted_tms_key = encrypted_key
            db.commit()

    return {
        "status": "ok",
        "sandbox_url": base_url,
        "tenant_key_masked": f"***{api_key[-4:]}" if len(api_key) >= 4 else "***",
        "fetched_ndrs": len(events[:6]),
        "created_shipments": created_count,
    }


@router.get("/patterns")
def list_patterns(db: Session = Depends(get_db_session)) -> dict[str, Any]:
    """List human-approved Gate 2 patterns and PatternCandidates with duplicate metadata."""
    approved = db.scalars(select(ApprovedPattern).order_by(ApprovedPattern.id.desc())).all()
    candidates = db.scalars(select(PatternCandidate).order_by(PatternCandidate.id.desc())).all()

    first_pending_by_sig: dict[tuple[str, str, str, str], int] = {}
    pending_counts_by_sig: dict[tuple[str, str, str, str], int] = {}
    for c in sorted(candidates, key=lambda item: item.id):
        if c.status != "pending_approval":
            continue
        sig = (
            c.proposed_pattern,
            c.language,
            c.proposed_intent,
            json.dumps(c.slots_json or {}, sort_keys=True),
        )
        first_pending_by_sig.setdefault(sig, c.id)
        pending_counts_by_sig[sig] = pending_counts_by_sig.get(sig, 0) + 1

    candidate_items: list[dict[str, Any]] = []
    for c in candidates:
        sig = (
            c.proposed_pattern,
            c.language,
            c.proposed_intent,
            json.dumps(c.slots_json or {}, sort_keys=True),
        )
        primary_id = first_pending_by_sig.get(sig) if c.status == "pending_approval" else None
        duplicate_of_id = primary_id if (primary_id is not None and primary_id != c.id) else None
        occurrence_count = pending_counts_by_sig.get(sig, 1) if c.status == "pending_approval" else 1
        candidate_items.append(
            {
                "id": c.id,
                "scrubbed_sample": c.scrubbed_sample,
                "proposed_pattern": c.proposed_pattern,
                "language": c.language,
                "proposed_intent": c.proposed_intent,
                "slots": c.slots_json,
                "status": c.status,
                "reviewed_by": c.reviewed_by,
                "created_at": c.created_at.isoformat() if c.created_at else None,
                "duplicate_of_id": duplicate_of_id,
                "occurrence_count": occurrence_count,
            }
        )

    return {
        "approved": [
            {
                "id": p.id,
                "pattern_text": p.pattern_text,
                "language": p.language,
                "intent": p.intent,
                "slots": p.slots_json,
                "approved_by": p.approved_by,
                "usage_count": p.usage_count,
                "is_active": p.is_active,
                "created_at": p.created_at.isoformat() if p.created_at else None,
            }
            for p in approved
        ],
        "candidates": candidate_items,
        "available_cue_tags": sorted(MEANINGFUL_CUE_TAGS),
    }


@router.post("/patterns", status_code=status.HTTP_201_CREATED)
def add_approved_pattern(
    body: CreatePatternRequest,
    db: Session = Depends(get_db_session),
) -> dict[str, Any]:
    """Create a human-approved structured Gate 2 cue pattern (never raw customer text)."""
    try:
        canonical, spec = build_cue_pattern_spec(
            cue_tags=body.cue_tags,
            language=body.language,
            intent=body.intent,
            has_negation=body.has_negation,
            allowed_states=list(body.allowed_states),
            day_offset=body.day_offset,
            slot=body.slot,
            rto_reason=body.rto_reason,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc

    norm_pattern = normalize_pattern_text(canonical)[:512]
    spec_dict = spec.model_dump(mode="json")
    existing = db.scalars(
        select(ApprovedPattern).where(
            ApprovedPattern.normalized_pattern == norm_pattern,
            ApprovedPattern.language == body.language,
            ApprovedPattern.intent == body.intent,
            ApprovedPattern.is_active.is_(True),
        )
    ).all()
    target_json = json.dumps(spec_dict, sort_keys=True)
    for row in existing:
        if json.dumps(row.slots_json or {}, sort_keys=True) == target_json:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"An active approved pattern (id={row.id}) already exists with identical cues and slots.",
            )

    pat = ApprovedPattern(
        pattern_text=canonical[:512],
        normalized_pattern=norm_pattern,
        language=body.language,
        intent=body.intent,
        slots_json=spec_dict,
        approved_by=body.approved_by.strip(),
        is_active=True,
    )
    db.add(pat)
    db.commit()
    db.refresh(pat)
    return {"id": pat.id, "status": "approved", "pattern_text": pat.pattern_text}


@router.post("/patterns/{pattern_id}/deactivate")
def deactivate_approved_pattern(
    pattern_id: int,
    db: Session = Depends(get_db_session),
) -> dict[str, Any]:
    """Deactivate an approved Gate 2 pattern without deleting audit history."""
    try:
        pat = set_approved_pattern_active(db, pattern_id=pattern_id, is_active=False)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return {"id": pat.id, "is_active": pat.is_active, "status": "deactivated"}


@router.post("/patterns/{pattern_id}/activate")
def activate_approved_pattern(
    pattern_id: int,
    db: Session = Depends(get_db_session),
) -> dict[str, Any]:
    """Re-activate a previously deactivated Gate 2 pattern."""
    try:
        pat = set_approved_pattern_active(db, pattern_id=pattern_id, is_active=True)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return {"id": pat.id, "is_active": pat.is_active, "status": "active"}


@router.post("/patterns/candidates/{candidate_id}/approve")
def approve_candidate(
    candidate_id: int,
    approved_by: str = Query(default="ops_admin"),
    db: Session = Depends(get_db_session),
) -> dict[str, Any]:
    """Approve a pending_approval PatternCandidate and promote it to Gate 2 KB."""
    try:
        pat = approve_pattern_candidate(db, candidate_id=candidate_id, approved_by=approved_by)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except InvalidCandidateStateError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    return {"status": "approved", "approved_pattern_id": pat.id}


@router.post("/patterns/candidates/{candidate_id}/reject")
def reject_candidate(
    candidate_id: int,
    reviewed_by: str = Query(default="ops_admin"),
    db: Session = Depends(get_db_session),
) -> dict[str, str]:
    """Reject a pending_approval PatternCandidate without activating it."""
    try:
        reject_pattern_candidate(db, candidate_id=candidate_id, reviewed_by=reviewed_by)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except InvalidCandidateStateError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return {"status": "rejected"}


@router.get("/brands")
def list_brands(db: Session = Depends(get_db_session)) -> list[dict[str, Any]]:
    """List configured per-brand policies."""
    rows = db.scalars(select(BrandConfig).order_by(BrandConfig.brand.asc())).all()
    return [
        {
            "brand": b.brand,
            "tone": b.tone,
            "allowed_actions": b.allowed_actions_json or [],
            "languages": b.languages_json or [],
        }
        for b in rows
    ]


@router.put("/brands/{brand}")
def upsert_brand_config(
    brand: str,
    body: BrandConfigRequest,
    db: Session = Depends(get_db_session),
) -> dict[str, Any]:
    """Create or update BrandConfig policy with case-insensitive brand matching."""
    cleaned_brand = brand.strip()
    if not cleaned_brand:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Brand name must not be blank.",
        )
    cfg = db.scalar(
        select(BrandConfig).where(func.lower(BrandConfig.brand) == cleaned_brand.lower())
    )
    if cfg is None:
        cfg = BrandConfig(
            brand=cleaned_brand,
            tone=body.tone,
            allowed_actions_json=list(body.allowed_actions),
            languages_json=list(body.languages),
        )
        db.add(cfg)
    else:
        cfg.brand = cleaned_brand
        cfg.tone = body.tone
        cfg.allowed_actions_json = list(body.allowed_actions)
        cfg.languages_json = list(body.languages)
    db.commit()
    return {
        "brand": cfg.brand,
        "tone": cfg.tone,
        "allowed_actions": cfg.allowed_actions_json,
        "languages": cfg.languages_json,
    }


@router.get("/integrations/health")
def get_integrations_health(
    db: Session = Depends(get_db_session),
) -> dict[str, Any]:
    """Return authenticated, secret-free runtime observability across DB, Gemini, TMS, and Scheduler."""
    settings = get_settings()
    gemini_info = get_gemini_runtime_status(settings)
    db_url = settings.DATABASE_URL.strip().lower()
    if not db_url or db_url.startswith("sqlite:"):
        db_dialect = "sqlite"
    elif db_url.startswith("postgres"):
        db_dialect = "postgresql"
    else:
        db_dialect = "other"
    return build_integrations_health_report(
        db,
        settings=settings,
        gemini_info=gemini_info,
        db_dialect=db_dialect,
    )


@router.get("/runtime-status")
def get_runtime_status() -> dict[str, Any]:
    """Return non-secret configuration readiness flags for Operations Console."""
    settings = get_settings()
    gemini_info = get_gemini_runtime_status(settings)
    db_url = settings.DATABASE_URL.strip().lower()
    if not db_url or db_url.startswith("sqlite:"):
        db_dialect = "sqlite"
    elif db_url.startswith("postgres"):
        db_dialect = "postgresql"
    else:
        db_dialect = "other"
    return {
        "app_env": settings.APP_ENV,
        "ops_auth_configured": bool(
            settings.OPS_USERNAME.strip() and settings.OPS_PASSWORD.strip()
        ),
        "gemini": gemini_info,
        "gemini_configured": gemini_info["configured"],
        "gemini_model": gemini_info["model"],
        "gemini_model_source": gemini_info["source"],
        "tms_configured": bool(settings.TMS_BASE_URL.strip() and settings.TMS_API_KEY.strip()),
        "eval_enabled": settings.EVAL_ENABLED,
        "background_worker_enabled": settings.BACKGROUND_WORKER_ENABLED,
        "webhook_enabled": settings.TMS_WEBHOOK_ENABLED,
        "tms_base_url_configured": bool(settings.TMS_BASE_URL.strip()),
        "database_configured": bool(settings.DATABASE_URL.strip()),
        "database_dialect": db_dialect,
    }


@router.get("/eval-summary")
def get_eval_summary() -> dict[str, Any]:
    """Serve non-PII aggregate docs/eval_report.json and docs/dataset_profile.json."""
    eval_path = _REPO_ROOT / "docs" / "eval_report.json"
    profile_path = _REPO_ROOT / "docs" / "dataset_profile.json"
    try:
        eval_report = (
            json.loads(eval_path.read_text(encoding="utf-8"))
            if eval_path.is_file()
            else None
        )
        dataset_profile = (
            json.loads(profile_path.read_text(encoding="utf-8"))
            if profile_path.is_file()
            else None
        )
    except (OSError, json.JSONDecodeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Evaluation summary JSON is malformed or unreadable.",
        ) from exc
    return {
        "eval_report": eval_report,
        "dataset_profile": dataset_profile,
    }
