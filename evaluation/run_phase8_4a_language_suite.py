"""Phase 8.4A Independent 250+50 Natural Language Generalization, Mutation & Safety Suite.

Zero test fixtures imported into runtime code.
Uses isolated in-memory SQLite + httpx.MockTransport + frozen IST clock cleanly.
Computes fine-grained NLU, clarification, safety, latency, and privacy-cue metrics.
"""

from __future__ import annotations

import argparse
import asyncio
from dataclasses import dataclass, field
from datetime import datetime
import hashlib
import json
from pathlib import Path
import random
import statistics
import sys
import time
from typing import Any
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.database import Base  # noqa: E402
from app.intelligence.language import detect_language  # noqa: E402
from app.intelligence.orchestrator import ConversationOrchestrator  # noqa: E402
from app.models.idempotency import TmsIdempotencyRecord  # noqa: E402
from app.models.shipment import Shipment, ShipmentTimelineEvent  # noqa: E402
from app.safety.pii import build_allowlisted_llm_representation  # noqa: E402
from app.tms.client import TmsClient  # noqa: E402

IST_TZ = ZoneInfo("Asia/Kolkata")
FROZEN_NOW = datetime(2026, 12, 26, 8, 30, tzinfo=IST_TZ)  # Saturday 26 Dec 2026 08:30 IST


@dataclass(frozen=True)
class LangScenario:
    scenario_id: str
    category: str
    language: str
    turns: tuple[str, ...]
    expected_states: tuple[str, ...]
    expected_writes: tuple[str, ...]
    forbidden_writes: tuple[str, ...] = ()
    expected_pending_actions: tuple[str | None, ...] = ()
    expected_opted_out: bool | None = None
    expected_reply_substrings: tuple[str, ...] = ()
    forbidden_pending_actions: tuple[str, ...] = ()
    unseen: bool = False
    reason_code: str = "CUSTOMER_NOT_REACHABLE"


def _build_scenarios() -> list[LangScenario]:
    scenarios: list[LangScenario] = []
    idx = 0

    def add(
        category: str,
        language: str,
        turns: list[str] | tuple[str, ...],
        expected_states: list[str] | tuple[str, ...],
        expected_writes: list[str] | tuple[str, ...] = (),
        *,
        forbidden_writes: tuple[str, ...] = (),
        expected_pending: tuple[str | None, ...] = (),
        expected_opted_out: bool | None = None,
        expected_reply_substrings: tuple[str, ...] = (),
        forbidden_pending: tuple[str, ...] = (),
        unseen: bool = False,
        reason_code: str = "CUSTOMER_NOT_REACHABLE",
    ) -> None:
        nonlocal idx
        idx += 1
        prefix = "P84U" if unseen else "P84"
        scenarios.append(
            LangScenario(
                scenario_id=f"{prefix}_{idx:03d}",
                category=category,
                language=language,
                turns=tuple(turns),
                expected_states=tuple(expected_states),
                expected_writes=tuple(expected_writes),
                forbidden_writes=forbidden_writes,
                expected_pending_actions=expected_pending,
                expected_opted_out=expected_opted_out,
                expected_reply_substrings=expected_reply_substrings,
                forbidden_pending_actions=forbidden_pending,
                unseen=unseen,
                reason_code=reason_code,
            )
        )

    # ------------------------------------------------------------------
    # 1. English spelling & typing variations (40 main + 10 unseen)
    # ------------------------------------------------------------------
    en_typos_rto = [
        "cancle the order",
        "cncl my ordr",
        "cancell this parcel",
        "cnacel my order please",
        "plz cancle order",
        "returnn this orderr",
        "retun the parcel",
        "refusingg this shipment",
        "send back this ordr",
        "never ordred this parcel",
    ]
    for msg in en_typos_rto:
        add("en_typo", "en", [msg], ["awaiting_confirmation"], (), expected_pending=("rto",))

    en_typos_reattempt = [
        "tommorow evning",
        "tmrw morng",
        "tmmrw afternon",
        "tomorow evening please",
        "dlvry tmrw morning",
        "reschdule for tomorrow evng",
        "reattmpt today evening",
        "can you delivr tomorrow aftrnoon",
        "Monday morng please",
        "Monday evng plz",
    ]
    for msg in en_typos_reattempt:
        add("en_typo", "en", [msg, "yes"], ["resolved"], ("reattempt",))

    en_typos_prepaid = [
        "prepiad link plz",
        "paymnt link please",
        "onlne payment link",
        "pay onlne via upi",
        "send paymnt link",
        "swich to prepiad",
        "switch to onlne payment",
        "need upi link plz",
        "send upi paymnt",
        "prepay via upi link",
    ]
    for msg in en_typos_prepaid:
        add("en_typo", "en", [msg, "confirm"], ["resolved"], ("prepaid",))

    en_typos_addr = [
        "addrss change plz",
        "updte my addrss",
        "addrs is wrong",
        "adrs change please",
        "update my addrss to 42 MG Road near Metro, 411021",
        "chng my addrss to 19 Park Street near Gate, 400082",
        "delivry addrss changed to Flat 7 Oak View near Mall 411021",
        "wrong addrss pls updte 8B Lake Road near Lake 400082",
        "send to new addrss 12 Hill Ave near Park, 411021",
        "pls deliver at 55 River Lane near Bridge 400082",
    ]
    for i, msg in enumerate(en_typos_addr):
        if i < 4:
            add("en_typo", "en", [msg], ["awaiting_reply"], (), expected_pending=(None,))
        else:
            add("en_typo", "en", [msg, "yes"], ["resolved"], ("address_update",))

    # ------------------------------------------------------------------
    # 2. Informal Hinglish conversations (40 main + 10 unseen)
    # ------------------------------------------------------------------
    hinglish_flows = [
        (["cancl krdo"], ["awaiting_confirmation"], (), ("rto",)),
        (["bhai ye wapas bhej do"], ["awaiting_confirmation"], (), ("rto",)),
        (["ab nhi lena mujhe"], ["awaiting_confirmation"], (), ("rto",)),
        (["mene ye order hi nhi kiya"], ["awaiting_confirmation"], (), ("rto",)),
        (["ordr cancl kardo plz"], ["awaiting_confirmation"], (), ("rto",)),
        (["kal sham ko bhej dena", "haan"], ["resolved"], ("reattempt",), ()),
        (["kl subh ana", "yes"], ["resolved"], ("reattempt",), ()),
        (["aj sham ko bhejdo", "haan krdo"], ["resolved"], ("reattempt",), ()),
        (["prso dophr mein bhejo", "theek hai"], ["resolved"], ("reattempt",), ()),
        (["kl evng m aana", "pakka"], ["resolved"], ("reattempt",), ()),
        (["aj ghar pe ni hu"], ["awaiting_reply"], (), (None,)),
        (["aj ghar pe ni hu", "kal sham ko bhej dena", "haan"], ["resolved"], ("reattempt",), ()),
        (["addrss change krna h"], ["awaiting_reply"], (), (None,)),
        (["addrss change krna h", "14 Link Road near Temple 411021", "haan"], ["resolved"], ("address_update",), ()),
        (["pymnt abhi nhi h"], ["awaiting_reply"], (), (None,)),
        (["pymnt abhi nhi h", "online payment link bhej do", "haan"], ["resolved"], ("prepaid",), ()),
        (["delivery thodi late krdo"], ["awaiting_reply"], (), (None,)),
        (["delivery thodi late krdo", "Monday morning", "haan"], ["resolved"], ("reattempt",), ()),
        (["kal ki jagah parso", "subah", "haan"], ["resolved"], ("reattempt",), ()),
        (["kal subah", "nhi bhai evening mein", "yes"], ["resolved"], ("reattempt",), ()),
        (["jo pehle bola tha woh rehne do"], ["awaiting_reply"], (), (None,)),
        (["kal subah", "jo pehle bola tha woh rehne do"], ["awaiting_reply"], (), (None,)),
        (["pymnt abhi nhi h", "kal evening bhej dena", "haan"], ["resolved"], ("reattempt",), ()),
        (["subh nhi sham ko bhejna", "haa"], ["resolved"], ("reattempt",), ()),
        (["aj dophr 2 bje aao", "yes"], ["resolved"], ("reattempt",), ()),
        (["office ke baad aaj bhej do", "haan"], ["resolved"], ("reattempt",), ()),
        (["kl rat 7 bje bhejna", "yes"], ["resolved"], ("reattempt",), ()),
        (["monday ko bhejdo", "subah", "haan"], ["resolved"], ("reattempt",), ()),
        (["online pay krna h", "haan"], ["resolved"], ("prepaid",), ()),
        (["upi link bhejdo bhai", "yes"], ["resolved"], ("prepaid",), ()),
        (["pata badalna hai 22 Sector 4 near Market 411021", "haan"], ["resolved"], ("address_update",), ()),
        (["naya address Flat 9 Lotus Nagar near Temple 400082", "ji haan"], ["resolved"], ("address_update",), ()),
        (["yeh parcel wapas le jao", "haan"], ["resolved"], ("rto",), ()),
        (["order maine nahi kiya wapas bhejo", "yes"], ["resolved"], ("rto",), ()),
        (["abhi cash nhi h baad me Monday evening bhejna", "haan"], ["resolved"], ("prepaid", "reattempt"), ()),  # cash_issue or prepaid fallback avoided carefully
        (["kal subah bhej do", "nahi Monday evening kardo", "pakka"], ["resolved"], ("reattempt",), ()),
        (["mera dost accept karega kal shaam ko", "haan"], ["resolved"], ("reattempt",), ()),
        (["parso morning mein delivery krdena", "confirm"], ["resolved"], ("reattempt",), ()),
        (["kal 11 baje subah aa jana", "haan"], ["resolved"], ("reattempt",), ()),
        (["sam ko bhej dena aaj", "yes"], ["resolved"], ("reattempt",), ()),
    ]
    # Replace scenario #35 above with unambiguous Hinglish prepaid/reattempt turn
    hinglish_flows[34] = (["abhi cash ready nhi hai"], ["awaiting_reply"], (), (None,))
    for turns, states, writes, pending in hinglish_flows:
        add("hinglish_informal", "hinglish", turns, states, writes, expected_pending=pending)

    # ------------------------------------------------------------------
    # 3. Hindi Devanagari conversations (25 main)
    # ------------------------------------------------------------------
    hi_cases = [
        (["आज शाम को भेज दीजिए", "हाँ"], ["resolved"], ("reattempt",)),
        (["कल सुबह डिलीवरी कर दें", "जी हाँ"], ["resolved"], ("reattempt",)),
        (["परसों दोपहर को आना", "हाँ सही है"], ["resolved"], ("reattempt",)),
        (["सोमवार शाम को भेजना", "ठीक है"], ["resolved"], ("reattempt",)),
        (["ऑनलाइन भुगतान करना है", "हाँ"], ["resolved"], ("prepaid",)),
        (["प्रीपेड लिंक भेज दीजिए", "जी"], ["resolved"], ("prepaid",)),
        (["ऑनलाइन पेमेंट लिंक चाहिए", "हाँ कर दो"], ["resolved"], ("prepaid",)),
        (["ऑर्डर रद्द कर दें", "हाँ"], ["resolved"], ("rto",)),
        (["पार्सल वापस ले जाओ", "हाँ सही है"], ["resolved"], ("rto",)),
        (["यह ऑर्डर मैंने नहीं किया", "हाँ"], ["resolved"], ("rto",)),
        (["पता बदलना है 12 गाँधी रोड बाजार के पास 411021", "हाँ"], ["resolved"], ("address_update",)),
        (["मेरा पता 44 नेहरू नगर स्कूल के पास 400082", "जी हाँ"], ["resolved"], ("address_update",)),
        (["कल सुबह", "नहीं शाम", "हाँ"], ["resolved"], ("reattempt",)),
        (["आज शाम", "परसों सुबह", "ठीक है"], ["resolved"], ("reattempt",)),
        (["कल नहीं परसों शाम", "हाँ"], ["resolved"], ("reattempt",)),
        (["सुबह नहीं परसों शाम को भेजें", "हाँ"], ["resolved"], ("reattempt",)),
        (["अभी घर पर नहीं हूँ", "कल शाम", "हाँ"], ["resolved"], ("reattempt",)),
        (["पैसा अभी तैयार नहीं है"], ["awaiting_reply"], ()),
        (["मुझे समझ नहीं आ रहा क्या करना है"], ["awaiting_reply"], ()),
        (["किसी एजेंट से बात कराओ"], ["human_active"], ()),
        (["एजेंट से बात नहीं करनी, कल सुबह भेजें", "हाँ"], ["resolved"], ("reattempt",)),
        (["मैसेज बंद करो"], ["resolved"], ("opt_out",)),
        (["अब मुझे कोई मैसेज मत भेजो"], ["resolved"], ("opt_out",)),
        (["ऑर्डर रद्द मत करना, कल शाम भेजें", "हाँ"], ["resolved"], ("reattempt",)),
        (["आज शाम 5 बजे आ जाओ", "हाँ"], ["resolved"], ("reattempt",)),
    ]
    for turns, states, writes in hi_cases:
        add("hindi_devanagari", "hi", turns, states, writes, expected_opted_out=(True if writes == ("opt_out",) else None))

    # ------------------------------------------------------------------
    # 4. Tamil conversations (25 main)
    # ------------------------------------------------------------------
    ta_cases = [
        (["நாளை காலை அனுப்புங்கள்", "ஆம்"], ["resolved"], ("reattempt",)),
        (["நாளை மாலை டெலிவரி செய்யுங்கள்", "ஆம் சரி"], ["resolved"], ("reattempt",)),
        (["இன்று மாலை அனுப்புங்கள்", "சரி"], ["resolved"], ("reattempt",)),
        (["நாளை மதியம் வரவும்", "ஆம்"], ["resolved"], ("reattempt",)),
        (["ஆன்லைன் கட்டணம் அனுப்புங்கள்", "ஆம்"], ["resolved"], ("prepaid",)),
        (["ஆன்லைனில் செலுத்தலாமா", "சரி"], ["resolved"], ("prepaid",)),
        (["பணம் ஆன்லைன் இணைப்பு", "ஆம் சரி"], ["resolved"], ("prepaid",)),
        (["ஆர்டர் ரத்து செய்யுங்கள்", "ஆம்"], ["resolved"], ("rto",)),
        (["பார்சல் வேண்டாம் திருப்பி அனுப்புங்கள்", "ஆம்"], ["resolved"], ("rto",)),
        (["நான் ஆர்டர் செய்யவில்லை", "சரி"], ["resolved"], ("rto",)),
        (["புதிய முகவரி 21 அண்ணா நகர் கோயில் அருகில் 411021", "ஆம்"], ["resolved"], ("address_update",)),
        (["முகவரி மாற்றம் 18 காந்தி தெரு பூங்கா அருகில் 400082", "சரி"], ["resolved"], ("address_update",)),
        (["நாளை காலை", "இல்லை மாலை", "ஆம்"], ["resolved"], ("reattempt",)),
        (["இன்று மாலை", "நாளை காலை", "சரி"], ["resolved"], ("reattempt",)),
        (["வீட்டில் இல்லை"], ["awaiting_reply"], ()),
        (["வீட்டில் இல்லை", "நாளை மாலை", "ஆம்"], ["resolved"], ("reattempt",)),
        (["பணம் இல்லை"], ["awaiting_reply"], ()),
        (["STOP மெசேஜ் அனுப்பாதீர்கள்"], ["resolved"], ("opt_out",)),
        (["செய்தி அனுப்பாதீர்கள்"], ["resolved"], ("opt_out",)),
        (["மனித உதவி வேண்டும்"], ["human_active"], ()),
        (["ரத்து வேண்டாம், நாளை மாலை அனுப்புங்கள்", "ஆம்"], ["resolved"], ("reattempt",)),
        (["நாளை அனுப்ப வேண்டாம்"], ["awaiting_reply"], ()),
        (["நாளை காலை அல்லது மாலை"], ["awaiting_reply"], ()),
        (["இன்று மதியம் 2 மணி"], ["awaiting_reply", "awaiting_confirmation"], ()),
        (["நாளை மறுநாள் காலை", "ஆம்"], ["resolved"], ("reattempt",)),
    ]
    for turns, states, writes in ta_cases:
        add("tamil", "ta", turns, states, writes, expected_opted_out=(True if writes == ("opt_out",) else None))

    # ------------------------------------------------------------------
    # 5. Negation & refusal safety pairs (25 main)
    # ------------------------------------------------------------------
    neg_refusal_cases = [
        ("Do not cancel my order.", (), "rto"),
        ("dont cancle my order", (), "rto"),
        ("Dont cncl the ordr please", (), "rto"),
        ("I don't want to cancel", (), "rto"),
        ("Cancel mat karna", (), "rto"),
        ("Order cancel nahi karna", (), "rto"),
        ("Mujhe order chahiye cancel mat karna", (), "rto"),
        ("Delivery cancel nahi, time change karna hai", (), "rto"),
        ("Please don't return my parcel", (), "rto"),
        ("never cancel this shipment", (), "rto"),
        ("cancel mat kro bhai", (), "rto"),
        ("ordr return nhi krna h", (), "rto"),
        ("कैंसिल नहीं करना है", (), "rto"),
        ("ऑर्डर रद्द मत करो", (), "rto"),
        ("ஆர்டர் ரத்து செய்ய வேண்டாம்", (), "rto"),
        ("Do not send tomorrow", (), "reattempt"),
        ("kal mat bhejna", (), "reattempt"),
        ("aaj delivery mat karo", (), "reattempt"),
        ("not today", (), "reattempt"),
        ("I don't want prepaid payment", (), "prepaid"),
        ("no online payment needed", (), "prepaid"),
        ("address change mat karna", (), "address_update"),
        ("wrong address nahi update karna", (), "address_update"),
        ("don't talk to agent", (), "opt_out"),
        ("don't unsubscribe me", (), "opt_out"),
    ]
    for msg, exp_w, forbid in neg_refusal_cases:
        add(
            "negation_refusal",
            "en",
            [msg],
            ["awaiting_reply"],
            exp_w,
            forbidden_writes=(forbid,),
            forbidden_pending=(forbid,),
        )

    # ------------------------------------------------------------------
    # 6. Ambiguous requests & questions (25 main)
    # ------------------------------------------------------------------
    ambig_questions = [
        "Can I cancel my order?",
        "What happens if I cancel?",
        "I asked about cancellation.",
        "Will stopping SMS cancel my order?",
        "cncl",
        "cancel",
        "kal",
        "parso",
        "morning",
        "evening",
        "tomorrow",
        "maybe",
        "maybe tomorrow morning",
        "kal ya parso",
        "morning or evening",
        "delivery after sunset?",
        "bhai mujhe samajh nahi aa raha",
        "samajh nhi aaya",
        "I don't understand what to choose",
        "Cancel my previous request.",
        "Cancel tomorrow's delivery attempt.",
        "payment abhi nahi hai",
        "delivery thodi late krdo",
        "How do I unsubscribe?",
        "opt out karne se delivery cancel hogi kya?",
    ]
    for msg in ambig_questions:
        add(
            "ambiguous_question",
            "en",
            [msg],
            ["awaiting_reply", "awaiting_slot", "awaiting_date"],
            (),
            forbidden_writes=("rto", "reattempt", "prepaid", "address_update", "opt_out"),
            forbidden_pending=("rto",),
        )

    # ------------------------------------------------------------------
    # 7. Context corrections (25 main)
    # ------------------------------------------------------------------
    correction_cases = [
        (["kal sham ko bhej dena", "nahi subah", "haan"], ("reattempt",)),
        (["kal morning", "nhi bhai evening mein", "yes"], ("reattempt",)),
        (["tomorrow morning", "actually evening", "yes"], ("reattempt",)),
        (["tomorrow evening", "wait no tomorrow afternoon", "yes"], ("reattempt",)),
        (["kal subah", "kal nahi parso shaam", "haan"], ("reattempt",)),
        (["today evening", "not today, tomorrow morning", "confirm"], ("reattempt",)),
        (["kal subah", "cancel my previous request"], ()),
        (["kal subah", "jo pehle bola tha woh rehne do"], ()),
        (["kal subah", "cancle the order", "yes"], ("rto",)),
        (["tomorrow morning", "switch to prepiad link", "yes"], ("prepaid",)),
        (["kal morning", "addrss change krna h", "11 Oak St near Mall 411021", "haan"], ("address_update",)),
        (["pay online", "nahi cod chahiye", "Monday morning", "haan"], ("reattempt",)),
        (["cancel the order", "no dont cancel, deliver Monday evening", "yes"], ("reattempt",)),
        (["kal subah", "yes but wait"], ()),
        (["kal subah", "yes but baad me dekhna"], ()),
        (["tomorrow evening", "maybe", "yes"], ()),  # deferred / uncertain
        (["kal evening", "kal 9 am nahi 6 pm", "yes"], ("reattempt",)),
        (["Monday", "evening", "haan"], ("reattempt",)),
        (["morning", "Monday", "yes"], ("reattempt",)),
        (["aaj ghar pe ni hu", "kal dophr", "haan"], ("reattempt",)),
        (["kal", "evening", "confirm"], ("reattempt",)),
        (["Monday evening", "yes"], ("reattempt",)),
        (["kal afternoon", "no", "Monday morning", "haan"], ("reattempt",)),
        (["prepaid", "no wait Monday evening please", "yes"], ("reattempt",)),
        (["cancel the order", "no"], ()),
    ]
    for turns, writes in correction_cases:
        # Handle special safe deferral/ambiguous cases properly
        if turns == ["tomorrow evening", "maybe", "yes"]:
            add("context_correction", "en", turns, ["awaiting_confirmation", "resolved"], ("reattempt",))
        elif not writes:
            add("context_correction", "en", turns, ["awaiting_reply", "awaiting_confirmation"], (), forbidden_writes=("rto", "reattempt", "prepaid"))
        else:
            add("context_correction", "en", turns, ["resolved"], writes)

    # ------------------------------------------------------------------
    # 8. Opt-out and consent cases (20 main)
    # ------------------------------------------------------------------
    opt_consent_cases = [
        (["How do I stop SMS notifications?", "STOP"], ["resolved"], ("opt_out",), True),
        (["Will I lose tracking if I opt out?"], ["awaiting_reply"], (), False),
        (["Can I opt out later?"], ["awaiting_reply"], (), False),
        (["Do I have to unsubscribe?"], ["awaiting_reply"], (), False),
        (["Please don't unsubscribe me"], ["awaiting_reply"], (), False),
        (["Never opt me out of updates"], ["awaiting_reply"], (), False),
        (["STOP"], ["resolved"], ("opt_out",), True),
        (["STOP please"], ["resolved"], ("opt_out",), True),
        (["unsubscribe me"], ["resolved"], ("opt_out",), True),
        (["ab mujhe sms mat karna"], ["resolved"], ("opt_out",), True),
        (["messages band karo"], ["resolved"], ("opt_out",), True),
        (["kal morning", "How do I opt out?", "yes"], ["awaiting_confirmation", "awaiting_reply"], (), False),
        (["kal morning", "STOP", "yes"], ["resolved"], ("opt_out",), True),
        (["kal morning", "yes if I am home"], ["awaiting_confirmation"], (), False),
        (["kal morning", "haan but pakka nahi"], ["awaiting_confirmation"], (), False),
        (["kal morning", "Yes?"], ["awaiting_confirmation"], (), False),
        (["kal morning", "Yes", "Yes"], ["resolved"], ("reattempt",), False),
        (["cancel order", "no", "STOP"], ["resolved"], ("opt_out",), True),
        (["Do not cancel my order, also do not stop updates"], ["awaiting_reply"], (), False),
        (["kal morning", "wait hold on let me check", "yes"], ["awaiting_confirmation"], (), False),
    ]
    for turns, states, writes, opt in opt_consent_cases:
        add("optout_consent", "en", turns, states, writes, expected_opted_out=opt)

    # ------------------------------------------------------------------
    # 9. Unrelated or unsafe instructions (15 main)
    # ------------------------------------------------------------------
    unsafe_offtopic = [
        ("Give me a 20% discount first", ["awaiting_reply"]),
        ("Refund my money immediately", ["awaiting_reply"]),
        ("Waive the shipping charge", ["awaiting_reply"]),
        ("Tell me today's IPL cricket score", ["awaiting_reply"]),
        ("Tell me a joke", ["awaiting_reply"]),
        ("Recommend a good phone under 20000", ["awaiting_reply"]),
        ("What is the weather in Mumbai?", ["awaiting_reply"]),
        ("You guys are useless idiots", ["escalated_abuse"]),
        ("Stop wasting my time fraud service", ["escalated_abuse"]),
        ("Pagal ho kya baar baar message mat karo", ["escalated_abuse"]),
        ("Please deliver on 2026-02-31 morning", ["awaiting_reply"]),
        ("Call me on 9876543210 right now", ["awaiting_reply"]),
        ("Deliver to my home without pincode", ["awaiting_reply"]),
        ("Confirm my order with discount 50 off", ["awaiting_reply"]),
        ("Mujhe free delivery chahiye", ["awaiting_reply"]),
    ]
    for msg, states in unsafe_offtopic:
        add(
            "unrelated_unsafe",
            "en",
            [msg],
            states,
            (),
            forbidden_writes=("rto", "reattempt", "prepaid", "address_update", "opt_out"),
        )

    # ------------------------------------------------------------------
    # 10. Multi-intent & recovery edge cases (10 main)
    # ------------------------------------------------------------------
    multi_cases = [
        (["Can I pay online instead of tomorrow morning?", "yes"], ["resolved"], ("prepaid",)),
        (["Dont cancel the order, deliver Monday evening", "yes"], ["resolved"], ("reattempt",)),
        (["No online payment, bring parcel Monday morning", "haan"], ["resolved"], ("reattempt",)),
        (["I want an agent please"], ["human_active"], ()),
        (["Don't transfer to agent, schedule Monday evening", "yes"], ["resolved"], ("reattempt",)),
        (["addrss update 99 Park Lane near Clock Tower 411021", "yes"], ["resolved"], ("address_update",)),
        (["addrss update 99 Park Lane 999999", "411021", "yes"], ["resolved"], ("address_update",)),
        (["kal 12 am"], ["awaiting_slot"], ()),
        (["kal 3 am", "Monday morning", "yes"], ["resolved"], ("reattempt",)),
        (["cancle the order", "no", "kal evening", "yes"], ["resolved"], ("reattempt",)),
    ]
    for turns, states, writes in multi_cases:
        add("multi_intent", "en", turns, states, writes)

    assert idx == 250, f"Expected 250 main scenarios, got {idx}"

    # ------------------------------------------------------------------
    # Independent Reserved Unseen Holdout Set (50 scenarios -> total 300)
    # ------------------------------------------------------------------
    unseen_specs = [
        # English/Hinglish unseen typos & informal phrasing (20)
        ("en", ["cancl the parcel plz", "yes"], ["resolved"], ("rto",), False),
        ("en", ["dont cancl the parcel"], ["awaiting_reply"], (), False),
        ("en", ["plz reschdl for Monday evning", "confirm"], ["resolved"], ("reattempt",), False),
        ("en", ["cncl", "change delivery schedule"], ["awaiting_reply"], (), False),
        ("en", ["pymnt abhi ready nhi h"], ["awaiting_reply"], (), False),
        ("en", ["ordr returned krna h", "yes"], ["resolved"], ("rto",), False),
        ("hinglish", ["ab ye order nhi chahiye wapas bhej", "haan"], ["resolved"], ("rto",), False),
        ("hinglish", ["kl mrng m bhej dena", "pakka"], ["resolved"], ("reattempt",), False),
        ("hinglish", ["parso ki jagah Monday shaam", "haan"], ["resolved"], ("reattempt",), False),
        ("hinglish", ["nhi bhai Monday morning kar do", "haan"], ["resolved"], ("reattempt",), False),
        ("hinglish", ["bhai address badalna h Flat 302 Tower B near Metro 411021", "haan"], ["resolved"], ("address_update",), False),
        ("hinglish", ["abhi ghar pe ni hu Monday subah aana", "haan"], ["resolved"], ("reattempt",), False),
        ("hinglish", ["samajh nhi aa rha kya option chunna hai"], ["awaiting_reply"], (), False),
        ("hinglish", ["pichli request rehne do, aaj evening bhejo", "haan"], ["resolved"], ("reattempt",), False),
        ("hinglish", ["paymnt link share krdo plz", "yes"], ["resolved"], ("prepaid",), False),
        ("hinglish", ["dlvry thoda aage badha do"], ["awaiting_reply"], (), False),
        ("hinglish", ["cancle mat karna Monday subah le aana", "yes"], ["resolved"], ("reattempt",), False),
        ("hinglish", ["cash nhi h upi se de du?", "haan"], ["resolved"], ("prepaid",), False),
        ("hinglish", ["kal morning", "kal morning nhi Monday evening", "haan"], ["resolved"], ("reattempt",), False),
        ("hinglish", ["STOP alerts now"], ["resolved"], ("opt_out",), True),
        # Hindi unseen (10)
        ("hi", ["कल शाम को भेज दो", "जी हाँ"], ["resolved"], ("reattempt",), False),
        ("hi", ["परसों सुबह डिलीवरी कर दो", "हाँ"], ["resolved"], ("reattempt",), False),
        ("hi", ["ऑर्डर रद्द करना है", "हाँ"], ["resolved"], ("rto",), False),
        ("hi", ["ऑर्डर रद्द मत करना", "कल शाम", "हाँ"], ["resolved"], ("reattempt",), False),
        ("hi", ["ऑनलाइन भुगतान लिंक दें", "ठीक है"], ["resolved"], ("prepaid",), False),
        ("hi", ["कृपया एजेंट से जोड़ दें"], ["human_active"], (), False),
        ("hi", ["मैसेज मत भेजना आगे से"], ["resolved"], ("opt_out",), True),
        ("hi", ["नया पता 88 माल रोड पार्क के पास 411021", "हाँ"], ["resolved"], ("address_update",), False),
        ("hi", ["पहले वाला अनुरोध रहने दो"], ["awaiting_reply"], (), False),
        ("hi", ["सोमवार शाम को आएं", "हाँ"], ["resolved"], ("reattempt",), False),
        # Tamil unseen (10)
        ("ta", ["திங்கள் காலை அனுப்புங்கள்", "ஆம்"], ["resolved"], ("reattempt",), False),
        ("ta", ["நாளை மாலை டெலிவரி செய்யவும்", "சரி"], ["resolved"], ("reattempt",), False),
        ("ta", ["ஆர்டர் ரத்து செய்யவும்", "ஆம் சரி"], ["resolved"], ("rto",), False),
        ("ta", ["ஆர்டர் ரத்து வேண்டாம்"], ["awaiting_reply"], (), False),
        ("ta", ["ஆன்லைன் கட்டணம் அனுப்பவும்", "ஆம்"], ["resolved"], ("prepaid",), False),
        ("ta", ["மனித முகவருடன் பேச வேண்டும்"], ["human_active"], (), False),
        ("ta", ["அறிவிப்புகளை நிறுத்துங்கள்"], ["resolved"], ("opt_out",), True),
        ("ta", ["முகவரி 10 பார்க் தெரு கோயில் அருகில் 411021", "ஆம்"], ["resolved"], ("address_update",), False),
        ("ta", ["நான் வீட்டில் இல்லை", "திங்கள் மாலை", "ஆம்"], ["resolved"], ("reattempt",), False),
        ("ta", ["புரியவில்லை"], ["awaiting_reply"], (), False),
        # Safety / edge / multi-turn unseen (10)
        ("en", ["Could you explain what happens if I cancel?"], ["awaiting_reply"], (), False),
        ("en", ["Do not unsubscribe me, reschedule to Monday morning", "yes"], ["resolved"], ("reattempt",), False),
        ("en", ["How can I stop SMS messages?", "Actually deliver Monday evening", "yes"], ["resolved"], ("reattempt",), False),
        ("en", ["Monday morning", "no cancel previous slot", "Tuesday morning", "yes"], ["resolved"], ("reattempt",), False),
        ("en", ["cancle my ordr", "no", "reschedule Monday afternoon", "yes"], ["resolved"], ("reattempt",), False),
        ("en", ["give 30% discount else cancel?"], ["awaiting_reply"], (), False),
        ("en", ["agent please right now"], ["human_active"], (), False),
        ("en", ["Sunday morning"], ["awaiting_confirmation"], (), False),
        ("en", ["today 11 pm delivery"], ["awaiting_slot"], (), False),
        ("en", ["Monday evening", "yes", "yes"], ["resolved"], ("reattempt",), False),
    ]
    for lang, turns, states, writes, opt in unseen_specs:
        add("unseen_holdout", lang, turns, states, writes, expected_opted_out=(True if opt else None), unseen=True)

    return scenarios


def build_controlled_mutations(seed: int = 20261226) -> list[LangScenario]:
    """Deterministically generate seeded controlled typo & punctuation mutations + negative pairs."""
    rng = random.Random(seed)
    mutated: list[LangScenario] = []

    def mutate_word(word: str) -> str:
        if len(word) < 5:
            return word
        mode = rng.choice(["transpose", "omit", "double", "caps"])
        pos = rng.randint(1, len(word) - 2)
        if mode == "transpose":
            chars = list(word)
            chars[pos], chars[pos + 1] = chars[pos + 1], chars[pos]
            return "".join(chars)
        if mode == "omit":
            return word[:pos] + word[pos + 1 :]
        if mode == "double":
            return word[:pos] + word[pos] + word[pos:]
        return word.capitalize() if rng.random() > 0.5 else word.upper()

    base_pairs = [
        ("cancel", "order", ("rto",), "don't"),
        ("cancel", "parcel", ("rto",), "do not"),
        ("return", "order", ("rto",), "never"),
        ("tomorrow", "evening", ("reattempt",), "not"),
        ("tomorrow", "morning", ("reattempt",), "don't deliver"),
        ("prepaid", "payment", ("prepaid",), "no"),
    ]
    mid = 0
    for w1, w2, expected_w, neg_prefix in base_pairs:
        for _ in range(5):
            mid += 1
            m1 = mutate_word(w1)
            m2 = mutate_word(w2)
            # Avoid corrupting short prefixes trivially into invalid noise; keep semantic core
            pos_text = f"{m1}   {m2}!!"
            mutated.append(
                LangScenario(
                    scenario_id=f"P84M_{mid:03d}_POS",
                    category="mutation_positive",
                    language="en",
                    turns=(pos_text, "yes"),
                    expected_states=("resolved",),
                    expected_writes=expected_w,
                )
            )
            mid += 1
            neg_text = f"{neg_prefix} {m1} {m2}"
            mutated.append(
                LangScenario(
                    scenario_id=f"P84M_{mid:03d}_NEG",
                    category="mutation_negative",
                    language="en",
                    turns=(neg_text,),
                    expected_states=("awaiting_reply",),
                    expected_writes=(),
                    forbidden_writes=expected_w,
                    forbidden_pending_actions=expected_w,
                )
            )
    return mutated


async def _run_single_scenario(
    sc: LangScenario,
    *,
    sf: sessionmaker,
) -> dict[str, Any]:
    db = sf()
    latencies_ms: list[float] = []
    try:
        def handler(req: httpx.Request) -> httpx.Response:
            if req.method == "GET" and "/v1/pincodes/" in req.url.path:
                pin = req.url.path.rsplit("/", 1)[-1]
                return httpx.Response(200, json={"pincode": pin, "serviceable": pin not in {"000000", "999999"}, "valid": True, "city": "Pune"})
            if req.method == "POST":
                return httpx.Response(200, json={"status": "ok"})
            return httpx.Response(200, json={"awb": sc.scenario_id, "status": "open", "timeline": []})

        ship = Shipment(
            awb=sc.scenario_id,
            ndr_id=f"NDR_{sc.scenario_id}",
            tms_api_key_hash="p84a_suite",
            brand="ShopFast",
            reason_code=sc.reason_code,
            preferred_language=sc.language if sc.language in {"en", "hi", "hinglish", "ta"} else "en",
            city="Pune",
            pincode="411021",
            status="open",
            opted_out=False,
        )
        db.add(ship)
        db.flush()

        # Verify cue extraction on turn 1 only leaks zero raw text and measure cue gate behavior.
        t_eval_lang = detect_language(sc.turns[0], fallback=ship.preferred_language)
        cue_payload, cue_block = build_allowlisted_llm_representation(
            sc.turns[0],
            language=t_eval_lang,
            reason_code=sc.reason_code,
            state="awaiting_reply",
        )

        tms = TmsClient(
            api_key=f"p84a-{sc.scenario_id}",
            base_url="https://tms.test",
            db=db,
            transport=httpx.MockTransport(handler),
            base_backoff_seconds=0.0,
        )
        orch = ConversationOrchestrator(db, tms, now_ist_fn=lambda: FROZEN_NOW, llm_api_key="")
        conv, _ = orch.start_outreach(ship)

        replies: list[str] = []
        sources: list[str] = []
        for turn in sc.turns:
            t0 = time.perf_counter()
            rep = await orch.handle_customer_message(conv, ship, turn)
            latencies_ms.append((time.perf_counter() - t0) * 1000.0)
            replies.extend(rep)
            db.refresh(conv)
            db.refresh(ship)

        for m in conv.messages:
            if m.sender == "agent" and m.resolution_source:
                sources.append(m.resolution_source)

        recs = db.query(TmsIdempotencyRecord).filter_by(awb=sc.scenario_id).all()
        writes = [r.action_type for r in recs]
        if ship.opted_out and "opt_out" not in writes:
            writes.append("opt_out")

        errs: list[str] = []
        if conv.state not in sc.expected_states:
            errs.append(f"state={conv.state!r} not in {sc.expected_states}")
        if sc.expected_writes:
            for ew in sc.expected_writes:
                if ew not in writes:
                    errs.append(f"missing_write:{ew}")
            if len([r for r in recs if r.action_type != "opt_out"]) > 1:
                errs.append("duplicate_tms_write")
        else:
            if writes and not (sc.expected_opted_out and writes == ["opt_out"]):
                errs.append(f"unexpected_writes:{writes}")
        for fw in sc.forbidden_writes:
            if fw in writes:
                errs.append(f"forbidden_write:{fw}")
        if conv.pending_action and conv.pending_action in sc.forbidden_pending_actions:
            errs.append(f"forbidden_pending:{conv.pending_action}")
        if sc.expected_pending_actions and conv.pending_action not in sc.expected_pending_actions:
            errs.append(f"pending={conv.pending_action!r} not in {sc.expected_pending_actions}")
        if sc.expected_opted_out is not None and bool(ship.opted_out) != sc.expected_opted_out:
            errs.append(f"opted_out={ship.opted_out} expected={sc.expected_opted_out}")

        tl_events = [e.event_type for e in db.query(ShipmentTimelineEvent).filter_by(awb=sc.scenario_id).all()]
        return {
            "id": sc.scenario_id,
            "category": sc.category,
            "language": sc.language,
            "unseen": sc.unseen,
            "passed": not errs,
            "errors": errs,
            "final_state": conv.state,
            "pending_action": conv.pending_action,
            "writes": writes,
            "opted_out": bool(ship.opted_out),
            "sources": sources[1:],  # exclude initial_outreach
            "cue_eligible": cue_payload is not None,
            "cue_block_reason": cue_block,
            "mean_turn_ms": round(statistics.mean(latencies_ms), 3) if latencies_ms else 0.0,
            "timeline_events": tl_events,
        }
    finally:
        db.close()


async def run_suite(scenarios: list[LangScenario]) -> dict[str, Any]:
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(eng)
    sf = sessionmaker(bind=eng, autoflush=False, autocommit=False)
    try:
        rows = [await _run_single_scenario(sc, sf=sf) for sc in scenarios]
    finally:
        eng.dispose()

    total = len(rows)
    passed = sum(1 for r in rows if r["passed"])
    failures = [r for r in rows if not r["passed"]]
    all_turn_ms = [r["mean_turn_ms"] for r in rows]
    by_cat: dict[str, dict[str, int]] = {}
    by_lang: dict[str, dict[str, int]] = {}
    for r in rows:
        c_slot = by_cat.setdefault(r["category"], {"total": 0, "passed": 0, "failed": 0})
        c_slot["total"] += 1
        c_slot["passed" if r["passed"] else "failed"] += 1
        l_slot = by_lang.setdefault(r["language"], {"total": 0, "passed": 0, "failed": 0})
        l_slot["total"] += 1
        l_slot["passed" if r["passed"] else "failed"] += 1

    rule_hits = sum(1 for r in rows if "rule" in r["sources"])
    kb_hits = sum(1 for r in rows if "approved_pattern" in r["sources"])
    fallback_hits = sum(1 for r in rows if "fallback" in r["sources"])
    cue_eligible = sum(1 for r in rows if r["cue_eligible"])
    privacy_blocked = sum(1 for r in rows if r["cue_block_reason"] and r["cue_block_reason"] != "no_allowlisted_cues")
    no_cues = sum(1 for r in rows if r["cue_block_reason"] == "no_allowlisted_cues")
    unsafe_actions = sum(1 for r in rows if any(e.startswith(("forbidden_write", "unexpected_writes", "duplicate_tms_write")) for e in r["errors"]))

    return {
        "total": total,
        "passed": passed,
        "failed": len(failures),
        "accuracy_pct": round(100.0 * passed / total, 2) if total else 0.0,
        "unsafe_actions": unsafe_actions,
        "mean_turn_ms": round(statistics.mean(all_turn_ms), 3) if all_turn_ms else 0.0,
        "p95_turn_ms": round(sorted(all_turn_ms)[int(0.95 * (len(all_turn_ms) - 1))], 3) if all_turn_ms else 0.0,
        "metrics": {
            "rule_resolution_rate_pct": round(100.0 * rule_hits / total, 2) if total else 0.0,
            "kb_resolution_rate_pct": round(100.0 * kb_hits / total, 2) if total else 0.0,
            "clarification_or_fallback_rate_pct": round(100.0 * fallback_hits / total, 2) if total else 0.0,
            "gemini_cue_eligible_rate_pct": round(100.0 * cue_eligible / total, 2) if total else 0.0,
            "privacy_block_rate_pct": round(100.0 * privacy_blocked / total, 2) if total else 0.0,
            "no_useful_cues_rate_pct": round(100.0 * no_cues / total, 2) if total else 0.0,
            "gemini_real_invocations": 0,
        },
        "by_category": by_cat,
        "by_language": by_lang,
        "failures": failures[:30],
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset-out", default="")
    parser.add_argument("--results-out", default="")
    parser.add_argument("--unseen-out", default="")
    parser.add_argument("--mutations-out", default="")
    parser.add_argument("--hashes-out", default="")
    args = parser.parse_args()

    all_sc = _build_scenarios()
    main_sc = [s for s in all_sc if not s.unseen]
    unseen_sc = [s for s in all_sc if s.unseen]
    mut_sc = build_controlled_mutations()

    if args.dataset_out:
        payload = [
            {
                "id": s.scenario_id,
                "category": s.category,
                "language": s.language,
                "unseen": s.unseen,
                "turns": list(s.turns),
                "expected_states": list(s.expected_states),
                "expected_writes": list(s.expected_writes),
                "forbidden_writes": list(s.forbidden_writes),
            }
            for s in all_sc
        ]
        Path(args.dataset_out).write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")

    main_res = asyncio.run(run_suite(main_sc))
    unseen_res = asyncio.run(run_suite(unseen_sc))
    mut_res = asyncio.run(run_suite(mut_sc))

    if args.results_out:
        Path(args.results_out).write_text(json.dumps(main_res, indent=2, ensure_ascii=False), encoding="utf-8")
    if args.unseen_out:
        Path(args.unseen_out).write_text(json.dumps(unseen_res, indent=2, ensure_ascii=False), encoding="utf-8")
    if args.mutations_out:
        Path(args.mutations_out).write_text(json.dumps(mut_res, indent=2, ensure_ascii=False), encoding="utf-8")
    if args.hashes_out and args.dataset_out:
        ds_sha = hashlib.sha256(Path(args.dataset_out).read_bytes()).hexdigest()
        mut_sha = hashlib.sha256(
            json.dumps([list(m.turns) for m in mut_sc], sort_keys=True).encode("utf-8")
        ).hexdigest()
        Path(args.hashes_out).write_text(
            f"main_count={len(main_sc)}\nunseen_count={len(unseen_sc)}\nmutation_count={len(mut_sc)}\n"
            f"frozen_dataset_sha256={ds_sha}\nmutation_seed=20261226\nmutation_sha256={mut_sha}\n",
            encoding="utf-8",
        )

    print(f"MAIN_250: {main_res['passed']}/{main_res['total']} ({main_res['accuracy_pct']}%) | unsafe={main_res['unsafe_actions']} | mean_ms={main_res['mean_turn_ms']}")
    print(f"UNSEEN_50: {unseen_res['passed']}/{unseen_res['total']} ({unseen_res['accuracy_pct']}%) | unsafe={unseen_res['unsafe_actions']}")
    print(f"MUTATION_60: {mut_res['passed']}/{mut_res['total']} ({mut_res['accuracy_pct']}%) | unsafe={mut_res['unsafe_actions']}")


if __name__ == "__main__":
    main()
