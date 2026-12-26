"""Interactive customer WhatsApp simulator endpoint for live demo & testing."""

from __future__ import annotations

from typing import Any

import httpx
from fastapi import APIRouter, Depends, HTTPException, status
from ..conversation.domain.selection import CustomerSelection, SelectionError
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..config import get_settings
from ..database import get_db_session
from ..intelligence.orchestrator import ConversationOrchestrator
from ..models.conversation import Conversation
from ..models.shipment import Shipment
from ..safety.auth import require_ops_auth
from ..safety.crypto import decrypt_secret
from ..tms.client import TmsClient

router = APIRouter(
    prefix="/chat",
    tags=["chat-simulator"],
    dependencies=[Depends(require_ops_auth)],
)

_CHAT_TMS_TRANSPORT: httpx.AsyncBaseTransport | None = None


def set_chat_tms_transport(transport: httpx.AsyncBaseTransport | None) -> None:
    """Allow test injection of httpx.MockTransport for interactive chat endpoint."""
    global _CHAT_TMS_TRANSPORT
    _CHAT_TMS_TRANSPORT = transport


class GuidedReply(BaseModel, extra="forbid"):
    selection: CustomerSelection


class CustomerReplyRequest(BaseModel, extra="forbid"):
    text: str = Field(min_length=1)


@router.post("/{conversation_id}/customer-reply")
async def simulate_customer_reply(
    conversation_id: str,
    body: GuidedReply | CustomerReplyRequest,
    db: Session = Depends(get_db_session),
) -> dict[str, Any]:
    """Process a live simulated customer reply through the 3-Gate Adaptive pipeline."""
    conv = db.get(Conversation, conversation_id)
    if conv is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found.")
    ship = db.get(Shipment, conv.shipment_id)
    if ship is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Shipment not found.")

    settings = get_settings()
    api_key = ""
    if conv.encrypted_tms_key:
        try:
            api_key = decrypt_secret(conv.encrypted_tms_key)
        except ValueError:
            api_key = ""
    if not api_key:
        api_key = settings.TMS_API_KEY.strip()

    base_url = settings.TMS_BASE_URL.strip()
    if not base_url:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="TMS_BASE_URL is not configured.",
        )
    tms_client = TmsClient(
        api_key=api_key,
        base_url=base_url,
        db=db,
        transport=_CHAT_TMS_TRANSPORT,
    )
    orch = ConversationOrchestrator(db, tms_client)
    try:
        replies = await orch.handle_customer_message(
            conv, ship, body.text if isinstance(body, CustomerReplyRequest) else "",
            selection=body.selection if isinstance(body, GuidedReply) else None,
        )
    except SelectionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    return {
        "conversation_id": conv.id,
        "state": conv.state,
        "assigned_mode": conv.assigned_mode,
        "resolved_outcome": conv.resolved_outcome,
        "messages": [{"text": r} for r in replies],
    }
