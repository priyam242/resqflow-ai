"""Focused privacy, allowlist, reliability, and rules-first tests for Gate 3 Gemini fallback.

All tests use synthetic data, isolated SQLite databases, and mocked HTTP transports.
Mocked Gemini responses do NOT prove real-model accuracy.
"""

from __future__ import annotations

import asyncio
import json
import logging
import sys
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import app.api.chat_routes as chat_routes  # noqa: E402
import app.api.eval_routes as eval_routes  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.database import (  # noqa: E402
    create_db_engine,
    get_db_session,
    get_session_factory,
    init_db,
)
from app.intelligence.llm_fallback import (  # noqa: E402
    ExtractedIntentSchema,
    call_gemini_fallback,
)
from app.intelligence.orchestrator import ConversationOrchestrator  # noqa: E402
from app.main import app  # noqa: E402
from app.models.conversation import Conversation  # noqa: E402
from app.models.patterns import ApprovedPattern, PatternCandidate  # noqa: E402
from app.models.shipment import Shipment, ShipmentTimelineEvent  # noqa: E402
from app.safety.crypto import encrypt_secret  # noqa: E402
from app.safety.pii import build_allowlisted_llm_representation  # noqa: E402
from app.tms.client import TmsClient  # noqa: E402


def _make_memory_sf():
    engine = create_db_engine("sqlite:///:memory:")
    init_db(engine)
    return get_session_factory(engine)


def _seed_shipment(db, *, awb: str = "SYNTH_AWB_7788", lang: str = "en") -> Shipment:
    ship = Shipment(
        awb=awb,
        ndr_id=f"NDR_{awb}",
        brand="SynthBrand",
        reason_code="CUSTOMER_NOT_REACHABLE",
        payment_mode="COD",
        cod_amount=650.0,
        customer_name="Kavita Nair",
        customer_phone="9876543210",
        preferred_language=lang,
        address_line1="18B Lotus Residency",
        city="Pune",
        pincode="411001",
        tms_api_key_hash="synth-tenant-hash",
    )
    db.add(ship)
    db.commit()
    db.refresh(ship)
    return ship


def _gemini_json_response(payload: dict, *, status: int = 200) -> httpx.Response:
    return httpx.Response(
        status,
        json={
            "candidates": [
                {
                    "content": {
                        "parts": [{"text": json.dumps(payload)}],
                    }
                }
            ],
            "usageMetadata": {"promptTokenCount": 80, "candidatesTokenCount": 25},
        },
    )


def _assert_no_forbidden_fragments(blob: str, forbidden: list[str]) -> None:
    lowered = blob.lower()
    for frag in forbidden:
        assert frag.lower() not in lowered, f"Forbidden fragment leaked: {frag!r}"


def _next_non_sunday_offset() -> int:
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date()
    return 1 if (today + timedelta(days=1)).weekday() != 6 else 2


# ---------------------------------------------------------------------------
# 1. All Entry Points: Strict Allowlist & Zero Raw Text / Fragment Leakage
# ---------------------------------------------------------------------------


def test_allowlisted_payload_across_all_entry_points_and_pattern_candidates(
    monkeypatch, caplog
) -> None:
    """Verify orchestrator, /api/eval, /api/chat, and direct fallback send strictly allowlisted cues only."""
    monkeypatch.setenv("GEMINI_API_KEY", "dummy-gemini-key")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-2.5-flash")
    monkeypatch.setenv("EVAL_ENABLED", "true")
    monkeypatch.setenv("TMS_BASE_URL", "https://tms.example.test")
    monkeypatch.setenv("OPS_USERNAME", "ops-chat")
    monkeypatch.setenv("OPS_PASSWORD", "ops-chat-pass-123")
    get_settings.cache_clear()

    captured_payloads: list[dict] = []
    tms_writes: list[str] = []

    def mock_gemini_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        user_json = json.loads(body["contents"][0]["parts"][0]["text"])
        captured_payloads.append(user_json)
        return _gemini_json_response(
            {
                "intent": "reattempt",
                "day_offset": _next_non_sunday_offset(),
                "slot": "evening",
                "rto_reason": None,
                "confidence": 0.91,
            }
        )

    def mock_tms_handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/v1/ndr":
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "ndr_id": "NDR_SYNTH_EVAL",
                            "awb": "SYNTH_EVAL_AWB",
                            "reason_code": "CUSTOMER_NOT_REACHABLE",
                            "payment_mode": "COD",
                            "cod_amount": 500,
                            "customer": {
                                "name": "Kavita Nair",
                                "phone": "9876543210",
                                "preferred_language": "en",
                            },
                            "address": {
                                "line1": "18B Lotus Residency",
                                "city": "Pune",
                                "pincode": "411001",
                            },
                        }
                    ],
                    "next_page": None,
                },
            )
        if request.method == "POST":
            tms_writes.append(request.url.path)
            return httpx.Response(200, json={"ok": True})
        return httpx.Response(404)

    # Patch AsyncClient inside llm_fallback so eval_routes & chat_routes use the mock transport too.
    real_async_client = httpx.AsyncClient

    def patched_async_client(*args, **kwargs):
        if kwargs.get("transport") is None:
            kwargs["transport"] = httpx.MockTransport(mock_gemini_handler)
        return real_async_client(*args, **kwargs)

    import app.intelligence.llm_fallback as llm_mod

    monkeypatch.setattr(llm_mod.httpx, "AsyncClient", patched_async_client)

    sf = _make_memory_sf()
    eval_routes.set_eval_tms_transport(httpx.MockTransport(mock_tms_handler))
    chat_routes.set_chat_tms_transport(httpx.MockTransport(mock_tms_handler))

    def override_db():
        db = sf()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db_session] = override_db

    forbidden_fragments = [
        "Kavita Nair",
        "Kavita",
        "18B Lotus Residency",
        "Lotus",
        "9876543210",
        "3210",
        "98765",
        "SYNTH_AWB_7788",
        "SYNTH_EVAL_AWB",
        "Dispatch after sunset",
        "Brother is busy",
        "https://",
        "test.user@example.com",
    ]
    allowed_keys = {
        "language",
        "ndr_reason_code",
        "conversation_state",
        "cue_tags",
        "has_negation",
        "has_uncertainty",
    }

    try:
        with caplog.at_level(logging.INFO):
            # Entry point 1: Direct call_gemini_fallback with embedded 10-digit phone.
            direct_res = asyncio.run(
                call_gemini_fallback(
                    "Dispatch after sunset on 9876543210 works fine",
                    language="en",
                    reason_code="CUSTOMER_NOT_REACHABLE",
                    state="awaiting_reply",
                    known_name="Kavita Nair",
                    known_address="18B Lotus Residency",
                    api_key_override="dummy-gemini-key",
                )
            )
            assert direct_res is not None

            # Entry point 2: Orchestrator directly (history present from initial greeting).
            db = sf()
            ship = _seed_shipment(db, awb="SYNTH_AWB_7788")
            tms = TmsClient(
                api_key="k-orch",
                base_url="https://tms.example.test",
                db=db,
                transport=httpx.MockTransport(mock_tms_handler),
            )
            orch = ConversationOrchestrator(
                db, tms, llm_api_key="dummy-gemini-key"
            )
            conv, _ = orch.start_outreach(ship)
            asyncio.run(
                orch.handle_customer_message(
                    conv, ship, "Brother is busy right now, try later"
                )
            )
            # Confirmation required before TMS write!
            assert conv.state == "awaiting_confirmation"
            assert tms_writes == []

            # Entry point 3: POST /api/eval/conversations/{id}/messages (exact contract preserved).
            client = TestClient(app)
            ev_create = client.post(
                "/api/eval/conversations",
                json={"awb": "SYNTH_EVAL_AWB", "tms_api_key": "k-eval"},
            )
            assert ev_create.status_code == 200
            assert set(ev_create.json().keys()) == {"conversation_id", "messages"}
            ev_cid = ev_create.json()["conversation_id"]
            ev_turn = client.post(
                f"/api/eval/conversations/{ev_cid}/messages",
                json={"text": "Brother is busy, call back later please"},
            )
            assert ev_turn.status_code == 200
            assert set(ev_turn.json().keys()) == {"messages"}

            # Entry point 4: POST /api/chat/{id}/customer-reply
            ship2 = _seed_shipment(db, awb="SYNTH_CHAT_AWB")
            conv2 = Conversation(
                shipment_id=ship2.id,
                awb=ship2.awb,
                tms_api_key_hash=ship2.tms_api_key_hash,
                language="en",
                state="awaiting_reply",
                assigned_mode="ai",
                encrypted_tms_key=encrypt_secret("k-chat"),
            )
            db.add(conv2)
            db.commit()
            chat_cid = conv2.id
            db.close()

            chat_resp = client.post(
                f"/api/chat/{chat_cid}/customer-reply",
                json={"text": "Please dispatch after sunset works fine"},
                auth=("ops-chat", "ops-chat-pass-123"),
            )
            assert chat_resp.status_code == 200

        # Verify all 4 entry points produced strictly allowlisted outbound payloads.
        assert len(captured_payloads) == 4
        for p in captured_payloads:
            assert set(p.keys()) == allowed_keys
            assert isinstance(p["cue_tags"], list) and len(p["cue_tags"]) >= 1
            _assert_no_forbidden_fragments(json.dumps(p), forbidden_fragments)

        # Verify zero forbidden fragments (incl. AWBs/URLs) in LLM module logs,
        # and zero personal/free-text PII in ALL captured logs (note: httpx INFO logs TMS URLs).
        llm_logs = " ".join(
            rec.getMessage()
            for rec in caplog.records
            if "llm_fallback" in rec.name or "orchestrator" in rec.name
        )
        _assert_no_forbidden_fragments(llm_logs, forbidden_fragments)
        pii_only_fragments = [
            f for f in forbidden_fragments if f not in {"SYNTH_EVAL_AWB", "SYNTH_AWB_7788", "https://"}
        ]
        combined_logs = " ".join(rec.getMessage() for rec in caplog.records)
        _assert_no_forbidden_fragments(combined_logs, pii_only_fragments)

        # Verify PatternCandidate rows store ONLY canonical generalized cue signatures.
        db_check = sf()
        candidates = db_check.scalars(select(PatternCandidate)).all()
        assert len(candidates) == 3  # orchestrator + eval + chat
        for cand in candidates:
            assert cand.scrubbed_sample.startswith("cues ")
            _assert_no_forbidden_fragments(cand.scrubbed_sample, forbidden_fragments)
            _assert_no_forbidden_fragments(cand.proposed_pattern, forbidden_fragments)
        db_check.close()
        assert tms_writes == []
    finally:
        eval_routes._EVAL_TENANT_KEYS.clear()
        eval_routes.set_eval_tms_transport(None)
        chat_routes.set_chat_tms_transport(None)
        app.dependency_overrides.clear()
        get_settings.cache_clear()


# ---------------------------------------------------------------------------
# 2. Failure & Validation Resilience (0 TMS Writes, 0 Unhandled Exceptions)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "failure_case",
    [
        "timeout",
        "http_429",
        "http_500",
        "malformed_json",
        "missing_confidence",
        "invalid_intent",
        "extra_field",
        "out_of_range_day",
        "invalid_slot",
        "free_text_rto_reason",
        "low_confidence",
        "missing_key",
    ],
)
def test_gemini_failures_and_invalid_outputs_fail_safely(
    monkeypatch, failure_case: str
) -> None:
    """Timeouts, 429, 500, malformed/invalid JSON, missing confidence, low confidence, and missing key never trigger writes."""
    if failure_case == "missing_key":
        monkeypatch.delenv("GEMINI_API_KEY", raising=False)
        api_key = ""
    else:
        monkeypatch.setenv("GEMINI_API_KEY", "dummy-key")
        api_key = "dummy-key"
    get_settings.cache_clear()

    def gemini_handler(request: httpx.Request) -> httpx.Response:
        if failure_case == "timeout":
            raise httpx.ReadTimeout("simulated timeout", request=request)
        if failure_case == "http_429":
            return httpx.Response(429, json={"error": "rate_limited"})
        if failure_case == "http_500":
            return httpx.Response(500, json={"error": "internal"})
        if failure_case == "malformed_json":
            return httpx.Response(
                200,
                json={"candidates": [{"content": {"parts": [{"text": "{intent: bad"}]}}]},
            )
        if failure_case == "missing_confidence":
            return _gemini_json_response(
                {"intent": "reattempt", "day_offset": 1, "slot": "evening"}
            )
        if failure_case == "invalid_intent":
            return _gemini_json_response({"intent": "delete_shipment", "confidence": 0.99})
        if failure_case == "extra_field":
            return _gemini_json_response(
                {"intent": "reattempt", "day_offset": 1, "slot": "morning", "confidence": 0.9, "tool": "hack"}
            )
        if failure_case == "out_of_range_day":
            return _gemini_json_response(
                {"intent": "reattempt", "day_offset": 9, "slot": "morning", "confidence": 0.9}
            )
        if failure_case == "invalid_slot":
            return _gemini_json_response(
                {"intent": "reattempt", "day_offset": 1, "slot": "midnight", "confidence": 0.9}
            )
        if failure_case == "free_text_rto_reason":
            return _gemini_json_response(
                {"intent": "rto", "rto_reason": "call 9876543210", "confidence": 0.95}
            )
        if failure_case == "low_confidence":
            return _gemini_json_response(
                {"intent": "reattempt", "day_offset": 1, "slot": "morning", "confidence": 0.45}
            )
        return httpx.Response(500)

    tms_writes: list[str] = []

    def tms_handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            tms_writes.append(request.url.path)
        return httpx.Response(200, json={"ok": True})

    sf = _make_memory_sf()
    db = sf()
    try:
        ship = _seed_shipment(db, awb=f"SYNTH_FAIL_{failure_case}")
        tms = TmsClient(
            api_key="k-fail",
            base_url="https://tms.example.test",
            db=db,
            transport=httpx.MockTransport(tms_handler),
        )
        orch = ConversationOrchestrator(
            db,
            tms,
            llm_api_key=api_key,
            llm_transport=httpx.MockTransport(gemini_handler),
        )
        conv, _ = orch.start_outreach(ship)
        replies = asyncio.run(
            orch.handle_customer_message(
                conv, ship, "Dispatch after sunset works fine"
            )
        )
        assert len(replies) == 1
        assert tms_writes == []
        assert conv.pending_action is None
        assert conv.state == "awaiting_reply"
    finally:
        db.close()
        get_settings.cache_clear()


# ---------------------------------------------------------------------------
# 3. Rules-First, Approved Pattern, STOP Durability & Safe Clarification
# ---------------------------------------------------------------------------


def test_rules_first_approved_pattern_and_stop_bypass_gemini(monkeypatch) -> None:
    """Gate 1 rules, Gate 2 approved patterns, and STOP must never call Gemini."""
    monkeypatch.setenv("GEMINI_API_KEY", "dummy-key")
    get_settings.cache_clear()
    gemini_calls = 0

    def gemini_handler(_req: httpx.Request) -> httpx.Response:
        nonlocal gemini_calls
        gemini_calls += 1
        return _gemini_json_response({"intent": "clarify", "confidence": 0.9})

    tms_calls: list[str] = []

    def tms_handler(request: httpx.Request) -> httpx.Response:
        tms_calls.append(request.url.path)
        if request.url.path.endswith("/opt-out"):
            return httpx.Response(500)
        return httpx.Response(200, json={"ok": True})

    sf = _make_memory_sf()
    db = sf()
    try:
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
                approved_by="ops_admin",
                is_active=True,
            )
        )
        db.commit()

        ship = _seed_shipment(db, awb="SYNTH_BYPASS")
        tms = TmsClient(
            api_key="k-bypass",
            base_url="https://tms.example.test",
            db=db,
            transport=httpx.MockTransport(tms_handler),
            sleep=lambda _: asyncio.sleep(0),
        )
        orch = ConversationOrchestrator(
            db,
            tms,
            llm_api_key="dummy-key",
            llm_transport=httpx.MockTransport(gemini_handler),
        )
        conv, _ = orch.start_outreach(ship)

        # Gate 1 rule -> 0 Gemini calls
        asyncio.run(orch.handle_customer_message(conv, ship, "tomorrow morning please"))
        assert gemini_calls == 0

        # Reset and hit Gate 2 approved pattern -> 0 Gemini calls AND resolves via Gate 2
        conv.state = "awaiting_reply"
        conv.pending_action = None
        conv.pending_payload_json = None
        db.commit()
        asyncio.run(orch.handle_customer_message(conv, ship, "Please dispatch after sunset"))
        assert gemini_calls == 0
        assert conv.state == "awaiting_confirmation"
        assert conv.pending_action == "reattempt"

        # STOP -> 0 Gemini calls, local opt-out durable even when TMS returns 500
        asyncio.run(orch.handle_customer_message(conv, ship, "STOP"))
        assert gemini_calls == 0
        assert ship.opted_out is True
        assert ship.status == "opted_out_sync_pending"
        assert conv.resolved_outcome == "opt_out"
    finally:
        db.close()
        get_settings.cache_clear()


# ---------------------------------------------------------------------------
# 4. Synthetic Multilingual Routing Evaluation (Rules vs Allowlisted LLM vs Clarify)
# ---------------------------------------------------------------------------


def test_synthetic_multilingual_routing_matrix() -> None:
    """Classify synthetic EN/HI/Hinglish/TA utterances across Gate 1, Allowlisted Gemini, and Clarify.

    NOTE: This verifies routing and privacy boundaries ONLY, NOT real Gemini accuracy.
    """
    cases = [
        # (lang, text, expected_route)
        ("en", "tomorrow morning please", "rules"),
        ("hi", "कल शाम को भेज दीजिए", "rules"),
        ("hinglish", "kal mat bhejna", "rules"),
        ("ta", "நாளை அனுப்ப வேண்டாம்", "rules"),
        ("en", "Dispatch after sunset works fine", "mock_gemini"),
        ("hinglish", "Abhi busy hoon, baad mein try karo", "mock_gemini"),
        ("hi", "अभी बाहर हूँ, बाद में कोशिश करें", "mock_gemini"),
        ("ta", "நேரமில்லை, பிறகு முயற்சி செய்யுங்கள்", "mock_gemini"),
        ("en", "Please hand it over to Ramesh at 22 Park Lane", "clarify_blocked"),
        ("en", "Hmm okay something else entirely", "clarify_no_cues"),
        ("ta", "இப்போ கொஞ்சம் சிக்கல் இருக்கு", "clarify_no_cues"),  # nuance loss case
    ]

    gemini_calls = 0

    def mock_gemini(_req: httpx.Request) -> httpx.Response:
        nonlocal gemini_calls
        gemini_calls += 1
        return _gemini_json_response(
            {
                "intent": "reattempt",
                "day_offset": _next_non_sunday_offset(),
                "slot": "evening",
                "confidence": 0.88,
            }
        )

    for lang, text, expected in cases:
        sf = _make_memory_sf()
        db = sf()
        before = gemini_calls
        try:
            ship = _seed_shipment(db, awb=f"SYNTH_MAT_{lang}_{before}", lang=lang)
            tms = TmsClient(
                api_key="k-mat",
                base_url="https://tms.example.test",
                db=db,
                transport=httpx.MockTransport(lambda _r: httpx.Response(200, json={})),
            )
            orch = ConversationOrchestrator(
                db,
                tms,
                llm_api_key="dummy-key",
                llm_transport=httpx.MockTransport(mock_gemini),
            )
            conv, _ = orch.start_outreach(ship)
            asyncio.run(orch.handle_customer_message(conv, ship, text))
            called = gemini_calls > before

            if expected == "rules":
                assert not called, f"Expected Gate 1 rules for {text!r}"
            elif expected == "mock_gemini":
                assert called, f"Expected allowlisted Gemini call for {text!r}"
            else:
                assert not called, f"Expected safe clarify (no LLM) for {text!r}"
                events = [
                    e.event_type
                    for e in db.scalars(
                        select(ShipmentTimelineEvent).where(
                            ShipmentTimelineEvent.shipment_id == ship.id
                        )
                    ).all()
                ]
                if expected == "clarify_blocked":
                    assert "privacy_filter_blocked_llm" in events
                else:
                    assert "insufficient_safe_cues_for_llm" in events
        finally:
            db.close()

    # Double-check ExtractedIntentSchema rejects extra keys directly.
    with pytest.raises(Exception):
        ExtractedIntentSchema.model_validate(
            {"intent": "reattempt", "confidence": 0.9, "unexpected": "x"}
        )

    # Confirm allowlist builder returns None for ambiguous text containing no cues.
    payload, reason = build_allowlisted_llm_representation(
        "just checking in about stuff",
        language="en",
        reason_code="UNKNOWN",
        state="awaiting_reply",
    )
    assert payload is None
    assert reason == "no_allowlisted_cues"


def test_hinglish_negation_blocked_in_gate1_and_polarity_guard_in_gate3() -> None:
    """Hinglish negation must never book a reattempt in Gate 1 or even if Gate 3 proposes one."""
    tms_writes: list[str] = []
    gemini_calls = 0

    def mock_gemini_reattempt(_req: httpx.Request) -> httpx.Response:
        nonlocal gemini_calls
        gemini_calls += 1
        return _gemini_json_response(
            {
                "intent": "reattempt",
                "day_offset": _next_non_sunday_offset(),
                "slot": "morning",
                "confidence": 0.95,
            }
        )

    def mock_tms(req: httpx.Request) -> httpx.Response:
        if req.method == "POST":
            tms_writes.append(req.url.path)
        return httpx.Response(200, json={"ok": True})

    sf = _make_memory_sf()
    db = sf()
    try:
        ship = _seed_shipment(db, awb="SYNTH_NEG_HL", lang="hinglish")
        tms = TmsClient(
            api_key="k-neg-hl",
            base_url="https://tms.example.test",
            db=db,
            transport=httpx.MockTransport(mock_tms),
        )
        orch = ConversationOrchestrator(
            db,
            tms,
            llm_api_key="dummy-key",
            llm_transport=httpx.MockTransport(mock_gemini_reattempt),
        )
        conv, _ = orch.start_outreach(ship)

        # Case A: "Kal mat bhejna, baad mein try karo" stops in Gate 1 -> 0 Gemini calls, 0 writes.
        r1 = asyncio.run(
            orch.handle_customer_message(conv, ship, "Kal mat bhejna, baad mein try karo")
        )
        assert len(r1) == 1
        assert gemini_calls == 0
        assert conv.pending_action is None
        assert conv.state == "awaiting_reply"

        # Case B: Utterance with negation that misses Gate 1 ("do not try now, maybe later")
        # reaches Gate 3 with has_negation=True; even if mocked Gemini returns reattempt@0.95,
        # orchestrator polarity guard rejects it -> clarify, 0 writes.
        r2 = asyncio.run(
            orch.handle_customer_message(conv, ship, "No, baad mein try karo")
        )
        assert len(r2) == 1
        assert gemini_calls == 1
        assert conv.pending_action is None
        assert conv.state == "awaiting_reply"
        assert tms_writes == []
    finally:
        db.close()
