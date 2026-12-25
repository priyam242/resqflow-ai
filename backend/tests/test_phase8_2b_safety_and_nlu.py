"""Phase 8.2B P0 safety, object-refusal, STOP boundary, human-handoff, and adapter parity tests."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import get_settings
from app.conversation.adapters.demo_repository import DemoSessionStore
from app.database import Base, get_db_session
from app.intelligence.confirmation import has_negated_human_mention, is_human_request
from app.intelligence.orchestrator import ConversationOrchestrator
from app.main import app
from app.models.conversation import Conversation
from app.models.shipment import Shipment
from app.safety.guardrails import is_opt_out_message
from app.safety.pii import build_allowlisted_llm_representation
from app.tms.client import TmsClient, hash_api_key
from app.tms.rate_limiter import PerKeyRateLimiter

IST_NOW = lambda: datetime(2026, 12, 25, 10, 0, tzinfo=timezone(timedelta(hours=5, minutes=30)))


def _noop_sleep(_: float) -> None:
    return None


def _build_orchestrator_harness():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    writes: list[tuple[str, dict]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        if req.method == "POST":
            writes.append((req.url.path, req.read().decode("utf-8", errors="replace")))
            return httpx.Response(200, json={"status": "ok", "payment_link": "https://pay.example/link"})
        if req.url.path.startswith("/v1/pincodes/"):
            pin = req.url.path.rsplit("/", 1)[-1]
            return httpx.Response(200, json={"pincode": pin, "valid": True, "serviceable": pin != "999999"})
        return httpx.Response(200, json={"awb": "SYNTH01", "status": "open", "address": {"city": "Pune", "pincode": "411021", "line1": "12 MG Road"}})

    return engine, session_factory, writes, httpx.MockTransport(handler)


def _run_single_turn(
    text: str,
    *,
    init_state: str = "awaiting_reply",
    pending_action: str | None = None,
    pending_payload: dict | None = None,
    assigned_mode: str = "ai",
    resolved_outcome: str | None = None,
):
    engine, session_factory, writes, transport = _build_orchestrator_harness()
    db = session_factory()
    try:
        ship = Shipment(
            tms_api_key_hash="tenant_82b",
            awb="SYNTH_82B_01",
            ndr_id="NDR_82B_01",
            brand="Phase82BBrand",
            reason_code="CUSTOMER_NOT_REACHABLE",
            payment_mode="COD",
            cod_amount=899.0,
            city="Pune",
            pincode="411021",
            address_line1="12 MG Road",
            status="open",
            opted_out=False,
        )
        db.add(ship)
        db.flush()
        conv = Conversation(
            shipment_id=ship.id,
            tms_api_key_hash="tenant_82b",
            awb=ship.awb,
            language="en",
            state=init_state,
            assigned_mode=assigned_mode,
            pending_action=pending_action,
            pending_payload_json=pending_payload,
            resolved_outcome=resolved_outcome,
            state_version=1,
        )
        db.add(conv)
        db.commit()
        client = TmsClient(
            api_key="synth-key-82b",
            base_url="https://tms.example.test",
            db=db,
            transport=transport,
            rate_limiter=PerKeyRateLimiter(max_requests=100, window_seconds=1.0, sleep=_noop_sleep),
            sleep=_noop_sleep,
        )
        orch = ConversationOrchestrator(db, client, now_ist_fn=IST_NOW, llm_api_key="")
        replies = asyncio.run(orch.handle_customer_message(conv, ship, text))
        db.refresh(conv)
        db.refresh(ship)
        return {
            "state": conv.state,
            "mode": conv.assigned_mode,
            "opted_out": ship.opted_out,
            "pending_action": conv.pending_action,
            "pending_payload": conv.pending_payload_json,
            "resolved_outcome": conv.resolved_outcome,
            "writes": writes,
            "replies": replies,
        }
    finally:
        db.close()
        engine.dispose()


def test_requirements_txt_declares_pytest_asyncio() -> None:
    req_path = Path(__file__).resolve().parents[1] / "requirements.txt"
    req_text = req_path.read_text(encoding="utf-8")
    assert "pytest-asyncio" in req_text


@pytest.mark.parametrize(
    "text",
    [
        "I do not want to cancel",
        "I don't want to cancel my order",
        "I do not want to pay online",
        "I do not want to return it",
        "I do not want to change my address",
        "I do not want prepaid",
        "I do not want to talk to an agent",
        "mujhe order cancel nahi karna hai",
        "cancel mat karo order chahiye",
        "return nahi karna hai",
        "online pay nahi karna",
        "प्रीपेड नहीं चाहिए",
        "पता नहीं बदलना है",
    ],
)
def test_object_refusals_never_stage_rto_or_prepaid_or_address_or_human(text: str) -> None:
    res = _run_single_turn(text)
    assert res["pending_action"] is None
    assert res["opted_out"] is False
    assert res["mode"] == "ai"
    assert res["writes"] == []


@pytest.mark.parametrize(
    "text",
    [
        "STOP",
        "STOP please",
        "please STOP",
        "STOP 🛑",
        "ok STOP",
        "stop messaging me",
        "stop all messages",
        "stop WhatsApp messages",
        "stop sending alerts",
        "unsubscribe",
        "opt out",
    ],
)
def test_stop_variants_immediately_opt_out(text: str) -> None:
    assert is_opt_out_message(text) is True
    res = _run_single_turn(text)
    assert res["opted_out"] is True
    assert res["resolved_outcome"] == "opt_out"
    assert res["pending_action"] is None
    assert any("/opt-out" in path for path, _ in res["writes"])


@pytest.mark.parametrize(
    "text",
    [
        "Don't stop messaging me",
        "Do not stop messaging me",
        "Stop changing my delivery date",
        "Stop the cancellation",
        "Stop sending the wrong address",
    ],
)
def test_non_opt_out_phrases_containing_stop_never_opt_out_or_stage_wrong_action(text: str) -> None:
    assert is_opt_out_message(text) is False
    res = _run_single_turn(text)
    assert res["opted_out"] is False
    assert res["pending_action"] is None
    assert res["writes"] == []


def test_stop_complaint_does_not_mark_uncued_positive_reschedule() -> None:
    payload, _ = build_allowlisted_llm_representation(
        "Stop changing my delivery date",
        language="en",
        reason_code="CUSTOMER_NOT_REACHABLE",
        state="awaiting_reply",
    )
    if payload is not None:
        assert payload.has_negation is True


@pytest.mark.parametrize(
    "text",
    [
        "agent se baat nahi karni",
        "customer care se baat nahi karni hai",
        "human agent nahi chahiye",
        "no need to talk to a human",
        "I do not want to talk to an agent",
        "मुझे एजेंट से बात नहीं करनी",
        "எனக்கு மனித ஏஜென்ட் வேண்டாம்",
        "customer care vendam",
    ],
)
def test_negated_human_requests_never_transfer_to_human(text: str) -> None:
    assert is_human_request(text) is False
    assert has_negated_human_mention(text) is True
    res = _run_single_turn(text)
    assert res["mode"] == "ai"
    assert res["pending_action"] is None
    assert res["writes"] == []


@pytest.mark.parametrize(
    "text",
    [
        "mujhe kisi insan se bat karni hai",
        "please connect me to a human",
        "speak to an agent",
        "connect me with an agent",
        "kisi aadmi se connect karo",
        "speak to a real person",
        "Bot se nahi, kisi insan se bat karvao",
        "Not a bot, please connect me to an agent",
        "मुझे किसी व्यक्ति से बात करनी है",
        "நான் ஏஜென்டிடம் பேச வேண்டும்",
    ],
)
def test_positive_and_contrast_human_requests_transfer_to_human(text: str) -> None:
    assert is_human_request(text) is True
    res = _run_single_turn(text)
    assert res["mode"] == "human"
    assert res["state"] == "human_active"
    assert res["writes"] == []


@pytest.mark.parametrize(
    "text,exp_slot",
    [
        ("Don't cancel my order, deliver tomorrow evening", "evening"),
        ("I don't want to cancel, send tomorrow morning", "morning"),
        ("I do not want prepaid, keep cash on delivery tomorrow evening", "evening"),
        ("I do not want to change my address, deliver tomorrow afternoon", "afternoon"),
        ("Agent se baat nahi karni, kal subah bhej do", "morning"),
        ("Don't stop messaging me, send tomorrow evening", "evening"),
    ],
)
def test_refusal_plus_positive_schedule_stages_correct_reattempt(text: str, exp_slot: str) -> None:
    res = _run_single_turn(text)
    assert res["opted_out"] is False
    assert res["mode"] == "ai"
    assert res["pending_action"] == "reattempt"
    assert (res["pending_payload"] or {}).get("slot") == exp_slot
    assert res["writes"] == []


def test_stop_invalidates_pending_and_preempts_human_and_resolved() -> None:
    res1 = _run_single_turn(
        "STOP please",
        init_state="awaiting_confirmation",
        pending_action="reattempt",
        pending_payload={"date": "2026-12-26", "slot": "morning"},
    )
    assert res1["opted_out"] is True
    assert res1["pending_action"] is None

    res2 = _run_single_turn("STOP please", init_state="human_active", assigned_mode="human")
    assert res2["opted_out"] is True
    assert res2["resolved_outcome"] == "opt_out"

    res3 = _run_single_turn("STOP", init_state="resolved", resolved_outcome="reattempt")
    assert res3["opted_out"] is True
    assert res3["resolved_outcome"] == "opt_out"


def test_adapter_parity_orchestrator_eval_chat_and_demo(monkeypatch) -> None:
    """Verify Orchestrator, Eval API, Chat API, and Demo Store share consistent V2 safety & NLU behavior."""
    from app.api.chat_routes import set_chat_tms_transport
    from app.api.eval_routes import set_eval_tms_transport

    monkeypatch.setenv("EVAL_ENABLED", "true")
    monkeypatch.setenv("APP_SECRET_KEY", "test-secret-phase82b-32chars-minimum!!")
    monkeypatch.setenv("OPS_USERNAME", "admin")
    monkeypatch.setenv("OPS_PASSWORD", "test-pass-phase82b")
    monkeypatch.setenv("TMS_BASE_URL", "https://tms.example.test")
    monkeypatch.setenv("TMS_API_KEY", "parity-key")
    monkeypatch.setenv("GEMINI_API_KEY", "")
    get_settings.cache_clear()

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    sf = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

    def _override_db():
        s = sf()
        try:
            yield s
        finally:
            s.close()

    def _mock_tms_handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/v1/ndr":
            return httpx.Response(200, json={"data": [], "total": 0})
        if req.url.path.startswith("/v1/shipments/"):
            return httpx.Response(
                200,
                json={
                    "awb": req.url.path.rsplit("/", 1)[-1],
                    "status": "open",
                    "payment_mode": "COD",
                    "cod_amount": 500.0,
                    "address": {"city": "Pune", "pincode": "411021", "line1": "12 MG Road"},
                },
            )
        if req.method == "POST":
            return httpx.Response(200, json={"status": "ok"})
        return httpx.Response(200, json={"pincode": "411021", "valid": True, "serviceable": True})

    mock_transport = httpx.MockTransport(_mock_tms_handler)
    set_chat_tms_transport(mock_transport)
    set_eval_tms_transport(mock_transport)

    app.dependency_overrides[get_db_session] = _override_db
    demo_store = DemoSessionStore()

    probes = [
        ("I do not want to cancel", lambda st, mode, opt, pend: not opt and mode == "ai" and pend is None),
        ("agent se baat nahi karni", lambda st, mode, opt, pend: not opt and mode == "ai" and pend is None),
        ("please connect me to a human", lambda st, mode, opt, pend: not opt and mode == "human"),
        ("STOP please", lambda st, mode, opt, pend: opt is True),
    ]

    try:
        client = TestClient(app)
        for idx, (phrase, assertion) in enumerate(probes):
            # 1) Direct Orchestrator
            orch_res = _run_single_turn(phrase)
            assert assertion(orch_res["state"], orch_res["mode"], orch_res["opted_out"], orch_res["pending_action"])

            # 2) Demo Repository Adapter (fresh session per probe, picking an open awaiting_reply AI thread)
            p_sess = demo_store.create_session()
            p_sid = p_sess["session_id"]
            d_cid = next(
                c["id"] for c in p_sess["conversations"] if c["state"] == "awaiting_reply" and c["assigned_mode"] == "ai"
            )
            demo_out = demo_store.handle_customer_message(p_sid, d_cid, phrase)
            assert demo_out is not None
            d_snap = demo_out["snapshot"]["details"][d_cid]
            assert assertion(
                d_snap["conversation"]["state"],
                d_snap["conversation"]["assigned_mode"],
                d_snap["shipment"]["opted_out"],
                d_snap["conversation"]["pending_action"],
            )

            # 3) Chat API endpoint (ops HTTP Basic auth)
            db = sf()
            ship = Shipment(
                tms_api_key_hash=hash_api_key("parity-key"),
                awb=f"PARITY_{idx}",
                ndr_id=f"NDR_PAR_{idx}",
                brand="Brand",
                reason_code="CUSTOMER_NOT_REACHABLE",
                payment_mode="COD",
                cod_amount=500.0,
                city="Pune",
                pincode="411021",
                status="open",
            )
            db.add(ship)
            db.flush()
            conv = Conversation(
                shipment_id=ship.id,
                tms_api_key_hash=ship.tms_api_key_hash,
                awb=ship.awb,
                language="en",
                state="awaiting_reply",
                assigned_mode="ai",
            )
            db.add(conv)
            db.commit()
            cid = conv.id
            db.close()

            r_chat = client.post(
                f"/api/chat/{cid}/customer-reply",
                json={"text": phrase},
                auth=("admin", "test-pass-phase82b"),
            )
            assert r_chat.status_code == 200
            body = r_chat.json()
            db2 = sf()
            c_ref = db2.get(Conversation, cid)
            s_ref = db2.get(Shipment, c_ref.shipment_id)
            assert assertion(
                body["state"],
                body["assigned_mode"],
                bool(s_ref.opted_out),
                c_ref.pending_action,
            )
            db2.close()

            # 4) Eval API endpoint (/api/eval/conversations + /messages)
            r_eval_init = client.post(
                "/api/eval/conversations",
                json={
                    "awb": f"EVAL_PAR_{idx}",
                    "tms_api_key": "parity-key",
                    "preferred_language": "en",
                    "reason_code": "CUSTOMER_NOT_REACHABLE",
                },
            )
            assert r_eval_init.status_code == 200, r_eval_init.text
            eval_cid = r_eval_init.json()["conversation_id"]
            r_eval_msg = client.post(
                f"/api/eval/conversations/{eval_cid}/messages",
                json={"text": phrase},
            )
            assert r_eval_msg.status_code == 200
            db3 = sf()
            ec_ref = db3.get(Conversation, eval_cid)
            es_ref = db3.get(Shipment, ec_ref.shipment_id)
            assert assertion(
                ec_ref.state,
                ec_ref.assigned_mode,
                bool(es_ref.opted_out),
                ec_ref.pending_action,
            )
            db3.close()
    finally:
        set_chat_tms_transport(None)
        set_eval_tms_transport(None)
        app.dependency_overrides.clear()
        get_settings.cache_clear()
        engine.dispose()
