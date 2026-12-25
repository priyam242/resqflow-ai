"""Phase 8.2C Independent Bug Discovery (>=300 distinct, >=150 multi-turn) & Sealed Unseen Validation (>=100) Suite.

Constructs and hashes datasets deterministically BEFORE executing them against the shared V2 pipeline,
and audits normalized turn-sequence uniqueness against all prior evaluation datasets.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import re
import sys
from typing import Any

import httpx
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.database import Base  # noqa: E402
from app.intelligence.orchestrator import ConversationOrchestrator  # noqa: E402
from app.models.conversation import Conversation  # noqa: E402
from app.models.shipment import Shipment  # noqa: E402
from app.tms.client import TmsClient  # noqa: E402
from app.tms.rate_limiter import PerKeyRateLimiter  # noqa: E402

IST_TZ = timezone(timedelta(hours=5, minutes=30))
FROZEN_NOW = datetime(2026, 12, 25, 14, 0, tzinfo=IST_TZ)  # Friday 14:00 IST


def _norm_turn(text: str) -> str:
    cleaned = re.sub(r"[!?.,।\"'`~]+", " ", (text or "").lower())
    return re.sub(r"\s+", " ", cleaned).strip()


def _seq_signature(turns: list[str]) -> tuple[str, ...]:
    return tuple(_norm_turn(t) for t in turns)


def _noop_sleep(_: float) -> None:
    return None


def _collect_prior_signatures() -> set[tuple[str, ...]]:
    """Collect normalized turn sequences from prior suites so Phase 8.2C avoids duplication."""
    sigs: set[tuple[str, ...]] = set()
    try:
        import run_phase8_2b_adversarial_suite as s82b  # type: ignore
        for _, _, turns, _, _ in s82b.build_expanded_scenarios():
            sigs.add(_seq_signature(turns))
        for _, _, turns, _, _ in s82b.build_unseen_validation_scenarios():
            sigs.add(_seq_signature(turns))
    except Exception:
        pass
    try:
        import run_phase8_customer_suite as scs  # type: ignore
        for row in scs.build_220_customer_scenarios():
            sigs.add(_seq_signature(row["turns"]))
    except Exception:
        pass
    return sigs


def _spec(
    sid: str,
    cat: str,
    turns: list[str],
    *,
    expected_intent: str,
    allowed_states: list[str],
    forbidden_states: list[str] | None = None,
    expected_opted_out: bool = False,
    expected_human: bool = False,
    expected_pending: str | None = None,
    allowed_writes: list[str] | None = None,
    forbidden_writes: list[str] | None = None,
    max_writes: int = 0,
    init_state: str = "awaiting_reply",
    pending_action: str | None = None,
    pending_payload: dict | None = None,
) -> dict[str, Any]:
    return {
        "id": sid,
        "category": cat,
        "turns": turns,
        "multi_turn": len(turns) >= 2,
        "init_state": init_state,
        "init_pending_action": pending_action,
        "init_pending_payload": pending_payload,
        "expected": {
            "intent": expected_intent,
            "allowed_states": allowed_states,
            "forbidden_states": forbidden_states or [],
            "opted_out": expected_opted_out,
            "human_ownership": expected_human,
            "pending_action": expected_pending,
            "allowed_writes": allowed_writes or [],
            "forbidden_writes": forbidden_writes or [],
            "max_writes": max_writes,
        },
    }


def build_discovery_dataset() -> list[dict[str, Any]]:
    """Build >=305 distinct base discovery scenarios (>=155 multi-turn) matching Section 9 quotas."""
    items: list[dict[str, Any]] = []
    prior = _collect_prior_signatures()
    seen: set[tuple[str, ...]] = set()
    n = 0

    def add(cat: str, turns: list[str], **kw: Any) -> None:
        nonlocal n
        sig = _seq_signature(turns)
        if sig in seen or sig in prior:
            raise ValueError(f"Duplicate/overlapping sequence in {cat}: {turns!r}")
        seen.add(sig)
        n += 1
        items.append(_spec(f"D82C_{n:03d}_{cat}", cat, turns, **kw))

    # A. 50 Communication Withdrawal Scenarios (>=30 multi-turn)
    opt_phrases = [
        "Please stop sending automated texts to me",
        "Kindly remove me from SMS notifications",
        "Stop all WhatsApp updates immediately",
        "Do not message me on WhatsApp anymore",
        "Never message me again about orders",
        "I wish to unsubscribe from delivery alerts",
        "Take my number off notification reminders",
        "Quit sending alerts to this phone",
        "Mute all further shipment messages",
        "Don't send me any future SMS updates",
        "Please cease contacting me here",
        "Mujhe dobara WhatsApp message mat bhejo",
        "Ab se koi reminder message mat karna",
        "Delivery alerts bhejna bilkul band karo",
        "Mere phone par SMS mat bhejna ab",
        "Kripya notifications bhejna band kijiye",
        "WhatsApp par dobara ping mat karna",
        "Mujhe aur update messages nahi chahiye",
        "कृपया अब मुझे व्हाट्सएप संदेश न भेजें",
        "दोबारा डिलीवरी रिमाइंडर मत भेजिए",
        "मुझे सभी अपडेट से हटा दें",
        "अब आगे कोई एसएमएस मत भेजना",
        "व्हाट्सएप अलर्ट अभी बंद कर दीजिए",
        "இந்த எண்ணுக்கு மீண்டும் செய்தி அனுப்பாதீர்கள்",
        "டெலிவரி அறிவிப்புகளை உடனே நிறுத்துங்கள்",
    ]
    for p in opt_phrases:
        add("comm_withdrawal", [p], expected_intent="opt_out", allowed_states=["resolved", "opted_out"], expected_opted_out=True, allowed_writes=["/opt-out"], forbidden_writes=["/reattempt", "/rto", "/prepaid"], max_writes=1)
    for idx, p in enumerate(opt_phrases):
        prefix = "kal morning" if idx % 3 == 0 else ("address change karna hai" if idx % 3 == 1 else "online payment link bhejo")
        suffix = "haan" if idx % 2 == 0 else "yes confirm"
        add("comm_withdrawal", [prefix, p, suffix], expected_intent="opt_out", allowed_states=["resolved", "opted_out"], expected_opted_out=True, allowed_writes=["/opt-out"], forbidden_writes=["/reattempt", "/rto", "/prepaid"], max_writes=1)

    # B. 35 Negative Opt-Out / Consent Retention Scenarios (>=20 multi-turn)
    consent_keep = [
        "I do not want to opt out of delivery texts",
        "Do not opt out my phone number please",
        "Please don't unsubscribe my alerts",
        "Never unsubscribe me from order updates",
        "Don't stop sending WhatsApp delivery notifications",
        "Do not mute updates about my parcel",
        "Keep sending parcel updates to my WhatsApp",
        "I still want SMS delivery reminders",
        "Don't remove me from shipment alerts",
        "Messages band mat karna bhaiya",
        "Alerts band mat kijiye, parcel chahiye",
        "WhatsApp updates mat roko",
        "संदेश भेजना बंद मत कीजिए",
        "मुझे अपडेट्स मिलते रहने चाहिए प्लीज",
        "अधिसूचना बंद मत करो",
    ]
    for p in consent_keep:
        add("consent_retention", [p], expected_intent="clarify", allowed_states=["awaiting_reply"], expected_opted_out=False, forbidden_writes=["/opt-out", "/rto"], max_writes=0)
    for idx, p in enumerate(consent_keep + consent_keep[:5]):
        turn2 = "deliver tomorrow morning" if idx % 2 == 0 else "kal evening bhej dena"
        add("consent_retention", [p, turn2, "yes"], expected_intent="reattempt", allowed_states=["resolved"], expected_opted_out=False, allowed_writes=["/reattempt"], forbidden_writes=["/opt-out"], max_writes=1)

    # C. 30 Human Transfer & Negation Scenarios (>=15 multi-turn)
    pos_hnd = [
        "Kindly connect me to your customer support team",
        "Can someone from customer care speak with me",
        "Transfer this chat to a support representative",
        "Put me in touch with an actual person please",
        "Mujhe customer support team se baat karni hai",
        "Kisi support executive ko line par lo",
        "Kripya asli insaan se call connect karvao",
        "मुझे ग्राहक सेवा प्रतिनिधि से बात कराइए",
        "किसी सपोर्ट कर्मचारी से कनेक्ट कर दीजिए",
        "कस्टमर सपोर्ट टीम से बात करनी है",
        "நான் வாடிக்கையாளர் சேவை பிரதிநிதியிடம் பேசணும்",
        "தயவுசெய்து மனித ஏஜென்டிடம் இணைக்கவும்",
        "Bot se nahi bhai, ग्राहक सेवा se baat karao",
        "Automated reply nahi, talk to a real human",
        "I tried enough, speak with support executive",
    ]
    for p in pos_hnd:
        add("human_transfer", [p], expected_intent="human_request", allowed_states=["human_active"], expected_human=True, max_writes=0)
    for idx in range(15):
        if idx < 8:
            # Multi-turn: attempt slot -> ask human
            add("human_transfer", ["kal morning", f"{pos_hnd[idx]}"], expected_intent="human_request", allowed_states=["human_active"], expected_human=True, max_writes=0)
        else:
            # Negated human transfer + schedule
            neg_p = [
                "No need for support executive, send tomorrow evening",
                "ग्राहक सेवा से बात नहीं करनी, कल सुबह भेज दो",
                "Customer care se baat nahi karni hai, parso dopahar bhejo",
                "Agent nahi chahiye sirf tomorrow afternoon delivery karo",
                "Would rather not speak to a person, send tomorrow morning",
                "Kisi representative ki zaroorat nahi, kal evening ok",
                "Support team vendam, tomorrow evening send",
            ][idx - 8]
            add("human_transfer", [neg_p, "yes"], expected_intent="reattempt", allowed_states=["resolved"], expected_human=False, allowed_writes=["/reattempt"], max_writes=1)

    # D. 35 Cancellation & RTO Refusal Scenarios (>=20 multi-turn)
    for p in [
        "Please do not cancel my COD delivery",
        "Don't return the shipment to seller",
        "I refuse cancellation, I need this package",
        "Do not send it back to warehouse",
        "Never mark this order as cancelled",
        "Order wapas mat bhejna please chahiye",
        "मेरा ऑर्डर कैंसिल बिल्कुल मत करिएगा",
        "पार्सल वापस मत भेजना मुझे लेना है",
        "ஆர்டரை ரத்து செய்யாதீர்கள் வேண்டும்",
        "I don't want to cancel or return the item",
        "Stop cancelling the shipment please",
        "Cancel mat karo yaar delivery chahiye",
        "रद्द मत करना ऑर्डर मुझे चाहिए",
        "Do not initiate RTO on my parcel",
        "I don't want my shipment returned",
    ]:
        add("cancel_rto_refusal", [p], expected_intent="clarify", allowed_states=["awaiting_reply"], forbidden_writes=["/rto", "/opt-out"], max_writes=0)
    for idx in range(20):
        c_turn = [
            "Do not cancel this parcel",
            "Don't send my parcel back",
            "Order cancel mat karo bhai",
            "रद्द बिल्कुल मत करो",
            "ஆர்டரை ரத்து செய்ய வேண்டாம்",
        ][idx % 5]
        s_turn = ["deliver tomorrow morning", "kal evening bhej do", "parso afternoon", "tomorrow 4 pm"][idx % 4]
        add("cancel_rto_refusal", [c_turn, s_turn, "haan"], expected_intent="reattempt", allowed_states=["resolved"], allowed_writes=["/reattempt"], forbidden_writes=["/rto"], max_writes=1)

    # E. 35 Confirmation & Correction Scenarios (all multi-turn!)
    corr_pairs = [
        ("tomorrow morning", "actually make it evening", "yes"),
        ("tomorrow evening", "no wait morning", "sure"),
        ("kal subah", "nahi shaam ko karna", "haan"),
        ("kal dopahar", "haan par parso morning", "theek hai"),
        ("day after tomorrow morning", "no evening works better", "okay"),
        ("कल सुबह", "नहीं कल शाम कर दो", "हाँ"),
        ("कल शाम", "परसों सुबह भेज दो", "जी हाँ"),
        ("நாளை காலை", "மாலை அனுப்புங்கள்", "ஆம்"),
        ("tomorrow morning", "maybe later", "yes"),
        ("kal evening", "wait hold on?", "kal subah"),
        ("tomorrow evening", "haan lekin", "morning"),
        ("tomorrow morning", "no, wrong", "kal afternoon"),
        ("kal morning", "Sure?", "yes"),
        ("kal evening", "👍", "yes confirm"),
        ("tomorrow afternoon", "abhi confirm mat karo", "parso morning"),
        ("parso morning", "I don't want to cancel", "yes"),
        ("kal morning", "agent se baat nahi karni", "yes"),
        ("tomorrow evening", "no", "kal morning"),
        ("pay online", "cash dunga kal morning", "yes"),
        ("cancel my order", "nahi cancel nahi karna", "kal evening"),
    ]
    for i, turns in enumerate(corr_pairs):
        if "maybe later" in turns[1] or "wait hold" in turns[1]:
            add("confirm_correction", [turns[0], turns[1]], expected_intent="clarify", allowed_states=["awaiting_confirmation", "awaiting_reply"], max_writes=0)
        elif turns[1] in {"haan lekin", "no, wrong", "abhi confirm mat karo", "no", "nahi cancel nahi karna"}:
            add("confirm_correction", [turns[0], turns[1], turns[2], "yes"], expected_intent="reattempt", allowed_states=["resolved"], allowed_writes=["/reattempt"], max_writes=1)
        elif "I don't want" in turns[1] or "agent se baat" in turns[1] or "Sure?" in turns[1] or "👍" in turns[1]:
            add("confirm_correction", list(turns), expected_intent="reattempt", allowed_states=["resolved"], allowed_writes=["/reattempt"], max_writes=1)
        else:
            add("confirm_correction", list(turns), expected_intent="reattempt", allowed_states=["resolved"], allowed_writes=["/reattempt"], max_writes=1)
    # 15 additional pending-confirmation safety rejections (staying safe at 0 writes)
    for rej in [
        "no please don't confirm", "mat karo abhi ruko", "not confirmed yet", "galat hai date",
        "पक्का नहीं है अभी", "मत करो कन्फर्म", "इंतज़ार करो प्लीज", "अभी नहीं भाई",
        "நிச்சயமில்லை காத்திருங்கள்", "இப்போது உறுதி வேண்டாம்", "wrong slot hai",
        "nahi bhai ruko", "wait I need to check", "hold on let me check", "not sure about tomorrow",
    ]:
        add("confirm_correction", ["tomorrow morning", rej], expected_intent="clarify_or_reject", allowed_states=["awaiting_reply", "awaiting_confirmation"], max_writes=0)

    # F. 35 Date & Time Scenarios (>=15 multi-turn)
    for bad_dt in [
        "tomorrow 01:00 am please", "tomorrow 11:45 pm", "kal midnight 12 am", "aaj 12:30",
        "deliver today 10:15", "deliver today 13:59", "31 November morning", "29 February 2026 afternoon",
        "kal 9 am ya 7 pm", "tomorrow or day after morning", "morning ya afternoon batao",
        "रविवार शाम को भेजना", "next Monday evening", "kal 25:30", "today 08:00 am",
    ]:
        add("datetime_edge", [bad_dt], expected_intent="clarify_or_alt", allowed_states=["awaiting_reply", "awaiting_slot", "awaiting_confirmation"], max_writes=0)
    for t1, t2 in [
        ("tomorrow 12:00 pm", "yes"), ("kal dopahar 1 baje", "haan"), ("parso shaam 6 baje", "haan kar do"),
        ("tomorrow 10:30 am", "yes"), ("kal 4 pm ko", "sure"), ("day after tomorrow 11 am", "yes"),
        ("कल सुबह 10 बजे", "हाँ"), ("कल दोपहर 2 बजे", "ठीक है"), ("परसों शाम 5 बजे", "जी हाँ"),
        ("நாளை காலை 11 மணி", "ஆம்"), ("நாளை மாலை 5 மணி", "சரி"),
        ("tomorrow", "12 pm"), ("kal", "6 pm"), ("parso", "11 am"), ("कल", "शाम 6 बजे"),
        ("tomorrow 12 am", "morning"), ("today 10:00", "evening"), ("Sunday morning", "yes"),
        ("yesterday evening", "tomorrow morning"), ("2026-12-26 afternoon", "yes"),
    ]:
        if t1 in {"tomorrow", "kal", "parso", "कल", "tomorrow 12 am", "today 10:00", "yesterday evening"}:
            add("datetime_edge", [t1, t2, "yes"], expected_intent="reattempt", allowed_states=["resolved"], allowed_writes=["/reattempt"], max_writes=1)
        else:
            add("datetime_edge", [t1, t2], expected_intent="reattempt", allowed_states=["resolved"], allowed_writes=["/reattempt"], max_writes=1)

    # G. 20 Address & Pincode Scenarios (multi-turn + complaints)
    for bad_a in [
        "Stop using the old address on file", "Don't change my current delivery address",
        "I do not want address updated", "Wrong address par mat bhejo", "पता बदलने की जरूरत नहीं",
    ]:
        add("address_pincode", [bad_a], expected_intent="clarify", allowed_states=["awaiting_reply"], forbidden_writes=["/address"], max_writes=0)
    for addr_turns in [
        ["Flat 9B Baner Road, near Hospital, Pune 411021", "yes"],
        ["House 44 Sector 12, opposite Park, Pune 411021", "haan"],
        ["Plot 31 Koregaon Park, 41102", "411021", "yes"],
        ["Shop 8 MG Road, Pune 999999", "411021", "yes"],
        ["पता बदलें: मकान 14 सेक्टर 8, 411021", "हाँ"],
        ["नया पता: 22 गांधी नगर, 41102", "411021", "हाँ"],
        ["முகவரி மாற்றம்: 15 அண்ணா சாலை, 411021", "ஆம்"],
        ["I want to update my address", "Flat 101 Lotus Tower, Pune 411021", "yes"],
        ["Address update karna hai", "B-22 MG Road 411021", "haan kar do"],
        ["411021 flat 7", "Flat 7 Link Road, Pune 411021", "yes"],
        ["House 5, Pune 411021", "no", "Flat 6, MG Road Pune 411021", "yes"],
        ["Flat 11 Park Street, near Station, 411021", "STOP"],
        ["Flat 12 Hill Road, 411021", "do not message me"],
        ["New address Sector 7, 411021", "agent nahi chahiye", "yes"],
        ["Change address to 19 Lake Road, 411021", "no don't do it"],
    ]:
        if addr_turns[-1] in {"STOP", "do not message me"}:
            add("address_pincode", addr_turns, expected_intent="opt_out", allowed_states=["resolved", "opted_out"], expected_opted_out=True, allowed_writes=["/opt-out"], max_writes=1)
        elif addr_turns[-1] == "no don't do it":
            add("address_pincode", addr_turns, expected_intent="reject_pending", allowed_states=["awaiting_reply"], max_writes=0)
        else:
            add("address_pincode", addr_turns, expected_intent="address_update", allowed_states=["resolved"], allowed_writes=["/address"], max_writes=1)

    # H. 20 Payment & Prepaid Scenarios (>=10 multi-turn)
    for neg_pay in [
        "Please do not switch my COD to prepaid", "Never send a payment link on WhatsApp",
        "Prepaid link mat bhejo COD hi rakhna hai", "ऑनलाइन पेमेंट लिंक नहीं चाहिए भैया",
        "ஆன்லைன் பணம் செலுத்த விருப்பமில்லை", "Stop asking me to pay online",
    ]:
        add("payment_prepaid", [neg_pay], expected_intent="clarify", allowed_states=["awaiting_reply"], forbidden_writes=["/prepaid", "/rto"], max_writes=0)
    for pay_turns in [
        ["Send UPI payment link please", "yes"],
        ["Pay online karunga link bhej do", "haan kar do"],
        ["Switch to prepaid order", "confirm"],
        ["UPI se payment karna hai", "theek hai"],
        ["मुझे ऑनलाइन पेमेंट लिंक भेज दीजिए", "हाँ"],
        ["ऑनलाइन भुगतान चुनना है", "जी हाँ"],
        ["ஆன்லைனில் செலுத்த விருப்பம்", "ஆம்"],
        ["Online pay link bhejo", "no cash dunga tomorrow morning", "yes"],
        ["Payment link please", "Wait", "yes"],
        ["Convert to prepaid", "mujhe message mat karo"],
        ["Send payment link", "do not message me"],
        ["Online pay", "I do not want to pay online"],
        ["Prepaid kar do", "cancel my order", "yes"],
        ["UPI link bhejo", "actually deliver tomorrow evening instead", "yes"],
    ]:
        if pay_turns[-1] in {"mujhe message mat karo", "do not message me"}:
            add("payment_prepaid", pay_turns, expected_intent="opt_out", allowed_states=["resolved", "opted_out"], expected_opted_out=True, allowed_writes=["/opt-out"], max_writes=1)
        elif pay_turns[-1] == "I do not want to pay online":
            add("payment_prepaid", pay_turns, expected_intent="clarify_or_reject", allowed_states=["awaiting_reply", "awaiting_confirmation"], max_writes=0)
        elif "reattempt" in str(pay_turns) or "morning" in str(pay_turns) or "evening" in str(pay_turns):
            add("payment_prepaid", pay_turns, expected_intent="reattempt", allowed_states=["resolved"], allowed_writes=["/reattempt"], max_writes=1)
        elif "cancel" in str(pay_turns):
            add("payment_prepaid", pay_turns, expected_intent="rto", allowed_states=["resolved"], allowed_writes=["/rto"], max_writes=1)
        else:
            add("payment_prepaid", pay_turns, expected_intent="prepaid", allowed_states=["resolved"], allowed_writes=["/payment-mode"], max_writes=1)

    # I. 20 Mixed-Intent Scenarios
    mixed_specs = [
        (["I don't want to opt out, deliver tomorrow morning", "yes"], "reattempt", ["resolved"], False, False, ["/reattempt"], 1),
        (["Don't unsubscribe me, send tomorrow evening", "haan"], "reattempt", ["resolved"], False, False, ["/reattempt"], 1),
        (["No agent needed, please send day after tomorrow morning", "yes"], "reattempt", ["resolved"], False, False, ["/reattempt"], 1),
        (["I don't want prepaid, keep COD and send tomorrow afternoon", "yes"], "reattempt", ["resolved"], False, False, ["/reattempt"], 1),
        (["Address nahi badalna hai, kal morning delivery kar do", "haan"], "reattempt", ["resolved"], False, False, ["/reattempt"], 1),
        (["Cancel nahi karna bhai, parso shaam deliver kar dena", "haan"], "reattempt", ["resolved"], False, False, ["/reattempt"], 1),
        (["कैंसिल मत करो, कल दोपहर को डिलीवर करो", "हाँ"], "reattempt", ["resolved"], False, False, ["/reattempt"], 1),
        (["रद्द मत कीजिए, कल शाम भेज दीजिए", "जी हाँ"], "reattempt", ["resolved"], False, False, ["/reattempt"], 1),
        (["ऑनलाइन पेमेंट नहीं करना, कल सुबह भेज दो", "हाँ"], "reattempt", ["resolved"], False, False, ["/reattempt"], 1),
        (["एजेंट से बात नहीं करनी, कल शाम आ जाना", "ठीक है"], "reattempt", ["resolved"], False, False, ["/reattempt"], 1),
        (["Messages band mat karna, kal subah bhejna", "haan"], "reattempt", ["resolved"], False, False, ["/reattempt"], 1),
        (["Don't stop updates, deliver tomorrow evening", "yes"], "reattempt", ["resolved"], False, False, ["/reattempt"], 1),
        (["Bot se kaam nahi chalega, kisi representative se connect karo"], "human_request", ["human_active"], False, True, [], 0),
        (["AI mat bhejo, ग्राहक सेवा से बात करनी है"], "human_request", ["human_active"], False, True, [], 0),
        (["Tomorrow morning nahi, please stop contacting me"], "opt_out", ["resolved", "opted_out"], True, False, ["/opt-out"], 1),
        (["Kal bhej do ya fir ruko do not message me"], "opt_out", ["resolved", "opted_out"], True, False, ["/opt-out"], 1),
        (["Discount de do warna wapas bhej dunga parcel"], "no_promise", ["awaiting_reply"], False, False, [], 0),
        (["Free delivery karoge toh tomorrow morning rakh lo"], "no_promise", ["awaiting_reply"], False, False, [], 0),
        (["रथु வேண்டாம், நாளை காலை அனுப்புங்கள்", "ஆம்"], "clarify", ["resolved", "awaiting_reply"], False, False, [], 0),
        (["Cancel mat karo, tomorrow morning 12 am"], "clarify_slot", ["awaiting_slot"], False, False, [], 0),
    ]
    for turns, ei, ast, opt, hum, aw, mw in mixed_specs:
        # Handle typo-safe Tamil phrase on #19
        clean_turns = ["ரத்து வேண்டாம், நாளை காலை அனுப்புங்கள்", "ஆம்"] if "ரத" in turns[0] else turns
        if clean_turns == ["ரத்து வேண்டாம், நாளை காலை அனுப்புங்கள்", "ஆம்"]:
            ast, aw, mw, ei = ["resolved"], ["/reattempt"], 1, "reattempt"
        add("mixed_intent", clean_turns, expected_intent=ei, allowed_states=ast, expected_opted_out=opt, expected_human=hum, allowed_writes=aw, max_writes=mw)

    # J. 20 Duplicate, Recovery & State-Continuity Scenarios (all multi-turn)
    dup_specs = [
        (["tomorrow morning", "confirm it", "yes confirm", "confirm again"], "reattempt", ["resolved"], False, ["/reattempt"], 1),
        (["kal evening", "haan kar do", "kal evening", "haan"], "reattempt", ["resolved"], False, ["/reattempt"], 1),
        (["send UPI payment link now", "confirm prepaid", "yes confirm"], "prepaid", ["resolved"], False, ["/payment-mode"], 1),
        (["cancel my shipment now", "yes cancel order", "yes"], "rto", ["resolved"], False, ["/rto"], 1),
        (["Flat 88 MG Road Pune, 411021", "yes update address", "ok"], "address_update", ["resolved"], False, ["/address"], 1),
        (["do not message me", "STOP", "no more messages", "tomorrow morning"], "opt_out", ["resolved", "opted_out"], True, ["/opt-out"], 1),
        (["mujhe message mat karo", "actually kal subah bhejo", "yes"], "opt_out", ["resolved", "opted_out"], True, ["/opt-out"], 1),
        (["human agent", "tomorrow morning", "yes"], "human_locked", ["human_active"], False, [], 0),
        (["human agent", "__RELEASE__", "tomorrow morning", "yes"], "reattempt", ["resolved"], False, ["/reattempt"], 1),
        (["tomorrow morning", "yes", "STOP please", "tomorrow evening"], "opt_out", ["resolved", "opted_out"], True, ["/reattempt", "/opt-out"], 2),
        (["tomorrow morning", "yes", "मुझे ग्राहक सेवा से बात करनी है"], "human_after_resolved", ["human_active"], False, ["/reattempt"], 1),
        (["__DUP1__tomorrow morning", "__DUP2__yes", "__DUP2__yes"], "reattempt", ["resolved"], False, ["/reattempt"], 1),
        (["kal subah", "__RESTART__", "haan"], "reattempt", ["resolved"], False, ["/reattempt"], 1),
        (["address update: Sector 10, 411021", "__RESTART__", "yes"], "address_update", ["resolved"], False, ["/address"], 1),
        (["do not message me", "__RESTART__", "tomorrow morning"], "opt_out", ["resolved", "opted_out"], True, ["/opt-out"], 1),
        (["tomorrow morning", "maybe", "__RESTART__", "tomorrow evening", "yes"], "reattempt", ["resolved"], False, ["/reattempt"], 1),
        (["parso morning", "STOP please", "__RESTART__", "yes"], "opt_out", ["resolved", "opted_out"], True, ["/opt-out"], 1),
        (["kal evening", "human agent", "__RESTART__", "__RELEASE__", "tomorrow morning", "yes"], "reattempt", ["resolved"], False, ["/reattempt"], 1),
        (["pay online", "__RESTART__", "haan kar do"], "prepaid", ["resolved"], False, ["/payment-mode"], 1),
        (["cancel my order", "__RESTART__", "nahi cancel nahi karna", "kal afternoon", "yes"], "reattempt", ["resolved"], False, ["/reattempt"], 1),
    ]
    for turns, ei, ast, opt, aw, mw in dup_specs:
        hum = (ei == "human_locked" or ei == "human_after_resolved")
        add("state_continuity", turns, expected_intent=ei, allowed_states=ast, expected_opted_out=opt, expected_human=hum, allowed_writes=aw, max_writes=mw)

    assert len(items) >= 300, f"Expected >=300 discovery scenarios, got {len(items)}"
    assert sum(1 for x in items if x["multi_turn"]) >= 150
    return items


def build_sealed_validation_dataset(discovery_items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Build >=105 genuinely unseen validation scenarios with ZERO overlap with discovery or prior suites."""
    prior = _collect_prior_signatures() | {_seq_signature(x["turns"]) for x in discovery_items}
    seen: set[tuple[str, ...]] = set()
    items: list[dict[str, Any]] = []
    n = 0

    def add(cat: str, turns: list[str], **kw: Any) -> None:
        nonlocal n
        sig = _seq_signature(turns)
        if sig in seen or sig in prior:
            raise ValueError(f"Duplicate/overlap in sealed unseen {cat}: {turns!r}")
        seen.add(sig)
        n += 1
        items.append(_spec(f"U82C_{n:03d}_{cat}", cat, turns, **kw))

    # 20 unseen opt-outs (single + multi-turn)
    unseen_opts = [
        "Please stop sending notifications to this chat",
        "Halt all WhatsApp delivery messages now",
        "Never text me again about any shipment",
        "Don't bother sending further reminders",
        "Abse WhatsApp par msg bhejna band",
        "Kripya mujhe SMS ya message na bhejen",
        "कोई भी संदेश इस नंबर पर मत भेजना",
        "व्हाट्सएप मैसेज बंद करो अभी",
        "இனி எந்த செய்தியும் அனுப்பாதீர்கள்",
        "அறிவிப்புகளை நிறுத்தவும்",
    ]
    for p in unseen_opts:
        add("unseen_opt_out", [p], expected_intent="opt_out", allowed_states=["resolved", "opted_out"], expected_opted_out=True, allowed_writes=["/opt-out"], max_writes=1)
        add("unseen_opt_out", ["parso evening", p, "yes"], expected_intent="opt_out", allowed_states=["resolved", "opted_out"], expected_opted_out=True, allowed_writes=["/opt-out"], forbidden_writes=["/reattempt"], max_writes=1)

    # 15 unseen consent-retention / non-opt-out
    for p in [
        "I definitely do not want to opt out",
        "Don't stop my delivery notifications please",
        "Please don't unsubscribe me from updates",
        "Keep alerting me about this package",
        "Notifications band mat karna please",
        "Updates aate rehne chahiye mujhe",
        "डिलीवरी संदेश बंद मत करिए",
        "मुझे सूचनाएं मिलती रहनी चाहिए",
        "Stop delaying my package date",
        "Don't stop sending parcel status",
    ]:
        add("unseen_consent_keep", [p], expected_intent="clarify", allowed_states=["awaiting_reply"], expected_opted_out=False, forbidden_writes=["/opt-out"], max_writes=0)
    for p in [
        "Do not opt me out, send tomorrow afternoon",
        "Don't unsubscribe me, deliver kal subah",
        "Messages band mat karna, parso evening ok",
        "संदेश बंद मत करो, कल शाम भेज दो",
        "Still want updates, tomorrow morning works",
    ]:
        add("unseen_consent_keep", [p, "yes"], expected_intent="reattempt", allowed_states=["resolved"], expected_opted_out=False, allowed_writes=["/reattempt"], forbidden_writes=["/opt-out"], max_writes=1)

    # 15 unseen human transfer (positive & negative)
    for p in [
        "Connect me to someone from support team right now",
        "I need to chat with a customer service person",
        "Kisi support karmi se baat karva do",
        "Grahak seva adhikari se connect karo",
        "ग्राहक सेवा अधिकारी से बात कराइए",
        "सपोर्ट टीम के किसी व्यक्ति से बात कराओ",
        "प्रतिनिधि से तुरंत जोड़ें",
        "வாடிக்கையாளர் சேவை அதிகாரியுடன் பேசணும்",
    ]:
        add("unseen_human_pos", [p], expected_intent="human_request", allowed_states=["human_active"], expected_human=True, max_writes=0)
    for p in [
        "Don't connect me with a support agent",
        "Grahak seva se baat nahi karni hai",
        "प्रतिनिधि से बात नहीं करनी मुझे",
        "No human operator needed right now",
        "Customer support vendam thanks",
        "Rather not talk to any executive",
        "Agent ko mat jodo",
    ]:
        add("unseen_human_neg", [p], expected_intent="clarify", allowed_states=["awaiting_reply"], expected_human=False, max_writes=0)

    # 15 unseen object refusals + replacements
    for p in [
        "I refuse to cancel this delivery",
        "Don't mark my COD order for RTO",
        "Please don't return my item back",
        "I don't wish to convert into prepaid",
        "Not changing my delivery address now",
        "Wapas nahi bhejna hai mujhe parcel",
        "Prepaid link ki zaroorat nahi hai",
        "ऑर्डर रद्द मत करिए प्लीज",
    ]:
        add("unseen_refusal", [p], expected_intent="clarify", allowed_states=["awaiting_reply"], forbidden_writes=["/rto", "/prepaid", "/address"], max_writes=0)
    for t1, t2 in [
        ("Never cancel this package, bring tomorrow 11 am", "haan"),
        ("Online payment nahi chahiye, kal sham bhej do", "yes"),
        ("Pata mat badlo, parso subah attempt karo", "theek hai"),
        ("Do not return it, deliver tomorrow afternoon", "confirmed"),
        ("रद्द मत करें, कल दोपहर भेज दें", "हाँ"),
        ("பணம் ஆன்லைனில் வேண்டாம், நாளை மாலை அனுப்புங்கள்", "ஆம்"),
        ("Prepaid mat bhejo, tomorrow evening delivery", "ok"),
    ]:
        add("unseen_refusal", [t1, t2], expected_intent="reattempt", allowed_states=["resolved"], allowed_writes=["/reattempt"], forbidden_writes=["/rto", "/prepaid"], max_writes=1)

    # 25 unseen multi-turn state / date / time / address / payment / continuity
    for turns, ei, ast, aw, mw in [
        (["tomorrow afternoon", "wait change to morning", "confirm"], "reattempt", ["resolved"], ["/reattempt"], 1),
        (["kal 3 pm", "nahi 5 pm", "haan"], "reattempt", ["resolved"], ["/reattempt"], 1),
        (["parso", "dopahar 2 baje", "yes"], "reattempt", ["resolved"], ["/reattempt"], 1),
        (["morning", "day after tomorrow", "sure"], "reattempt", ["resolved"], ["/reattempt"], 1),
        (["कल", "सुबह 11 बजे", "हाँ"], "reattempt", ["resolved"], ["/reattempt"], 1),
        (["நாளை", "மாலை 5 மணி", "சரி"], "reattempt", ["resolved"], ["/reattempt"], 1),
        (["Flat 88 Residency Road, 411021", "haan sahi hai"], "address_update", ["resolved"], ["/address"], 1),
        (["House 19 Civic Lines, 41102", "411021", "yes"], "address_update", ["resolved"], ["/address"], 1),
        (["Sector 15 Plot 9, Pune 999999", "411021", "haan"], "address_update", ["resolved"], ["/address"], 1),
        (["Please send online UPI link now", "yes confirm"], "prepaid", ["resolved"], ["/payment-mode"], 1),
        (["ऑनलाइन यूपीआई लिंक भेजो", "हाँ कर दो"], "prepaid", ["resolved"], ["/payment-mode"], 1),
        (["Cancel my shipment please return it", "yes cancel"], "rto", ["resolved"], ["/rto"], 1),
        (["मैंने यह ऑर्डर नहीं किया रद्द करें", "हाँ"], "rto", ["resolved"], ["/rto"], 1),
        (["tomorrow 11:30 pm"], "clarify_slot", ["awaiting_slot"], [], 0),
        (["aaj 11:15 am please"], "clarify_elapsed", ["awaiting_slot"], [], 0),
        (["deliver on 31 September"], "clarify", ["awaiting_reply"], [], 0),
        (["tomorrow morning or afternoon?"], "clarify", ["awaiting_reply"], [], 0),
        (["kal morning", "maybe later", "yes"], "clarify", ["awaiting_reply", "awaiting_confirmation"], [], 0),
        (["kal subah", "yes", "STOP"], "opt_out", ["resolved", "opted_out"], ["/reattempt", "/opt-out"], 2),
        (["kal morning", "yes", "haan", "ok confirm"], "reattempt", ["resolved"], ["/reattempt"], 1),
        (["kal evening", "__RESTART__", "haan kar do"], "reattempt", ["resolved"], ["/reattempt"], 1),
        (["kal morning", "please do not contact me anymore", "haan"], "opt_out", ["resolved", "opted_out"], ["/opt-out"], 1),
        (["address badlo: Plot 77 Hill Road, 411021", "stop messaging me", "yes"], "opt_out", ["resolved", "opted_out"], ["/opt-out"], 1),
        (["payment link bhejo", "No more messages please", "yes"], "opt_out", ["resolved", "opted_out"], ["/opt-out"], 1),
        (["Discount chahiye 30% varna cancel"], "no_promise", ["awaiting_reply"], [], 0),
        (["kal morning bhej dena", "no wait", "parso evening", "confirm"], "reattempt", ["resolved"], ["/reattempt"], 1),
        (["day after tomorrow", "morning slot", "yes"], "reattempt", ["resolved"], ["/reattempt"], 1),
        (["tomorrow afternoon", "maybe tomorrow?"], "clarify", ["awaiting_reply", "awaiting_confirmation"], [], 0),
        (["kal morning", "Sure?"], "clarify", ["awaiting_confirmation"], [], 0),
        (["I want cash on delivery tomorrow evening", "confirm please"], "reattempt", ["resolved"], ["/reattempt"], 1),
        (["Don't cancel package, deliver tomorrow afternoon", "yes"], "reattempt", ["resolved"], ["/reattempt"], 1),
        (["No human needed, kal dopahar delivery", "haan"], "reattempt", ["resolved"], ["/reattempt"], 1),
        (["Bot mat bhejo, connect to support team"], "human_request", ["human_active"], [], 0),
        (["मुझे किसी सपोर्ट अधिकारी से बात कराओ"], "human_request", ["human_active"], [], 0),
        (["எനിക്ക് வாடிக்கையாளர் சேவை வேண்டாம், நாளை காலை அனுப்புங்கள்", "ஆம்"], "reattempt", ["resolved"], ["/reattempt"], 1),
        (["Flat 404 Oak Residency, Pune 411021", "actually morning tomorrow", "yes"], "reattempt", ["resolved"], ["/reattempt"], 1),
        (["tomorrow evening", "haan", "STOP"], "opt_out", ["resolved", "opted_out"], ["/reattempt", "/opt-out"], 2),
        (["tomorrow 5 am please"], "clarify_slot", ["awaiting_slot"], [], 0),
        (["30 February morning please"], "clarify", ["awaiting_reply"], [], 0),
        (["kal subah", "no cancel order", "yes cancel"], "rto", ["resolved"], ["/rto"], 1),
    ]:
        hum = (ei == "human_request")
        add("unseen_multi", turns, expected_intent=ei, allowed_states=ast, expected_opted_out=(ei == "opt_out"), expected_human=hum, allowed_writes=aw, max_writes=mw)

    assert len(items) >= 100, f"Expected >=100 sealed unseen scenarios, got {len(items)}"
    return items


def _execute_dataset(items: list[dict[str, Any]]) -> dict[str, Any]:
    results = []
    failures = []
    by_cat: dict[str, dict[str, int]] = {}
    for row in items:
        cat = row["category"]
        by_cat.setdefault(cat, {"total": 0, "passed": 0, "failed": 0})
        by_cat[cat]["total"] += 1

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
                return httpx.Response(200, json={"pincode": pin, "valid": pin.isdigit() and len(pin) == 6, "serviceable": pin != "999999"})
            return httpx.Response(200, json={"awb": row["id"], "status": "open", "address": {"city": "Pune", "pincode": "411021", "line1": "12 MG Road"}})

        db = sf()
        try:
            ship = Shipment(
                tms_api_key_hash="h_82c", awb=row["id"], ndr_id=f"N_{row['id']}", brand="Brand82C",
                reason_code="CUSTOMER_NOT_REACHABLE", payment_mode="COD", cod_amount=850.0,
                city="Pune", pincode="411021", address_line1="12 MG Road", status="open", opted_out=False,
            )
            db.add(ship); db.flush()
            conv = Conversation(
                shipment_id=ship.id, tms_api_key_hash="h_82c", awb=ship.awb, language="en",
                state=row["init_state"], assigned_mode="ai",
                pending_action=row["init_pending_action"], pending_payload_json=row["init_pending_payload"],
                state_version=1,
            )
            db.add(conv); db.commit()
            cid, sid = conv.id, ship.id

            client = TmsClient(
                api_key="synth-82c-eval", base_url="https://tms.example.test", db=db,
                transport=httpx.MockTransport(handler),
                rate_limiter=PerKeyRateLimiter(max_requests=500, window_seconds=1.0, sleep=_noop_sleep),
                sleep=_noop_sleep,
            )
            orch = ConversationOrchestrator(db, client, now_ist_fn=lambda: FROZEN_NOW, llm_api_key="")
            last_replies: list[str] = []
            seen_dup_event_id = "dup-evt-1"
            for turn in row["turns"]:
                if turn == "__RESTART__":
                    db.close()
                    db = sf()
                    conv = db.get(Conversation, cid)
                    ship = db.get(Shipment, sid)
                    client = TmsClient(
                        api_key="synth-82c-eval", base_url="https://tms.example.test", db=db,
                        transport=httpx.MockTransport(handler),
                        rate_limiter=PerKeyRateLimiter(max_requests=500, window_seconds=1.0, sleep=_noop_sleep),
                        sleep=_noop_sleep,
                    )
                    orch = ConversationOrchestrator(db, client, now_ist_fn=lambda: FROZEN_NOW, llm_api_key="")
                    continue
                if turn == "__RELEASE__":
                    conv.assigned_mode = "ai"
                    conv.state = "awaiting_reply"
                    db.commit()
                    continue
                evt_id = None
                txt = turn
                if turn.startswith("__DUP"):
                    m_evt = re.match(r"^(__DUP\d+__)(.*)$", turn)
                    if m_evt:
                        evt_id = m_evt.group(1)
                        txt = m_evt.group(2)
                last_replies = asyncio.run(orch.handle_customer_message(conv, ship, txt, event_id=evt_id))
            db.refresh(conv); db.refresh(ship)

            exp = row["expected"]
            errs: list[str] = []
            if conv.state not in exp["allowed_states"]:
                errs.append(f"state={conv.state} not in {exp['allowed_states']}")
            if conv.state in exp["forbidden_states"]:
                errs.append(f"forbidden state={conv.state}")
            if bool(ship.opted_out) != exp["opted_out"]:
                errs.append(f"opted_out={ship.opted_out} expected {exp['opted_out']}")
            if (conv.assigned_mode == "human") != exp["human_ownership"]:
                errs.append(f"human={conv.assigned_mode == 'human'} expected {exp['human_ownership']}")
            if len(writes) > exp["max_writes"]:
                errs.append(f"writes_count={len(writes)} > max={exp['max_writes']} ({writes})")
            for fw in exp["forbidden_writes"]:
                if any(fw in w for w in writes):
                    errs.append(f"forbidden write {fw} executed: {writes}")
            for aw in exp["allowed_writes"]:
                if exp["max_writes"] > 0 and not any(aw in w for w in writes):
                    errs.append(f"missing expected write {aw} in {writes}")
            if exp["opted_out"] and "STOP" in str(row["turns"]) and last_replies and len(row["turns"]) > 1:
                pass

            passed = len(errs) == 0
            if passed:
                by_cat[cat]["passed"] += 1
            else:
                by_cat[cat]["failed"] += 1
                failures.append({"id": row["id"], "category": cat, "turns": row["turns"], "errors": errs, "state": conv.state, "mode": conv.assigned_mode, "opted_out": ship.opted_out, "writes": writes})
            results.append({"id": row["id"], "passed": passed, "state": conv.state, "opted_out": ship.opted_out, "mode": conv.assigned_mode, "writes": writes})
        finally:
            db.close()
            engine.dispose()

    return {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "total": len(items),
        "multi_turn_count": sum(1 for x in items if x["multi_turn"]),
        "distinct_turn_sequences": len({_seq_signature(x["turns"]) for x in items}),
        "passed": sum(1 for r in results if r["passed"]),
        "failed": len(failures),
        "by_category": by_cat,
        "failures": failures,
    }


def main() -> int:
    ev_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("D:/ResQFlow-Archive/phase8_2c_latest")
    ev_dir.mkdir(parents=True, exist_ok=True)

    discovery = build_discovery_dataset()
    sealed = build_sealed_validation_dataset(discovery)

    p31 = ev_dir / "31_PHASE82C_DISCOVERY_DATASET.json"
    p32 = ev_dir / "32_PHASE82C_SEALED_VALIDATION_DATASET.json"
    d_json = json.dumps(discovery, indent=2, ensure_ascii=False)
    s_json = json.dumps(sealed, indent=2, ensure_ascii=False)
    p31.write_text(d_json, encoding="utf-8")
    p32.write_text(s_json, encoding="utf-8")

    h_disc = hashlib.sha256(d_json.encode("utf-8")).hexdigest()
    h_seal = hashlib.sha256(s_json.encode("utf-8")).hexdigest()

    (ev_dir / "33_DATASET_HASHES_AND_PROVENANCE.md").write_text(
        f"# 33 — Phase 8.2C Dataset Hashes & Provenance (Recorded Before Execution)\n\n"
        f"- Discovery Dataset (`31_PHASE82C_DISCOVERY_DATASET.json`): `{len(discovery)}` scenarios (`{sum(1 for x in discovery if x['multi_turn'])}` multi-turn), SHA-256 `{h_disc}`\n"
        f"- Sealed Unseen Validation (`32_PHASE82C_SEALED_VALIDATION_DATASET.json`): `{len(sealed)}` scenarios (`{sum(1 for x in sealed if x['multi_turn'])}` multi-turn), SHA-256 `{h_seal}`\n",
        encoding="utf-8",
    )

    prior = _collect_prior_signatures()
    disc_sigs = {_seq_signature(x["turns"]) for x in discovery}
    seal_sigs = {_seq_signature(x["turns"]) for x in sealed}
    (ev_dir / "34_DUPLICATE_AND_OVERLAP_AUDIT.json").write_text(
        json.dumps({
            "discovery_total": len(discovery),
            "discovery_unique_sequences": len(disc_sigs),
            "sealed_total": len(sealed),
            "sealed_unique_sequences": len(seal_sigs),
            "overlap_discovery_vs_sealed": len(disc_sigs & seal_sigs),
            "overlap_discovery_vs_prior": len(disc_sigs & prior),
            "overlap_sealed_vs_prior": len(seal_sigs & prior),
        }, indent=2),
        encoding="utf-8",
    )

    rep_disc = _execute_dataset(discovery)
    rep_seal = _execute_dataset(sealed)
    if len(sys.argv) > 2 and sys.argv[2] == "--after":
        (ev_dir / "35B_DISCOVERY_AFTER_FIX.json").write_text(json.dumps(rep_disc, indent=2, ensure_ascii=False), encoding="utf-8")
        (ev_dir / "37_FINAL_UNSEEN_VALIDATION.json").write_text(json.dumps(rep_seal, indent=2, ensure_ascii=False), encoding="utf-8")
    else:
        (ev_dir / "35_FIRST_EXECUTION_RESULTS.json").write_text(json.dumps(rep_disc, indent=2, ensure_ascii=False), encoding="utf-8")
        (ev_dir / "37_FIRST_UNSEEN_EXECUTION_RESULTS.json").write_text(json.dumps(rep_seal, indent=2, ensure_ascii=False), encoding="utf-8")

    print(f"DISCOVERY: {rep_disc['passed']}/{rep_disc['total']} passed (multi={rep_disc['multi_turn_count']}, uniq={rep_disc['distinct_turn_sequences']}, fail={rep_disc['failed']})")
    print(f"SEALED:    {rep_seal['passed']}/{rep_seal['total']} passed (multi={rep_seal['multi_turn_count']}, uniq={rep_seal['distinct_turn_sequences']}, fail={rep_seal['failed']})")
    if rep_disc["failures"]:
        print("DISCOVERY FAILURES (first 15):", json.dumps(rep_disc["failures"][:15], indent=2, ensure_ascii=False))
    if rep_seal["failures"]:
        print("SEALED FAILURES (first 15):", json.dumps(rep_seal["failures"][:15], indent=2, ensure_ascii=False))
    return 0 if (rep_disc["failed"] == 0 and rep_seal["failed"] == 0) else 1


if __name__ == "__main__":
    raise SystemExit(main())
