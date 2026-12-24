"""Env-guarded automated judge evaluation endpoints."""

from __future__ import annotations

import re
from threading import Lock
from typing import Any

import httpx
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..config import get_settings
from ..database import get_db_session
from ..intelligence.orchestrator import ConversationOrchestrator
from ..models.conversation import Conversation
from ..models.shipment import Shipment
from ..safety.crypto import decrypt_secret, encrypt_secret
from ..safety.pii import get_safe_logger
from ..schemas.tms import NdrEventPayload
from ..services.ndr_ingestion import upsert_ndr_event
from ..tms.client import (
    TmsClient,
    TmsClientError,
    TmsPermanentError,
    TmsTimeoutError,
    TmsTransientError,
)

logger = get_safe_logger(__name__)
router = APIRouter(prefix="/eval", tags=["evaluation"])

# Transient in-memory runtime map keyed by conversation_id; never persisted or logged.
_EVAL_KEY_LOCK = Lock()
_EVAL_TENANT_KEYS: dict[str, str] = {}
_EVAL_TMS_TRANSPORT: httpx.AsyncBaseTransport | None = None


def set_eval_tms_transport(transport: httpx.AsyncBaseTransport | None) -> None:
    """Allow deterministic test injection of httpx.MockTransport for eval routes."""
    global _EVAL_TMS_TRANSPORT
    _EVAL_TMS_TRANSPORT = transport


def require_eval_enabled() -> None:
    """Block /api/eval/* completely when EVAL_ENABLED is False."""
    if not get_settings().EVAL_ENABLED:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Evaluation endpoints are disabled.",
        )


class EvalCreateConversationRequest(BaseModel):
    awb: str = Field(min_length=1)
    tms_api_key: str = Field(min_length=1)


class EvalMessageOut(BaseModel):
    text: str


class EvalCreateConversationResponse(BaseModel):
    conversation_id: str
    messages: list[EvalMessageOut]


class EvalTurnRequest(BaseModel):
    text: str


class EvalTurnResponse(BaseModel):
    messages: list[EvalMessageOut]


_AWB_SAFE_RE = re.compile(r"^[A-Za-z0-9_-]{3,64}$")


def _http_exception_from_tms_error(exc: TmsClientError) -> HTTPException:
    """Map upstream TMS errors to accurate, sanitized HTTP responses without tenant leakage."""
    if isinstance(exc, TmsTimeoutError):
        return HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail="Timed out communicating with upstream TMS.",
        )
    if isinstance(exc, TmsTransientError):
        return HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Upstream TMS is temporarily unavailable or rate-limited.",
        )
    if isinstance(exc, TmsPermanentError):
        if exc.status_code == status.HTTP_404_NOT_FOUND:
            return HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Shipment or NDR not found for the supplied TMS key.",
            )
        if exc.status_code in {status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN}:
            return HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Upstream TMS rejected the supplied tenant credentials.",
            )
        if exc.status_code in {status.HTTP_400_BAD_REQUEST, status.HTTP_422_UNPROCESSABLE_CONTENT}:
            return HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid shipment query rejected by upstream TMS.",
            )
        return HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Upstream TMS returned an unexpected client error.",
        )
    return HTTPException(
        status_code=status.HTTP_502_BAD_GATEWAY,
        detail="Failed to communicate with upstream TMS.",
    )


def _build_ndr_event_from_shipment(awb: str, shipment_data: dict[str, Any]) -> NdrEventPayload:
    customer = shipment_data.get("customer") or {}
    address = shipment_data.get("address") or {}
    return NdrEventPayload.model_validate(
        {
            "ndr_id": shipment_data.get("ndr_id"),
            "awb": shipment_data.get("awb") or awb,
            "brand": shipment_data.get("brand"),
            "reason_code": shipment_data.get("reason_code"),
            "courier_remark": shipment_data.get("courier_remark"),
            "attempt_no": shipment_data.get("attempt_no", 1),
            "payment_mode": shipment_data.get("payment_mode"),
            "cod_amount": shipment_data.get("cod_amount"),
            "status": shipment_data.get("status"),
            "customer": customer if isinstance(customer, dict) else {},
            "address": address if isinstance(address, dict) else {},
            "items": shipment_data.get("items") or [],
        }
    )


@router.post(
    "/conversations",
    response_model=EvalCreateConversationResponse,
    dependencies=[Depends(require_eval_enabled)],
)
async def create_eval_conversation(
    body: EvalCreateConversationRequest,
    db: Session = Depends(get_db_session),
) -> EvalCreateConversationResponse:
    """Fetch tenant-scoped NDR details from TMS, start outreach, and return conversation_id."""
    clean_awb = body.awb.strip()
    clean_key = body.tms_api_key.strip()
    if not clean_awb or not _AWB_SAFE_RE.fullmatch(clean_awb):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid AWB format.",
        )
    if not clean_key:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Valid tms_api_key is required.",
        )

    settings = get_settings()
    base_url = settings.TMS_BASE_URL.strip()
    if not base_url:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="TMS_BASE_URL is not configured.",
        )
    tms_client = TmsClient(
        api_key=clean_key,
        base_url=base_url,
        db=db,
        transport=_EVAL_TMS_TRANSPORT,
    )

    try:
        events = await tms_client.fetch_ndr_by_awb(clean_awb)
        if events:
            ndr_event = events[0]
        else:
            shipment_data = await tms_client.get_shipment(clean_awb)
            ndr_event = _build_ndr_event_from_shipment(clean_awb, shipment_data)
    except TmsClientError as exc:
        try:
            db.commit()
        except Exception:  # noqa: BLE001
            db.rollback()
        logger.warning(
            "Eval conversation init TMS error for awb=%s type=%s",
            clean_awb,
            type(exc).__name__,
        )
        raise _http_exception_from_tms_error(exc) from exc

    shipment, _ = upsert_ndr_event(
        db,
        ndr_event,
        tenant_key_hash=tms_client.key_hash,
        source="eval",
    )

    orchestrator = ConversationOrchestrator(db, tms_client)
    conversation, initial_text = orchestrator.start_outreach(shipment)
    conversation.encrypted_tms_key = encrypt_secret(clean_key)
    db.commit()

    with _EVAL_KEY_LOCK:
        _EVAL_TENANT_KEYS[conversation.id] = clean_key

    return EvalCreateConversationResponse(
        conversation_id=conversation.id,
        messages=[EvalMessageOut(text=initial_text)],
    )


@router.post(
    "/conversations/{conversation_id}/messages",
    response_model=EvalTurnResponse,
    dependencies=[Depends(require_eval_enabled)],
)
async def post_eval_message(
    conversation_id: str,
    body: EvalTurnRequest,
    db: Session = Depends(get_db_session),
) -> EvalTurnResponse:
    """Process one customer message synchronously through Adaptive Intelligence & TMS writes."""
    conversation = db.get(Conversation, conversation_id)
    if conversation is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Conversation not found.",
        )

    shipment = db.get(Shipment, conversation.shipment_id)
    if shipment is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Shipment not found for conversation.",
        )

    with _EVAL_KEY_LOCK:
        tenant_api_key = _EVAL_TENANT_KEYS.get(conversation_id, "")

    if not tenant_api_key and conversation.encrypted_tms_key:
        try:
            tenant_api_key = decrypt_secret(conversation.encrypted_tms_key)
            with _EVAL_KEY_LOCK:
                _EVAL_TENANT_KEYS[conversation_id] = tenant_api_key
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to recover tenant TMS credentials.",
            ) from exc

    if not tenant_api_key:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Tenant TMS session key unavailable for this conversation.",
        )

    settings = get_settings()
    base_url = settings.TMS_BASE_URL.strip()
    if not base_url:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="TMS_BASE_URL is not configured.",
        )
    tms_client = TmsClient(
        api_key=tenant_api_key,
        base_url=base_url,
        db=db,
        transport=_EVAL_TMS_TRANSPORT,
    )
    orchestrator = ConversationOrchestrator(db, tms_client)
    replies = await orchestrator.handle_customer_message(conversation, shipment, body.text)

    return EvalTurnResponse(messages=[EvalMessageOut(text=reply) for reply in replies])
