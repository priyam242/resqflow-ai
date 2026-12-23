"""End-to-end regression tests for learned pattern reuse, relative slots, governance, TMS errors, and eval config."""

from __future__ import annotations

import asyncio
import json
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import select

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import app.api.eval_routes as eval_routes  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.database import (  # noqa: E402
    create_db_engine,
    get_db_session,
    get_session_factory,
    init_db,
)
from app.intelligence.orchestrator import ConversationOrchestrator  # noqa: E402
from app.main import app  # noqa: E402
from app.models.conversation import Conversation, Message  # noqa: E402
from app.models.idempotency import TmsIdempotencyRecord  # noqa: E402
from app.models.patterns import ApprovedPattern, PatternCandidate  # noqa: E402
from app.models.shipment import Shipment, ShipmentTimelineEvent  # noqa: E402
from app.safety.crypto import encrypt_secret  # noqa: E402
from app.tms.client import TmsClient, hash_api_key  # noqa: E402


def _make_memory_sf():
    engine = create_db_engine("sqlite:///:memory:")
    init_db(engine)
    return engine, get_session_factory(engine)


def _seed_shipment(db, *, awb: str = "SYNTH_ARCH_01", key: str = "arch-test-key") -> Shipment:
    ship = Shipment(
        awb=awb,
        ndr_id=f"NDR_{awb}",
        brand="SynthBrand",
        reason_code="CUSTOMER_NOT_REACHABLE",
        payment_mode="COD",
        cod_amount=750.0,
        customer_name="Rohan Verma",
        customer_phone="9876543210",
        preferred_language="en",
        address_line1="12 Sample Street",
        city="Pune",
        pincode="411001",
        status="open",
        tms_api_key_hash=hash_api_key(key),
    )
    db.add(ship)
    db.commit()
    db.refresh(ship)
    return ship


def _gemini_json_response(obj: dict) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "candidates": [{"content": {"parts": [{"text": json.dumps(obj)}]}}],
            "usageMetadata": {"promptTokenCount": 80, "candidatesTokenCount": 20},
        },
    )


def _next_valid_non_sunday_ist() -> tuple[str, str]:
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date()
    for offset, phrase in ((1, "Tomorrow morning please"), (2, "Day after tomorrow morning please")):
        cand = today + timedelta(days=offset)
        if cand.weekday() != 6:
            return phrase, cand.isoformat()
    return "Today morning please", today.isoformat()


def test_end_to_end_learned_pattern_lifecycle_and_relative_date_reuse(monkeypatch) -> None:
    """Candidate created -> blocked pre-approval -> ops approves -> reused on later days with 0 AI calls."""
    monkeypatch.setenv("OPS_USERNAME", "ops-admin")
    monkeypatch.setenv("OPS_PASSWORD", "ops-pass-123")
    monkeypatch.setenv("TMS_BASE_URL", "https://tms.example.test")
    get_settings.cache_clear()

    engine, sf = _make_memory_sf()
    app.dependency_overrides[get_db_session] = lambda: (yield from _yield_session(sf))

    tms_writes: list[tuple[str, dict]] = []
    gemini_calls = 0

    def tms_handler(req: httpx.Request) -> httpx.Response:
        if req.method == "POST":
            tms_writes.append((req.url.path, json.loads(req.content.decode("utf-8") or "{}")))
            return httpx.Response(200, json={"status": "reattempt_scheduled"})
        return httpx.Response(404)

    def gemini_handler(_req: httpx.Request) -> httpx.Response:
        nonlocal gemini_calls
        gemini_calls += 1
        return _gemini_json_response(
            {
                "intent": "reattempt",
                "day_offset": 1,
                "slot": "evening",
                "confidence": 0.93,
            }
        )

    try:
        # Step 1: Unknown cue-bearing utterance hits Gate 3 on Monday Dec 21 -> creates pending candidate
        db = sf()
        s1 = _seed_shipment(db, awb="SYNTH_L1")
        tms1 = TmsClient(
            api_key="arch-test-key",
            base_url="https://tms.example.test",
            db=db,
            transport=httpx.MockTransport(tms_handler),
        )
        orch1 = ConversationOrchestrator(
            db,
            tms1,
            today_ist_fn=lambda: date(2026, 12, 21),
            llm_transport=httpx.MockTransport(gemini_handler),
            llm_api_key="fake-gemini",
        )
        c1, _ = orch1.start_outreach(s1)
        asyncio.run(orch1.handle_customer_message(c1, s1, "Dispatch after sunset works fine"))
        assert gemini_calls == 1

        cand = db.scalar(select(PatternCandidate))
        assert cand is not None
        assert cand.status == "pending_approval"
        assert cand.scrubbed_sample == "cues en ask_dispatch time_after_sunset will_be_available"
        assert "Dispatch" not in cand.scrubbed_sample
        assert cand.slots_json is not None
        assert "date" not in cand.slots_json
        assert cand.slots_json["day_offset"] == 1
        assert cand.slots_json["slot"] == "evening"
        cand_id = cand.id

        # Step 2: Candidate MUST NOT be usable before explicit approval (0 AI calls when Gemini disabled)
        s2 = _seed_shipment(db, awb="SYNTH_L2")
        orch_no_llm = ConversationOrchestrator(
            db,
            tms1,
            today_ist_fn=lambda: date(2026, 12, 21),
            llm_api_key="",
        )
        c2, _ = orch_no_llm.start_outreach(s2)
        r_pre = asyncio.run(
            orch_no_llm.handle_customer_message(c2, s2, "Please dispatch after sunset works fine")
        )
        assert c2.state == "awaiting_reply"
        assert c2.pending_action is None
        assert "schedule" in r_pre[0].lower() or "reschedule" in r_pre[0].lower()
        db.close()

        # Step 3: Human approves candidate in Ops API
        client = TestClient(app)
        r_app = client.post(
            f"/api/ops/patterns/candidates/{cand_id}/approve",
            auth=("ops-admin", "ops-pass-123"),
        )
        assert r_app.status_code == 200

        # Step 4: Future message on a DIFFERENT day (Wednesday Dec 23) reuses approved pattern with 0 AI calls!
        def fail_if_gemini_called(_req: httpx.Request) -> httpx.Response:
            raise AssertionError("Gemini must not be called when Gate 2 pattern matches!")

        db2 = sf()
        s3 = _seed_shipment(db2, awb="SYNTH_L3")
        tms3 = TmsClient(
            api_key="arch-test-key",
            base_url="https://tms.example.test",
            db=db2,
            transport=httpx.MockTransport(tms_handler),
        )
        orch_wed = ConversationOrchestrator(
            db2,
            tms3,
            today_ist_fn=lambda: date(2026, 12, 23),  # Wednesday -> +1d = Thursday 2026-12-24
            llm_transport=httpx.MockTransport(fail_if_gemini_called),
            llm_api_key="fake-gemini",
        )
        c3, _ = orch_wed.start_outreach(s3)
        r_wed = asyncio.run(
            orch_wed.handle_customer_message(c3, s3, "Can you dispatch after sunset? Looks fine")
        )
        assert c3.llm_calls_count == 0
        assert c3.state == "awaiting_confirmation"
        assert "2026-12-24" in r_wed[0]
        assert "evening" in r_wed[0]

        last_agent = db2.scalar(
            select(Message)
            .where(Message.conversation_id == c3.id, Message.sender == "agent")
            .order_by(Message.id.desc())
        )
        assert last_agent is not None
        assert last_agent.resolution_source == "approved_pattern"

        asyncio.run(orch_wed.handle_customer_message(c3, s3, "Yes, correct"))
        assert len(tms_writes) == 1
        assert tms_writes[0][1]["date"] == "2026-12-24"
        assert tms_writes[0][1]["slot"] == "evening"

        # Step 5: Same approved pattern reused on Saturday Dec 26 (+1d = Sunday Dec 27 -> shifts to Mon Dec 28!)
        s4 = _seed_shipment(db2, awb="SYNTH_L4")
        orch_sat = ConversationOrchestrator(
            db2,
            tms3,
            today_ist_fn=lambda: date(2026, 12, 26),
            llm_transport=httpx.MockTransport(fail_if_gemini_called),
            llm_api_key="fake-gemini",
        )
        c4, _ = orch_sat.start_outreach(s4)
        r_sat = asyncio.run(
            orch_sat.handle_customer_message(c4, s4, "Dispatch after sunset works fine")
        )
        assert c4.llm_calls_count == 0
        assert c4.state == "awaiting_confirmation"
        assert "2026-12-28" in r_sat[0]
        assert "2026-12-27" not in r_sat[0]
        assert "Sunday" in r_sat[0]
        db2.close()
    finally:
        app.dependency_overrides.clear()
        engine.dispose()
        get_settings.cache_clear()


def _yield_session(sf):
    db = sf()
    try:
        yield db
    finally:
        db.close()


def test_gate2_safeguards_negation_ambiguity_mismatch_rejected_legacy_malformed() -> None:
    """Gate 2 rejects negated, ambiguous, cue-mismatched, rejected, legacy raw-text, and malformed patterns."""
    engine, sf = _make_memory_sf()
    db = sf()
    tms_calls: list[str] = []

    def tms_handler(req: httpx.Request) -> httpx.Response:
        tms_calls.append(req.url.path)
        return httpx.Response(200, json={"ok": True})

    try:
        # 1. Valid active approved pattern: cues=["ask_dispatch", "time_after_sunset"]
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
                approved_by="ops",
                is_active=True,
            )
        )
        # 2. Legacy literal-text & resolved-date patterns + malformed patterns MUST be ignored safely!
        db.add_all(
            [
                ApprovedPattern(
                    pattern_text="after tea works",
                    normalized_pattern="after tea works",
                    language="en",
                    intent="reattempt",
                    slots_json={"date": "2026-12-21", "slot": "evening"},
                    approved_by="legacy",
                    is_active=True,
                ),
                ApprovedPattern(
                    pattern_text="cues en ask_online_payment",
                    normalized_pattern="cues en ask_online_payment",
                    language="en",
                    intent="reattempt",
                    slots_json={"cue_tags": ["ask_online_payment"]},  # missing day_offset & slot!
                    approved_by="legacy",
                    is_active=True,
                ),
                ApprovedPattern(
                    pattern_text="cues en ask_hold",
                    normalized_pattern="cues en ask_hold",
                    language="en",
                    intent="reattempt",
                    slots_json="not-a-dict",  # type: ignore[arg-type]
                    approved_by="legacy",
                    is_active=True,
                ),
            ]
        )
        # 3. Rejected candidate must NEVER become active or usable
        db.add(
            PatternCandidate(
                scrubbed_sample="cues en ask_hold time_after_work",
                proposed_pattern="cues en ask_hold time_after_work",
                language="en",
                proposed_intent="reattempt",
                slots_json={
                    "cue_tags": ["ask_hold", "time_after_work"],
                    "has_negation": False,
                    "has_uncertainty": False,
                    "allowed_states": ["awaiting_reply"],
                    "day_offset": 2,
                    "slot": "evening",
                },
                status="rejected",
                reviewed_by="ops",
            )
        )
        db.commit()

        ship = _seed_shipment(db, awb="SYNTH_G2_SAFE")
        tms = TmsClient(
            api_key="arch-test-key",
            base_url="https://tms.example.test",
            db=db,
            transport=httpx.MockTransport(tms_handler),
        )
        orch = ConversationOrchestrator(
            db, tms, today_ist_fn=lambda: date(2026, 12, 21), llm_api_key=""
        )
        conv, _ = orch.start_outreach(ship)

        unsafe_or_unmatched_inputs = [
            "Don't dispatch after sunset",  # Negation
            "Maybe dispatch after sunset",  # Ambiguity / uncertainty
            "Dispatch after sunset, brother",  # Mismatch extra cue (family_member_ref)
            "after tea works",  # Legacy raw text row ignored
            "Hold it please",  # Ignored malformed slots_json row (cues=["ask_hold"])
            "Hold until after work",  # Rejected candidate ignored
        ]
        for text in unsafe_or_unmatched_inputs:
            conv.state = "awaiting_reply"
            conv.pending_action = None
            conv.pending_payload_json = None
            db.commit()
            asyncio.run(orch.handle_customer_message(conv, ship, text))
            assert conv.pending_action is None
            assert conv.state == "awaiting_reply"

        from app.intelligence.pattern_kb import lookup_approved_pattern

        assert lookup_approved_pattern(db, "Dispatch after sunset, brother", language="en") is None
        assert lookup_approved_pattern(db, "Don't dispatch after sunset", language="en") is None
        assert lookup_approved_pattern(db, "Maybe dispatch after sunset", language="en") is None
        assert lookup_approved_pattern(db, "after tea works", language="en") is None
        assert lookup_approved_pattern(db, "Hold it please", language="en") is None
        assert lookup_approved_pattern(db, "Hold until after work", language="en") is None

        # Wrong context state (awaiting_pincode) must NOT trigger reattempt Gate 2 pattern!
        conv.state = "awaiting_pincode"
        conv.pending_action = "address_update"
        conv.pending_payload_json = {"line1": "Plot 1", "landmark": "", "city": "Pune"}
        db.commit()
        asyncio.run(orch.handle_customer_message(conv, ship, "Dispatch after sunset"))
        assert conv.pending_action == "address_update"
        assert tms_calls == []
    finally:
        db.close()
        engine.dispose()


def test_candidate_state_machine_and_manual_pattern_privacy_fail_closed(monkeypatch) -> None:
    """Enforce pending_approval transitions (409), fail-closed manual POST /patterns (422), and safe slot guards."""
    monkeypatch.setenv("OPS_USERNAME", "ops-admin")
    monkeypatch.setenv("OPS_PASSWORD", "ops-pass-123")
    monkeypatch.setenv("TMS_BASE_URL", "https://tms.example.test")
    get_settings.cache_clear()

    engine, sf = _make_memory_sf()
    app.dependency_overrides[get_db_session] = lambda: (yield from _yield_session(sf))

    try:
        db = sf()
        c_approve = PatternCandidate(
            scrubbed_sample="cues en ask_dispatch time_after_sunset",
            proposed_pattern="cues en ask_dispatch time_after_sunset",
            language="en",
            proposed_intent="reattempt",
            slots_json={
                "cue_tags": ["ask_dispatch", "time_after_sunset"],
                "has_negation": False,
                "has_uncertainty": False,
                "allowed_states": ["awaiting_reply"],
                "day_offset": 1,
                "slot": "evening",
            },
            status="pending_approval",
        )
        c_reject = PatternCandidate(
            scrubbed_sample="cues en ask_hold time_after_work",
            proposed_pattern="cues en ask_hold time_after_work",
            language="en",
            proposed_intent="reattempt",
            slots_json={
                "cue_tags": ["ask_hold", "time_after_work"],
                "has_negation": False,
                "has_uncertainty": False,
                "allowed_states": ["awaiting_reply"],
                "day_offset": 1,
                "slot": "evening",
            },
            status="pending_approval",
        )
        db.add_all([c_approve, c_reject])
        db.commit()
        id_approve, id_reject = c_approve.id, c_reject.id
        db.close()

        client = TestClient(app)
        auth = ("ops-admin", "ops-pass-123")

        # 1. Approve once -> 200; approve twice -> 409; reject after approve -> 409
        assert client.post(f"/api/ops/patterns/candidates/{id_approve}/approve", auth=auth).status_code == 200
        assert client.post(f"/api/ops/patterns/candidates/{id_approve}/approve", auth=auth).status_code == 409
        assert client.post(f"/api/ops/patterns/candidates/{id_approve}/reject", auth=auth).status_code == 409

        # 2. Reject -> 200; approve after reject -> 409; reject twice -> 409; missing -> 404
        assert client.post(f"/api/ops/patterns/candidates/{id_reject}/reject", auth=auth).status_code == 200
        assert client.post(f"/api/ops/patterns/candidates/{id_reject}/approve", auth=auth).status_code == 409
        assert client.post(f"/api/ops/patterns/candidates/{id_reject}/reject", auth=auth).status_code == 409
        assert client.post("/api/ops/patterns/candidates/999999/approve", auth=auth).status_code == 404

        # 3. Direct POST /api/ops/patterns rejects raw customer text and invalid/missing slots (422)
        invalid_payloads = [
            {"pattern_text": "deliver to flat 4B", "language": "en", "intent": "reattempt", "slots": {}},
            {"cue_tags": [], "language": "en", "intent": "reattempt", "day_offset": 1, "slot": "evening"},
            {"cue_tags": ["raw_user_phrase_leak"], "language": "en", "intent": "reattempt", "day_offset": 1, "slot": "evening"},
            {"cue_tags": ["ask_dispatch"], "language": "en", "intent": "reattempt"},  # missing day_offset & slot
            {"cue_tags": ["ask_dispatch"], "language": "en", "intent": "reattempt", "day_offset": 5, "slot": "evening"},
            {"cue_tags": ["ask_dispatch"], "language": "en", "intent": "reattempt", "day_offset": 1, "slot": "evening", "has_negation": True},
        ]
        for bad_body in invalid_payloads:
            r_bad = client.post("/api/ops/patterns", json=bad_body, auth=auth)
            assert r_bad.status_code == 422

        # 4. Valid structured manual pattern succeeds cleanly
        r_ok = client.post(
            "/api/ops/patterns",
            json={
                "cue_tags": ["ask_hold", "time_after_work"],
                "language": "en",
                "intent": "reattempt",
                "day_offset": 1,
                "slot": "evening",
            },
            auth=auth,
        )
        assert r_ok.status_code == 201

        # 5. Missing/malformed pending_payload_json before _execute_confirmed_action must clarify without KeyError
        db2 = sf()
        s = _seed_shipment(db2, awb="SYNTH_BAD_PENDING")
        tms = TmsClient(
            api_key="arch-test-key",
            base_url="https://tms.example.test",
            db=db2,
            transport=httpx.MockTransport(lambda _r: (_ for _ in ()).throw(AssertionError("No TMS call allowed"))),
        )
        orch = ConversationOrchestrator(db2, tms, today_ist_fn=lambda: date(2026, 12, 21))
        conv, _ = orch.start_outreach(s)
        conv.state = "awaiting_confirmation"
        conv.pending_action = "reattempt"
        conv.pending_payload_json = {}  # missing date & slot!
        db2.commit()

        reply = asyncio.run(orch.handle_customer_message(conv, s, "Yes"))
        assert len(reply) == 1
        assert conv.state == "awaiting_reply"
        assert conv.pending_action is None
        db2.close()
    finally:
        app.dependency_overrides.clear()
        engine.dispose()
        get_settings.cache_clear()


def test_tms_failures_truthful_responses_and_stop_durability(monkeypatch) -> None:
    """Transient, permanent, unknown/mismatch, pincode 500, and STOP failure all fail truthfully without HTTP 500."""
    monkeypatch.setenv("EVAL_ENABLED", "true")
    monkeypatch.setenv("TMS_BASE_URL", "https://tms.example.test")
    get_settings.cache_clear()

    async def noop_sleep(_: float) -> None:
        return None

    engine, sf = _make_memory_sf()
    app.dependency_overrides[get_db_session] = lambda: (yield from _yield_session(sf))

    phrase, _target_date = _next_valid_non_sunday_ist()
    retry_keys_seen: list[str] = []

    def handler_by_awb(req: httpx.Request) -> httpx.Response:
        if req.method == "GET" and req.url.path == "/v1/ndr":
            awb = req.url.params.get("awb", "AWB_ERR")
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "ndr_id": f"NDR_{awb}",
                            "awb": awb,
                            "reason_code": "CUSTOMER_NOT_REACHABLE",
                            "payment_mode": "COD",
                            "cod_amount": 500,
                            "customer": {"name": "Synth", "phone": "9876543210", "preferred_language": "en"},
                            "address": {"line1": "10 Synth", "city": "Pune", "pincode": "411001"},
                        }
                    ],
                    "next_page": None,
                },
            )

        # Transient 503 exhausted + GET returns open/unapplied -> unknown outcome
        if req.url.path == "/v1/shipments/AWB_TRANS_FAIL/reattempt":
            retry_keys_seen.append(req.headers.get("Idempotency-Key", ""))
            return httpx.Response(503, json={"error": "unavailable"})
        if req.url.path == "/v1/shipments/AWB_TRANS_FAIL":
            return httpx.Response(200, json={"awb": "AWB_TRANS_FAIL", "status": "open", "next_attempt": None})

        # Timeout + GET reconciliation mismatch (different date) -> unknown outcome
        if req.url.path == "/v1/shipments/AWB_MISMATCH/reattempt":
            raise httpx.ReadTimeout("timeout", request=req)
        if req.url.path == "/v1/shipments/AWB_MISMATCH":
            return httpx.Response(
                200,
                json={
                    "awb": "AWB_MISMATCH",
                    "status": "open",
                    "next_attempt": {"date": "2099-01-01", "slot": "morning"},
                },
            )

        # Permanent 400 error
        if req.url.path == "/v1/shipments/AWB_PERM_FAIL/reattempt":
            return httpx.Response(400, json={"error": "invalid_state"})

        # Pincode serviceability 500
        if req.url.path == "/v1/pincodes/411021":
            return httpx.Response(500, json={"error": "pincode_down"})

        # STOP failure (500)
        if req.url.path == "/v1/shipments/AWB_STOP_FAIL/opt-out":
            return httpx.Response(500, json={"error": "tms_down"})

        return httpx.Response(404)

    # Speed up retries by using TmsClient directly or patching asyncio.sleep during eval test
    monkeypatch.setattr(asyncio, "sleep", noop_sleep)
    eval_routes.set_eval_tms_transport(httpx.MockTransport(handler_by_awb))

    try:
        client = TestClient(app)

        # Case A: Transient 503 exhausted -> HTTP 200 truthful uncertain reply, Idempotency-Key reused
        c_t = client.post("/api/eval/conversations", json={"awb": "AWB_TRANS_FAIL", "tms_api_key": "k-t"}).json()["conversation_id"]
        client.post(f"/api/eval/conversations/{c_t}/messages", json={"text": phrase})
        r_t = client.post(f"/api/eval/conversations/{c_t}/messages", json={"text": "Yes, correct"})
        assert r_t.status_code == 200
        msg_t = r_t.json()["messages"][0]["text"]
        assert "not verify" in msg_t.lower()
        assert "confirmed!" not in msg_t.lower()
        assert len(retry_keys_seen) == 4 and len(set(retry_keys_seen)) == 1

        # Case B: Timeout + reconciliation mismatch -> HTTP 200 truthful unknown reply, pending preserved
        c_m = client.post("/api/eval/conversations", json={"awb": "AWB_MISMATCH", "tms_api_key": "k-m"}).json()["conversation_id"]
        client.post(f"/api/eval/conversations/{c_m}/messages", json={"text": phrase})
        r_m = client.post(f"/api/eval/conversations/{c_m}/messages", json={"text": "Yes, correct"})
        assert r_m.status_code == 200
        assert "not verify" in r_m.json()["messages"][0]["text"].lower()

        # Case C: Permanent 400 -> HTTP 200 truthful handoff reply (no "Confirmed!")
        c_p = client.post("/api/eval/conversations", json={"awb": "AWB_PERM_FAIL", "tms_api_key": "k-p"}).json()["conversation_id"]
        client.post(f"/api/eval/conversations/{c_p}/messages", json={"text": phrase})
        r_p = client.post(f"/api/eval/conversations/{c_p}/messages", json={"text": "Yes, correct"})
        assert r_p.status_code == 200
        msg_p = r_p.json()["messages"][0]["text"]
        assert "could not complete" in msg_p.lower()
        assert "confirmed!" not in msg_p.lower()

        # Case D: Pincode check TMS 500 -> HTTP 200 truthful handoff
        c_pin = client.post("/api/eval/conversations", json={"awb": "AWB_PIN_FAIL", "tms_api_key": "k-pin"}).json()["conversation_id"]
        r_pin = client.post(
            f"/api/eval/conversations/{c_pin}/messages",
            json={"text": "Address galat hai. Plot 9, MG Road, Mandir ke paas, pincode 411021"},
        )
        assert r_pin.status_code == 200
        assert "operations team" in r_pin.json()["messages"][0]["text"].lower()

        # Case E: STOP when TMS fails -> immediate local suppression + sync pending + future suppressed
        c_s = client.post("/api/eval/conversations", json={"awb": "AWB_STOP_FAIL", "tms_api_key": "k-s"}).json()["conversation_id"]
        r_s1 = client.post(f"/api/eval/conversations/{c_s}/messages", json={"text": "STOP"})
        assert r_s1.status_code == 200
        assert "opted out" in r_s1.json()["messages"][0]["text"].lower()
        r_s2 = client.post(f"/api/eval/conversations/{c_s}/messages", json={"text": "Hello?"})
        assert r_s2.json() == {"messages": []}

        # Inspect persisted DB state across cases
        db = sf()
        conv_t = db.get(Conversation, c_t)
        conv_p = db.get(Conversation, c_p)
        conv_m = db.get(Conversation, c_m)
        conv_pin = db.get(Conversation, c_pin)
        assert conv_t is not None and conv_t.assigned_mode == "human" and conv_t.resolved_outcome is None and conv_t.pending_action == "reattempt"
        assert conv_m is not None and conv_m.assigned_mode == "human" and conv_m.resolved_outcome is None
        assert conv_p is not None and conv_p.assigned_mode == "human" and conv_p.resolved_outcome is None
        assert conv_pin is not None and conv_pin.assigned_mode == "human" and conv_pin.pending_action == "address_update"

        idem_t = db.scalar(select(TmsIdempotencyRecord).where(TmsIdempotencyRecord.awb == "AWB_TRANS_FAIL"))
        idem_p = db.scalar(select(TmsIdempotencyRecord).where(TmsIdempotencyRecord.awb == "AWB_PERM_FAIL"))
        idem_m = db.scalar(select(TmsIdempotencyRecord).where(TmsIdempotencyRecord.awb == "AWB_MISMATCH"))
        assert idem_t is not None and idem_t.status == "pending"
        assert idem_m is not None and idem_m.status == "pending"
        assert idem_p is not None and idem_p.status == "failed_permanent"

        ship_s = db.scalar(select(Shipment).where(Shipment.awb == "AWB_STOP_FAIL"))
        assert ship_s is not None and ship_s.opted_out is True and ship_s.status == "opted_out_sync_pending"
        db.close()
    finally:
        eval_routes._EVAL_TENANT_KEYS.clear()
        eval_routes.set_eval_tms_transport(None)
        app.dependency_overrides.clear()
        engine.dispose()
        get_settings.cache_clear()


def test_blank_tms_base_url_fails_cleanly_on_eval_and_contract_preserved(monkeypatch) -> None:
    """Blank TMS_BASE_URL fails cleanly with 503 on both /api/eval/* endpoints with 0 outbound calls."""
    monkeypatch.setenv("EVAL_ENABLED", "true")
    monkeypatch.setenv("TMS_BASE_URL", "")
    get_settings.cache_clear()

    engine, sf = _make_memory_sf()
    app.dependency_overrides[get_db_session] = lambda: (yield from _yield_session(sf))

    outbound_urls: list[str] = []

    def fail_if_called(req: httpx.Request) -> httpx.Response:
        outbound_urls.append(str(req.url))
        return httpx.Response(500)

    eval_routes.set_eval_tms_transport(httpx.MockTransport(fail_if_called))

    try:
        db = sf()
        s = _seed_shipment(db, awb="AWB_EVAL_CFG")
        c = Conversation(
            shipment_id=s.id,
            awb=s.awb,
            tms_api_key_hash=s.tms_api_key_hash,
            language="en",
            state="awaiting_reply",
            encrypted_tms_key=encrypt_secret("eval-secret-xyz"),
        )
        db.add(c)
        db.commit()
        cid = c.id
        db.close()

        client = TestClient(app)

        r1 = client.post(
            "/api/eval/conversations",
            json={"awb": "AWB_EVAL_CFG", "tms_api_key": "eval-secret-xyz"},
        )
        assert r1.status_code == 503
        assert "TMS_BASE_URL" in r1.json()["detail"]
        assert "eval-secret-xyz" not in r1.text

        r2 = client.post(
            f"/api/eval/conversations/{cid}/messages",
            json={"text": "tomorrow morning"},
        )
        assert r2.status_code == 503
        assert "TMS_BASE_URL" in r2.json()["detail"]
        assert "eval-secret-xyz" not in r2.text
        assert outbound_urls == []
    finally:
        eval_routes._EVAL_TENANT_KEYS.clear()
        eval_routes.set_eval_tms_transport(None)
        app.dependency_overrides.clear()
        engine.dispose()
        get_settings.cache_clear()
