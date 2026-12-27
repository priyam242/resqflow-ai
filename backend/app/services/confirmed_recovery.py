"""Explicit, operator-scoped sandbox reconciliation. No public endpoint or automatic retries."""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..database import get_session_factory
from ..models.conversation import Conversation
from ..models.idempotency import TmsIdempotencyRecord as Record
from ..models.shipment import Shipment, ShipmentTimelineEvent, utc_now
from ..tms.client import TmsClient

log = logging.getLogger(__name__)
SANDBOX = "https://d2fx6o52qv8n2b.cloudfront.net"


def matches(data: dict, action: str, payload: dict) -> bool:
    if action == "rto":
        return data.get("status") == "RTO_CONFIRMED"
    slot = data.get("next_attempt")
    return (action == "reattempt" and data.get("status") == "REATTEMPT_SCHEDULED"
            and isinstance(slot, dict) and all(slot.get(k) == payload[k] for k in ("date", "slot")))


async def reconcile(db: Session, client: TmsClient, record_id: int, version: int) -> str:
    if client.base_url != SANDBOX or not client.api_key:
        return "wrong_environment"
    # Keep the same lock order as an operator turn. The client has no database
    # session, so its network telemetry cannot commit these locks prematurely.
    if client.db is not None:
        raise ValueError("Use an independent HTTP client")
    raw = db.get(Record, record_id)
    if not raw:
        return "not_found"
    conv = db.scalar(select(Conversation).where(
        Conversation.awb == raw.awb, Conversation.tms_api_key_hash == client.key_hash
    ).with_for_update())
    if not conv:
        return "wrong_tenant"
    ship = db.get(Shipment, conv.shipment_id, with_for_update=True)
    rec = db.get(Record, record_id, populate_existing=True, with_for_update=True)
    ctx = conv.context_json or {}
    proposal = ctx.get("current_proposal") or {}
    action = rec.action_type
    payload = rec.request_payload_json
    if not (ship and ship.awb == rec.awb == conv.awb and ship.tms_api_key_hash == client.key_hash
            and rec.logical_action_key.startswith(f"{client.key_hash}:{ship.awb}:{action}:")
            and rec.endpoint == f"/v1/shipments/{ship.awb}/{action}"
            and action in {"reattempt", "rto"} and rec.idempotency_key
            and rec.status == "pending" and rec.execution_state == "RETRYABLE_FAILURE"
            and rec.lease_expires_at is None and not ship.opted_out and not ctx.get("opted_out")
            and ship.status == "open" and conv.state_version == version
            and conv.state == "human_active" and conv.assigned_mode == "human"
            and not conv.resolved_outcome and conv.pending_action == action
            and ctx.get("confirmation_status") == "confirmed"
            and proposal.get("status") == "confirmed" and proposal.get("action_type") == action
            and proposal.get("proposal_version") == conv.proposal_version):
        return "ineligible"
    fields = ("date", "slot") if action == "reattempt" else ("reason",)
    if not all(payload.get(k) and d.get(k) == payload[k] for k in fields
               for d in (conv.pending_payload_json or {}, proposal.get("normalized_payload") or {})):
        return "proposal_mismatch"
    before = await client.get_shipment(ship.awb)
    if before.get("awb") != ship.awb or before.get("opted_out") is not False:
        return "remote_mismatch"
    result = before
    sent = 0
    code = None
    if not matches(before, action, payload):
        history = before.get("timeline") or []
        if (before.get("status") != "NDR" or before.get("next_attempt") is not None
                or not history or any(e.get("event") != "DELIVERY_FAILED" for e in history)):
            return "remote_conflict"
        now = utc_now()
        if datetime.fromisoformat(proposal["expires_at_iso"]) <= now:
            return "expired"
        if action == "reattempt":
            day = date.fromisoformat(payload["date"])
            today = now.astimezone(ZoneInfo("Asia/Kolkata")).date()
            if not today <= day <= today + timedelta(days=3) or day.weekday() == 6:
                return "invalid_day"
        sent = 1
        try:
            response = await client._request_once(
                "POST", rec.endpoint, json_body=payload,
                extra_headers={"Idempotency-Key": rec.idempotency_key},
            )
            code = response.status_code
        except httpx.TransportError:
            pass
        # Even a 2xx is insufficient. A lost response may already have committed.
        result = await client.get_shipment(ship.awb)
    if (result.get("awb") != ship.awb or result.get("opted_out") is not False
            or not matches(result, action, payload)):
        return "unverified"
    proof = dict(reconciled=True, remote_status=result["status"], next_attempt=result.get("next_attempt"),
                 events_before=len(before.get("timeline") or []), events_after=len(result.get("timeline") or []),
                 recovery_posts=sent, read_back_at=utc_now().isoformat())
    rec.status, rec.execution_state = "reconciled", "SUCCEEDED"
    rec.response_json = proof
    rec.attempt_count += sent
    rec.lease_owner = rec.lease_expires_at = None
    if sent:
        rec.http_status = code
    ship.status = "rto_confirmed" if action == "rto" else "reattempt_scheduled"
    conv.resolved_outcome, conv.state, conv.resolved_at = action, "resolved", utc_now()
    conv.pending_action = conv.pending_payload_json = None
    conv.state_version += 1
    conv.context_json = dict(ctx, current_proposal=None, current_intent=None,
                             resolved_outcome=action, last_successful_action=action,
                             state_version=conv.state_version, last_updated_iso=utc_now().isoformat())
    db.add(ShipmentTimelineEvent(shipment_id=ship.id, awb=ship.awb, event_type="tms_reconciled",
                                 actor="ops_operator", summary="Confirmed action verified by TMS read-back.",
                                 metadata_json=proof))
    db.commit()
    return "verified"


async def recover_selected(batch: str) -> None:
    """Format: comma-separated record_id:conversation_version, max two per deployment."""
    cfg = get_settings()
    entries = batch.split(",")
    if len(entries) > 2:
        return
    for entry in set(entries):
        try:
            rid, version = map(int, entry.split(":"))
            client = TmsClient(api_key=cfg.TMS_API_KEY.strip(), base_url=cfg.TMS_BASE_URL)
            with get_session_factory()() as db:
                outcome = await reconcile(db, client, rid, version)
            log.warning("Scoped sandbox recovery record=%d result=%s", rid, outcome)
        except Exception as exc:
            log.warning("Scoped sandbox recovery stopped: %s", type(exc).__name__)
