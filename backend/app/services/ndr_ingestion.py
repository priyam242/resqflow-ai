"""Idempotent NDR ingestion from webhooks and TMS polling reconciliation."""

from __future__ import annotations

from typing import Any

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from ..intelligence.orchestrator import ConversationOrchestrator
from ..models.conversation import Conversation
from ..models.shipment import Shipment, ShipmentTimelineEvent
from ..safety.pii import get_safe_logger
from ..schemas.tms import NdrEventPayload
from ..tms.client import TmsClient

logger = get_safe_logger(__name__)


def _build_timeline_metadata(event: NdrEventPayload) -> dict[str, Any]:
    """Return strictly non-PII operational metadata for timeline storage."""
    return {
        "ndr_id": event.ndr_id,
        "reason_code": event.reason_code,
        "attempt_no": event.attempt_no,
        "payment_mode": event.payment_mode,
        "pincode": event.address.pincode,
        "city": event.address.city,
        "brand": event.brand,
    }


def upsert_ndr_event(
    db: Session,
    event: NdrEventPayload,
    *,
    tenant_key_hash: str = "local_default",
    source: str = "poll",
) -> tuple[Shipment, bool]:
    """Insert or idempotently reconcile a tenant-scoped NDR event."""
    id_filters = [Shipment.awb == event.awb]
    if event.ndr_id:
        id_filters.append(Shipment.ndr_id == event.ndr_id)

    existing = db.scalar(
        select(Shipment).where(
            and_(Shipment.tms_api_key_hash == tenant_key_hash, or_(*id_filters))
        )
    )
    items_payload = [item.model_dump(mode="json") for item in event.items]

    if existing is None:
        shipment = Shipment(
            awb=event.awb,
            ndr_id=event.ndr_id,
            brand=event.brand,
            reason_code=event.reason_code,
            courier_remark=event.courier_remark,
            attempt_no=event.attempt_no,
            attempted_at=event.attempted_at,
            payment_mode=event.payment_mode,
            cod_amount=event.cod_amount,
            customer_name=event.customer.name,
            customer_phone=event.customer.phone,
            preferred_language=event.customer.preferred_language,
            address_line1=event.address.line1,
            city=event.address.city,
            pincode=event.address.pincode,
            items_json=items_payload,
            status=event.status or "open",
            tms_api_key_hash=tenant_key_hash,
        )
        db.add(shipment)
        db.flush()

        db.add(
            ShipmentTimelineEvent(
                shipment_id=shipment.id,
                awb=shipment.awb,
                event_type="ndr_ingested",
                actor=source,
                summary=f"Ingested NDR ({event.reason_code or 'UNKNOWN'}) via {source}.",
                metadata_json=_build_timeline_metadata(event),
            )
        )
        db.commit()
        db.refresh(shipment)
        logger.info("Ingested new NDR shipment awb=%s source=%s", shipment.awb, source)
        return shipment, True

    # Deduplicate identical NDR deliveries while allowing genuine new attempts.
    is_new_attempt = bool(
        (event.ndr_id and existing.ndr_id != event.ndr_id)
        or (event.attempt_no > existing.attempt_no)
    )
    if is_new_attempt:
        if event.ndr_id:
            existing.ndr_id = event.ndr_id
        existing.reason_code = event.reason_code or existing.reason_code
        existing.courier_remark = event.courier_remark or existing.courier_remark
        existing.attempt_no = max(existing.attempt_no, event.attempt_no)
        existing.attempted_at = event.attempted_at or existing.attempted_at
        existing.payment_mode = event.payment_mode or existing.payment_mode
        if event.cod_amount is not None:
            existing.cod_amount = event.cod_amount
        if event.status:
            existing.status = event.status

        db.add(
            ShipmentTimelineEvent(
                shipment_id=existing.id,
                awb=existing.awb,
                event_type="ndr_updated",
                actor=source,
                summary=f"Updated NDR attempt #{existing.attempt_no} via {source}.",
                metadata_json=_build_timeline_metadata(event),
            )
        )
        db.commit()
        db.refresh(existing)

    return existing, False


async def poll_and_reconcile_ndrs(
    db: Session,
    tms_client: TmsClient,
    *,
    auto_outreach: bool = False,
    max_pages: int | None = None,
) -> dict[str, int]:
    """Poll paginated open NDRs from TMS and upsert any missed events idempotently.

    When auto_outreach=True (used by the background maintenance cycle), ensures each
    uncontacted, non-opted-out shipment starts exactly one initial outreach conversation
    and never creates duplicate outreach across repeated polling runs.
    """
    if max_pages is not None:
        events = await tms_client.fetch_all_open_ndrs(max_pages=max_pages)
    else:
        events = await tms_client.fetch_all_open_ndrs()
    created_count = 0
    existing_count = 0
    outreach_started = 0
    orchestrator = ConversationOrchestrator(db, tms_client) if auto_outreach else None

    for event in events:
        shipment, created = upsert_ndr_event(
            db,
            event,
            tenant_key_hash=tms_client.key_hash,
            source="tms_poll",
        )
        if created:
            created_count += 1
        else:
            existing_count += 1

        if orchestrator is not None and not shipment.opted_out:
            existing_conv = db.scalar(
                select(Conversation).where(
                    Conversation.shipment_id == shipment.id,
                    Conversation.tms_api_key_hash == shipment.tms_api_key_hash,
                )
            )
            if existing_conv is None:
                orchestrator.start_outreach(shipment)
                outreach_started += 1

    summary: dict[str, int] = {
        "fetched": len(events),
        "created": created_count,
        "existing": existing_count,
    }
    if auto_outreach:
        summary["outreach_started"] = outreach_started
    return summary
