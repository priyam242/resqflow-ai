"""Operations Console, Sandbox Bootstrap, Pattern Governance, and Voice Fallback APIs."""

from __future__ import annotations

import json
from datetime import date, datetime, timezone
from pathlib import Path
from statistics import median
from typing import Any

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..database import get_db_session
from ..intelligence.orchestrator import ConversationOrchestrator
from ..models.conversation import Conversation, Message
from ..models.idempotency import TmsIdempotencyRecord
from ..models.patterns import ApprovedPattern, BrandConfig, PatternCandidate
from ..models.shipment import Shipment, ShipmentTimelineEvent, utc_now
from ..safety.auth import require_ops_auth
from ..safety.crypto import decrypt_secret, encrypt_secret
from ..safety.pii import get_safe_logger, mask_address_line1, mask_name, mask_phone, scrub_text
from ..schemas.tms import (
    AddressUpdateRequest,
    NdrEventPayload,
    ReattemptRequest,
    RtoRequest,
)
from ..services.ndr_ingestion import upsert_ndr_event
from ..services.reminders import process_no_reply_reminders
from ..services.scheduler import run_maintenance_cycle
from ..tms.client import PincodeNotServiceableError, TmsClient, TmsClientError

logger = get_safe_logger(__name__)
router = APIRouter(
    prefix="/ops",
    tags=["operations"],
    dependencies=[Depends(require_ops_auth)],
)

_REPO_ROOT = Path(__file__).resolve().parents[3]
_DEFAULT_SANDBOX_URL = "https://d2fx6o52qv8n2b.cloudfront.net"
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
    pattern_text: str = Field(min_length=1)
    language: str = "en"
    intent: str = Field(min_length=1)
    slots: dict[str, Any] = Field(default_factory=dict)
    approved_by: str = "ops_admin"


class BrandConfigRequest(BaseModel):
    tone: str = "helpful_concise"
    allowed_actions: list[str] = Field(
        default_factory=lambda: ["reattempt", "address_update", "prepaid", "rto"]
    )
    languages: list[str] = Field(default_factory=lambda: ["en", "hi", "hinglish", "ta"])


def _resolve_tms_client(db: Session, conversation: Conversation) -> TmsClient | None:
    settings = get_settings()
    base_url = (settings.TMS_BASE_URL or _DEFAULT_SANDBOX_URL).strip()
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
    actioned_count = sum(1 for c in conversations if c.resolved_outcome in actioned_outcomes)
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
    for m in messages:
        if m.sender in {"agent", "ops"} and m.resolution_source in gate_breakdown:
            gate_breakdown[m.resolution_source] += 1

    actioned_pct = (
        round((actioned_count / total_shipments) * 100.0, 2) if total_shipments else None
    )
    contact_rate_pct = (
        round((contacted_count / total_shipments) * 100.0, 2) if total_shipments else None
    )

    return {
        "total_shipments": total_shipments,
        "contacted_count": contacted_count,
        "resolved_count": resolved_count,
        "actioned_count": actioned_count,
        "actioned_pct": actioned_pct,
        # Backward-compatible aliases representing scheduled/actioned intents (NOT confirmed deliveries).
        "rescued_count": actioned_count,
        "rescued_pct": actioned_pct,
        # Live physical delivery confirmation from TMS is not implemented yet -> explicitly None (unavailable).
        "confirmed_deliveries_count": None,
        "confirmed_delivery_rate_pct": None,
        "rto_count": rto_count,
        "opted_out_count": opted_out_count,
        "human_escalated_count": human_escalated_count,
        "contact_rate_pct": contact_rate_pct,
        "median_time_to_resolve_minutes": median_resolve_min,
        "total_llm_calls": total_llm_calls,
        "total_estimated_cost_inr": total_cost_inr,
        "cost_per_rescued_shipment_inr": cost_per_actioned,
        "under_inr_10_threshold": (
            cost_per_actioned < 10.0 if cost_per_actioned is not None else None
        ),
        "gate_breakdown": gate_breakdown,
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

    results: list[dict[str, Any]] = []
    for conv, ship in rows:
        last_msg = db.scalar(
            select(Message).where(Message.conversation_id == conv.id).order_by(Message.id.desc())
        )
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

    return {
        "conversation": {
            "id": conv.id,
            "awb": conv.awb,
            "language": conv.language,
            "state": conv.state,
            "assigned_mode": conv.assigned_mode,
            "reminder_sent": conv.reminder_sent,
            "pending_action": conv.pending_action,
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
            for ev in timeline
        ],
        "idempotency_records": [
            {
                "id": rec.id,
                "idempotency_key": rec.idempotency_key,
                "action_type": rec.action_type,
                "endpoint": rec.endpoint,
                "status": rec.status,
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
    conv = db.get(Conversation, conversation_id)
    if conv is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found.")
    ship = db.get(Shipment, conv.shipment_id)
    if ship is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Shipment not found.")

    conv.assigned_mode = "human"
    if conv.state != "resolved":
        conv.state = "human_active"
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
    """Return conversation control from human operator back to AI."""
    conv = db.get(Conversation, conversation_id)
    if conv is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found.")
    ship = db.get(Shipment, conv.shipment_id)
    if ship is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Shipment not found.")

    conv.assigned_mode = "ai"
    if conv.state == "human_active":
        conv.state = "awaiting_reply"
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
    conv = db.get(Conversation, conversation_id)
    if conv is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found.")
    ship = db.get(Shipment, conv.shipment_id)
    if ship is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Shipment not found.")

    db.add(
        Message(
            conversation_id=conv.id,
            sender="ops",
            text=body.text,
            intent_detected=body.action,
            resolution_source="human",
        )
    )

    executed_action = None
    if body.action:
        tms_client = _resolve_tms_client(db, conv)
        if tms_client is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="TMS API key is required to execute manual write-back.",
            )
        try:
            if body.action == "reattempt":
                req = ReattemptRequest(
                    date=date.fromisoformat(str(body.payload["date"])),
                    slot=body.payload["slot"],
                    note=str(body.payload.get("note") or "Manual Ops Reattempt"),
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
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail="Unsupported manual action.",
                )
        except (ValueError, KeyError, PincodeNotServiceableError) as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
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
        executed_action = body.action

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
    return await run_maintenance_cycle(db, reminder_delay_minutes=delay_minutes)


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
    base_url = (settings.TMS_BASE_URL or _DEFAULT_SANDBOX_URL).strip().rstrip("/")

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
    """List human-approved Gate 2 patterns and pending PatternCandidates."""
    approved = db.scalars(select(ApprovedPattern).order_by(ApprovedPattern.id.desc())).all()
    candidates = db.scalars(select(PatternCandidate).order_by(PatternCandidate.id.desc())).all()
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
            }
            for p in approved
        ],
        "candidates": [
            {
                "id": c.id,
                "scrubbed_sample": c.scrubbed_sample,
                "proposed_pattern": c.proposed_pattern,
                "language": c.language,
                "proposed_intent": c.proposed_intent,
                "slots": c.slots_json,
                "status": c.status,
                "reviewed_by": c.reviewed_by,
            }
            for c in candidates
        ],
    }


@router.post("/patterns", status_code=status.HTTP_201_CREATED)
def add_approved_pattern(
    body: CreatePatternRequest,
    db: Session = Depends(get_db_session),
) -> dict[str, Any]:
    """Create a human-approved Gate 2 pattern directly."""
    from ..intelligence.pattern_kb import normalize_pattern_text

    scrubbed = scrub_text(body.pattern_text).strip()
    pat = ApprovedPattern(
        pattern_text=scrubbed,
        normalized_pattern=normalize_pattern_text(scrubbed),
        language=body.language.strip().lower(),
        intent=body.intent.strip().lower(),
        slots_json=body.slots,
        approved_by=body.approved_by,
        is_active=True,
    )
    db.add(pat)
    db.commit()
    db.refresh(pat)
    return {"id": pat.id, "status": "approved"}


@router.post("/patterns/candidates/{candidate_id}/approve")
def approve_candidate(
    candidate_id: int,
    approved_by: str = Query(default="ops_admin"),
    db: Session = Depends(get_db_session),
) -> dict[str, Any]:
    """Approve a pending PatternCandidate and promote it to Gate 2 KB."""
    from ..intelligence.pattern_kb import approve_pattern_candidate

    try:
        pat = approve_pattern_candidate(db, candidate_id=candidate_id, approved_by=approved_by)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return {"status": "approved", "approved_pattern_id": pat.id}


@router.post("/patterns/candidates/{candidate_id}/reject")
def reject_candidate(
    candidate_id: int,
    reviewed_by: str = Query(default="ops_admin"),
    db: Session = Depends(get_db_session),
) -> dict[str, str]:
    """Reject a pending PatternCandidate without activating it."""
    candidate = db.get(PatternCandidate, candidate_id)
    if candidate is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Candidate not found.")
    candidate.status = "rejected"
    candidate.reviewed_by = reviewed_by
    candidate.reviewed_at = datetime.now(timezone.utc)
    db.commit()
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
    """Create or update BrandConfig policy."""
    cfg = db.scalar(select(BrandConfig).where(BrandConfig.brand == brand))
    if cfg is None:
        cfg = BrandConfig(
            brand=brand,
            tone=body.tone,
            allowed_actions_json=body.allowed_actions,
            languages_json=body.languages,
        )
        db.add(cfg)
    else:
        cfg.tone = body.tone
        cfg.allowed_actions_json = body.allowed_actions
        cfg.languages_json = body.languages
    db.commit()
    return {
        "brand": cfg.brand,
        "tone": cfg.tone,
        "allowed_actions": cfg.allowed_actions_json,
        "languages": cfg.languages_json,
    }


@router.get("/eval-summary")
def get_eval_summary() -> dict[str, Any]:
    """Serve non-PII aggregate docs/eval_report.json and docs/dataset_profile.json."""
    eval_path = _REPO_ROOT / "docs" / "eval_report.json"
    profile_path = _REPO_ROOT / "docs" / "dataset_profile.json"
    return {
        "eval_report": json.loads(eval_path.read_text(encoding="utf-8")) if eval_path.is_file() else None,
        "dataset_profile": json.loads(profile_path.read_text(encoding="utf-8")) if profile_path.is_file() else None,
    }
