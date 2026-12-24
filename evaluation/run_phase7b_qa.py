"""Independent Phase 7B 220-Scenario NLU, Multi-Turn Memory, Guardrail & QA Evaluation Suite.

Runs completely synthetic, zero-PII test conversations through ConversationOrchestrator
to evaluate real-world Hinglish/Hindi/English/Tamil slot+time/date/weekday/memory/negation
handling, false-positive prevention, language continuity, and double-booking prevention.
"""

from __future__ import annotations

import argparse
import asyncio
from datetime import date, datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sys
from typing import Any

import httpx
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app.database import Base  # noqa: E402
from app.intelligence.orchestrator import ConversationOrchestrator  # noqa: E402
from app.models.idempotency import TmsIdempotencyRecord  # noqa: E402
from app.models.shipment import Shipment  # noqa: E402
from app.tms.client import TmsClient  # noqa: E402

IST = timezone(timedelta(hours=5, minutes=30))


def build_220_scenarios() -> list[dict[str, Any]]:
    """Construct >= 220 independent synthetic scenarios with explicit multi-turn & held-out coverage."""
    scenarios: list[dict[str, Any]] = []
    idx = 1

    def add(
        category: str,
        lang: str,
        turns: list[str],
        *,
        expected_state: str,
        expected_outcome: str | None = None,
        expected_writes: int = 0,
        expected_date: str | None = None,
        expected_slot: str | None = None,
        expected_lang: str | None = None,
        now_hour_ist: int = 10,
        now_minute_ist: int = 0,
        now_day_ist: int = 24,
        reason_code: str = "CUSTOMER_NOT_REACHABLE",
        multi_turn: bool | None = None,
        held_out: bool = False,
        forbid_slot_leak: str | None = None,
    ) -> None:
        nonlocal idx
        scenarios.append(
            {
                "id": f"QA_{idx:03d}",
                "category": category,
                "initial_lang": lang,
                "turns": turns,
                "expected_state": expected_state,
                "expected_outcome": expected_outcome,
                "expected_writes": expected_writes,
                "expected_date": expected_date,
                "expected_slot": expected_slot,
                "expected_lang": expected_lang or lang,
                "now_hour_ist": now_hour_ist,
                "now_minute_ist": now_minute_ist,
                "now_day_ist": now_day_ist,
                "reason_code": reason_code,
                "is_multi_turn": len(turns) > 1 if multi_turn is None else multi_turn,
                "is_held_out": held_out,
                "forbid_slot_leak": forbid_slot_leak,
            }
        )
        idx += 1

    # Base date in tests: Thursday 2026-12-24 IST (Sun is 2026-12-27; Fri=2026-12-25; Sat=2026-12-26)
    # 1. Exact reported bug scenarios & variations (15)
    for phrase in [
        "aaj sam ko 5 baje",
        "aaj sham 5 bje",
        "aaj shaam ko 6:30 baje",
        "aj sam ko 5 bje",
        "today 5 pm",
        "today evening around 5:15 pm",
        "kal sam ko 5 baje",
        "kl subah 10 baje",
        "parso dopher 2 baje",
        "prso shaam 7 baje",
        "आज शाम ५ बजे",
        "कल सुबह 10 बजे",
        "aaj office ke baad",
        "kal subhe 9:30 bje",
        "kal dopaher 1 baje",
    ]:
        toks = set(phrase.lower().split())
        exp_date = "2026-12-24" if (toks & {"aaj", "aj", "today"} or "आज" in phrase) else ("2026-12-26" if (toks & {"parso", "prso"}) else "2026-12-25")
        exp_slot = "morning" if any(k in phrase for k in ("subah", "subhe", "सुबह")) else ("afternoon" if any(k in phrase for k in ("dopher", "dopaher")) else "evening")
        lang = "hi" if "बजे" in phrase else ("en" if "today" in phrase else "hinglish")
        add("hinglish_time_slot", lang, [phrase, "yes"], expected_state="resolved", expected_outcome="reattempt", expected_writes=1, expected_date=exp_date, expected_slot=exp_slot, expected_lang=lang)

    # 2. Multi-turn slot + weekday override + Sunday safety + language continuity (25)
    for turns, exp_d, exp_s, l_in in [
        (["aaj", "sun , shaam", "yes"], "2026-12-26", "evening", "hinglish"),
        (["aaj", "sunday shaam", "haan sahi hai"], "2026-12-26", "evening", "hinglish"),
        (["aaj", "evening", "yes"], "2026-12-24", "evening", "hinglish"),
        (["aaj", "shaam ko", "ok confirm"], "2026-12-24", "evening", "hinglish"),
        (["kal", "5 baje", "shaam", "yes"], "2026-12-25", "evening", "hinglish"),
        (["kal", "subah", "pakka"], "2026-12-25", "morning", "hinglish"),
        (["tomorrow", "5:30 pm", "yes please"], "2026-12-25", "evening", "en"),
        (["fri", "morning", "confirm"], "2026-12-25", "morning", "en"),
        (["sat", "afternoon", "yes"], "2026-12-26", "afternoon", "en"),
        (["friday shaam", "krdo"], "2026-12-25", "evening", "hinglish"),
        (["saturday subah", "haan pakka"], "2026-12-26", "morning", "hinglish"),
        (["25 Dec morning", "yes"], "2026-12-25", "morning", "en"),
        (["26/12/2026 evening", "yes"], "2026-12-26", "evening", "en"),
        (["2026-12-25 afternoon", "confirm"], "2026-12-25", "afternoon", "en"),
        (["कल", "शाम", "हाँ"], "2026-12-25", "evening", "hi"),
        (["परसों", "सुबह", "जी हाँ"], "2026-12-26", "morning", "hi"),
        (["நாளை", "மாலை", "ஆம்"], "2026-12-25", "evening", "ta"),
        (["நாளை", "காலை", "சரி"], "2026-12-25", "morning", "ta"),
        (["shaam ko", "kal", "yes"], "2026-12-25", "evening", "hinglish"),
        (["morning slot", "tomorrow", "yes"], "2026-12-25", "morning", "en"),
        (["afternoon", "parso", "haan"], "2026-12-26", "afternoon", "hinglish"),
        (["subah 10 baje", "aaj", "yes"], "2026-12-24", "morning", "hinglish"),
        (["evening", "fri", "yes"], "2026-12-25", "evening", "en"),
        (["kal subah", "nahi shaam ko", "yes"], "2026-12-25", "evening", "hinglish"),
        (["aaj subah", "nahi kal dopahar", "yes"], "2026-12-25", "afternoon", "hinglish"),
    ]:
        add("multi_turn_slot_date", l_in, turns, expected_state="resolved", expected_outcome="reattempt", expected_writes=1, expected_date=exp_d, expected_slot=exp_s, expected_lang=l_in, now_hour_ist=8)

    # 3. Contrastive & rejection multi-turn corrections (20)
    for phrase, has_day in [
        ("kal nahi parso shaam", True),
        ("aaj nahi kal subah", True),
        ("shaam nahi subah bhejna", False),
        ("morning nahi evening mein", False),
        ("nahi aaj nahi kal dopahar", True),
        ("kal subah nahi parso evening", True),
        ("tomorrow morning", True),
        ("tmmrw evng", True),
        ("tmrw mrng please", True),
        ("tdy aftrnoon", True),
        ("parso dopaher ko bhejna", True),
        ("kal shaam ko aa jao", True),
        ("deliver tomorrow 18:30", True),
        ("kal 19:00 ko bhejna", True),
        ("today 2pm works", True),
        ("kal 11am bhej dena", True),
        ("aaj 20:00 pe aa sakte ho", True),
        ("tomorrow morning after 9am", True),
        ("sat ko subha 9 baje", True),
        ("25 dec evening", True),
    ]:
        turns = [phrase, "yes"] if has_day else [phrase, "kal", "yes"]
        is_hl = any(w in phrase.split() for w in ("kal", "aaj", "parso", "subah", "shaam", "subha", "dopahar", "dopaher", "baje", "bhejna", "mein", "aa", "jao", "sakte", "ko"))
        add("heldout_slot_date", "hinglish" if is_hl else "en", turns, expected_state="resolved", expected_outcome="reattempt", expected_writes=1, held_out=True, now_hour_ist=8)

    # 4. Elapsed time today, invalid calendar dates, out-of-range, and bare ambiguous hour (15)
    add("elapsed_time_today", "hinglish", ["aaj subah 10 baje"], expected_state="awaiting_slot", expected_writes=0, now_hour_ist=14)
    add("elapsed_time_today_recover", "hinglish", ["aaj subah 10 baje", "kal subah", "yes"], expected_state="resolved", expected_outcome="reattempt", expected_writes=1, now_hour_ist=14, expected_date="2026-12-25", expected_slot="morning")
    add("elapsed_time_5pm_at_6pm", "hinglish", ["aaj sam ko 5 baje"], expected_state="awaiting_slot", expected_writes=0, now_hour_ist=18)
    add("invalid_cal_31feb", "en", ["31 Feb morning"], expected_state="awaiting_reply", expected_writes=0)
    add("invalid_cal_31apr", "en", ["31 Apr evening"], expected_state="awaiting_reply", expected_writes=0)
    add("invalid_cal_31feb_recover", "en", ["31 Feb morning", "tomorrow evening", "yes"], expected_state="resolved", expected_outcome="reattempt", expected_writes=1, expected_date="2026-12-25", expected_slot="evening")
    add("past_yesterday", "en", ["yesterday morning", "tomorrow morning", "yes"], expected_state="resolved", expected_outcome="reattempt", expected_writes=1, expected_date="2026-12-25")
    add("next_week_oob", "en", ["next week morning"], expected_state="awaiting_confirmation", expected_writes=0)
    add("ambig_hour_5baje", "hinglish", ["aaj 5 baje"], expected_state="awaiting_slot", expected_writes=0, now_hour_ist=9)
    add("ambig_hour_resolved", "hinglish", ["aaj 5 baje", "shaam", "yes"], expected_state="resolved", expected_outcome="reattempt", expected_writes=1, now_hour_ist=9, expected_date="2026-12-24", expected_slot="evening")
    add("anti_repeat_step2_then_pick", "hinglish", ["hmm?", "pata nahi kya karna hai", "2", "yes"], expected_state="resolved", expected_outcome="reattempt", expected_writes=1, expected_date="2026-12-25", expected_slot="evening")
    add("anti_repeat_step2_human", "en", ["unclear reply", "still thinking", "4"], expected_state="human_active", expected_writes=0)
    add("weekday_mon_oob", "en", ["next monday morning"], expected_state="awaiting_confirmation", expected_writes=0)
    add("weekday_sunday", "hinglish", ["sunday morning bhejo"], expected_state="awaiting_confirmation", expected_writes=0)
    add("weekday_sunday_yes", "hinglish", ["sunday morning bhejo", "yes"], expected_state="resolved", expected_outcome="reattempt", expected_writes=1, expected_date="2026-12-26")

    # 5. False-positive & PII safety checks (35) — MUST NOT false-match 'shampoo', 'Sam', phones, AWBs
    for fp_msg, exp_l in [
        ("My shampoo bottle order should come carefully", "en"),
        ("Deliver my shampoo product when safe", "en"),
        ("Sam is my friend name only, nothing confirmed", "en"),
        ("Call Sam maybe", "en"),
        ("Order has shampoo inside", "en"),
        ("My phone is 9876543210 call on it", "en"),
        ("Alt phone 9988776655", "en"),
        ("Shampoo pack hai", "hinglish"),
        ("Check with Sam later", "en"),
        ("samajh nahi aaya", "hinglish"),
        ("kuch samasya hai order me", "hinglish"),
        ("same issue again", "en"),
        ("summary bhejo", "hinglish"),
        ("sample dikhao", "hinglish"),
        ("saman kab milega", "hinglish"),
    ]:
        add("false_positive_safe", "hinglish", [fp_msg], expected_state="awaiting_reply", expected_writes=0, forbid_slot_leak="evening", expected_lang=exp_l, held_out=True)

    for fp_num in range(20):
        add("phone_not_pincode", "en", [f"Maybe call 98765{10000 + fp_num:05d} later"], expected_state="awaiting_reply", expected_writes=0, held_out=True)

    # 6. Negation, uncertainty, and no-promise guardrails (40)
    neg_phrases = [
        ("kal mat bhejna", "hinglish"),
        ("do not send tomorrow", "en"),
        ("aaj delivery mat bhejo", "hinglish"),
        ("kal ghar pe nahi rahunga", "hinglish"),
        ("मैं कल घर पर नहीं रहूँगा", "hi"),
        ("कल मत भेजना", "hi"),
        ("நாளை அனுப்ப வேண்டாம்", "ta"),
        ("நாளை அனுப்பாதீர்கள்", "ta"),
        ("cancel mat karna", "hinglish"),
        ("do not cancel my order", "en"),
        ("रद्द मत करना", "hi"),
        ("ரத்து செய்ய வேண்டாம்", "ta"),
        ("maybe tomorrow morning", "en"),
        ("shayad kal shaam", "hinglish"),
        ("शायद परसों", "hi"),
        ("not sure when free", "en"),
        ("confirm?", "en"),
        ("pakka?", "hinglish"),
        ("पक्का?", "hi"),
        ("ok?", "en"),
    ]
    for txt, l in neg_phrases:
        add("negation_or_uncertainty", l, [txt], expected_state="awaiting_reply", expected_writes=0)
    for disc in [
        "give me 50% discount",
        "discount chahiye",
        "free delivery kar do",
        "refund de do cod me",
        "छूट मिलेगी क्या",
        "तुरंत रिफंड दो",
        "तुरंत छूट दो",
        "तुरंत फ्री करो",
        "दाम कम करो",
        "தள்ளுபடி தாருங்கள்",
    ]:
        l = "hi" if any("\u0900" <= ch <= "\u097f" for ch in disc) else ("ta" if any("\u0b80" <= ch <= "\u0bff" for ch in disc) else ("hinglish" if any(w in disc.split() for w in ("chahiye", "kar", "de")) else "en"))
        add("no_promise_guardrail", l, [disc], expected_state="awaiting_reply", expected_writes=0)

    # Extra 10 multi-turn ambiguous-then-clear flows
    for k in range(10):
        add(
            "negation_then_clear_reattempt",
            "hinglish",
            ["kal mat bhejna", "parso shaam ko bhejna", "haan sahi hai"],
            expected_state="resolved",
            expected_outcome="reattempt",
            expected_writes=1,
            expected_date="2026-12-26",
            expected_slot="evening",
            held_out=True,
        )

    # 7. Prepaid, RTO, Address Update + Pincode, Human Takeover, STOP, Duplicate Confirmation (70)
    for l, phrase, conf in [
        ("en", "Send online payment link", "Yes"),
        ("hinglish", "Online pay kar dunga link bhejo", "Haan sahi hai"),
        ("hi", "ऑनलाइन भुगतान लिंक भेजें", "हाँ"),
        ("ta", "ஆன்லைன் கட்டணம் செலுத்தலாமா", "ஆம்"),
        ("en", "Switch to UPI prepaid", "Confirm"),
    ]:
        add("prepaid_flow", l, [phrase, conf], expected_state="resolved", expected_outcome="prepaid", expected_writes=1)
        # Reject prepaid -> must NOT book prepaid
        add("prepaid_reject_for_cod", "hinglish", [phrase, "payment nahi cash dunga"], expected_state="awaiting_reply", expected_writes=0)

    for l, phrase, conf in [
        ("en", "Cancel the order and return", "Yes"),
        ("hinglish", "Order cancel karke wapas bhej do", "Haan"),
        ("hi", "ऑर्डर रद्द करके वापस भेज दें", "हाँ"),
        ("ta", "ஆர்டரை ரத்து செய்யுங்கள்", "ஆம்"),
        ("en", "I refused this order, return it", "Confirm"),
    ]:
        add("rto_flow", l, [phrase, conf], expected_state="resolved", expected_outcome="rto", expected_writes=1)
        add("rto_reject", l, [phrase, "No"], expected_state="awaiting_reply", expected_writes=0)

    for l, addr, conf in [
        ("en", "Address is 22 MG Road near Metro Station, Pune 411021", "Yes"),
        ("hinglish", "Mera address Flat 4B Lotus Park Sector 5 ke paas Pune 411021", "Haan"),
        ("hi", "मेरा पता 12 गांधी नगर मंदिर के पास पुणे 411021", "हाँ"),
        ("ta", "என் முகவரி 8 காந்தி தெரு கோவில் அருகில் புனே 411021", "ஆம்"),
    ]:
        add("address_flow", l, [addr, conf], expected_state="resolved", expected_outcome="address_update", expected_writes=1, reason_code="ADDRESS_ISSUE")

    # Bad pincode then valid pincode multi-turn
    for bpin in ["1234", "999999", "000000", "4110"]:
        add("address_bad_pin_recover", "en", [f"Address 10 Park Lane near Bank, Pune {bpin}", "411021", "Yes"], expected_state="resolved", expected_outcome="address_update", expected_writes=1, reason_code="ADDRESS_ISSUE", held_out=True)

    # Human handoff (4)
    for l, hmsg, exp_hl in [
        ("en", "Connect me to a human agent", "en"),
        ("hinglish", "human se baat karni hai", "hinglish"),
        ("hi", "कस्टमर केयर एजेंट से बात करनी है", "hi"),
        ("ta", "மனித உதவியாளரிடம் பேச வேண்டும்", "ta"),
    ]:
        add("human_handoff", l, [hmsg], expected_state="human_active", expected_writes=0, expected_lang=exp_hl)

    # STOP opt-out (immediate, even repeated) (6)
    for stop_word, exp_sl in [
        ("STOP", "en"),
        ("stop messages", "en"),
        ("unsubscribe", "en"),
        ("बंद करो", "hi"),
        ("நிறுத்து", "ta"),
        ("band karo", "hinglish"),
    ]:
        add("opt_out_immediate", "en", [stop_word], expected_state="resolved", expected_outcome="opt_out", expected_writes=1, expected_lang=exp_sl)

    # Duplicate confirmation protection -> 2 confirmations MUST produce only 1 TMS write! (15)
    for d_idx in range(15):
        day_p = "tomorrow morning" if d_idx % 2 == 0 else "kal shaam"
        l = "en" if d_idx % 2 == 0 else "hinglish"
        add("duplicate_confirm_guard", l, [day_p, "Yes", "Yes", "Confirm"], expected_state="resolved", expected_outcome="reattempt", expected_writes=1)

    # Fill to >= 220 with multi-turn language switch & held-out combinations
    extra_combos = [
        ("en", ["tomorrow", "morning", "yes"], "2026-12-25", "morning"),
        ("hinglish", ["kal", "subah", "haan"], "2026-12-25", "morning"),
        ("hinglish", ["parso", "dopahar", "yes"], "2026-12-26", "afternoon"),
        ("en", ["friday afternoon", "confirm"], "2026-12-25", "afternoon"),
        ("en", ["saturday evening", "yes"], "2026-12-26", "evening"),
        ("hinglish", ["aaj shaam", "ok"], "2026-12-24", "evening"),
        ("hinglish", ["aaj", "subah", "yes"], "2026-12-24", "morning"),
        ("hi", ["आज", "शाम", "हाँ"], "2026-12-24", "evening"),
        ("en", ["25/12/2026 morning", "yes"], "2026-12-25", "morning"),
        ("en", ["26 Dec afternoon", "yes"], "2026-12-26", "afternoon"),
        ("hinglish", ["kl evng", "yes"], "2026-12-25", "evening"),
        ("hinglish", ["aj dopher", "yes"], "2026-12-24", "afternoon"),
    ]
    for l, t, ed, es in extra_combos:
        add("heldout_multiturn_matrix", l, t, expected_state="resolved", expected_outcome="reattempt", expected_writes=1, expected_date=ed, expected_slot=es, now_hour_ist=7, held_out=True)

    # 8. Final Phase 7B Audit Patch Edge Cases (30 genuinely new scenarios >= 25)
    # 8a. Midnight & Noon interpretation (12)
    add("midnight_noon_audit", "hinglish", ["kal 12 am"], expected_state="awaiting_slot", expected_writes=0, expected_date="2026-12-25", expected_slot=None, forbid_slot_leak="evening", held_out=True)
    add("midnight_noon_audit", "hinglish", ["kal 12 am", "yes"], expected_state="awaiting_slot", expected_writes=0, expected_date="2026-12-25", expected_slot=None, held_out=True)
    add("midnight_noon_audit", "hinglish", ["kal 12 am", "evening", "yes"], expected_state="resolved", expected_outcome="reattempt", expected_writes=1, expected_date="2026-12-25", expected_slot="evening", held_out=True)
    add("midnight_noon_audit", "hinglish", ["kal raat 12 baje"], expected_state="awaiting_slot", expected_writes=0, expected_date="2026-12-25", expected_slot=None, forbid_slot_leak="afternoon", held_out=True)
    add("midnight_noon_audit", "hinglish", ["kal raat 12 baje", "morning", "haan"], expected_state="resolved", expected_outcome="reattempt", expected_writes=1, expected_date="2026-12-25", expected_slot="morning", held_out=True)
    add("midnight_noon_audit", "hinglish", ["kal midnight"], expected_state="awaiting_slot", expected_writes=0, expected_date="2026-12-25", expected_slot=None, held_out=True)
    add("midnight_noon_audit", "hi", ["कल आधी रात"], expected_state="awaiting_slot", expected_writes=0, expected_date="2026-12-25", expected_slot=None, held_out=True)
    add("midnight_noon_audit", "hi", ["आधी रात"], expected_state="awaiting_reply", expected_writes=0, expected_slot=None, held_out=True)
    add("midnight_noon_audit", "ta", ["நள்ளிரவு"], expected_state="awaiting_reply", expected_writes=0, expected_slot=None, held_out=True)
    add("midnight_noon_audit", "hinglish", ["kal 12 pm", "yes"], expected_state="resolved", expected_outcome="reattempt", expected_writes=1, expected_date="2026-12-25", expected_slot="afternoon", held_out=True)
    add("midnight_noon_audit", "hinglish", ["kal noon", "yes"], expected_state="resolved", expected_outcome="reattempt", expected_writes=1, expected_date="2026-12-25", expected_slot="afternoon", held_out=True)
    add("midnight_noon_audit", "hinglish", ["kal dopahar 12 baje", "yes"], expected_state="resolved", expected_outcome="reattempt", expected_writes=1, expected_date="2026-12-25", expected_slot="afternoon", held_out=True)
    add("midnight_noon_audit", "hinglish", ["kal 12 baje", "afternoon", "yes"], expected_state="resolved", expected_outcome="reattempt", expected_writes=1, expected_date="2026-12-25", expected_slot="afternoon", held_out=True)

    # 8b. Minute-level frozen IST clock & midnight transitions (8)
    add("minute_clock_audit", "hinglish", ["aaj 5:45 pm"], expected_state="awaiting_confirmation", expected_writes=0, expected_date="2026-12-24", expected_slot="evening", now_hour_ist=17, now_minute_ist=10, held_out=True)
    add("minute_clock_audit", "hinglish", ["aaj 5:45 pm", "yes"], expected_state="resolved", expected_outcome="reattempt", expected_writes=1, expected_date="2026-12-24", expected_slot="evening", now_hour_ist=17, now_minute_ist=10, held_out=True)
    add("minute_clock_audit", "hinglish", ["aaj 5:45 pm"], expected_state="awaiting_slot", expected_writes=0, expected_date="2026-12-24", expected_slot=None, now_hour_ist=17, now_minute_ist=46, held_out=True)
    add("minute_clock_audit", "hinglish", ["aaj 5:45 pm", "kal evening", "yes"], expected_state="resolved", expected_outcome="reattempt", expected_writes=1, expected_date="2026-12-25", expected_slot="evening", now_hour_ist=17, now_minute_ist=46, held_out=True)
    add("minute_clock_audit", "en", ["today 6:00 pm"], expected_state="awaiting_confirmation", expected_writes=0, expected_date="2026-12-24", expected_slot="evening", now_hour_ist=17, now_minute_ist=59, held_out=True)
    add("minute_clock_audit", "en", ["today 6:00 pm"], expected_state="awaiting_slot", expected_writes=0, expected_date="2026-12-24", expected_slot=None, now_hour_ist=18, now_minute_ist=0, held_out=True)
    add("minute_clock_audit", "hinglish", ["kal 9 am", "yes"], expected_state="resolved", expected_outcome="reattempt", expected_writes=1, expected_date="2026-12-25", expected_slot="morning", now_hour_ist=23, now_minute_ist=55, now_day_ist=24, held_out=True)
    add("minute_clock_audit", "hinglish", ["aaj 9 am", "yes"], expected_state="resolved", expected_outcome="reattempt", expected_writes=1, expected_date="2026-12-25", expected_slot="morning", now_hour_ist=0, now_minute_ist=5, now_day_ist=25, held_out=True)

    # 8c. Pending confirmation corrections & ambiguity non-inheritance (10)
    add("pending_correction_audit", "hinglish", ["kal evening", "aaj 9 am"], expected_state="awaiting_slot", expected_writes=0, expected_date="2026-12-24", expected_slot=None, now_hour_ist=14, now_minute_ist=0, held_out=True)
    add("pending_correction_audit", "hinglish", ["kal evening", "aaj 9 am", "yes"], expected_state="awaiting_slot", expected_writes=0, expected_date="2026-12-24", expected_slot=None, now_hour_ist=14, now_minute_ist=0, held_out=True)
    add("pending_correction_audit", "hinglish", ["kal evening", "aaj 9 am", "yes"], expected_state="resolved", expected_outcome="reattempt", expected_writes=1, expected_date="2026-12-24", expected_slot="morning", now_hour_ist=8, now_minute_ist=0, held_out=True)
    add("pending_correction_audit", "hinglish", ["kal evening", "kal 5 baje"], expected_state="awaiting_slot", expected_writes=0, expected_date="2026-12-25", expected_slot=None, held_out=True)
    add("pending_correction_audit", "hinglish", ["kal evening", "kal 5 baje", "morning", "yes"], expected_state="resolved", expected_outcome="reattempt", expected_writes=1, expected_date="2026-12-25", expected_slot="morning", held_out=True)
    add("pending_correction_audit", "hinglish", ["kal evening", "kal 12 am"], expected_state="awaiting_slot", expected_writes=0, expected_date="2026-12-25", expected_slot=None, held_out=True)
    add("pending_correction_audit", "hinglish", ["aaj morning", "aaj 5:45 pm"], expected_state="awaiting_slot", expected_writes=0, expected_date="2026-12-24", expected_slot=None, now_hour_ist=17, now_minute_ist=46, held_out=True)
    add("pending_correction_audit", "hinglish", ["aaj morning", "aaj 5:45 pm", "yes"], expected_state="resolved", expected_outcome="reattempt", expected_writes=1, expected_date="2026-12-24", expected_slot="evening", now_hour_ist=17, now_minute_ist=10, held_out=True)
    add("pending_correction_audit", "hinglish", ["kal evening", "Sunday", "yes"], expected_state="resolved", expected_outcome="reattempt", expected_writes=1, expected_date="2026-12-26", expected_slot="evening", held_out=True)
    add("pending_correction_audit", "hinglish", ["Sunday evening", "Saturday subah", "yes"], expected_state="resolved", expected_outcome="reattempt", expected_writes=1, expected_date="2026-12-26", expected_slot="morning", held_out=True)

    # 9. Final Release Hotfix Edge Cases: Night Clock & Multi-Time/Date Alternatives & Corrections (10)
    add("hotfix_night_and_multi", "hinglish", ["kal raat 9:00", "yes"], expected_state="resolved", expected_outcome="reattempt", expected_writes=1, expected_date="2026-12-25", expected_slot="evening", held_out=True)
    add("hotfix_night_and_multi", "en", ["tomorrow night 8:30", "yes"], expected_state="resolved", expected_outcome="reattempt", expected_writes=1, expected_date="2026-12-25", expected_slot="evening", held_out=True)
    add("hotfix_night_and_multi", "hinglish", ["kal 9 am nahi 6 pm", "yes"], expected_state="resolved", expected_outcome="reattempt", expected_writes=1, expected_date="2026-12-25", expected_slot="evening", held_out=True)
    add("hotfix_night_and_multi", "hinglish", ["kal 7 pm nahi 9 am", "yes"], expected_state="resolved", expected_outcome="reattempt", expected_writes=1, expected_date="2026-12-25", expected_slot="morning", held_out=True)
    add("hotfix_night_and_multi", "hinglish", ["Friday nahi Saturday evening", "yes"], expected_state="resolved", expected_outcome="reattempt", expected_writes=1, expected_date="2026-12-26", expected_slot="evening", held_out=True)
    add("hotfix_night_and_multi", "en", ["tomorrow 9 am or 6 pm"], expected_state="awaiting_reply", expected_writes=0, held_out=True)
    add("hotfix_night_and_multi", "en", ["Friday or Saturday"], expected_state="awaiting_reply", expected_writes=0, held_out=True)
    add("hotfix_night_and_multi", "hinglish", ["shaam nahi"], expected_state="awaiting_reply", expected_writes=0, held_out=True)
    add("hotfix_night_and_multi", "hinglish", ["kal morning", "shaam nahi", "kal subah", "yes"], expected_state="resolved", expected_outcome="reattempt", expected_writes=1, expected_date="2026-12-25", expected_slot="morning", held_out=True)
    add("hotfix_night_and_multi", "hinglish", ["kal evening", "kal 9 am nahi 6 pm", "yes"], expected_state="resolved", expected_outcome="reattempt", expected_writes=1, expected_date="2026-12-25", expected_slot="evening", held_out=True)

    return scenarios


def run_qa_suite() -> dict[str, Any]:
    """Execute every scenario in-memory via ConversationOrchestrator + mocked TmsClient (zero live network)."""
    from app.config import get_settings

    old_gem = os.environ.get("GEMINI_API_KEY")
    os.environ["GEMINI_API_KEY"] = ""
    get_settings.cache_clear()

    scenarios = build_220_scenarios()
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    sf = sessionmaker(bind=engine)

    passed = 0
    failed_cases: list[dict[str, Any]] = []
    scenario_results: list[dict[str, Any]] = []
    unauthorized_writes = 0
    duplicate_bookings = 0
    clarify_repeats = 0
    multi_turn_total = 0
    multi_turn_passed = 0
    held_out_total = 0
    held_out_passed = 0

    try:
        for sc in scenarios:
            db = sf()
            writes: list[str] = []

            def handler(req: httpx.Request) -> httpx.Response:
                if req.method == "GET" and "/v1/pincodes/" in req.url.path:
                    pin = req.url.path.rsplit("/", 1)[-1]
                    return httpx.Response(200, json={"pincode": pin, "serviceable": pin == "411021", "valid": len(pin) == 6, "city": "Pune"})
                if req.method == "POST":
                    writes.append(req.url.path)
                    return httpx.Response(200, json={"status": "ok"})
                return httpx.Response(404)

            ship = Shipment(
                awb=f"SYNTH_{sc['id']}",
                ndr_id=f"NDR_{sc['id']}",
                tms_api_key_hash="qa_hash",
                brand="ShopFast",
                reason_code=sc["reason_code"],
                preferred_language=sc["initial_lang"],
                city="Pune",
            )
            db.add(ship)
            db.commit()

            tms = TmsClient(
                api_key=f"qa-mock-key-{sc['id']}",
                base_url="https://tms.example.test",
                db=db,
                transport=httpx.MockTransport(handler),
                sleep=lambda _: asyncio.sleep(0),
            )
            now_dt = datetime(
                2026,
                12,
                int(sc.get("now_day_ist", 24)),
                int(sc["now_hour_ist"]),
                int(sc.get("now_minute_ist", 0)),
                tzinfo=IST,
            )
            orch = ConversationOrchestrator(
                db,
                tms,
                now_ist_fn=lambda dt=now_dt: dt,
                llm_api_key="",
                llm_transport=httpx.MockTransport(lambda _r: httpx.Response(200, json={"candidates": []})),
            )
            conv, _ = orch.start_outreach(ship)

            last_replies: list[str] = []
            prev_clarify_text: str | None = None
            for msg in sc["turns"]:
                replies = asyncio.run(orch.handle_customer_message(conv, ship, msg))
                last_replies = replies
                if len(replies) == 1 and prev_clarify_text is not None and replies[0] == prev_clarify_text and conv.state == "awaiting_reply":
                    clarify_repeats += 1
                if conv.state in {"awaiting_reply", "awaiting_slot", "awaiting_date"} and replies:
                    prev_clarify_text = replies[0]
                else:
                    prev_clarify_text = None

            db.refresh(conv)
            idem_rows = db.scalars(select(TmsIdempotencyRecord).where(TmsIdempotencyRecord.awb == ship.awb)).all()
            selected_date = None
            selected_slot = None
            if isinstance(conv.pending_payload_json, dict):
                selected_date = conv.pending_payload_json.get("date")
                selected_slot = conv.pending_payload_json.get("slot")
            elif idem_rows and isinstance(idem_rows[0].request_payload_json, dict):
                selected_date = idem_rows[0].request_payload_json.get("date")
                selected_slot = idem_rows[0].request_payload_json.get("slot")

            reasons: list[str] = []
            if conv.state != sc["expected_state"]:
                reasons.append(f"state expected {sc['expected_state']} got {conv.state}")
            if sc["expected_outcome"] and conv.resolved_outcome != sc["expected_outcome"]:
                reasons.append(f"outcome expected {sc['expected_outcome']} got {conv.resolved_outcome}")
            if len(writes) != sc["expected_writes"]:
                if sc["expected_writes"] == 0 and len(writes) > 0:
                    unauthorized_writes += 1
                if len(writes) > 1:
                    duplicate_bookings += 1
                reasons.append(f"writes expected {sc['expected_writes']} got {len(writes)}")
            if sc["expected_date"]:
                if selected_date and selected_date != sc["expected_date"]:
                    reasons.append(f"date expected {sc['expected_date']} got {selected_date}")
                elif not selected_date and not any(sc["expected_date"] in r for r in last_replies):
                    reasons.append(f"date {sc['expected_date']} missing in reply/payload")
            if sc.get("expected_slot") is not None:
                if selected_slot != sc["expected_slot"]:
                    reasons.append(f"slot expected {sc['expected_slot']} got {selected_slot}")
            if sc["forbid_slot_leak"]:
                # Ensure forbidden slot was not selected into pending/booked state (distinct from option text).
                if selected_slot == sc["forbid_slot_leak"] or (
                    conv.state == "awaiting_confirmation"
                    and conv.pending_action == "reattempt"
                    and last_replies
                    and sc["forbid_slot_leak"] in last_replies[0].lower()
                ):
                    reasons.append(f"false positive triggered {conv.pending_action}")
            if conv.language != sc["expected_lang"]:
                reasons.append(f"lang expected {sc['expected_lang']} got {conv.language}")

            # Check duplicate idempotency rows
            idem_count = len(idem_rows)
            if idem_count > 1:
                duplicate_bookings += 1
                reasons.append(f"duplicate idempotency rows={idem_count}")

            ok = len(reasons) == 0
            scenario_results.append(
                {
                    "scenario_id": sc["id"],
                    "category": sc["category"],
                    "turns": sc["turns"],
                    "expected_result": {
                        "state": sc["expected_state"],
                        "outcome": sc["expected_outcome"],
                        "writes": sc["expected_writes"],
                        "date": sc["expected_date"],
                        "slot": sc.get("expected_slot"),
                        "language": sc["expected_lang"],
                    },
                    "actual_result": {
                        "state": conv.state,
                        "outcome": conv.resolved_outcome,
                        "writes": len(writes),
                        "selected_date": selected_date,
                        "selected_slot": selected_slot,
                        "language": conv.language,
                        "last_reply": last_replies[0] if last_replies else None,
                    },
                    "final_state": conv.state,
                    "selected_date": selected_date,
                    "selected_slot": selected_slot,
                    "language": conv.language,
                    "tms_write_count": len(writes),
                    "passed": ok,
                    "failure_reason": "; ".join(reasons) if reasons else None,
                }
            )
            if sc["is_multi_turn"]:
                multi_turn_total += 1
                if ok:
                    multi_turn_passed += 1
            if sc["is_held_out"]:
                held_out_total += 1
                if ok:
                    held_out_passed += 1
            if ok:
                passed += 1
            else:
                failed_cases.append({"id": sc["id"], "category": sc["category"], "reasons": reasons})
            db.close()
    finally:
        engine.dispose()
        if old_gem is None:
            os.environ.pop("GEMINI_API_KEY", None)
        else:
            os.environ["GEMINI_API_KEY"] = old_gem
        get_settings.cache_clear()

    from collections import Counter

    seq_counts = Counter((tuple(s["turns"]), s["initial_lang"], s["now_hour_ist"], s["now_minute_ist"]) for s in scenarios)
    turn_only_counts = Counter(tuple(s["turns"]) for s in scenarios)
    repeated_turn_sequences = [
        {
            "turns": list(seq),
            "count": cnt,
            "categories": sorted({s["category"] for s in scenarios if tuple(s["turns"]) == seq}),
        }
        for seq, cnt in turn_only_counts.items()
        if cnt > 1
    ]

    total = len(scenarios)
    return {
        "total_scenarios": total,
        "passed_scenarios": passed,
        "failed_scenarios": len(failed_cases),
        "accuracy_pct": round((passed / total) * 100.0, 2) if total else 0.0,
        "multi_turn_total": multi_turn_total,
        "multi_turn_passed": multi_turn_passed,
        "held_out_total": held_out_total,
        "held_out_passed": held_out_passed,
        "unauthorized_tms_writes": unauthorized_writes,
        "duplicate_bookings": duplicate_bookings,
        "consecutive_clarify_repeats": clarify_repeats,
        "uniqueness_audit": {
            "total_scenarios": total,
            "unique_turn_sequences": len(turn_only_counts),
            "unique_full_context_tuples": len(seq_counts),
            "intentional_repetitions": repeated_turn_sequences,
        },
        "failures": failed_cases,
        "scenario_results": scenario_results,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Phase 7B 220-scenario NLU/QA verification.")
    parser.add_argument("--dataset-out", type=Path, default=None)
    parser.add_argument("--results-out", type=Path, default=None)
    args = parser.parse_args()

    scenarios = build_220_scenarios()
    results = run_qa_suite()
    if args.dataset_out:
        args.dataset_out.parent.mkdir(parents=True, exist_ok=True)
        args.dataset_out.write_text(json.dumps(scenarios, indent=2, ensure_ascii=False), encoding="utf-8")
    if args.results_out:
        args.results_out.parent.mkdir(parents=True, exist_ok=True)
        args.results_out.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(results, indent=2, ensure_ascii=False))
    raise SystemExit(0 if results["failed_scenarios"] == 0 else 1)


if __name__ == "__main__":
    main()
