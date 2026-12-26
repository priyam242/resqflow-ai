"""Single-reminder and human escalation service for unresponsive conversations."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..intelligence import templates
from ..intelligence.language import LanguageCode
from ..models.conversation import Conversation, Message
from ..models.shipment import Shipment, ShipmentTimelineEvent


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def process_no_reply_reminders(
    db: Session,
    *,
    now_utc: datetime | None = None,
    reminder_delay_minutes: int | None = None,
) -> dict[str, int]:
    """Send at most 1 polite reminder, then escalate unresponsive threads to human ops."""
    current_time = now_utc or datetime.now(timezone.utc)
    delay_mins = (
        reminder_delay_minutes
        if reminder_delay_minutes is not None
        else get_settings().REMINDER_DELAY_MINUTES
    )
    cutoff = current_time - timedelta(minutes=delay_mins)

    open_convs = db.scalars(
        select(Conversation).where(
            Conversation.assigned_mode == "ai",
            Conversation.state.in_(["awaiting_reply", "awaiting_confirmation", "awaiting_pincode", "awaiting_slot", "awaiting_date"]),
        ).with_for_update(skip_locked=True)
    ).all()

    reminded = 0
    escalated = 0

    for conv in open_convs:
        shipment = db.get(Shipment, conv.shipment_id)
        if shipment is None or shipment.opted_out:
            continue

        last_msg = db.scalar(
            select(Message)
            .where(Message.conversation_id == conv.id)
            .order_by(Message.id.desc())
        )
        last_activity = _ensure_utc(last_msg.created_at) if last_msg else _ensure_utc(conv.started_at)
        # A release after a timeout gives the customer a full response window.
        if last_msg and conv.reminder_sent and conv.updated_at:
            last_activity = max(last_activity, _ensure_utc(conv.updated_at))
        if last_activity > cutoff:
            continue

        if not conv.reminder_sent:
            lang: LanguageCode = (conv.language or "en")  # type: ignore[assignment]
            reminder_text = templates.single_reminder(lang)
            conv.reminder_sent = True
            db.add(
                Message(
                    conversation_id=conv.id,
                    sender="agent",
                    text=reminder_text,
                    intent_detected="single_reminder",
                    resolution_source="template",
                    created_at=current_time,
                )
            )
            db.add(
                ShipmentTimelineEvent(
                    shipment_id=shipment.id,
                    awb=shipment.awb,
                    event_type="reminder_sent",
                    actor="reminder_worker",
                    summary="Sent single automated reminder after inactivity threshold.",
                )
            )
            reminded += 1
        else:
            conv.state_version = (conv.state_version or 1) + 1
            conv.assigned_mode = "human"
            conv.state = "escalated_no_reply"
            conv.resolved_outcome = "no_reply"
            # Do NOT set resolved_at: escalating an unanswered thread to human ops is NOT resolved.
            conv.resolved_at = None
            db.add(
                ShipmentTimelineEvent(
                    shipment_id=shipment.id,
                    awb=shipment.awb,
                    event_type="escalated_no_reply",
                    actor="reminder_worker",
                    summary="Escalated to human ops desk after no reply to single reminder.",
                )
            )
            escalated += 1

    db.commit()
    return {"reminded": reminded, "escalated": escalated}
