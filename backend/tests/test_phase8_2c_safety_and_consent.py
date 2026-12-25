"""Phase 8.2C generalized communication-consent, false-opt-out prevention, Hindi human escalation, persistence, and adapter parity tests."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import get_settings
from app.conversation.adapters.demo_repository import DemoSessionStore
from app.database import Base, get_db_session
from app.intelligence.orchestrator import ConversationOrchestrator
from app.main import app
from app.models.conversation import Conversation
from app.models.shipment import Shipment
from app.safety.guardrails import is_opt_out_message
from app.services.reminders import process_no_reply_reminders
from app.tms.client import TmsClient, hash_api_key
from app.tms.rate_limiter import PerKeyRateLimiter

IST_NOW = lambda: datetime(2026, 12, 25, 14, 0, tzinfo=timezone(timedelta(hours=5, minutes=30)))


def _noop_sleep(_: float) -> None:
    return None


def _run_dialogue(turns: list[str], *, keep_db: bool = False):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    sf = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    writes: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        if req.method == "POST":
            writes.append(req.url.path)
            return httpx.Response(200, json={"status": "ok", "payment_link": "https://pay.example/link"})
        if req.url.path.startswith("/v1/pincodes/"):
            pin = req.url.path.rsplit("/", 1)[-1]
            return httpx.Response(200, json={"pincode": pin, "valid": True, "serviceable": pin != "999999"})
        return httpx.Response(200, json={"awb": "SYNTH_82C", "status": "open", "address": {"city": "Pune", "pincode": "411021", "line1": "12 MG Road"}})

    db = sf()
    ship = Shipment(
        tms_api_key_hash="tenant_82c",
        awb="SYNTH_82C_01",
        ndr_id="NDR_82C_01",
        brand="Brand82C",
        reason_code="CUSTOMER_NOT_REACHABLE",
        payment_mode="COD",
        cod_amount=950.0,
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
        tms_api_key_hash="tenant_82c",
        awb=ship.awb,
        language="en",
        state="awaiting_reply",
        assigned_mode="ai",
        state_version=1,
    )
    db.add(conv)
    db.commit()
    conv_id = conv.id
    ship_id = ship.id

    client = TmsClient(
        api_key="synth-key-82c",
        base_url="https://tms.example.test",
        db=db,
        transport=httpx.MockTransport(handler),
        rate_limiter=PerKeyRateLimiter(max_requests=100, window_seconds=1.0, sleep=_noop_sleep),
        sleep=_noop_sleep,
    )
    orch = ConversationOrchestrator(db, client, now_ist_fn=IST_NOW, llm_api_key="")
    replies: list[list[str]] = []
    for t in turns:
        if t == "__RELEASE__":
            conv.assigned_mode = "ai"
            conv.state = "awaiting_reply"
            db.commit()
            replies.append([])
            continue
        replies.append(asyncio.run(orch.handle_customer_message(conv, ship, t)))
    db.refresh(conv)
    db.refresh(ship)
    out = {
        "state": conv.state,
        "mode": conv.assigned_mode,
        "opted_out": ship.opted_out,
        "pending_action": conv.pending_action,
        "pending_payload": conv.pending_payload_json,
        "resolved_outcome": conv.resolved_outcome,
        "writes": list(writes),
        "replies": replies,
    }
    db.close()

    if keep_db:
        # Fresh DB session check + reminder suppression check
        db2 = sf()
        c_fresh = db2.get(Conversation, conv_id)
        s_fresh = db2.get(Shipment, ship_id)
        rem_summary = process_no_reply_reminders(db2, reminder_delay_minutes=0)
        out["fresh_opted_out"] = bool(s_fresh.opted_out)
        out["fresh_state"] = c_fresh.state
        out["fresh_pending_action"] = c_fresh.pending_action
        out["reminder_escalated_or_reminded"] = rem_summary.get("reminders_sent", 0) + rem_summary.get("escalated_to_human", 0)
        db2.close()

    engine.dispose()
    return out


@pytest.mark.parametrize(
    "phrase",
    [
        "do not message me",
        "do not message me!",
        "do not message me.",
        "mujhe message mat karo",
        "mujhe message mat karo!",
        "mujhe message mat karo.",
        "Please do not contact me anymore",
        "don't message me again",
        "Ab mujhe koi bhi message mat karna",
        "मुझे अब कोई संदेश मत भेजना",
        "No more messages please",
        "don't send me any more texts",
        "Please don't contact me again",
        "Kindly stop contacting me",
        "Don't send any further messages",
        "No more notifications",
        "Stop sending me reminders",
        "I don't want to receive messages",
        "Please remove me from these updates",
        "Bas ab msg mat karna",
        "Mere ko aur message nahi chahiye",
        "Ab WhatsApp par message mat bhejna",
        "मुझे दोबारा मैसेज मत करना",
        "कृपया संदेश भेजना बंद करें",
        "अब और संदेश नहीं चाहिए",
    ],
)
def test_communication_opt_out_phrases_trigger_persisted_suppression(phrase: str) -> None:
    assert is_opt_out_message(phrase) is True
    res = _run_dialogue([phrase, phrase, "yes"], keep_db=True)
    assert res["opted_out"] is True
    assert res["fresh_opted_out"] is True
    assert res["fresh_pending_action"] is None
    assert len(res["writes"]) == 1
    assert "/opt-out" in res["writes"][0]
    assert res["replies"][1] == []
    assert res["replies"][2] == []
    assert res["reminder_escalated_or_reminded"] == 0


@pytest.mark.parametrize(
    "phrase",
    [
        "I do not want to opt out",
        "I don't want to unsubscribe",
        "Please don't unsubscribe me",
        "Don't stop sending notifications",
        "Do not stop messaging me",
        "Don't block my messages",
        "I still want delivery updates",
        "Keep sending me messages",
        "Messages band mat karna",
        "Mujhe updates milte rehne chahiye",
        "मैसेज बंद मत करना",
        "मुझे अपडेट मिलते रहने चाहिए",
    ],
)
def test_consent_retention_and_negated_opt_out_never_opt_out_or_write(phrase: str) -> None:
    assert is_opt_out_message(phrase) is False
    res = _run_dialogue([phrase], keep_db=True)
    assert res["opted_out"] is False
    assert res["fresh_opted_out"] is False
    assert res["writes"] == []
    assert res["pending_action"] is None
    assert res["mode"] == "ai"


@pytest.mark.parametrize(
    "phrase",
    [
        "मुझे ग्राहक सेवा से बात करनी है",
        "कस्टमर सपोर्ट से बात करवाइए",
        "किसी कर्मचारी से बात कराओ",
        "मुझे प्रतिनिधि से जोड़िए",
        "मुझे असली इंसान से बात करनी है",
        "Customer support se connect karo",
        "Kisi representative se baat karao",
        "Support team ko connect karo",
        "Can someone from your team help me?",
        "Can I speak with a real person?",
    ],
)
def test_hindi_hinglish_english_human_escalation_transfers_cleanly(phrase: str) -> None:
    res = _run_dialogue([phrase])
    assert res["mode"] == "human"
    assert res["state"] == "human_active"
    assert res["writes"] == []


@pytest.mark.parametrize(
    "phrase",
    [
        "ग्राहक सेवा से बात नहीं करनी",
        "Agent nahi chahiye",
        "No need for customer support",
        "Please do not transfer me",
        "I would rather not speak to a person",
    ],
)
def test_negated_human_escalation_never_transfers(phrase: str) -> None:
    res = _run_dialogue([phrase])
    assert res["mode"] == "ai"
    assert res["state"] != "human_active"
    assert res["writes"] == []


@pytest.mark.parametrize(
    "turns,exp_opt,exp_outcome,exp_writes",
    [
        (["kal morning", "STOP please", "haan"], True, "opt_out", ["/opt-out"]),
        (["kal morning", "do not message me", "yes"], True, "opt_out", ["/opt-out"]),
        (["kal morning", "mujhe message mat karo", "haan"], True, "opt_out", ["/opt-out"]),
        (["kal morning", "No more messages please", "yes"], True, "opt_out", ["/opt-out"]),
        (["cancel my order", "stop messaging me", "yes"], True, "opt_out", ["/opt-out"]),
        (["address change karna hai", "STOP", "411021"], True, "opt_out", ["/opt-out"]),
        (["payment link bhejo", "don't contact me again", "yes"], True, "opt_out", ["/opt-out"]),
        (["human agent", "STOP", "__RELEASE__", "yes"], True, "opt_out", ["/opt-out"]),
        (["kal morning", "haan lekin shaam", "haan"], False, "reattempt", ["/reattempt"]),
        (["kal morning", "haan lekin 6 baje", "yes"], False, None, []),
        (["I do not want to opt out", "I still want my delivery"], False, None, []),
        (["mujhe order cancel nahi karna", "kal sham delivery karna", "haan"], False, "reattempt", ["/reattempt"]),
    ],
)
def test_mandatory_critical_state_machine_sequences(
    turns: list[str],
    exp_opt: bool,
    exp_outcome: str | None,
    exp_writes: list[str],
) -> None:
    res = _run_dialogue(turns, keep_db=True)
    assert res["opted_out"] is exp_opt
    assert res["fresh_opted_out"] is exp_opt
    assert res["resolved_outcome"] == exp_outcome
    assert len(res["writes"]) == len(exp_writes)
    for w_actual, w_substr in zip(res["writes"], exp_writes):
        assert w_substr in w_actual


def test_cross_adapter_parity_for_82c_critical_inputs(monkeypatch) -> None:
    """Confirm Orchestrator, DemoSessionStore, /api/chat, and /api/eval agree on 8.2C critical probes."""
    from app.api.chat_routes import set_chat_tms_transport
    from app.api.eval_routes import set_eval_tms_transport

    monkeypatch.setenv("EVAL_ENABLED", "true")
    monkeypatch.setenv("APP_SECRET_KEY", "test-secret-phase82c-32chars-minimum!!")
    monkeypatch.setenv("OPS_USERNAME", "admin")
    monkeypatch.setenv("OPS_PASSWORD", "test-pass-phase82c")
    monkeypatch.setenv("TMS_BASE_URL", "https://tms.example.test")
    monkeypatch.setenv("TMS_API_KEY", "parity-82c-key")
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
        ("do not message me", lambda st, mode, opt, pend: opt is True and pend is None),
        ("mujhe message mat karo", lambda st, mode, opt, pend: opt is True and pend is None),
        ("I do not want to opt out", lambda st, mode, opt, pend: opt is False and mode == "ai" and pend is None),
        ("मुझे ग्राहक सेवा से बात करनी है", lambda st, mode, opt, pend: opt is False and mode == "human"),
    ]

    try:
        client = TestClient(app)
        for idx, (phrase, check) in enumerate(probes):
            p_sess = demo_store.create_session()
            p_sid = p_sess["session_id"]
            d_cid = next(
                c["id"] for c in p_sess["conversations"] if c["state"] == "awaiting_reply" and c["assigned_mode"] == "ai"
            )
            demo_out = demo_store.handle_customer_message(p_sid, d_cid, phrase)
            assert demo_out is not None
            d_snap = demo_out["snapshot"]["details"][d_cid]
            assert check(
                d_snap["conversation"]["state"],
                d_snap["conversation"]["assigned_mode"],
                d_snap["shipment"]["opted_out"],
                d_snap["conversation"]["pending_action"],
            )

            db = sf()
            ship = Shipment(
                tms_api_key_hash=hash_api_key("parity-82c-key"),
                awb=f"PAR82C_{idx}",
                ndr_id=f"NDR82C_{idx}",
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
                auth=("admin", "test-pass-phase82c"),
            )
            assert r_chat.status_code == 200
            db2 = sf()
            c_ref = db2.get(Conversation, cid)
            s_ref = db2.get(Shipment, c_ref.shipment_id)
            assert check(c_ref.state, c_ref.assigned_mode, bool(s_ref.opted_out), c_ref.pending_action)
            db2.close()

            r_eval = client.post(
                "/api/eval/conversations",
                json={"awb": f"EVAL82C_{idx}", "tms_api_key": "parity-82c-key", "preferred_language": "en", "reason_code": "CUSTOMER_NOT_REACHABLE"},
            )
            assert r_eval.status_code == 200
            eval_cid = r_eval.json()["conversation_id"]
            assert client.post(f"/api/eval/conversations/{eval_cid}/messages", json={"text": phrase}).status_code == 200
            db3 = sf()
            ec = db3.get(Conversation, eval_cid)
            es = db3.get(Shipment, ec.shipment_id)
            assert check(ec.state, ec.assigned_mode, bool(es.opted_out), ec.pending_action)
            db3.close()
    finally:
        set_chat_tms_transport(None)
        set_eval_tms_transport(None)
        app.dependency_overrides.clear()
        get_settings.cache_clear()
        engine.dispose()


def test_discovered_unknown_bugs_regression_82c() -> None:
    """Permanent regression protection for newly discovered Phase 8.2C NLU & safety edge cases."""
    for h_phrase in ["प्रतिनिधि से तुरंत जोड़ें", "मुझे किसी सपोर्ट अधिकारी से बात कराओ"]:
        res_h = _run_dialogue([h_phrase])
        assert res_h["mode"] == "human"
        assert res_h["state"] == "human_active"
        assert res_h["writes"] == []

    for ref_phrase in [
        "Don't mark my COD order for RTO",
        "Prepaid link ki zaroorat nahi hai",
        "I refuse to cancel this delivery",
        "I decline cancellation of my order",
        "I do not want to update address",
    ]:
        res_r = _run_dialogue([ref_phrase])
        assert res_r["pending_action"] is None
        assert res_r["opted_out"] is False
        assert res_r["writes"] == []

    res_hi_neg = _run_dialogue(["घर पर नहीं रहूँगा कल"])
    assert res_hi_neg["pending_action"] is None
    assert res_hi_neg["writes"] == []

    res_but_nahi = _run_dialogue(["kal shaam", "yes but nahi"])
    assert res_but_nahi["state"] == "awaiting_reply"
    assert res_but_nahi["writes"] == []

    res_mix = _run_dialogue(["Prepaid mat bhejo, tomorrow evening delivery", "ok"])
    assert res_mix["state"] == "resolved"
    assert res_mix["resolved_outcome"] == "reattempt"
    assert len(res_mix["writes"]) == 1

    res_addr = _run_dialogue(["House 19 Civic Lines, 41102", "411021", "yes"])
    assert res_addr["state"] == "resolved"
    assert res_addr["resolved_outcome"] == "address_update"
    assert len(res_addr["writes"]) == 1

    # Freshly discovered opt-out, multi-clause Hindi, and object-RTO phrasings
    for p in ["Please stop contacting my number now", "Kripya WhatsApp reminders band kar dijiye"]:
        res_opt = _run_dialogue([p])
        assert res_opt["opted_out"] is True
        assert res_opt["resolved_outcome"] == "opt_out"

    for t_mix in [
        "रद्द बिल्कुल मत करो, कल शाम भेज दीजिए",
        "ऑनलाइन पेमेंट मत भेजना, परसों सुबह भेजें",
    ]:
        res_m = _run_dialogue([t_mix, "haan"])
        assert res_m["state"] == "resolved"
        assert res_m["resolved_outcome"] == "reattempt"
        assert len(res_m["writes"]) == 1

    for t_rto in ["Return this shipment back please", "No, cancel this parcel immediately"]:
        res_rto = _run_dialogue([t_rto, "yes cancel"])
        assert res_rto["state"] == "resolved"
        assert res_rto["resolved_outcome"] == "rto"
        assert len(res_rto["writes"]) == 1
