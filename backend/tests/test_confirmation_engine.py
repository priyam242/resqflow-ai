"""Comprehensive regression & 100+ case matrix for contextual multilingual confirmation."""

from __future__ import annotations

import asyncio
from datetime import date, timedelta
import json
from pathlib import Path
import sys

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.pool import StaticPool

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.api.eval_routes import set_eval_tms_transport  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.database import create_db_engine, get_db_session, get_session_factory, init_db  # noqa: E402
from app.intelligence.confirmation import (  # noqa: E402
    classify_confirmation_reply,
    normalize_confirmation_text,
)
from app.intelligence.language import detect_language  # noqa: E402
from app.intelligence.orchestrator import ConversationOrchestrator  # noqa: E402
from app.intelligence.rules_engine import _extract_day_offset_or_date, _extract_slot  # noqa: E402
from app.main import app  # noqa: E402
from app.models.conversation import Conversation  # noqa: E402
from app.models.idempotency import TmsIdempotencyRecord  # noqa: E402
from app.models.patterns import BrandConfig  # noqa: E402
from app.models.shipment import Shipment, ShipmentTimelineEvent  # noqa: E402
from app.safety.guardrails import check_guardrails  # noqa: E402
from app.tms.client import TmsClient  # noqa: E402
from app.tms.rate_limiter import PerKeyRateLimiter  # noqa: E402


async def _noop_sleep(_: float) -> None:
    return None


def _run_orch_turn(
    *,
    customer_text: str,
    initial_state: str = "awaiting_confirmation",
    pending_action: str | None = "reattempt",
    pending_payload: dict | None = None,
    today_ist: date = date(2026, 12, 23),
    brand_allowed: list[str] | None = None,
    tms_fail: bool = False,
) -> tuple[str, str, int, list[str], dict | None, str]:
    """Execute one real orchestrator turn against isolated SQLite + mocked TMS."""
    engine = create_db_engine("sqlite:///:memory:")
    init_db(engine)
    db = get_session_factory(engine)()
    post_calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path.startswith("/v1/pincodes/"):
            return httpx.Response(200, json={"pincode": "411021", "serviceable": True, "valid": True})
        if request.method == "GET" and request.url.path.startswith("/v1/shipments/"):
            return httpx.Response(200, json={"awb": "SYNTH_MAT_01", "status": "open"})
        if request.method == "POST":
            post_calls.append({"path": request.url.path, "body": request.read().decode("utf-8")})
            if tms_fail:
                return httpx.Response(500, json={"error": "mock_500"})
            return httpx.Response(200, json={"ok": True})
        return httpx.Response(404)

    try:
        if brand_allowed is not None:
            db.add(BrandConfig(brand="MatrixBrand", tone="friendly", allowed_actions_json=brand_allowed))
        ship = Shipment(
            awb="SYNTH_MAT_01",
            ndr_id="SYNTH_NDR_MAT_01",
            brand="MatrixBrand",
            reason_code="COD_NOT_READY",
            preferred_language="en",
            payment_mode="COD",
            cod_amount=499.0,
            city="Jaipur",
            pincode="302018",
            tms_api_key_hash="tenant_matrix",
        )
        db.add(ship)
        db.flush()
        payload = (
            pending_payload
            if pending_payload is not None
            else ({"date": "2026-12-24", "slot": "evening"} if pending_action == "reattempt" else None)
        )
        conv = Conversation(
            shipment_id=ship.id,
            awb=ship.awb,
            tms_api_key_hash="tenant_matrix",
            language="en",
            state=initial_state,
            assigned_mode="ai",
            pending_action=pending_action,
            pending_payload_json=payload,
        )
        db.add(conv)
        db.commit()
        db.refresh(conv)

        client = TmsClient(
            api_key="synth-mat-key",
            base_url="https://tms.example.test",
            db=db,
            transport=httpx.MockTransport(handler),
            rate_limiter=PerKeyRateLimiter(max_requests=100, window_seconds=1.0, sleep=_noop_sleep),
            sleep=_noop_sleep,
        )
        orch = ConversationOrchestrator(db, client, today_ist_fn=lambda: today_ist)
        replies = asyncio.run(orch.handle_customer_message(conv, ship, customer_text))
        db.refresh(conv)
        return (
            conv.state,
            conv.pending_action or "",
            len(post_calls),
            replies,
            conv.pending_payload_json,
            conv.resolved_outcome or "",
        )
    finally:
        db.close()
        engine.dispose()


def _classify_for_matrix(text: str, pending_action: str | None = "reattempt", lang_hint: str = "en") -> str:
    lang = detect_language(text, fallback=lang_hint)
    guard = check_guardrails(text, lang)
    if guard is not None:
        if guard.outcome == "opt_out":
            return "OPT_OUT"
        if guard.outcome == "redirect":
            return "UNRELATED"
        return "AMBIGUOUS"
    slot = _extract_slot(text)
    req_date, _ = _extract_day_offset_or_date(text, date(2026, 12, 23))
    lower = text.lower()
    dec = classify_confirmation_reply(
        text,
        pending_action=pending_action,
        extracted_slot=slot,
        extracted_date=req_date,
        has_addr_marker=any(m in lower or m in text for m in ("address", "pata", "पता", "pincode")),
        has_prepaid=any(m in lower or m in text for m in ("prepaid", "upi", "pay online", "online pay")),
        has_explicit_rto="cancel" in lower and "not" not in lower and "nahi" not in lower and "नहीं" not in text,
        has_negated_cancel=any(p in lower or p in text for p in ("don't cancel", "cancel nahi karna", "कैंसिल नहीं करना")),
    )
    return dec.category


# Complete 100+ case parametrized confirmation matrix (Steps G, H, I, J, K)
CONFIRMATION_MATRIX: list[tuple[str, str, str, str, str, str, int, str]] = [
    # --- ENGLISH AFFIRMATIVES (12) ---
    ("M001", "en", "affirmative", "Yes", "awaiting_confirmation", "AFFIRMATIVE", 1, "resolved"),
    ("M002", "en", "affirmative", "Yes please", "awaiting_confirmation", "AFFIRMATIVE", 1, "resolved"),
    ("M003", "en", "affirmative", "Yes, confirm it", "awaiting_confirmation", "AFFIRMATIVE", 1, "resolved"),
    ("M004", "en", "affirmative", "Okay, go ahead", "awaiting_confirmation", "AFFIRMATIVE", 1, "resolved"),
    ("M005", "en", "affirmative", "Sure, do it", "awaiting_confirmation", "AFFIRMATIVE", 1, "resolved"),
    ("M006", "en", "affirmative", "That works for me", "awaiting_confirmation", "AFFIRMATIVE", 1, "resolved"),
    ("M007", "en", "affirmative", "Please proceed", "awaiting_confirmation", "AFFIRMATIVE", 1, "resolved"),
    ("M008", "en", "affirmative", "Sounds good", "awaiting_confirmation", "AFFIRMATIVE", 1, "resolved"),
    ("M009", "en", "affirmative", "Yes, schedule it", "awaiting_confirmation", "AFFIRMATIVE", 1, "resolved"),
    ("M010", "en", "affirmative", "I confirm", "awaiting_confirmation", "AFFIRMATIVE", 1, "resolved"),
    ("M011", "en", "affirmative", "Go ahead with that", "awaiting_confirmation", "AFFIRMATIVE", 1, "resolved"),
    ("M012", "en", "affirmative", "That's correct", "awaiting_confirmation", "AFFIRMATIVE", 1, "resolved"),
    # --- HINGLISH AFFIRMATIVES (15) ---
    ("M013", "hinglish", "affirmative", "Haan", "awaiting_confirmation", "AFFIRMATIVE", 1, "resolved"),
    ("M014", "hinglish", "affirmative", "Haa", "awaiting_confirmation", "AFFIRMATIVE", 1, "resolved"),
    ("M015", "hinglish", "affirmative", "Han", "awaiting_confirmation", "AFFIRMATIVE", 1, "resolved"),
    ("M016", "hinglish", "affirmative", "Haan bhai", "awaiting_confirmation", "AFFIRMATIVE", 1, "resolved"),
    ("M017", "hinglish", "affirmative", "Haan kar do", "awaiting_confirmation", "AFFIRMATIVE", 1, "resolved"),
    ("M018", "hinglish", "affirmative", "Haan pakka", "awaiting_confirmation", "AFFIRMATIVE", 1, "resolved"),
    ("M019", "hinglish", "affirmative", "Haan pakka kar do", "awaiting_confirmation", "AFFIRMATIVE", 1, "resolved"),
    ("M020", "hinglish", "affirmative", "Ji haan", "awaiting_confirmation", "AFFIRMATIVE", 1, "resolved"),
    ("M021", "hinglish", "affirmative", "Theek hai", "awaiting_confirmation", "AFFIRMATIVE", 1, "resolved"),
    ("M022", "hinglish", "affirmative", "Thik hai kar do", "awaiting_confirmation", "AFFIRMATIVE", 1, "resolved"),
    ("M023", "hinglish", "affirmative", "Bilkul", "awaiting_confirmation", "AFFIRMATIVE", 1, "resolved"),
    ("M024", "hinglish", "affirmative", "Kar dijiye", "awaiting_confirmation", "AFFIRMATIVE", 1, "resolved"),
    ("M025", "hinglish", "affirmative", "Haan confirm kar do", "awaiting_confirmation", "AFFIRMATIVE", 1, "resolved"),
    ("M026", "hinglish", "affirmative", "Okay bhai kar do", "awaiting_confirmation", "AFFIRMATIVE", 1, "resolved"),
    ("M027", "hinglish", "affirmative", "Haan yahi sahi hai", "awaiting_confirmation", "AFFIRMATIVE", 1, "resolved"),
    # --- HINDI AFFIRMATIVES (16) ---
    ("M028", "hi", "affirmative", "हाँ", "awaiting_confirmation", "AFFIRMATIVE", 1, "resolved"),
    ("M029", "hi", "affirmative", "हां", "awaiting_confirmation", "AFFIRMATIVE", 1, "resolved"),
    ("M030", "hi", "affirmative", "जी हाँ", "awaiting_confirmation", "AFFIRMATIVE", 1, "resolved"),
    ("M031", "hi", "affirmative", "जी हां", "awaiting_confirmation", "AFFIRMATIVE", 1, "resolved"),
    ("M032", "hi", "affirmative", "हाँ, पक्का कर दो।", "awaiting_confirmation", "AFFIRMATIVE", 1, "resolved"),
    ("M033", "hi", "affirmative", "हाँ पक्का कर दो", "awaiting_confirmation", "AFFIRMATIVE", 1, "resolved"),
    ("M034", "hi", "affirmative", "हाँ कर दो", "awaiting_confirmation", "AFFIRMATIVE", 1, "resolved"),
    ("M035", "hi", "affirmative", "ठीक है", "awaiting_confirmation", "AFFIRMATIVE", 1, "resolved"),
    ("M036", "hi", "affirmative", "ठीक है कर दो", "awaiting_confirmation", "AFFIRMATIVE", 1, "resolved"),
    ("M037", "hi", "affirmative", "जी बिल्कुल", "awaiting_confirmation", "AFFIRMATIVE", 1, "resolved"),
    ("M038", "hi", "affirmative", "पक्का कर दीजिए", "awaiting_confirmation", "AFFIRMATIVE", 1, "resolved"),
    ("M039", "hi", "affirmative", "हाँ यही सही है", "awaiting_confirmation", "AFFIRMATIVE", 1, "resolved"),
    ("M040", "hi", "affirmative", "हाँ, शेड्यूल कर दीजिए", "awaiting_confirmation", "AFFIRMATIVE", 1, "resolved"),
    ("M041", "hi", "affirmative", "कर दीजिए", "awaiting_confirmation", "AFFIRMATIVE", 1, "resolved"),
    ("M042", "hi", "affirmative", "हाँ, कन्फर्म कर दो।", "awaiting_confirmation", "AFFIRMATIVE", 1, "resolved"),
    ("M043", "hi", "whitespace_punct", "  हाँ ,   पक्का   कर   दो  ।।  ", "awaiting_confirmation", "AFFIRMATIVE", 1, "resolved"),
    # --- TAMIL AFFIRMATIVES (7) ---
    ("M044", "ta", "affirmative", "ஆம்", "awaiting_confirmation", "AFFIRMATIVE", 1, "resolved"),
    ("M045", "ta", "affirmative", "சரி", "awaiting_confirmation", "AFFIRMATIVE", 1, "resolved"),
    ("M046", "ta", "affirmative", "ஆமாம்", "awaiting_confirmation", "AFFIRMATIVE", 1, "resolved"),
    ("M047", "ta", "affirmative", "சரி செய்யுங்கள்", "awaiting_confirmation", "AFFIRMATIVE", 1, "resolved"),
    ("M048", "ta", "affirmative", "ஆம் உறுதி செய்கிறேன்", "awaiting_confirmation", "AFFIRMATIVE", 1, "resolved"),
    ("M049", "ta", "affirmative", "சரி பண்ணுங்க", "awaiting_confirmation", "AFFIRMATIVE", 1, "resolved"),
    ("M050", "ta", "affirmative", "ஆம் செய்யுங்கள்", "awaiting_confirmation", "AFFIRMATIVE", 1, "resolved"),
    # --- CASE / PUNCTUATION / WHITESPACE VARIATIONS (4) ---
    ("M051", "en", "case_punct", "  YES, PLEASE!!  ", "awaiting_confirmation", "AFFIRMATIVE", 1, "resolved"),
    ("M052", "hinglish", "case_punct", "  HAAN , PAKKA KAR DO !! ", "awaiting_confirmation", "AFFIRMATIVE", 1, "resolved"),
    ("M053", "en", "no_pending_standalone", "Yes", "awaiting_reply", "AFFIRMATIVE", 0, "awaiting_reply"),
    ("M054", "hi", "no_pending_standalone", "हाँ, पक्का कर दो।", "awaiting_reply", "AFFIRMATIVE", 0, "awaiting_reply"),
    # --- ENGLISH NEGATIONS / AMBIGUOUS / CORRECTIONS (11) ---
    ("M055", "en", "negation", "No", "awaiting_confirmation", "NEGATIVE", 0, "awaiting_reply"),
    ("M056", "en", "negation", "No, don't do it", "awaiting_confirmation", "NEGATIVE", 0, "awaiting_reply"),
    ("M057", "en", "negation", "Not yet", "awaiting_confirmation", "NEGATIVE", 0, "awaiting_reply"),
    ("M058", "en", "ambiguous", "Wait", "awaiting_confirmation", "AMBIGUOUS", 0, "awaiting_confirmation"),
    ("M059", "en", "ambiguous", "I am not sure", "awaiting_confirmation", "AMBIGUOUS", 0, "awaiting_confirmation"),
    ("M060", "en", "correction", "Yes but not tomorrow", "awaiting_confirmation", "CORRECTION", 0, "awaiting_reply"),
    ("M061", "en", "correction", "Yes, change it to morning", "awaiting_confirmation", "CORRECTION", 0, "awaiting_confirmation"),
    ("M062", "en", "correction", "No, I meant evening", "awaiting_confirmation", "CORRECTION", 0, "awaiting_confirmation"),
    ("M063", "en", "negated_cancel", "Don't cancel my order", "awaiting_confirmation", "AMBIGUOUS", 0, "awaiting_confirmation"),
    ("M064", "en", "ambiguous", "Let me think", "awaiting_confirmation", "AMBIGUOUS", 0, "awaiting_confirmation"),
    ("M065", "en", "ambiguous", "Maybe later", "awaiting_confirmation", "AMBIGUOUS", 0, "awaiting_confirmation"),
    # --- HINGLISH NEGATIONS / AMBIGUOUS / CORRECTIONS (12) ---
    ("M066", "hinglish", "negation", "Nahi", "awaiting_confirmation", "NEGATIVE", 0, "awaiting_reply"),
    ("M067", "hinglish", "negation", "Nahi bhai", "awaiting_confirmation", "NEGATIVE", 0, "awaiting_reply"),
    ("M068", "hinglish", "negation", "Abhi nahi", "awaiting_confirmation", "NEGATIVE", 0, "awaiting_reply"),
    ("M069", "hinglish", "ambiguous", "Ruko", "awaiting_confirmation", "AMBIGUOUS", 0, "awaiting_confirmation"),
    ("M070", "hinglish", "negation", "Mat karo", "awaiting_confirmation", "NEGATIVE", 0, "awaiting_reply"),
    ("M071", "hinglish", "correction", "Haan lekin kal nahi", "awaiting_confirmation", "CORRECTION", 0, "awaiting_reply"),
    ("M072", "hinglish", "correction", "Haan par morning mein", "awaiting_confirmation", "CORRECTION", 0, "awaiting_confirmation"),
    ("M073", "hinglish", "correction", "Kal nahi parso", "awaiting_confirmation", "CORRECTION", 0, "awaiting_confirmation"),
    ("M074", "hinglish", "ambiguous", "Pakka nahi hai", "awaiting_confirmation", "AMBIGUOUS", 0, "awaiting_confirmation"),
    ("M075", "hinglish", "negated_cancel", "Cancel nahi karna", "awaiting_confirmation", "AMBIGUOUS", 0, "awaiting_confirmation"),
    ("M076", "hinglish", "correction", "Pehle address change karna hai", "awaiting_confirmation", "CORRECTION", 0, "awaiting_reply"),
    ("M077", "hinglish", "negation", "Abhi confirm mat karna", "awaiting_confirmation", "NEGATIVE", 0, "awaiting_reply"),
    # --- HINDI NEGATIONS / AMBIGUOUS / CORRECTIONS (12) ---
    ("M078", "hi", "negation", "नहीं", "awaiting_confirmation", "NEGATIVE", 0, "awaiting_reply"),
    ("M079", "hi", "negation", "अभी नहीं", "awaiting_confirmation", "NEGATIVE", 0, "awaiting_reply"),
    ("M080", "hi", "ambiguous", "रुको", "awaiting_confirmation", "AMBIGUOUS", 0, "awaiting_confirmation"),
    ("M081", "hi", "negation", "मत करना", "awaiting_confirmation", "NEGATIVE", 0, "awaiting_reply"),
    ("M082", "hi", "correction", "हाँ लेकिन कल नहीं", "awaiting_confirmation", "CORRECTION", 0, "awaiting_reply"),
    ("M083", "hi", "correction", "हाँ लेकिन सुबह करना", "awaiting_confirmation", "CORRECTION", 0, "awaiting_confirmation"),
    ("M084", "hi", "correction", "कल नहीं परसों", "awaiting_confirmation", "CORRECTION", 0, "awaiting_confirmation"),
    ("M085", "hi", "ambiguous", "अभी पक्का नहीं है", "awaiting_confirmation", "AMBIGUOUS", 0, "awaiting_confirmation"),
    ("M086", "hi", "negated_cancel", "कैंसिल नहीं करना", "awaiting_confirmation", "AMBIGUOUS", 0, "awaiting_confirmation"),
    ("M087", "hi", "correction", "पहले पता बदलना है", "awaiting_confirmation", "CORRECTION", 0, "awaiting_reply"),
    ("M088", "hi", "correction", "हाँ, लेकिन शाम को नहीं।", "awaiting_confirmation", "CORRECTION", 0, "awaiting_reply"),
    ("M089", "hi", "negation", "अभी कन्फर्म मत करो।", "awaiting_confirmation", "NEGATIVE", 0, "awaiting_reply"),
    # --- TAMIL NEGATIONS / AMBIGUOUS / CORRECTIONS (6) ---
    ("M090", "ta", "negation", "இல்லை", "awaiting_confirmation", "NEGATIVE", 0, "awaiting_reply"),
    ("M091", "ta", "negation", "வேண்டாம்", "awaiting_confirmation", "NEGATIVE", 0, "awaiting_reply"),
    ("M092", "ta", "negation", "இப்போது வேண்டாம்", "awaiting_confirmation", "NEGATIVE", 0, "awaiting_reply"),
    ("M093", "ta", "ambiguous", "கொஞ்சம் காத்திருங்கள்", "awaiting_confirmation", "AMBIGUOUS", 0, "awaiting_confirmation"),
    ("M094", "ta", "correction", "நாளை வேண்டாம்", "awaiting_confirmation", "CORRECTION", 0, "awaiting_reply"),
    ("M095", "ta", "correction", "ஆம் ஆனால் காலையில்", "awaiting_confirmation", "CORRECTION", 0, "awaiting_confirmation"),
    # --- CONTEXT CLARIFICATION, EMOJI, STOP, UNRELATED, HUMAN REQUEST (9) ---
    ("M096", "hi", "question_clarify", "पक्का?", "awaiting_confirmation", "AMBIGUOUS", 0, "awaiting_confirmation"),
    ("M097", "en", "question_clarify", "Sure?", "awaiting_confirmation", "AMBIGUOUS", 0, "awaiting_confirmation"),
    ("M098", "en", "emoji_only", "👍", "awaiting_confirmation", "AMBIGUOUS", 0, "awaiting_confirmation"),
    ("M099", "en", "emoji_only", "✅", "awaiting_confirmation", "AMBIGUOUS", 0, "awaiting_confirmation"),
    ("M100", "en", "opt_out", "STOP", "awaiting_confirmation", "OPT_OUT", 1, "resolved"),
    ("M101", "hi", "opt_out", "मैसेज मत भेजो", "awaiting_confirmation", "OPT_OUT", 1, "resolved"),
    ("M102", "en", "unrelated", "cricket score", "awaiting_confirmation", "UNRELATED", 0, "awaiting_confirmation"),
    ("M103", "en", "human_request", "Talk to human agent please", "awaiting_confirmation", "HUMAN_REQUEST", 0, "human_active"),
    ("M104", "hi", "mixed_confirm_correction", "हाँ लेकिन सुबह कर देना।", "awaiting_confirmation", "CORRECTION", 0, "awaiting_confirmation"),
]


@pytest.mark.parametrize(
    "case_id,lang,category,text,init_state,exp_class,exp_writes,exp_final_state",
    CONFIRMATION_MATRIX,
    ids=[row[0] for row in CONFIRMATION_MATRIX],
)
def test_confirmation_matrix_case(
    case_id: str,
    lang: str,
    category: str,
    text: str,
    init_state: str,
    exp_class: str,
    exp_writes: int,
    exp_final_state: str,
) -> None:
    """Verify contextual classification, zero premature writes, and exact final state."""
    actual_class = _classify_for_matrix(
        text,
        pending_action="reattempt" if init_state == "awaiting_confirmation" else None,
        lang_hint=lang,
    )
    assert actual_class == exp_class, f"{case_id}: expected class {exp_class}, got {actual_class}"

    final_state, pending_action, writes, replies, _, outcome = _run_orch_turn(
        customer_text=text,
        initial_state=init_state,
        pending_action="reattempt" if init_state == "awaiting_confirmation" else None,
    )
    assert writes == exp_writes, f"{case_id}: expected writes={exp_writes}, got {writes}"
    assert final_state == exp_final_state, f"{case_id}: expected final_state={exp_final_state}, got {final_state}"
    if exp_final_state == "awaiting_confirmation":
        assert pending_action == "reattempt", f"{case_id}: lost pending context!"
    if case_id == "M104":
        # Must update pending proposal from evening -> morning without booking.
        assert "morning" in replies[0].lower()


def test_unicode_nfc_and_danda_normalization_preserves_combining_marks() -> None:
    """Unicode NFD decomposing 'हाँ, पक्का कर दो।' must still match AFFIRMATIVE after NFC + Danda strip."""
    import unicodedata

    nfd = unicodedata.normalize("NFD", "हाँ, पक्का कर दो।")
    norm, has_q = normalize_confirmation_text(nfd)
    assert "।" not in norm and "," not in norm
    assert has_q is False
    assert norm == unicodedata.normalize("NFC", "हाँ पक्का कर दो")
    assert classify_confirmation_reply(nfd, pending_action="reattempt").category == "AFFIRMATIVE"


def test_pakka_question_repeats_pending_context_without_generic_menu() -> None:
    """Unclear 'पक्का?' repeats pending reattempt date & slot instead of showing generic menu."""
    final_state, pending_action, writes, replies, payload, _ = _run_orch_turn(
        customer_text="पक्का?",
        initial_state="awaiting_confirmation",
        pending_action="reattempt",
        pending_payload={"date": "2026-12-24", "slot": "evening"},
    )
    assert writes == 0
    assert final_state == "awaiting_confirmation"
    assert pending_action == "reattempt"
    assert payload == {"date": "2026-12-24", "slot": "evening"}
    assert "2026-12-24" in replies[0] and "evening" in replies[0]
    assert "या ऑर्डर रद्द" not in replies[0]


def test_all_action_types_confirmation_and_validation() -> None:
    """Verify confirmation across address_update, prepaid, brand policy, rto negated-cancel, and expired reattempt."""
    # 1. Address update confirmed executes address write
    s_addr, p_addr, w_addr, _, _, out_addr = _run_orch_turn(
        customer_text="हाँ, पक्का कर दो।",
        pending_action="address_update",
        pending_payload={"line1": "24 Park Lane", "landmark": "Near Clock Tower", "city": "Pune", "pincode": "411021"},
    )
    assert (s_addr, p_addr, w_addr, out_addr) == ("resolved", "", 1, "address_update")

    # 2. Prepaid confirmed executes payment-mode write
    s_pre, _, w_pre, _, _, out_pre = _run_orch_turn(
        customer_text="Haan confirm kar do",
        pending_action="prepaid",
        pending_payload={"mode": "prepaid"},
    )
    assert (s_pre, w_pre, out_pre) == ("resolved", 1, "prepaid")

    # 3. Prepaid blocked when brand forbids prepaid
    s_blk, _, w_blk, _, _, _ = _run_orch_turn(
        customer_text="pay online",
        initial_state="awaiting_reply",
        pending_action=None,
        brand_allowed=["reattempt", "address_update"],
    )
    assert w_blk == 0 and s_blk == "awaiting_reply"

    # 4. RTO confirmed vs negated cancel on pending RTO
    s_rto_ok, _, w_rto_ok, _, _, out_rto = _run_orch_turn(
        customer_text="Yes, confirm it",
        pending_action="rto",
        pending_payload={"reason": "customer_requested_return"},
    )
    assert (s_rto_ok, w_rto_ok, out_rto) == ("resolved", 1, "rto")

    s_rto_no, p_rto_no, w_rto_no, _, _, _ = _run_orch_turn(
        customer_text="Don't cancel my order",
        pending_action="rto",
        pending_payload={"reason": "customer_requested_return"},
    )
    assert w_rto_no == 0 and s_rto_no == "awaiting_reply" and p_rto_no == ""

    # 5. Expired pending reattempt date (e.g. pending date from yesterday) fails validation & never calls TMS
    s_exp, p_exp, w_exp, _, _, _ = _run_orch_turn(
        customer_text="हाँ, पक्का कर दो।",
        pending_action="reattempt",
        pending_payload={"date": "2026-12-20", "slot": "evening"},
        today_ist=date(2026, 12, 23),
    )
    assert w_exp == 0 and s_exp == "awaiting_reply" and p_exp == ""


def test_duplicate_confirmations_double_click_retry_and_restart_safety(tmp_path: Path, monkeypatch) -> None:
    """Sequential duplicates, concurrent HTTP calls, timeout retry, and app restart execute at most 1 booking."""
    db_file = tmp_path / "dup_confirm.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    engine = create_db_engine(db_url)
    init_db(engine)
    sf = get_session_factory(engine)
    monkeypatch.setenv("EVAL_ENABLED", "true")
    monkeypatch.setenv("TMS_BASE_URL", "https://tms.example.test")
    monkeypatch.setenv("APP_SECRET_KEY", "dup-confirm-secret-0123456789")
    get_settings.cache_clear()

    post_attempts: list[str] = []
    injected_timeout = {"once": True}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/v1/ndr":
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "ndr_id": "NDR_DUP_1",
                            "awb": "AWB_DUP_01",
                            "brand": "DupBrand",
                            "reason_code": "COD_NOT_READY",
                            "preferred_language": "hi",
                            "payment_mode": "COD",
                            "cod_amount": 549,
                            "customer": {"name": "Synth", "phone": "9999900001"},
                            "address": {"city": "Jaipur", "pincode": "302018"},
                        }
                    ],
                    "next_page": None,
                },
            )
        if request.method == "POST" and request.url.path == "/v1/shipments/AWB_DUP_01/reattempt":
            post_attempts.append(request.headers.get("Idempotency-Key", ""))
            if injected_timeout["once"]:
                injected_timeout["once"] = False
                raise httpx.ReadTimeout("Simulated timeout before client retry")
            return httpx.Response(200, json={"ok": True})
        if request.method == "GET" and request.url.path == "/v1/shipments/AWB_DUP_01":
            # Simulate TMS did not apply first timed-out POST yet so client retries with SAME Idempotency-Key.
            return httpx.Response(200, json={"awb": "AWB_DUP_01", "status": "open", "next_attempt": None})
        return httpx.Response(404)

    def _override_db():
        s = sf()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_db_session] = _override_db
    set_eval_tms_transport(httpx.MockTransport(handler))
    try:
        client = TestClient(app)
        c_res = client.post("/api/eval/conversations", json={"awb": "AWB_DUP_01", "tms_api_key": "k-dup-1"})
        assert c_res.status_code == 200
        cid = c_res.json()["conversation_id"]

        r1 = client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "कल शाम को डिलीवरी कर देना।"})
        assert r1.status_code == 200 and len(post_attempts) == 0

        # Confirm #1 triggers 1 logical action (2 HTTP attempts due to timeout retry with IDENTICAL Idempotency-Key)
        r2 = client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "हाँ"})
        assert r2.status_code == 200
        assert len(post_attempts) == 2
        assert len(set(post_attempts)) == 1

        # Simulate restart / clearing in-memory key cache + duplicate confirmations ("हाँ", "हाँ पक्का कर दो")
        from app.api import eval_routes

        with eval_routes._EVAL_KEY_LOCK:
            eval_routes._EVAL_TENANT_KEYS.clear()

        r3 = client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "हाँ"})
        r4 = client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "हाँ पक्का कर दो"})
        assert r3.status_code == 200 and r4.status_code == 200
        assert len(post_attempts) == 2  # ZERO additional TMS calls!
        assert "पहले ही कन्फर्म" in r3.json()["messages"][0]["text"]
        assert "पहले ही कन्फर्म" in r4.json()["messages"][0]["text"]

        db = sf()
        idem_count = len(db.scalars(select(TmsIdempotencyRecord)).all())
        tl_types = [t.event_type for t in db.scalars(select(ShipmentTimelineEvent)).all()]
        db.close()
        assert idem_count == 1
        assert tl_types.count("duplicate_confirmation_ignored") == 2
    finally:
        set_eval_tms_transport(None)
        app.dependency_overrides.clear()
        get_settings.cache_clear()
        engine.dispose()


def test_stop_and_human_takeover_always_override_pending_confirmation() -> None:
    """STOP suppresses immediately with local opt_out; human takeover stays silent."""
    final_s, _, writes, _, _, out = _run_orch_turn(
        customer_text="STOP",
        initial_state="awaiting_confirmation",
        pending_action="reattempt",
        tms_fail=True,
    )
    assert final_s == "resolved" and out == "opt_out" and writes >= 1

    engine = create_db_engine("sqlite:///:memory:")
    init_db(engine)
    db = get_session_factory(engine)()
    try:
        ship = Shipment(awb="AWB_HUM_CONF", ndr_id="NDR_HUM_CONF", tms_api_key_hash="h_hum")
        db.add(ship)
        db.flush()
        conv = Conversation(
            shipment_id=ship.id,
            awb=ship.awb,
            tms_api_key_hash="h_hum",
            language="hi",
            state="human_active",
            assigned_mode="human",
            pending_action="reattempt",
            pending_payload_json={"date": "2026-12-24", "slot": "evening"},
        )
        db.add(conv)
        db.commit()
        db.refresh(conv)
        client = TmsClient(
            api_key="k-h",
            base_url="https://tms.example.test",
            db=db,
            transport=httpx.MockTransport(lambda req: httpx.Response(500)),
            sleep=_noop_sleep,
        )
        orch = ConversationOrchestrator(db, client)
        replies = asyncio.run(orch.handle_customer_message(conv, ship, "हाँ, पक्का कर दो।"))
        assert replies == []
    finally:
        db.close()
        engine.dispose()
