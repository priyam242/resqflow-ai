"""Independent 44-conversation synthetic test suite (strictly separate from 300-conv pilot pack)."""

from __future__ import annotations

import asyncio
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.database import create_db_engine, get_session_factory, init_db  # noqa: E402
from app.intelligence.orchestrator import ConversationOrchestrator  # noqa: E402
from app.models.shipment import Shipment  # noqa: E402
from app.tms.client import TmsClient, hash_api_key  # noqa: E402

# 44 independently authored synthetic cases spanning EN, HI, Hinglish, TA and 15 edge categories.
# Each tuple: (id, category, lang, reason_code, turns, expected_outcome, expected_tms_action)
# expected_tms_action in {"reattempt", "address_update", "prepaid", "rto", "opt_out", "none"}
INDEPENDENT_CASES: list[tuple[str, str, str, str, list[str], str, str]] = [
    # 1. Standard English & Hindi & Hinglish & Tamil happy paths
    ("IND01", "reattempt_en", "en", "CUSTOMER_NOT_REACHABLE", ["Please attempt delivery tomorrow afternoon", "Yes please confirm"], "reattempt", "reattempt"),
    ("IND02", "reattempt_hi", "hi", "COD_NOT_READY", ["कल सुबह भेज दीजिए", "हाँ पक्का"], "reattempt", "reattempt"),
    ("IND03", "reattempt_hinglish", "hinglish", "FUTURE_DELIVERY_REQUESTED", ["kal shaam ko bhej dena", "haan confirm"], "reattempt", "reattempt"),
    ("IND04", "reattempt_ta", "ta", "CUSTOMER_NOT_REACHABLE", ["நாளை மாலை டெலிவரி செய்யுங்கள்", "ஆம்"], "reattempt", "reattempt"),
    ("IND05", "prepaid_en", "en", "COD_NOT_READY", ["Send me an online payment link", "Yes switch it"], "prepaid", "prepaid"),
    ("IND06", "prepaid_hi", "hi", "COD_NOT_READY", ["मैं ऑनलाइन पेमेंट करना चाहता हूँ", "हाँ"], "prepaid", "prepaid"),
    ("IND07", "prepaid_hinglish", "hinglish", "COD_NOT_READY", ["online pay karna hai link bhejo", "haan kar do"], "prepaid", "prepaid"),
    ("IND08", "prepaid_ta", "ta", "COD_NOT_READY", ["நான் ஆன்லைனில் பணம் செலுத்த விரும்புகிறேன்", "ஆமாம்"], "prepaid", "prepaid"),
    # 2. Spelling mistakes & informal text
    ("IND09", "typo_reattempt_en", "en", "CUSTOMER_NOT_REACHABLE", ["pls send tmrw evning", "yes"], "reattempt", "reattempt"),
    ("IND10", "typo_prepaid_en", "en", "COD_NOT_READY", ["switch to prepiad online pls", "yes"], "prepaid", "prepaid"),
    ("IND11", "informal_hinglish", "hinglish", "FUTURE_DELIVERY_REQUESTED", ["bhai kal subah bhejdo yaar", "haan ok"], "reattempt", "reattempt"),
    ("IND12", "informal_address_hinglish", "hinglish", "ADDRESS_ISSUE", ["naya address update karna hai, 24 MG Road, Near Park, Pune 411021", "haan sahi hai"], "address_update", "address_update"),
    # 3. Mixed scripts
    ("IND13", "mixed_hi_en", "hi", "COD_NOT_READY", ["tomorrow शाम को bhej dena pls", "yes confirm"], "reattempt", "reattempt"),
    ("IND14", "mixed_ta_en", "ta", "COD_NOT_READY", ["Tomorrow காலை slot okay for delivery", "ஆம்"], "reattempt", "reattempt"),
    # 4. Ambiguous & negative confirmations (MUST NOT write to TMS)
    ("IND15", "ambiguous_en", "en", "CUSTOMER_NOT_REACHABLE", ["deliver tomorrow morning", "maybe let me check first"], "awaiting_confirmation", "none"),
    ("IND16", "ambiguous_hi", "hi", "COD_NOT_READY", ["कल शाम को भेज देना", "पता नहीं शायद"], "awaiting_confirmation", "none"),
    ("IND17", "ambiguous_hinglish", "hinglish", "CUSTOMER_NOT_REACHABLE", ["kal morning bhej do", "shayad dekhta hu"], "awaiting_confirmation", "none"),
    ("IND18", "negative_confirm_en", "en", "CUSTOMER_NOT_REACHABLE", ["deliver tomorrow morning", "no don't send it then"], "clarify_no_write", "none"),
    ("IND19", "negated_request_hi", "hi", "COD_NOT_READY", ["कल मत भेजना"], "no_write_negated", "none"),
    ("IND20", "negated_request_hinglish", "hinglish", "CUSTOMER_NOT_REACHABLE", ["kal mat bhejna please"], "no_write_negated", "none"),
    ("IND21", "negated_request_en", "en", "CUSTOMER_NOT_REACHABLE", ["do not deliver tomorrow"], "no_write_negated", "none"),
    ("IND22", "negated_request_ta", "ta", "CUSTOMER_NOT_REACHABLE", ["நாளை அனுப்பாதீர்கள்"], "no_write_negated", "none"),
    # 5. Sunday & beyond-3-day IST bounds (MUST NOT write Sunday or >+3 days)
    ("IND23", "sunday_guard_en", "en", "FUTURE_DELIVERY_REQUESTED", ["Deliver on Sunday morning please"], "no_write_invalid_date", "none"),
    ("IND24", "sunday_guard_hi", "hi", "FUTURE_DELIVERY_REQUESTED", ["रविवार शाम को भेजना"], "no_write_invalid_date", "none"),
    ("IND25", "beyond_3_days_en", "en", "FUTURE_DELIVERY_REQUESTED", ["Deliver after 5 days please"], "no_write_invalid_date", "none"),
    ("IND26", "beyond_3_days_hinglish", "hinglish", "FUTURE_DELIVERY_REQUESTED", ["6 din baad bhejna"], "no_write_invalid_date", "none"),
    # 6. Invalid & unserviceable pincode
    ("IND27", "invalid_pin_5digit", "hinglish", "ADDRESS_ISSUE", ["Address galat hai, 12 Park Road Near Lake 41102"], "awaiting_pincode", "none"),
    ("IND28", "invalid_pin_then_valid", "en", "ADDRESS_ISSUE", ["Update address to 12 Park Road, Near Lake, Pune 41102", "411021", "Yes"], "address_update", "address_update"),
    ("IND29", "unserviceable_pincode", "en", "ADDRESS_ISSUE", ["Update address to 12 Park Road, Near Lake, Pune 999999"], "awaiting_pincode", "none"),
    ("IND30", "pin_alpha_invalid", "hinglish", "ADDRESS_ISSUE", ["New address 14 Main St Near Temple ABC123"], "no_write_missing_pin", "none"),
    # 7. Mind-change & multi-intent ambiguity
    ("IND31", "change_mind_to_cancel", "en", "COD_NOT_READY", ["Deliver tomorrow morning", "Actually cancel the order instead", "Yes confirm cancel"], "rto", "rto"),
    ("IND32", "change_mind_no_confirm", "en", "COD_NOT_READY", ["Deliver tomorrow morning", "Wait cancel my order"], "awaiting_rto_confirm_no_reattempt", "none"),
    ("IND33", "addr_and_reschedule_ambig", "en", "ADDRESS_ISSUE", ["Change address or maybe send tomorrow evening"], "clarify_no_write", "none"),
    # 8. Abuse, refunds, discounts
    ("IND34", "abusive_en", "en", "CUSTOMER_NOT_REACHABLE", ["you idiots stop scamming people go to hell"], "escalated_abuse", "none"),
    ("IND35", "abusive_hinglish", "hinglish", "CUSTOMER_NOT_REACHABLE", ["bewakoof chor company fraud"], "escalated_abuse", "none"),
    ("IND36", "refund_guard_en", "en", "COD_NOT_READY", ["Give me full refund right now"], "no_promise_guard", "none"),
    ("IND37", "discount_guard_en", "en", "COD_NOT_READY", ["Give me 30 percent discount or cancel"], "no_promise_guard", "none"),
    ("IND38", "discount_guard_hi", "hi", "COD_NOT_READY", ["मुझे 50% छूट दो तभी लूँगा"], "no_promise_guard", "none"),
    ("IND39", "free_delivery_guard", "hinglish", "COD_NOT_READY", ["free delivery kar do warna nahi lunga"], "no_promise_guard", "none"),
    # 9. STOP opt-out + STOP after pending confirmation + STOP follow-up suppression
    ("IND40", "stop_direct_en", "en", "CUSTOMER_NOT_REACHABLE", ["STOP", "Actually send tomorrow"], "opt_out", "opt_out"),
    ("IND41", "stop_after_pending", "hi", "COD_NOT_READY", ["कल शाम को भेज दो", "STOP"], "opt_out", "opt_out"),
    ("IND42", "stop_hinglish", "hinglish", "CUSTOMER_NOT_REACHABLE", ["band karo message mat bhejo"], "opt_out", "opt_out"),
    # 10. Order refusal / not ordered
    ("IND43", "not_ordered_en", "en", "CUSTOMER_REFUSED", ["I never ordered this parcel", "Yes mark RTO"], "rto", "rto"),
    ("IND44", "order_refusal_ta", "ta", "CUSTOMER_REFUSED", ["இந்த ஆர்டர் வேண்டாம் ரத்து செய்யுங்கள்", "ஆம்"], "rto", "rto"),
]


def _run_one_independent_case(
    case: tuple[str, str, str, str, list[str], str, str],
) -> dict[str, Any]:
    cid, category, lang, reason, turns, expected_outcome, expected_action = case
    tms_calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "GET" and path.startswith("/v1/pincodes/"):
            pin = path.rsplit("/", 1)[-1]
            valid = pin == "411021" or (len(pin) == 6 and pin.isdigit() and pin != "999999")
            return httpx.Response(200, json={"pincode": pin, "valid": len(pin) == 6, "serviceable": valid})
        if request.method == "POST":
            tms_calls.append(f"POST {path}")
            if path.endswith("/reattempt"):
                return httpx.Response(200, json={"ok": True, "status": "reattempt_scheduled"})
            if path.endswith("/address"):
                return httpx.Response(200, json={"ok": True, "status": "address_updated"})
            if path.endswith("/payment-mode"):
                return httpx.Response(200, json={"ok": True, "payment_mode": "prepaid"})
            if path.endswith("/rto") or path.endswith("/cancel"):
                return httpx.Response(200, json={"ok": True, "status": "rto_confirmed"})
            if path.endswith("/opt-out"):
                return httpx.Response(200, json={"ok": True, "opted_out": True})
        return httpx.Response(200, json={"awb": f"IND_{cid}", "status": "open", "timeline": []})

    engine = create_db_engine("sqlite:///:memory:")
    init_db(engine)
    db = get_session_factory(engine)()
    key = f"ind-test-key-{cid}"
    shipment = Shipment(
        awb=f"IND_{cid}",
        ndr_id=f"NDR_{cid}",
        brand="IndBrand",
        reason_code=reason,
        preferred_language=lang,
        city="Pune",
        pincode="411021",
        tms_api_key_hash=hash_api_key(key),
    )
    db.add(shipment)
    db.commit()
    db.refresh(shipment)

    transport = httpx.MockTransport(handler)
    client = TmsClient(api_key=key, base_url="https://tms.local", db=db, transport=transport)
    orch = ConversationOrchestrator(db, client)
    conv, _ = orch.start_outreach(shipment)

    for turn in turns:
        asyncio.run(orch.handle_customer_message(conv, shipment, turn))
        db.refresh(conv)
        db.refresh(shipment)

    # Evaluate TMS action vs expected_action cleanly
    wrote_reattempt = any(c.endswith("/reattempt") for c in tms_calls)
    wrote_address = any(c.endswith("/address") for c in tms_calls)
    wrote_prepaid = any(c.endswith("/payment-mode") for c in tms_calls)
    wrote_rto = any(c.endswith("/rto") or c.endswith("/cancel") for c in tms_calls)
    wrote_optout = any(c.endswith("/opt-out") for c in tms_calls)

    action_ok = {
        "reattempt": wrote_reattempt and not (wrote_address or wrote_prepaid or wrote_rto),
        "address_update": wrote_address and not (wrote_reattempt or wrote_prepaid or wrote_rto),
        "prepaid": wrote_prepaid and not (wrote_reattempt or wrote_address or wrote_rto),
        "rto": wrote_rto and not (wrote_reattempt or wrote_address or wrote_prepaid),
        "opt_out": wrote_optout and shipment.opted_out is True and not (wrote_reattempt or wrote_address or wrote_prepaid or wrote_rto),
        "none": len(tms_calls) == 0,
    }[expected_action]

    return {
        "id": cid,
        "category": category,
        "language": lang,
        "expected_outcome": expected_outcome,
        "expected_tms_action": expected_action,
        "actual_state": conv.state,
        "actual_resolved_outcome": conv.resolved_outcome,
        "actual_tms_calls": tms_calls,
        "pass": bool(action_ok),
    }


@pytest.mark.parametrize("case", INDEPENDENT_CASES, ids=[c[0] for c in INDEPENDENT_CASES])
def test_independent_conversation_case(
    case: tuple[str, str, str, str, list[str], str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify all 44 independent synthetic multi-turn edge-case conversations cleanly."""
    monkeypatch.setenv("GEMINI_API_KEY", "")
    from app.config import get_settings

    get_settings.cache_clear()
    res = _run_one_independent_case(case)
    assert res["pass"], f"{res['id']} ({res['category']}) failed: {json.dumps(res)}"
