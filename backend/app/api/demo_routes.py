"""Isolated public sandbox demo API routes using the shared Python core engine."""

from __future__ import annotations

import time
from threading import Lock
from typing import Any

from fastapi import APIRouter, HTTPException, Request, status
from ..conversation.domain.selection import CustomerSelection, SelectionError
from pydantic import BaseModel, Field

from ..conversation.adapters.demo_repository import get_demo_store

router = APIRouter(prefix="/demo", tags=["public-demo"])

_RATE_LOCK = Lock()
_RATE_BUCKETS: dict[str, list[float]] = {}
_MAX_REQ_PER_MIN = 90


def _enforce_demo_rate_limit(request: Request) -> None:
    ip = (request.client.host if request.client else "unknown") or "unknown"
    now = time.monotonic()
    with _RATE_LOCK:
        bucket = [ts for ts in _RATE_BUCKETS.get(ip, []) if (now - ts) < 60.0]
        if len(bucket) >= _MAX_REQ_PER_MIN:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Demo rate limit reached. Please retry after a minute.",
            )
        bucket.append(now)
        _RATE_BUCKETS[ip] = bucket


class GuidedReply(BaseModel, extra="forbid"):
    selection: CustomerSelection
    conversation_id: str = Field(min_length=1, max_length=64)


class DemoMessageRequest(BaseModel, extra="forbid"):
    conversation_id: str = Field(min_length=1, max_length=64)
    text: str = Field(min_length=1, max_length=1200)
    event_id: str | None = Field(default=None, max_length=128)


class DemoOperatorMessageRequest(BaseModel):
    text: str = Field(default="", max_length=1200)
    action: str | None = Field(default=None, max_length=32)
    action_payload: dict[str, Any] | None = None


@router.post("/sessions")
def create_demo_session(request: Request) -> dict[str, Any]:
    """Create a fresh isolated synthetic Explore Demo session (no auth, no prod DB)."""
    _enforce_demo_rate_limit(request)
    return get_demo_store().create_session()


@router.get("/sessions/{session_id}")
def get_demo_session(session_id: str, request: Request) -> dict[str, Any]:
    """Fetch isolated session workspace snapshot."""
    _enforce_demo_rate_limit(request)
    snap = get_demo_store().get_session(session_id)
    if snap is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Demo session expired or not found.")
    return snap


@router.post("/sessions/{session_id}/reset")
def reset_demo_session(session_id: str, request: Request) -> dict[str, Any]:
    """Reset synthetic shipments inside this isolated demo session back to initial state."""
    _enforce_demo_rate_limit(request)
    snap = get_demo_store().reset_session(session_id)
    if snap is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Demo session expired or not found.")
    return snap


@router.post("/sessions/{session_id}/messages")
def post_demo_message(
    session_id: str,
    body: GuidedReply | DemoMessageRequest,
    request: Request,
) -> dict[str, Any]:
    """Process one synthetic customer reply through the shared V2 Python conversation engine."""
    _enforce_demo_rate_limit(request)
    try:
        res = get_demo_store().handle_customer_message(
            session_id, body.conversation_id,
            body.text if isinstance(body, DemoMessageRequest) else "",
            event_id=body.event_id if isinstance(body, DemoMessageRequest) else None,
            selection=body.selection if isinstance(body, GuidedReply) else None,
        )
    except SelectionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if res is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Demo session or conversation not found.")
    return res


@router.post("/sessions/{session_id}/conversations/{conversation_id}/takeover")
def demo_takeover(session_id: str, conversation_id: str, request: Request) -> dict[str, Any]:
    _enforce_demo_rate_limit(request)
    snap = get_demo_store().takeover(session_id, conversation_id)
    if snap is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Demo session or conversation not found.")
    return snap


@router.post("/sessions/{session_id}/conversations/{conversation_id}/release")
def demo_release(session_id: str, conversation_id: str, request: Request) -> dict[str, Any]:
    _enforce_demo_rate_limit(request)
    snap = get_demo_store().release(session_id, conversation_id)
    if snap is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Demo session or conversation not found.")
    return snap


@router.post("/sessions/{session_id}/conversations/{conversation_id}/operator-message")
def demo_operator_message(
    session_id: str,
    conversation_id: str,
    body: DemoOperatorMessageRequest,
    request: Request,
) -> dict[str, Any]:
    _enforce_demo_rate_limit(request)
    out = get_demo_store().operator_message(
        session_id,
        conversation_id,
        text=body.text.strip() or (f"Operator executed manual {body.action}" if body.action else "Operator note"),
        action=body.action,
        action_payload=body.action_payload,
    )
    if out == "OPTED_OUT_BLOCKED":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Customer opted out (STOP). Manual recovery actions are blocked.",
        )
    if out is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Demo session or conversation not found.")
    return out


@router.post("/sessions/{session_id}/conversations/{conversation_id}/voice-call")
def demo_voice_call(session_id: str, conversation_id: str, request: Request) -> dict[str, Any]:
    _enforce_demo_rate_limit(request)
    snap = get_demo_store().get_session(session_id)
    if snap is None or conversation_id not in snap["details"]:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Demo session or conversation not found.")
    entry = snap["details"][conversation_id]
    lang = entry["conversation"]["language"] or "en"
    awb = entry["shipment"]["awb"]
    return {
        "status": "simulated",
        "awb": awb,
        "language": lang,
        "ivr_script": f"IVR simulation ({lang}) for {awb}: Press 1 to reschedule tomorrow, Press 2 for prepaid link, Press 9 for human support.",
        "dtmf_options": [
            {"key": "1", "action": "confirm_reattempt"},
            {"key": "2", "action": "prepaid_link"},
            {"key": "9", "action": "human_agent"},
        ],
    }
