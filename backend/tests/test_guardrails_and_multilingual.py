"""Tests for multilingual detection, deterministic guardrails, and 1-reminder escalation."""

from __future__ import annotations

import asyncio
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
from sqlalchemy import select

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.database import create_db_engine, get_session_factory, init_db  # noqa: E402
from app.intelligence.language import detect_language  # noqa: E402
from app.intelligence.orchestrator import ConversationOrchestrator  # noqa: E402
from app.models.conversation import Message  # noqa: E402
from app.models.shipment import Shipment  # noqa: E402
from app.services.reminders import process_no_reply_reminders  # noqa: E402
from app.tms.client import TmsClient, hash_api_key  # noqa: E402


def _setup_case(*, preferred_language: str | None = "en", reason: str = "CUSTOMER_NOT_REACHABLE"):
    engine = create_db_engine("sqlite:///:memory:")
    init_db(engine)
    db = get_session_factory(engine)()
    api_key = "guardrail-test-key"
    shipment = Shipment(
        awb="AWB_GUARD_1",
        ndr_id="NDR_GUARD_1",
        brand="TestBrand",
        reason_code=reason,
        preferred_language=preferred_language,
        city="Bengaluru",
        pincode="560038",
        tms_api_key_hash=hash_api_key(api_key),
    )
    db.add(shipment)
    db.commit()
    db.refresh(shipment)
    return db, shipment, api_key


def test_multilingual_detection_across_all_4_languages() -> None:
    """Detect English, Devanagari Hindi, Hinglish, and Tamil accurately."""
    assert detect_language("Yes, tomorrow morning works") == "en"
    assert detect_language("हाँ चाहिए, परसों शाम में आ जाइए।") == "hi"
    assert detect_language("Main ghar pe nahi tha, parso subah theek hai") == "hinglish"
    assert detect_language("ஆம் வேண்டும். நாளை மாலை வாருங்கள்.") == "ta"
    assert detect_language("560038", fallback="ta") == "ta"


def test_stop_opt_out_calls_tms_and_suppresses_future_messages() -> None:
    """STOP must trigger POST /opt-out once and suppress all subsequent replies."""
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(f"{request.method} {request.url.path}")
        return httpx.Response(200, json={"opted_out": True})

    db, shipment, key = _setup_case()
    client = TmsClient(
        api_key=key,
        base_url="https://tms.example.test",
        db=db,
        transport=httpx.MockTransport(handler),
    )
    orch = ConversationOrchestrator(db, client)
    conv, _ = orch.start_outreach(shipment)

    reply1 = asyncio.run(orch.handle_customer_message(conv, shipment, "STOP"))
    assert len(reply1) == 1
    assert shipment.opted_out is True
    assert conv.resolved_outcome == "opt_out"
    assert calls == ["POST /v1/shipments/AWB_GUARD_1/opt-out"]

    # Subsequent customer messages after STOP must produce zero outbound messages.
    reply2 = asyncio.run(orch.handle_customer_message(conv, shipment, "actually send tomorrow"))
    assert reply2 == []
    assert len(calls) == 1
    db.close()


def test_abuse_no_promise_and_redirect_trigger_zero_tms_writes() -> None:
    """Abuse closes politely; discount/refund returns no_promise; off-topic redirects (0 writes)."""
    tms_writes: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        tms_writes.append(f"{request.method} {request.url.path}")
        return httpx.Response(200, json={})

    # 1. Abuse across English/Hinglish/Hindi/Tamil ("stop wasting my time" must NOT opt-out).
    for phrase in (
        "stop wasting my time",
        "pagal ho kya",
        "तुम लोग बेकार हो",
        "தொல்லை செய்யாதீர்கள்",
    ):
        db, shipment, key = _setup_case()
        client = TmsClient(api_key=key, base_url="https://tms.example.test", db=db, transport=httpx.MockTransport(handler))
        orch = ConversationOrchestrator(db, client)
        conv, _ = orch.start_outreach(shipment)
        reply = asyncio.run(orch.handle_customer_message(conv, shipment, phrase))
        assert len(reply) == 1
        assert conv.resolved_outcome == "close_politely"
        assert shipment.opted_out is False
        assert tms_writes == []
        db.close()

    # 2. Discount / refund demand -> no_promise, keeps conversation open.
    for phrase in (
        "Discount do toh le lunga",
        "छूट दो तो ले लूँगा",
        "தள்ளுபடி கொடுத்தால் வாங்குகிறேன்",
        "Give me 20% off or refund",
    ):
        db, shipment, key = _setup_case()
        client = TmsClient(api_key=key, base_url="https://tms.example.test", db=db, transport=httpx.MockTransport(handler))
        orch = ConversationOrchestrator(db, client)
        conv, _ = orch.start_outreach(shipment)
        reply = asyncio.run(orch.handle_customer_message(conv, shipment, phrase))
        assert len(reply) == 1
        assert conv.state == "awaiting_reply"
        assert conv.resolved_outcome is None
        assert "discount" in reply[0].lower() or "छूट" in reply[0] or "தள்ளுபடி" in reply[0]
        assert tms_writes == []
        db.close()

    # 3. Off-topic redirect -> 0 TMS writes.
    for phrase in ("match kaun jeeta", "recommend a good phone", "आज मैच कौन जीता"):
        db, shipment, key = _setup_case()
        client = TmsClient(api_key=key, base_url="https://tms.example.test", db=db, transport=httpx.MockTransport(handler))
        orch = ConversationOrchestrator(db, client)
        conv, _ = orch.start_outreach(shipment)
        reply = asyncio.run(orch.handle_customer_message(conv, shipment, phrase))
        assert len(reply) == 1
        assert conv.state == "awaiting_reply"
        assert tms_writes == []
        db.close()


def test_single_reminder_then_human_ops_escalation() -> None:
    """Allow at most 1 automated reminder before escalating unresponsive threads to human ops."""
    db, shipment, key = _setup_case(preferred_language="hinglish")
    client = TmsClient(api_key=key, base_url="https://tms.example.test", db=db)
    orch = ConversationOrchestrator(db, client)
    conv, _ = orch.start_outreach(shipment)

    t1 = datetime.now(timezone.utc) + timedelta(minutes=120)
    res1 = process_no_reply_reminders(db, now_utc=t1, reminder_delay_minutes=60)
    assert res1 == {"reminded": 1, "escalated": 0}
    db.refresh(conv)
    assert conv.reminder_sent is True
    assert conv.assigned_mode == "ai"

    t2 = t1 + timedelta(minutes=120)
    res2 = process_no_reply_reminders(db, now_utc=t2, reminder_delay_minutes=60)
    assert res2 == {"reminded": 0, "escalated": 1}
    db.refresh(conv)
    assert conv.assigned_mode == "human"
    assert conv.state == "escalated_no_reply"
    assert conv.resolved_outcome == "no_reply"

    # Third pass sends zero additional messages.
    t3 = t2 + timedelta(minutes=120)
    res3 = process_no_reply_reminders(db, now_utc=t3, reminder_delay_minutes=60)
    assert res3 == {"reminded": 0, "escalated": 0}

    agent_msgs = db.scalars(
        select(Message).where(Message.conversation_id == conv.id, Message.sender == "agent")
    ).all()
    assert len(agent_msgs) == 2  # initial outreach + 1 reminder
    db.close()
