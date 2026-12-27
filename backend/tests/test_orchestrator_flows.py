"""Multi-turn confirmation flows, 3-gate routing, and PII-masked LLM fallback tests."""

from __future__ import annotations

import asyncio
import json
import sys
from datetime import date
from pathlib import Path

import httpx
from sqlalchemy import select

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.database import create_db_engine, get_session_factory, init_db  # noqa: E402
from app.intelligence.orchestrator import ConversationOrchestrator  # noqa: E402
from app.models.patterns import ApprovedPattern, PatternCandidate  # noqa: E402
from app.models.shipment import Shipment  # noqa: E402
from app.tms.client import TmsClient, hash_api_key  # noqa: E402


def _make_orchestrator(
    handler,
    *,
    preferred_language: str = "en",
    reason_code: str = "CUSTOMER_NOT_REACHABLE",
    today_ist: date = date(2026, 12, 21),  # Monday
    llm_handler=None,
    llm_api_key: str | None = None,
):
    engine = create_db_engine("sqlite:///:memory:")
    init_db(engine)
    db = get_session_factory(engine)()
    api_key = "orch-test-key"
    shipment = Shipment(
        awb="AWB_FLOW_1",
        ndr_id="NDR_FLOW_1",
        brand="TestBrand",
        reason_code=reason_code,
        preferred_language=preferred_language,
        city="Pune",
        pincode="411001",
        tms_api_key_hash=hash_api_key(api_key),
    )
    db.add(shipment)
    db.commit()
    db.refresh(shipment)

    async def noop_sleep(_: float) -> None:
        return None

    client = TmsClient(
        api_key=api_key,
        base_url="https://tms.example.test",
        db=db,
        transport=httpx.MockTransport(handler),
        sleep=noop_sleep,
    )
    orch = ConversationOrchestrator(
        db,
        client,
        today_ist_fn=lambda: today_ist,
        llm_transport=httpx.MockTransport(llm_handler) if llm_handler else None,
        llm_api_key=llm_api_key,
    )
    return db, shipment, orch


def test_reattempt_confirmation_and_sunday_rejection() -> None:
    """Sunday dates must be rejected deterministically; valid confirmed reattempts call TMS."""
    tms_calls: list[tuple[str, dict]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8") or "{}")
        tms_calls.append((request.url.path, body))
        return httpx.Response(200, json={"status": "reattempt_scheduled"})

    # Today = Saturday Dec 26, 2026 -> tomorrow ("kal") is Sunday Dec 27!
    db, shipment, orch = _make_orchestrator(
        handler, preferred_language="hi", today_ist=date(2026, 12, 26)
    )
    conv, _ = orch.start_outreach(shipment)

    r1 = asyncio.run(orch.handle_customer_message(conv, shipment, "हाँ चाहिए, कल शाम में आ जाइए।"))
    assert "रविवार" in r1[0] or "2026-12-28" in r1[0]
    assert tms_calls == []  # Never write Sunday to TMS without valid date confirmation!

    r2 = asyncio.run(orch.handle_customer_message(conv, shipment, "हाँ, सही है"))
    assert len(tms_calls) == 1
    assert tms_calls[0][0] == "/v1/shipments/AWB_FLOW_1/reattempt"
    assert tms_calls[0][1]["date"] != "2026-12-27"
    assert tms_calls[0][1]["slot"] == "evening"
    assert conv.resolved_outcome == "reattempt"
    assert "पुष्टि" in r2[0]
    db.close()


def test_address_update_rejects_5_digit_pincode_then_completes_on_correction() -> None:
    """Reject 5-digit pincode, preserve line1+landmark, verify valid pincode, then confirm write."""
    tms_calls: list[tuple[str, str, dict]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/v1/pincodes/411021":
            tms_calls.append(("GET", request.url.path, {}))
            return httpx.Response(200, json={"pincode": "411021", "serviceable": True})
        if request.method == "POST" and request.url.path == "/v1/shipments/AWB_FLOW_1/address":
            body = json.loads(request.content.decode("utf-8") or "{}")
            tms_calls.append(("POST", request.url.path, body))
            return httpx.Response(200, json={"status": "address_updated"})
        return httpx.Response(404)

    db, shipment, orch = _make_orchestrator(
        handler, preferred_language="hinglish", reason_code="ADDRESS_ISSUE"
    )
    conv, _ = orch.start_outreach(shipment)

    r1 = asyncio.run(
        orch.handle_customer_message(
            conv, shipment, "Address galat hai. Plot 9, MG Road, Mandir ke paas, pincode 41102"
        )
    )
    assert conv.state == "awaiting_pincode"
    assert "41102" in r1[0]
    assert tms_calls == []  # 5-digit rejected locally without wasting TMS quota!

    r2 = asyncio.run(orch.handle_customer_message(conv, shipment, "Sorry, 411021 hai"))
    assert conv.state == "awaiting_confirmation"
    assert "411021" in r2[0]
    assert tms_calls == [("GET", "/v1/pincodes/411021", {})]

    asyncio.run(orch.handle_customer_message(conv, shipment, "Haan sahi hai"))
    assert conv.resolved_outcome == "address_update"
    post_calls = [c for c in tms_calls if c[0] == "POST"]
    assert len(post_calls) == 1
    assert post_calls[0][2]["line1"] == "Plot 9, MG Road"
    assert post_calls[0][2]["landmark"] == "Mandir"
    assert post_calls[0][2]["pincode"] == "411021"
    db.close()


def test_prepaid_rto_and_human_takeover_suppression() -> None:
    """Verify prepaid (no invented URL), RTO confirmation, and human takeover silence."""
    tms_calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        tms_calls.append(request.url.path)
        return httpx.Response(200, json={"ok": True})

    # Prepaid flow
    db, shipment, orch = _make_orchestrator(handler, reason_code="COD_NOT_READY")
    conv, _ = orch.start_outreach(shipment)
    r1 = asyncio.run(orch.handle_customer_message(conv, shipment, "UPI link bhej do"))
    assert "http" not in r1[0].lower()  # Never invent payment link!
    assert conv.state == "awaiting_confirmation"
    asyncio.run(orch.handle_customer_message(conv, shipment, "Haan sahi hai"))
    assert tms_calls == ["/v1/shipments/AWB_FLOW_1/payment-mode"]
    assert conv.resolved_outcome == "prepaid"
    db.close()

    # RTO + Human Takeover suppression
    tms_calls.clear()
    db2, shipment2, orch2 = _make_orchestrator(handler)
    conv2, _ = orch2.start_outreach(shipment2)
    asyncio.run(orch2.handle_customer_message(conv2, shipment2, "I never ordered this, cancel it"))
    assert conv2.state == "awaiting_confirmation"
    asyncio.run(orch2.handle_customer_message(conv2, shipment2, "Yes, correct"))
    assert tms_calls == ["/v1/shipments/AWB_FLOW_1/rto"]
    assert conv2.resolved_outcome == "rto"

    # Human takeover active -> AI must stay silent
    conv2.assigned_mode = "human"
    conv2.state = "human_active"
    db2.commit()
    silent = asyncio.run(orch2.handle_customer_message(conv2, shipment2, "Anyone there?"))
    assert silent == []
    db2.close()


def test_gate2_approved_pattern_and_gate3_pii_masked_llm_fallback() -> None:
    """Gate 2 matches approved structured cue KB at 0 LLM cost; Gate 3 masks PII before Gemini."""
    # Gate 2 test (structured cue signature + relative day_offset resolved against today_ist=Mon Dec 21)
    db, shipment, orch = _make_orchestrator(lambda _r: httpx.Response(200, json={}))
    db.add(
        ApprovedPattern(
            pattern_text="cues en ask_dispatch time_after_sunset",
            normalized_pattern="cues en ask_dispatch time_after_sunset",
            language="en",
            intent="reattempt",
            slots_json={
                "cue_tags": ["ask_dispatch", "time_after_sunset"],
                "has_negation": False,
                "has_uncertainty": False,
                "allowed_states": ["awaiting_reply"],
                "day_offset": 1,
                "slot": "evening",
            },
            approved_by="ops_lead",
            is_active=True,
        )
    )
    db.commit()
    conv, _ = orch.start_outreach(shipment)
    reply = asyncio.run(
        orch.handle_customer_message(conv, shipment, "Please dispatch after sunset")
    )
    assert conv.state == "awaiting_confirmation"
    assert conv.llm_calls_count == 0
    assert "2026-12-22" in reply[0]
    db.close()

    # Gate 3 test (novel phrasing + embedded phone number must be scrubbed!)
    captured_bodies: list[str] = []

    def fake_gemini(request: httpx.Request) -> httpx.Response:
        captured_bodies.append(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "text": json.dumps(
                                        {
                                            "intent": "reattempt",
                                            "day_offset": 1,
                                            "slot": "evening",
                                            "confidence": 0.92,
                                        }
                                    )
                                }
                            ]
                        }
                    }
                ],
                "usageMetadata": {"promptTokenCount": 100, "candidatesTokenCount": 30},
            },
        )

    db2, shipment2, orch2 = _make_orchestrator(
        lambda _r: httpx.Response(200, json={}),
        llm_handler=fake_gemini,
        llm_api_key="dummy-gemini-test-key",
    )
    conv2, _ = orch2.start_outreach(shipment2)
    novel_msg = "Dispatch after sunset on my number 9876543210 works fine"
    r_llm = asyncio.run(orch2.handle_customer_message(conv2, shipment2, novel_msg))

    assert len(captured_bodies) == 1
    assert "9876543210" not in captured_bodies[0]
    assert "3210" not in captured_bodies[0]
    assert "Dispatch after sunset" not in captured_bodies[0]
    assert "ask_dispatch" in captured_bodies[0]
    assert "time_after_sunset" in captured_bodies[0]
    assert conv2.llm_calls_count == 1
    assert 0 < conv2.estimated_cost_inr < 1.0  # Far below INR 10 threshold!
    assert "2026-12-22" in r_llm[0]

    candidate = db2.scalar(select(PatternCandidate))
    assert candidate is not None
    assert candidate.status == "pending_approval"
    assert "9876543210" not in candidate.scrubbed_sample
    assert "3210" not in candidate.scrubbed_sample
    assert "Dispatch after sunset" not in candidate.scrubbed_sample
    assert candidate.scrubbed_sample.startswith("cues ")
    db2.close()


def test_guided_schedule_requires_matching_fresh_confirmation():
    import pytest
    from app.conversation.domain.selection import CustomerSelection, SelectionError
    writes = []

    def handler(req):
        writes.append(json.loads(req.content))
        return httpx.Response(200, json={"status": "reattempt_scheduled"})

    db, ship, orch = _make_orchestrator(handler, preferred_language="hi", today_ist=date(2026, 12, 26))
    conv, _ = orch.start_outreach(ship)

    def turn(choice, **kwargs):
        sel = CustomerSelection(choice=choice, revision=kwargs.pop("revision", conv.state_version), **kwargs)
        return asyncio.run(orch.handle_customer_message(conv, ship, "", selection=sel))

    with pytest.raises(SelectionError):
        turn("schedule", day="2026-12-27", slot="morning")
    turn("schedule", day="2026-12-28", slot="evening")
    assert conv.pending_action == "reattempt" and not writes
    revision = conv.state_version
    with pytest.raises(SelectionError):
        turn("accept", target="rto")
    assert not writes
    turn("accept", target="reattempt")
    assert conv.resolved_outcome == "reattempt"
    with pytest.raises(SelectionError):
        turn("accept", target="reattempt", revision=revision)
    assert len(writes) == 1
    assert writes[0]["slot"] == "evening" and writes[0]["date"] == "2026-12-28"
    db.close()


def test_guided_demo_decline_replay_address_and_stop():
    from fastapi.testclient import TestClient
    from app.main import app
    client = TestClient(app)
    snap = client.post("/api/demo/sessions").json()
    path = "/api/demo/sessions/" + snap["session_id"] + "/messages"
    key = "demo-en-6"

    def turn(choice, revision, **extra):
        return client.post(path, json={"conversation_id": key, "selection": dict(choice=choice, revision=revision, **extra)})

    def detail(response):
        response.raise_for_status()
        return response.json()["snapshot"]["details"][key]

    assert turn("accept", 1, target="rto").status_code == 409
    assert turn("return", 1, text="yes").status_code == 422
    assert detail(turn("return", 1))["conversation"]["pending_action"] == "rto"
    assert turn("accept", 1, target="rto").status_code == 409
    assert detail(turn("decline", 2, target="rto"))["conversation"]["pending_action"] is None
    assert detail(turn("address", 3))["conversation"]["assigned_mode"] == "human"
    assert turn("return", 4).status_code == 409
    assert detail(turn("stop", 4))["shipment"]["opted_out"]


def test_timeout_late_choice_discards_old_consent_and_writes_once():
    from datetime import datetime, timezone, timedelta
    import pytest
    from app.api.ops_routes import get_ops_metrics
    from app.conversation.domain.selection import CustomerSelection, SelectionError
    from app.services.reminders import process_no_reply_reminders

    writes = []

    def handler(req):
        writes.append(req.url.path)
        return httpx.Response(200, json={"status": "reattempt_scheduled"})

    db, ship, orch = _make_orchestrator(handler)
    conv, _ = orch.start_outreach(ship)

    def send(choice, **kw):
        sel = CustomerSelection(choice=choice, revision=kw.pop("revision", conv.state_version), **kw)
        return asyncio.run(orch.handle_customer_message(conv, ship, "", selection=sel))

    send("return")
    revision = conv.state_version
    now = datetime.now(timezone.utc) + timedelta(days=2)
    assert process_no_reply_reminders(db, now_utc=now)["reminded"] == 1
    assert process_no_reply_reminders(db, now_utc=now + timedelta(days=1))["escalated"] == 1
    m = get_ops_metrics(None, db)
    assert m["no_reply_waiting_count"] == 1 and m["operator_replied_count"] == 0
    assert conv.state_version > revision
    with pytest.raises(SelectionError):
        send("accept", target="rto", revision=revision)
    with pytest.raises(SelectionError):
        send("accept", target="rto")
    assert conv.state == "escalated_no_reply" and not writes
    send("schedule", day="2026-12-22", slot="evening")
    assert conv.pending_action == "reattempt" and conv.assigned_mode == "ai" and not writes
    assert get_ops_metrics(None, db)["no_reply_waiting_count"] == 0
    send("accept", target="reattempt")
    assert writes == ["/v1/shipments/AWB_FLOW_1/reattempt"]
    db.close()


def test_release_after_timeout_preserves_takeover_and_opt_out():
    from app.api.ops_routes import release_conversation, takeover_conversation
    from app.conversation.domain.selection import CustomerSelection, SelectionError
    import pytest
    db, ship, orch = _make_orchestrator(lambda req: pytest.fail("unexpected transport write"))
    conv, _ = orch.start_outreach(ship)
    for manual in (False, True):
        conv.state, conv.assigned_mode, conv.resolved_outcome = "escalated_no_reply", "human", "no_reply"
        conv.reminder_sent = True
        db.commit()
        if manual:
            takeover_conversation(conv.id, db)
            with pytest.raises(SelectionError):
                asyncio.run(orch.handle_customer_message(conv, ship, "", selection=CustomerSelection(
                    choice="prepaid", revision=conv.state_version)))
        release_conversation(conv.id, db)
        assert conv.state == "awaiting_reply" and conv.resolved_outcome is None and conv.reminder_sent
    ship.opted_out = True
    db.commit()
    release_conversation(conv.id, db)
    assert ship.opted_out and conv.state == "resolved"
    db.close()


def test_guided_transcript_localizes_display_only():
    from app.conversation.domain.selection import CustomerSelection
    choice = CustomerSelection(choice="prepaid", revision=1)
    assert choice.transcript("hi", "Pay online") == "ऑनलाइन भुगतान"
    assert choice.transcript("ta", "Pay online") == "இணையத்தில் செலுத்து"
    assert choice.transcript("hinglish", "Pay online") == "Online pay karein"
    assert choice.transcript("en", "Pay online") == "Pay online"
    assert CustomerSelection(choice="stop", revision=1).transcript("hi", "STOP") == "STOP"


def test_demo_slot_skips_sunday_at_ist_boundary():
    from datetime import datetime, timezone
    from app.conversation.adapters.demo_repository import _seed_demo_conversations
    for minute, expected in [(29, "2026-12-26"), (30, "2026-12-28")]:
        instant = datetime(2026, 12, 25, 18, minute, tzinfo=timezone.utc)
        thread = _seed_demo_conversations(instant)["demo-hi-1"]
        assert thread["conversation"]["pending_payload_json"]["date"] == expected
        assert all(expected in message["text"] for message in thread["messages"][-2:])
        assert thread["messages"][-1]["decision_explanation"]["validated_date"] == expected


def test_guided_address_review_validation_and_idempotence():
    from fastapi.testclient import TestClient
    from app.main import app
    client = TestClient(app)
    snap = client.post("/api/demo/sessions").json()
    url = "/api/demo/sessions/" + snap["session_id"] + "/messages"
    key = "demo-en-6"
    address = dict(line1="Flat 12, Test Lane", landmark="Test Park", city="Mumbai", pincode="400001")

    def turn(choice, revision, **extra):
        return client.post(url, json={"conversation_id": key, "selection": dict(
            choice=choice, revision=revision, **extra)})

    def detail(response):
        response.raise_for_status()
        return response.json()["snapshot"]["details"][key]

    for bad in [dict(city=" "), dict(pincode="012345"), dict(landmark=""), dict(line1="")]:
        assert turn("address", 1, address={**address, **bad}).status_code == 422
    assert turn("stop", 1, address=address).status_code == 422
    review = detail(turn("address", 1, address=address))
    assert review["conversation"]["pending_action"] == "address_update"
    assert "Test Park" in review["messages"][-1]["text"]
    assert not review["idempotency_records"]
    assert turn("accept", 2, target="rto").status_code == 409
    assert not detail(turn("decline", 2, target="address_update"))["idempotency_records"]
    assert not detail(turn("address", 3, address={**address, "pincode":"999999"}))["idempotency_records"]
    review = detail(turn("address", 4, address=address))
    assert review["conversation"]["pending_action"] == "address_update"
    done = detail(turn("accept", 5, target="address_update"))
    assert done["shipment"]["status"] == "address_updated"
    assert len(done["idempotency_records"]) == 1
    assert turn("accept", 5, target="address_update").status_code == 409


def test_free_text_address_separates_city_from_street_before_write():
    writes = []

    def handler(request):
        if request.method == "GET":
            return httpx.Response(200, json={"serviceable": True, "pincode": "411021"})
        writes.append(json.loads(request.content))
        return httpx.Response(200, json={"status": "address_updated"})

    db, shipment, orch = _make_orchestrator(handler, preferred_language="en", reason_code="ADDRESS_ISSUE")
    shipment.city = "Mumbai"
    conv, _ = orch.start_outreach(shipment)
    text = "Update my address to 73 River Road, Near Blue Park, Pune 411021"
    asyncio.run(orch.handle_customer_message(conv, shipment, text))
    assert not writes
    assert conv.pending_payload_json["city"] == "Pune"
    asyncio.run(orch.handle_customer_message(conv, shipment, "Yes, correct"))
    assert writes == [dict(line1="73 River Road", landmark="Blue Park", city="Pune", pincode="411021")]
    db.close()


def test_refusal_scope_preserves_consent_and_conflicting_instructions():
    from app.intelligence.semantic_interpreter import rto_conflict

    for phrase in ("I do not want this parcel, please return it", "Maine order nahi kiya. Cancel karo"):
        assert not rto_conflict(phrase, pending=False)
    for phrase in ("I don't want to return it", "I don't want it, return it only when I ask",
                   "Maine order hi nahi kiya. Cancel mat karo", "Cancel nahi karna",
                   "I don't want this, cancel notifications"):
        assert rto_conflict(phrase, pending=False)
    assert rto_conflict("wait, not now", pending=True)


def test_scoped_recovery_checks_remote_before_and_after_original_key():
    from datetime import timedelta
    from app.services.confirmed_recovery import reconcile, SANDBOX
    from app.models.idempotency import TmsIdempotencyRecord
    from app.models.shipment import utc_now

    for mode in ("already", "lost", "conflict", "unverified", "no_consent"):
        posts = []
        def handler(request):
            if request.method == "POST":
                posts.append(request.headers["Idempotency-Key"])
                assert json.loads(request.content) == payload
                if mode == "lost":
                    raise httpx.ReadTimeout("lost")
                return httpx.Response(200, json={})
            status = "RTO_CONFIRMED" if mode == "already" or (mode == "lost" and posts) else "NDR"
            return httpx.Response(200, json=dict(awb=ship.awb, status=status, opted_out=False,
                next_attempt={} if mode == "conflict" else None, timeline=[{"event":"DELIVERY_FAILED"}]))
        db, ship, orch = _make_orchestrator(handler)
        conv, _ = orch.start_outreach(ship)
        payload = {"reason":"customer_requested_return"}
        conv.state, conv.assigned_mode = "human_active", "human"
        conv.pending_action, conv.pending_payload_json = "rto", payload
        conv.context_json = dict(confirmation_status="rejected" if mode == "no_consent" else "confirmed",
            current_proposal=dict(status="confirmed", action_type="rto", proposal_version=conv.proposal_version,
            normalized_payload=payload, expires_at_iso=(utc_now()+timedelta(hours=1)).isoformat()))
        client = TmsClient(api_key="orch-test-key", base_url=SANDBOX, transport=httpx.MockTransport(handler))
        rec = TmsIdempotencyRecord(awb=ship.awb, action_type="rto", request_payload_json=payload,
            logical_action_key=f"{client.key_hash}:{ship.awb}:rto:sample", idempotency_key="original",
            endpoint=f"/v1/shipments/{ship.awb}/rto", status="pending", execution_state="RETRYABLE_FAILURE")
        db.add(rec)
        db.commit()
        v = conv.state_version
        result = asyncio.run(reconcile(db,client,rec.id,v))
        if mode in ("already","lost"):
            assert result == "verified" and conv.state == "resolved"
            assert asyncio.run(reconcile(db,client,rec.id,v)) == "ineligible"
        else:
            assert rec.status == "pending" and conv.state == "human_active"
        assert posts == (["original"] if mode in ("lost","unverified") else [])
        db.close()


def test_selected_reply_language_preserves_consent_and_history():
    import pytest
    from app.conversation.domain.selection import CustomerSelection, SelectionError
    writes = []

    def handler(req):
        writes.append(req.method)
        return httpx.Response(200, json={"status":"RTO_CONFIRMED"})

    db, ship, orch = _make_orchestrator(handler, preferred_language="en")
    conv, greeting = orch.start_outreach(ship)
    def turn(choice, language, **extra):
        sel = CustomerSelection(choice=choice, language=language, revision=conv.state_version, **extra)
        return asyncio.run(orch.handle_customer_message(conv, ship, "", selection=sel))
    assert "ऑर्डर" in turn("return", "hi")[0]
    assert conv.language == "hi" and conv.pending_action == "rto"
    assert conv.messages[0].text == greeting
    with pytest.raises(SelectionError):
        turn("accept", "ta", target="prepaid")
    assert not writes and conv.language == "hi"
    turn("decline", "hinglish", target="rto")
    assert conv.language == "hinglish" and not conv.pending_action
    assert "ஆர்டரை" in turn("return", "ta")[0]
    assert not writes
    turn("accept", "en", target="rto")
    assert writes == ["POST"] and conv.language == "en"
    db.close()


def test_demo_reply_language_is_per_conversation():
    from fastapi.testclient import TestClient
    from app.main import app
    client = TestClient(app)
    snap = client.post("/api/demo/sessions").json()
    path = "/api/demo/sessions/" + snap["session_id"] + "/messages"
    msg = {"conversation_id":"demo-en-6","selection":{"choice":"return","revision":1,"language":"bad"}}
    assert client.post(path,json=msg).status_code == 422
    msg["selection"]["language"] = "ta"
    result = client.post(path,json=msg).json()
    assert result["snapshot"]["details"]["demo-en-6"]["conversation"]["language"] == "ta"
    assert "ஆர்டரை" in result["snapshot"]["details"]["demo-en-6"]["messages"][-1]["text"]
    assert not result["snapshot"]["details"]["demo-en-6"]["idempotency_records"]
