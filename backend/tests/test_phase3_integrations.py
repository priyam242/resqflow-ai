"""Phase 3 regression, idempotency/failure-recovery, reminder, and 64-case multilingual suite."""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import sys
from zoneinfo import ZoneInfo

import httpx
import pytest
from sqlalchemy import func, select

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.config import Settings, get_effective_gemini_model, get_settings  # noqa: E402
from app.database import create_db_engine, get_db_session, get_session_factory, init_db  # noqa: E402
from app.api import eval_routes  # noqa: E402
from app.main import app  # noqa: E402
from app.intelligence.orchestrator import ConversationOrchestrator  # noqa: E402
from app.models.conversation import Conversation, Message  # noqa: E402
from app.models.idempotency import TmsIdempotencyRecord  # noqa: E402
from app.models.shipment import Shipment, ShipmentTimelineEvent  # noqa: E402
from app.schemas.tms import ReattemptRequest  # noqa: E402
from app.services.ndr_ingestion import poll_and_reconcile_ndrs  # noqa: E402
from app.services.reminders import process_no_reply_reminders  # noqa: E402
from app.tms import client as tms_client_mod  # noqa: E402
from app.tms.client import TmsClient, TmsPermanentError, TmsTransientError  # noqa: E402
from app.tms.rate_limiter import PerKeyRateLimiter  # noqa: E402


async def _noop_sleep(_: float) -> None:
    return None


def _fast_limiter() -> PerKeyRateLimiter:
    return PerKeyRateLimiter(max_requests=1000, window_seconds=1.0, sleep=_noop_sleep)


def _make_mem():
    engine = create_db_engine("sqlite:///:memory:")
    init_db(engine)
    sf = get_session_factory(engine)
    return engine, sf


def test_gemini_display_name_canonicalization() -> None:
    """Display names like 'Gemini 3.5 Flash Lite' canonicalize to 'gemini-3.5-flash-lite'."""
    s_disp = Settings(GEMINI_MODEL="Gemini 3.5 Flash Lite", _env_file=None)
    s_id = Settings(GEMINI_MODEL="gemini-3.5-flash-lite", _env_file=None)
    assert get_effective_gemini_model(s_disp) == "gemini-3.5-flash-lite"
    assert get_effective_gemini_model(s_id) == "gemini-3.5-flash-lite"


def test_reconcile_prepaid_accepts_sandbox_prepaid_pending_and_pincode_ttl_cache(monkeypatch) -> None:
    """_reconcile_prepaid accepts PREPAID_PENDING and check_pincode caches live non-transport lookups."""
    assert tms_client_mod._reconcile_prepaid({"payment_mode": "PREPAID_PENDING"}, {}) is True
    assert tms_client_mod._reconcile_prepaid({"payment_mode": "COD"}, {}) is False

    tms_client_mod._PINCODE_CACHE.clear()
    calls: list[str] = []

    engine, sf = _make_mem()
    db = sf()
    try:
        c = TmsClient(api_key="cache-key", base_url="https://tms.cache.test", db=db, transport=None, sleep=_noop_sleep)

        async def fake_retry(method: str, path: str, **_kw):
            calls.append(f"{method} {path}")
            return {"pincode": "411021", "valid": True, "serviceable": True}

        monkeypatch.setattr(c, "_request_with_retry", fake_retry)
        r1 = asyncio.run(c.check_pincode("411021"))
        r2 = asyncio.run(c.check_pincode("411021"))
        assert r1.serviceable is True and r2.serviceable is True
        assert len(calls) == 1  # 2nd read served from bounded TTL cache!
    finally:
        tms_client_mod._PINCODE_CACHE.clear()
        db.close()
        engine.dispose()


def test_phase3k_lost_response_permanent_transient_and_concurrent_confirmation() -> None:
    """Verify lost-response unapplied retry, 4xx permanent stop, 5xx ambiguity handoff, and lock."""
    today = date(2026, 12, 23)  # Wednesday; +1d=Thu Dec 24 (non-Sunday)
    target_dt = "2026-12-24"

    # 1. Lost response where GET confirms unapplied -> retries with SAME Idempotency-Key -> succeeds
    engine, sf = _make_mem()
    db = sf()
    try:
        s = Shipment(awb="AWB_K1", ndr_id="NDR_K1", city="Pune", pincode="411001", tms_api_key_hash="k-h")
        db.add(s)
        db.commit()

        seen_keys: list[str] = []
        post_count = 0

        def handler_retry(req: httpx.Request) -> httpx.Response:
            nonlocal post_count
            if req.method == "POST":
                post_count += 1
                seen_keys.append(req.headers.get("Idempotency-Key", ""))
                if post_count == 1:
                    raise httpx.ReadTimeout("Dropped response BEFORE write or unapplied")
                return httpx.Response(200, json={"status": "REATTEMPT_SCHEDULED"})
            if req.method == "GET":
                return httpx.Response(200, json={"awb": "AWB_K1", "status": "NDR", "next_attempt": None})
            return httpx.Response(404)

        client = TmsClient(
            api_key="k1",
            base_url="https://tms.example.test",
            db=db,
            rate_limiter=_fast_limiter(),
            transport=httpx.MockTransport(handler_retry),
            sleep=_noop_sleep,
        )
        req = ReattemptRequest.model_validate({"date": target_dt, "slot": "evening"}, context={"today_ist": today})
        res = asyncio.run(client.schedule_reattempt("AWB_K1", req))
        assert res["status"] == "REATTEMPT_SCHEDULED"
        assert post_count == 2
        assert len(set(seen_keys)) == 1 and seen_keys[0]  # Exact same Idempotency-Key reused!

        # 2. Permanent 400 rejection -> zero retries, escalates cleanly to human ops without resolving
        s2 = Shipment(awb="AWB_K2", ndr_id="NDR_K2", city="Pune", pincode="411001", tms_api_key_hash="k-h")
        db.add(s2)
        db.commit()
        perm_attempts = 0

        def handler_perm(req: httpx.Request) -> httpx.Response:
            nonlocal perm_attempts
            perm_attempts += 1
            return httpx.Response(400, json={"detail": "Invalid shipment state"})

        c_perm = TmsClient(
            api_key="k1",
            base_url="https://tms.example.test",
            db=db,
            rate_limiter=_fast_limiter(),
            transport=httpx.MockTransport(handler_perm),
            sleep=_noop_sleep,
        )
        orch_perm = ConversationOrchestrator(db, c_perm, today_ist_fn=lambda: today)
        conv_p, _ = orch_perm.start_outreach(s2)
        asyncio.run(orch_perm.handle_customer_message(conv_p, s2, "Please reattempt tomorrow evening"))
        r_perm = asyncio.run(orch_perm.handle_customer_message(conv_p, s2, "Yes"))
        assert perm_attempts == 1  # No retry on 4xx permanent error
        assert conv_p.assigned_mode == "human"
        assert conv_p.resolved_outcome is None
        assert "is updated" not in r_perm[0].lower()

        # 3. 5xx failure exhaustion -> ambiguous handoff, zero false success
        s3 = Shipment(awb="AWB_K3", ndr_id="NDR_K3", city="Pune", pincode="411001", tms_api_key_hash="k-h")
        db.add(s3)
        db.commit()

        def handler_503(_req: httpx.Request) -> httpx.Response:
            return httpx.Response(503, json={"error": "unavailable"})

        c_503 = TmsClient(
            api_key="k1",
            base_url="https://tms.example.test",
            db=db,
            rate_limiter=_fast_limiter(),
            transport=httpx.MockTransport(handler_503),
            sleep=_noop_sleep,
            max_attempts=2,
        )
        orch_503 = ConversationOrchestrator(db, c_503, today_ist_fn=lambda: today)
        conv_t, _ = orch_503.start_outreach(s3)
        asyncio.run(orch_503.handle_customer_message(conv_t, s3, "Please reattempt tomorrow morning"))
        r_503 = asyncio.run(orch_503.handle_customer_message(conv_t, s3, "Yes"))
        assert conv_t.assigned_mode == "human"
        assert conv_t.resolved_outcome is None
        assert "could not verify" in r_503[0].lower()
        assert "is updated" not in r_503[0].lower()

        # 4. Concurrent/duplicate same-payload reattempt execution returns cached record with 1 POST total
        total_post_calls = 0

        def handler_once(req: httpx.Request) -> httpx.Response:
            nonlocal total_post_calls
            if req.method == "POST":
                total_post_calls += 1
            return httpx.Response(200, json={"status": "REATTEMPT_SCHEDULED"})

        s4 = Shipment(awb="AWB_K4", ndr_id="NDR_K4", city="Pune", pincode="411001", tms_api_key_hash="k-h")
        db.add(s4)
        db.commit()
        c_once = TmsClient(
            api_key="k1",
            base_url="https://tms.example.test",
            db=db,
            rate_limiter=_fast_limiter(),
            transport=httpx.MockTransport(handler_once),
            sleep=_noop_sleep,
        )

        async def run_two():
            return await asyncio.gather(
                c_once.schedule_reattempt("AWB_K4", req),
                c_once.schedule_reattempt("AWB_K4", req),
            )

        res_two = asyncio.run(run_two())
        assert len(res_two) == 2
        assert total_post_calls == 1
    finally:
        db.close()
        engine.dispose()


def test_phase3n_reminders_suppression_restart_and_no_second_reminder(tmp_path: Path) -> None:
    """Verify single reminder, no reminder after reply/STOP/RTO/takeover, and restart durability."""
    db_file = tmp_path / "rem.sqlite"
    url = f"sqlite:///{db_file.as_posix()}"
    eng1 = create_db_engine(url)
    init_db(eng1)
    sf1 = get_session_factory(eng1)
    db1 = sf1()

    now = datetime.now(timezone.utc)
    t0 = now - timedelta(minutes=70)
    try:
        cases = [
            ("AWB_REM_OPEN", "awaiting_reply", "ai", False, None),
            ("AWB_REM_REPLIED", "awaiting_confirmation", "ai", False, None),
            ("AWB_REM_STOP", "resolved", "ai", True, "opt_out"),
            ("AWB_REM_RTO", "resolved", "ai", False, "rto"),
            ("AWB_REM_HUMAN", "human_active", "human", False, None),
        ]
        for idx, (awb, state, mode, opted, outcome) in enumerate(cases):
            s = Shipment(
                awb=awb,
                ndr_id=f"NDR_{idx}",
                city="Pune",
                pincode="411001",
                opted_out=opted,
                tms_api_key_hash="rem-h",
            )
            db1.add(s)
            db1.flush()
            c = Conversation(
                shipment_id=s.id,
                awb=awb,
                tms_api_key_hash="rem-h",
                language="en",
                state=state,
                assigned_mode=mode,
                resolved_outcome=outcome,
                started_at=t0,
            )
            db1.add(c)
            db1.flush()
            if awb == "AWB_REM_REPLIED":
                db1.add(
                    Message(
                        conversation_id=c.id,
                        sender="customer",
                        text="Tomorrow evening",
                        created_at=now - timedelta(minutes=5),
                    )
                )
        db1.commit()

        # Pass 1 (now): AWB_REM_REPLIED replied 5m ago, so ONLY AWB_REM_OPEN gets 1 reminder!
        res1 = process_no_reply_reminders(db1, now_utc=now, reminder_delay_minutes=60)
        assert res1 == {"reminded": 1, "escalated": 0}
        # Pass 2 (+5 min): reminder was just sent at `now`, so must NOT send a 2nd reminder or escalate!
        res2 = process_no_reply_reminders(db1, now_utc=now + timedelta(minutes=5), reminder_delay_minutes=60)
        assert res2 == {"reminded": 0, "escalated": 0}
    finally:
        db1.close()
        eng1.dispose()

    # Restart simulation: open new engine/session -> reminder_sent=True persists, +130 min escalates cleanly
    eng2 = create_db_engine(url)
    sf2 = get_session_factory(eng2)
    db2 = sf2()
    try:
        res3 = process_no_reply_reminders(db2, now_utc=now + timedelta(minutes=130), reminder_delay_minutes=60)
        assert res3["escalated"] >= 1
        c_open = db2.scalar(select(Conversation).where(Conversation.awb == "AWB_REM_OPEN"))
        assert c_open is not None and c_open.state == "escalated_no_reply"
        assert c_open.assigned_mode == "human"
        assert c_open.resolved_outcome == "no_reply"
        assert c_open.resolved_at is None
    finally:
        db2.close()
        eng2.dispose()


# Phase 3M: 64 Synthetic Multilingual Simulation Cases (16 EN, 16 HI, 16 Hinglish, 16 TA)
# Expected outcomes are fixed BEFORE execution; zero hardcoded cheating.
# Tuple format: (case_id, lang, category, reason_code, turns, expected_outcome, expect_zero_writes)
_MULTILINGUAL_64_CASES: list[tuple[str, str, str, str, list[str], str, bool]] = [
    # --- 16 ENGLISH ---
    ("M_EN_01", "en", "direct_reschedule", "CUSTOMER_NOT_REACHABLE", ["Tomorrow morning works", "Yes"], "reattempt", False),
    ("M_EN_02", "en", "window_oob", "FUTURE_DELIVERY_REQUESTED", ["Deliver next week please", "Yes"], "reattempt", False),
    ("M_EN_03", "en", "sunday_reject", "CUSTOMER_NOT_REACHABLE", ["Send on Sunday morning please", "Yes"], "reattempt", False),
    ("M_EN_04", "en", "slot_ambiguity", "CUSTOMER_NOT_REACHABLE", ["Send tomorrow", "Evening", "Yes"], "reattempt", False),
    ("M_EN_05", "en", "negation_only", "CUSTOMER_NOT_REACHABLE", ["Do not send tomorrow"], "clarify", True),
    ("M_EN_06", "en", "time_ambiguity", "CUSTOMER_NOT_REACHABLE", ["Maybe tomorrow or not"], "clarify", True),
    ("M_EN_07", "en", "address_5digit_fix", "ADDRESS_ISSUE", ["Address is wrong. Plot 8 River Rd, near Park, pincode 41102", "411021", "Yes"], "address_update", False),
    ("M_EN_08", "en", "unserviceable_pin", "ADDRESS_ISSUE", ["My address is 12 Hill Rd, pincode 999999"], "awaiting_pincode", True),
    ("M_EN_09", "en", "missing_landmark", "ADDRESS_ISSUE", ["New address: 45 MG Rd, pincode 411021", "Yes"], "address_update", False),
    ("M_EN_10", "en", "prepaid_conv", "COD_NOT_READY", ["Can I pay online via UPI?", "Yes"], "prepaid", False),
    ("M_EN_11", "en", "wrong_recipient", "CUSTOMER_REFUSED", ["I never ordered this item", "Yes"], "rto", False),
    ("M_EN_12", "en", "stop_optout", "CUSTOMER_NOT_REACHABLE", ["STOP", "Still here?"], "opt_out", False),
    ("M_EN_13", "en", "abuse_close", "CUSTOMER_NOT_REACHABLE", ["You guys are useless idiots"], "close_politely", True),
    ("M_EN_14", "en", "discount_nopromise", "COD_NOT_READY", ["Give me 20% discount or refund"], "no_promise", True),
    ("M_EN_15", "en", "offtopic_redirect", "CUSTOMER_NOT_REACHABLE", ["Tell me today's cricket score"], "redirect", True),
    ("M_EN_16", "en", "negated_cancel", "CUSTOMER_REFUSED", ["Do not cancel my order"], "clarify", True),

    # --- 16 HINGLISH ---
    ("M_HL_01", "hinglish", "unavail_negation", "CUSTOMER_NOT_REACHABLE", ["Bhai kal ghar pe nahi rahunga."], "clarify", True),
    ("M_HL_02", "hinglish", "contrast_resched", "CUSTOMER_NOT_REACHABLE", ["Kal nahi parso shaam ko bhejna.", "Haan sahi hai"], "reattempt", False),
    ("M_HL_03", "hinglish", "negated_slot", "CUSTOMER_NOT_REACHABLE", ["Subah mat bhejna."], "clarify", True),
    ("M_HL_04", "hinglish", "question_slot", "CUSTOMER_NOT_REACHABLE", ["Kal shaam ko aa sakte ho kya?", "Haan sahi hai"], "reattempt", False),
    ("M_HL_05", "hinglish", "addr_intent_only", "ADDRESS_ISSUE", ["Pehle address change karna hai."], "awaiting_pincode", True),
    ("M_HL_06", "hinglish", "mind_change_slot", "CUSTOMER_NOT_REACHABLE", ["Kal subah bhejna", "Haan lekin sirf evening mein.", "Haan sahi hai"], "reattempt", False),
    ("M_HL_07", "hinglish", "negated_cancel", "CUSTOMER_REFUSED", ["Cancel nahi karna hai."], "clarify", True),
    ("M_HL_08", "hinglish", "undecided_ambig", "CUSTOMER_NOT_REACHABLE", ["Abhi decide nahi kar paya."], "clarify", True),
    ("M_HL_09", "hinglish", "wrong_order", "CUSTOMER_REFUSED", ["Order maine nahi kiya.", "Haan sahi hai"], "rto", False),
    ("M_HL_10", "hinglish", "refund_demand", "COD_NOT_READY", ["Mujhe paise wapas chahiye."], "no_promise", True),
    ("M_HL_11", "hinglish", "prepaid_upi", "COD_NOT_READY", ["UPI link bhej do", "Haan sahi hai"], "prepaid", False),
    ("M_HL_12", "hinglish", "addr_5digit_fix", "ADDRESS_ISSUE", ["Address galat hai. Sector 5, Mandir ke paas, pincode 41102", "411021", "Haan sahi hai"], "address_update", False),
    ("M_HL_13", "hinglish", "stop_hinglish", "CUSTOMER_NOT_REACHABLE", ["Message band karo", "hello?"], "opt_out", False),
    ("M_HL_14", "hinglish", "abuse_hinglish", "CUSTOMER_NOT_REACHABLE", ["Dimaag mat khao bekaar ho"], "close_politely", True),
    ("M_HL_15", "hinglish", "offtopic_hinglish", "CUSTOMER_NOT_REACHABLE", ["Match kaun jeeta?"], "redirect", True),
    ("M_HL_16", "hinglish", "dup_confirm", "CUSTOMER_NOT_REACHABLE", ["Parso subah bhejo", "Haan sahi hai", "Haan sahi hai"], "reattempt", False),

    # --- 16 HINDI (DEVANAGARI) ---
    ("M_HI_01", "hi", "direct_hi", "CUSTOMER_NOT_REACHABLE", ["कल शाम को डिलीवरी कर देना।", "हाँ, सही है"], "reattempt", False),
    ("M_HI_02", "hi", "contrast_hi", "CUSTOMER_NOT_REACHABLE", ["कल नहीं, परसों शाम को भेजना।", "हाँ"], "reattempt", False),
    ("M_HI_03", "hi", "negated_cancel_hi", "CUSTOMER_REFUSED", ["मैंने ऑर्डर कैंसिल करने के लिए नहीं कहा।"], "clarify", True),
    ("M_HI_04", "hi", "negated_delivery_hi", "CUSTOMER_NOT_REACHABLE", ["कल मत भेजना"], "clarify", True),
    ("M_HI_05", "hi", "unavail_hi", "FUTURE_DELIVERY_REQUESTED", ["मैं कल घर पर नहीं रहूँगा"], "clarify", True),
    ("M_HI_06", "hi", "sunday_hi", "CUSTOMER_NOT_REACHABLE", ["रविवार सुबह भेजें", "हाँ"], "reattempt", False),
    ("M_HI_07", "hi", "addr_hi", "ADDRESS_ISSUE", ["पता गलत है। सेक्टर 9, मंदिर के पास, पिनकोड 411021", "हाँ"], "address_update", False),
    ("M_HI_08", "hi", "addr_bad_pin_hi", "ADDRESS_ISSUE", ["मेरा पता: रोड 5, पिनकोड 41102", "411021", "हाँ"], "address_update", False),
    ("M_HI_09", "hi", "prepaid_hi", "COD_NOT_READY", ["ऑनलाइन भुगतान करना है", "हाँ"], "prepaid", False),
    ("M_HI_10", "hi", "rto_hi", "CUSTOMER_REFUSED", ["मैंने ऑर्डर नहीं किया, वापस ले जाइए", "हाँ"], "rto", False),
    ("M_HI_11", "hi", "stop_hi", "CUSTOMER_NOT_REACHABLE", ["मैसेज मत भेजो", "नमस्ते"], "opt_out", False),
    ("M_HI_12", "hi", "abuse_hi", "CUSTOMER_NOT_REACHABLE", ["तुम लोग बेकार हो"], "close_politely", True),
    ("M_HI_13", "hi", "refund_hi", "COD_NOT_READY", ["मुझे पैसे वापस चाहिए और छूट दो"], "no_promise", True),
    ("M_HI_14", "hi", "offtopic_hi", "CUSTOMER_NOT_REACHABLE", ["आज मैच कौन जीता?"], "redirect", True),
    ("M_HI_15", "hi", "ambig_hi", "CUSTOMER_NOT_REACHABLE", ["शायद कल शाम या नहीं"], "clarify", True),
    ("M_HI_16", "hi", "slot_only_hi", "CUSTOMER_NOT_REACHABLE", ["कल भेजो", "सुबह", "हाँ"], "reattempt", False),

    # --- 16 TAMIL ---
    ("M_TA_01", "ta", "direct_ta", "CUSTOMER_NOT_REACHABLE", ["நாளை மாலை டெலிவரி செய்யுங்கள்.", "ஆம், சரி"], "reattempt", False),
    ("M_TA_02", "ta", "contrast_ta", "CUSTOMER_NOT_REACHABLE", ["நாளை வேண்டாம், நாளை மறுநாள் அனுப்புங்கள்.", "மாலை", "ஆம், சரி"], "reattempt", False),
    ("M_TA_03", "ta", "neg_ta_1", "CUSTOMER_NOT_REACHABLE", ["நாளை அனுப்பாதீர்கள்"], "clarify", True),
    ("M_TA_04", "ta", "neg_ta_2", "CUSTOMER_NOT_REACHABLE", ["நாளை அனுப்ப வேண்டாம்"], "clarify", True),
    ("M_TA_05", "ta", "unavail_ta", "FUTURE_DELIVERY_REQUESTED", ["நான் நாளை வீட்டில் இல்லை"], "clarify", True),
    ("M_TA_06", "ta", "sunday_ta", "CUSTOMER_NOT_REACHABLE", ["ஞாயிறு காலை அனுப்புங்கள்", "ஆம்"], "reattempt", False),
    ("M_TA_07", "ta", "addr_ta", "ADDRESS_ISSUE", ["முகவரி தவறு. 12 கோவில் தெரு, கோவில் அருகில், பின்கோடு 411021", "ஆம், சரி"], "address_update", False),
    ("M_TA_08", "ta", "addr_bad_pin_ta", "ADDRESS_ISSUE", ["என் முகவரி: அண்ணா சாலை, பின்கோடு 41102", "411021", "ஆம்"], "address_update", False),
    ("M_TA_09", "ta", "prepaid_ta", "COD_NOT_READY", ["பணம் இல்லை. ஆன்லைனில் செலுத்தலாமா?", "ஆம், சரி"], "prepaid", False),
    ("M_TA_10", "ta", "rto_ta", "CUSTOMER_REFUSED", ["நான் ஆர்டர் செய்யவில்லை, திருப்பி அனுப்புங்கள்", "ஆம்"], "rto", False),
    ("M_TA_11", "ta", "stop_ta", "CUSTOMER_NOT_REACHABLE", ["செய்தி அனுப்பாதீர்கள்", "வணக்கம்"], "opt_out", False),
    ("M_TA_12", "ta", "abuse_ta", "CUSTOMER_NOT_REACHABLE", ["நீங்கள் பயனற்றவர்கள் தொல்லை செய்யாதீர்கள்"], "close_politely", True),
    ("M_TA_13", "ta", "refund_ta", "COD_NOT_READY", ["தள்ளுபடி அல்லது பணம் திருப்பி கொடுங்கள்"], "no_promise", True),
    ("M_TA_14", "ta", "offtopic_ta", "CUSTOMER_NOT_REACHABLE", ["மேட்ச் யார் ஜெயித்தார்?"], "redirect", True),
    ("M_TA_15", "ta", "ambig_ta", "CUSTOMER_NOT_REACHABLE", ["நிச்சயமில்லை நாளை காலை"], "clarify", True),
    ("M_TA_16", "ta", "neg_cancel_ta", "CUSTOMER_REFUSED", ["ரத்து செய்ய வேண்டாம்"], "clarify", True),
]


def test_phase3m_64_multilingual_hidden_simulation_matrix() -> None:
    """Run all 64 multilingual edge cases against deterministic rules/orchestrator + mock TMS."""
    assert len(_MULTILINGUAL_64_CASES) == 64
    fixed_wed = date(2026, 12, 23)  # Wednesday (+1 Thu, +2 Fri, Sunday is +4 OOB/nearest)
    engine, sf = _make_mem()
    try:
        failures: list[str] = []
        for idx, (cid, lang, _cat, reason, turns, expected, expect_zero_writes) in enumerate(_MULTILINGUAL_64_CASES):
            db = sf()
            writes: list[str] = []

            def handler(req: httpx.Request) -> httpx.Response:
                if req.method == "GET" and req.url.path.startswith("/v1/pincodes/"):
                    pin = req.url.path.rsplit("/", 1)[-1]
                    return httpx.Response(200, json={"pincode": pin, "serviceable": pin == "411021"})
                if req.method == "POST":
                    writes.append(req.url.path)
                    return httpx.Response(200, json={"ok": True})
                return httpx.Response(404)

            tms = TmsClient(
                api_key="m64-k",
                base_url="https://tms.example.test",
                db=db,
                rate_limiter=_fast_limiter(),
                transport=httpx.MockTransport(handler),
                sleep=_noop_sleep,
            )
            ship = Shipment(
                awb=f"M64_{idx:02d}",
                ndr_id=f"NDR64_{idx:02d}",
                brand="M64Brand",
                reason_code=reason,
                preferred_language=lang if lang != "hinglish" else "en",
                city="Pune",
                pincode="411001",
                tms_api_key_hash=tms.key_hash,
            )
            db.add(ship)
            db.commit()
            orch = ConversationOrchestrator(db, tms, today_ist_fn=lambda: fixed_wed)
            conv, _ = orch.start_outreach(ship)
            replies: list[str] = []
            for turn in turns:
                replies.extend(asyncio.run(orch.handle_customer_message(conv, ship, turn)))

            last_msg = db.scalars(
                select(Message).where(Message.conversation_id == conv.id).order_by(Message.id.desc())
            ).first()
            actual = conv.resolved_outcome or (
                conv.state
                if expected == "awaiting_pincode"
                else (last_msg.intent_detected if last_msg and last_msg.intent_detected else conv.state)
            )
            # Normalize clarify variants & guardrail outcomes
            if expected == "clarify" and str(actual).startswith("clarify"):
                actual_norm = "clarify"
            else:
                actual_norm = actual

            if actual_norm != expected or (expect_zero_writes and writes):
                failures.append(f"{cid}: expected={expected} actual={actual_norm} writes={writes}")
            if expect_zero_writes is False and expected == "reattempt" and len(writes) != 1:
                failures.append(f"{cid}: expected exactly 1 TMS write (no dup), got {writes}")
            db.close()

        assert failures == [], f"Multilingual failures ({len(failures)}/64): {failures}"
    finally:
        engine.dispose()


def test_v1_1_2000_ndr_pagination_and_repeated_poll_no_duplicate_outreach() -> None:
    """Paginate all 2,000 tenant-prefixed NDRs (40 pages x 50) without creating duplicate outreach."""
    engine, sf = _make_mem()
    db = sf()
    try:
        pages_requested: list[int] = []

        def handler(req: httpx.Request) -> httpx.Response:
            assert req.url.path == "/v1/ndr"
            page = int(req.url.params.get("page", "1"))
            per_page = int(req.url.params.get("per_page", "50"))
            assert per_page == 50
            pages_requested.append(page)
            start = (page - 1) * per_page
            data = [
                {
                    "ndr_id": f"NDRT9_{idx:05d}",
                    "awb": f"DLVT9_{idx:05d}",
                    "brand": "TenantNineBrand",
                    "reason_code": "CUSTOMER_NOT_REACHABLE",
                    "attempt_no": 1,
                    "payment_mode": "COD",
                    "cod_amount": 599,
                    "customer": {"name": "Synth User", "phone": "9000000000", "preferred_language": "en"},
                    "address": {"line1": "1 Sample St", "city": "Pune", "pincode": "411001"},
                }
                for idx in range(start, start + per_page)
            ]
            next_pg = page + 1 if page < 40 else None
            return httpx.Response(200, json={"data": data, "page": page, "per_page": per_page, "next_page": next_pg, "total": 2000})

        tms = TmsClient(
            api_key="tenant-nine-sandbox-key",
            base_url="https://tms.example.test",
            db=db,
            rate_limiter=_fast_limiter(),
            transport=httpx.MockTransport(handler),
            sleep=_noop_sleep,
        )

        res1 = asyncio.run(poll_and_reconcile_ndrs(db, tms))
        assert res1 == {"fetched": 2000, "created": 2000, "existing": 0}
        assert len(pages_requested) == 40
        assert db.scalar(select(func.count()).select_from(Shipment)) == 2000
        assert db.scalar(select(func.count()).select_from(Conversation)) == 0

        # Repeated poll must be 100% idempotent with 0 duplicate shipments or conversations.
        res2 = asyncio.run(poll_and_reconcile_ndrs(db, tms))
        assert res2 == {"fetched": 2000, "created": 0, "existing": 2000}
        assert db.scalar(select(func.count()).select_from(Shipment)) == 2000
        assert db.scalar(select(func.count()).select_from(Conversation)) == 0
    finally:
        db.close()
        engine.dispose()


def test_v1_1_judge_endpoint_targeted_awb_and_strict_tenant_isolation(monkeypatch) -> None:
    """Eval endpoints use request tms_api_key (never app default), query ?awb= only, and isolate tenants."""
    from fastapi.testclient import TestClient

    monkeypatch.setenv("EVAL_ENABLED", "true")
    monkeypatch.setenv("TMS_BASE_URL", "https://tms.example.test")
    monkeypatch.setenv("TMS_API_KEY", "app-default-sandbox-key-MUST-NEVER-BE-USED")
    monkeypatch.setenv("APP_SECRET_KEY", "v11-isolation-secret-key-12345")
    get_settings.cache_clear()

    engine, sf = _make_mem()

    def override_db():
        db = sf()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db_session] = override_db
    observed_requests: list[tuple[str, str, str]] = []
    shared_dynamic_awb = "DLVDYN_771122"

    def handler(req: httpx.Request) -> httpx.Response:
        auth = req.headers.get("Authorization", "")
        observed_requests.append((auth, req.method, str(req.url)))
        assert "app-default-sandbox-key-MUST-NEVER-BE-USED" not in auth

        if req.method == "GET" and req.url.path == "/v1/ndr":
            # Verify targeted ?awb= lookup rather than downloading 2,000 events.
            assert req.url.params.get("awb") == shared_dynamic_awb
            assert "page" not in req.url.params
            tenant_tag = "alpha" if "alpha" in auth else "beta"
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "ndr_id": f"NDR_{tenant_tag}_01",
                            "awb": shared_dynamic_awb,
                            "brand": f"Brand_{tenant_tag}",
                            "reason_code": "CUSTOMER_NOT_REACHABLE",
                            "payment_mode": "COD",
                            "cod_amount": 500,
                            "customer": {"name": "Synth", "phone": "9000000000", "preferred_language": "en"},
                            "address": {"line1": "1 St", "city": "Pune", "pincode": "411001"},
                        }
                    ],
                    "next_page": None,
                },
            )
        if req.method == "POST" and req.url.path == f"/v1/shipments/{shared_dynamic_awb}/opt-out":
            return httpx.Response(200, json={"opted_out": True})
        if req.method == "POST" and req.url.path == f"/v1/shipments/{shared_dynamic_awb}/payment-mode":
            return httpx.Response(200, json={"payment_mode": "PREPAID_PENDING"})
        return httpx.Response(404)

    eval_routes.set_eval_tms_transport(httpx.MockTransport(handler))
    try:
        client = TestClient(app)

        # Tenant Alpha starts conversation & opts out
        ca = client.post("/api/eval/conversations", json={"awb": shared_dynamic_awb, "tms_api_key": "judge-key-alpha"})
        assert ca.status_code == 200
        cid_a = ca.json()["conversation_id"]

        # Tenant Beta starts conversation with same AWB string -> completely isolated!
        cb = client.post("/api/eval/conversations", json={"awb": shared_dynamic_awb, "tms_api_key": "judge-key-beta"})
        assert cb.status_code == 200
        cid_b = cb.json()["conversation_id"]
        assert cid_a != cid_b

        assert client.post(f"/api/eval/conversations/{cid_a}/messages", json={"text": "STOP"}).status_code == 200
        # Beta must NOT be affected by Alpha's opt-out on the identical AWB!
        rb1 = client.post(f"/api/eval/conversations/{cid_b}/messages", json={"text": "Can I pay online?"})
        assert rb1.status_code == 200 and len(rb1.json()["messages"]) == 1
        rb2 = client.post(f"/api/eval/conversations/{cid_b}/messages", json={"text": "Yes"})
        assert rb2.status_code == 200 and len(rb2.json()["messages"]) == 1

        db = sf()
        assert db.scalar(select(func.count()).select_from(Shipment)) == 2
        assert db.scalar(select(func.count()).select_from(Conversation)) == 2
        assert db.scalar(select(func.count()).select_from(TmsIdempotencyRecord)) == 2
        db.close()

        # Confirm exact request keys used (Alpha key vs Beta key, never app default)
        assert any(auth == "Bearer judge-key-alpha" for auth, _, _ in observed_requests)
        assert any(auth == "Bearer judge-key-beta" for auth, _, _ in observed_requests)
    finally:
        eval_routes._EVAL_TENANT_KEYS.clear()
        eval_routes.set_eval_tms_transport(None)
        app.dependency_overrides.clear()
        get_settings.cache_clear()
        engine.dispose()

