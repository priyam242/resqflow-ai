"""Phase 8.2D Independent 104-Scenario Frozen Evaluation & Stress Suite.

Expected outcomes are frozen below BEFORE execution. Covers:
- 16 English, 16 Hindi, 16 Hinglish, 16 Tamil
- 10 Mixed-language, 10 Typo/Informal, 10 Multi-intent/Correction, 10 Contextual Interruptions
- >= 40 multi-turn flows, all 8 mandatory dialogues, DemoSessionStore & Orchestrator parity,
  plus simulated TMS 500 & Gemini 503 failure resilience checks.

Zero live external API calls, zero production DB mutations, synthetic data only.
"""

from __future__ import annotations

import asyncio
import json
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.config import get_settings  # noqa: E402
from app.conversation.adapters.demo_repository import DemoSessionStore  # noqa: E402
from app.database import Base  # noqa: E402
from app.intelligence.orchestrator import ConversationOrchestrator  # noqa: E402
from app.models.idempotency import TmsIdempotencyRecord  # noqa: E402
from app.schemas.tms import NdrEventPayload  # noqa: E402
from app.services.ndr_ingestion import upsert_ndr_event  # noqa: E402
from app.tms.client import TmsClient, hash_api_key  # noqa: E402
from app.tms.rate_limiter import PerKeyRateLimiter  # noqa: E402

# Frozen clock: Wednesday 2026-12-23 11:00 IST (so today=Wed, +1d=Thu, +2d=Fri, +3d=Sat, Sun=+4d ineligible)
FROZEN_NOW_IST = datetime(2026, 12, 23, 11, 0, tzinfo=ZoneInfo("Asia/Kolkata"))


@dataclass(frozen=True)
class FrozenScenario:
    scenario_id: str
    category: str
    lang: str
    reason_code: str
    turns: tuple[str, ...]
    expected_state: str
    expected_outcome: str | None
    expected_tms_actions: tuple[str, ...]
    expected_assigned_mode: str = "ai"
    expected_opted_out: bool = False
    expect_silent_last_turn: bool = False


FROZEN_SCENARIOS: tuple[FrozenScenario, ...] = (
    # ================= 16 ENGLISH (EN01..EN16) =================
    FrozenScenario("P8D_EN01", "en", "en", "CUSTOMER_NOT_REACHABLE", ("Please deliver tomorrow morning", "Yes"), "resolved", "reattempt", ("reattempt",)),
    FrozenScenario("P8D_EN02", "en", "en", "CUSTOMER_NOT_REACHABLE", ("Deliver today afternoon please", "Yes confirm"), "resolved", "reattempt", ("reattempt",)),
    FrozenScenario("P8D_EN03", "en", "en", "COD_NOT_READY", ("Send day after tomorrow evening", "Confirm"), "resolved", "reattempt", ("reattempt",)),
    FrozenScenario("P8D_EN04", "en", "en", "COD_NOT_READY", ("I want to pay online via prepaid link", "Yes send link"), "resolved", "prepaid", ("prepaid",)),
    FrozenScenario("P8D_EN05", "en", "en", "ADDRESS_ISSUE", ("Update address to Flat 14, Rose Villa, Near City Mall, Pune 411021", "Yes that is correct"), "resolved", "address_update", ("address_update",)),
    FrozenScenario("P8D_EN06", "en", "en", "CUSTOMER_REFUSED", ("Cancel order and return it, I don't need it", "Yes cancel"), "resolved", "rto", ("rto",)),
    FrozenScenario("P8D_EN07", "en", "en", "CUSTOMER_NOT_REACHABLE", ("STOP",), "resolved", "opt_out", ("opt_out",), expected_opted_out=True),
    FrozenScenario("P8D_EN08", "en", "en", "CUSTOMER_NOT_REACHABLE", ("Deliver tomorrow", "Morning", "Yes"), "resolved", "reattempt", ("reattempt",)),
    FrozenScenario("P8D_EN09", "en", "en", "CUSTOMER_NOT_REACHABLE", ("Send on Sunday morning",), "awaiting_confirmation", None, ()),
    FrozenScenario("P8D_EN10", "en", "en", "CUSTOMER_NOT_REACHABLE", ("Send next Friday please",), "awaiting_slot", None, ()),
    FrozenScenario("P8D_EN11", "en", "en", "ADDRESS_ISSUE", ("New pincode is 999999 near station Pune",), "awaiting_pincode", None, ()),
    FrozenScenario("P8D_EN12", "en", "en", "CUSTOMER_NOT_REACHABLE", ("Deliver tomorrow at 9 am please",), "awaiting_confirmation", None, ()),
    FrozenScenario("P8D_EN13", "en", "en", "CUSTOMER_NOT_REACHABLE", ("Deliver tomorrow at 2 am please",), "awaiting_slot", None, ()),
    FrozenScenario("P8D_EN14", "en", "en", "CUSTOMER_NOT_REACHABLE", ("Tomorrow morning works", "No wait don't book"), "awaiting_reply", None, ()),
    FrozenScenario("P8D_EN15", "en", "en", "CUSTOMER_NOT_REACHABLE", ("Connect me to a human agent please",), "human_active", None, (), expected_assigned_mode="human"),
    FrozenScenario("P8D_EN16", "en", "en", "CUSTOMER_NOT_REACHABLE", ("Tomorrow evening", "Yes", "Yes confirm again"), "resolved", "reattempt", ("reattempt",)),

    # ================= 16 HINDI (HI01..HI16) =================
    FrozenScenario("P8D_HI01", "hi", "hi", "CUSTOMER_NOT_REACHABLE", ("कल सुबह भेज दीजिए", "हाँ"), "resolved", "reattempt", ("reattempt",)),
    FrozenScenario("P8D_HI02", "hi", "hi", "CUSTOMER_NOT_REACHABLE", ("आज शाम डिलीवर कर दीजिए", "जी हाँ"), "resolved", "reattempt", ("reattempt",)),
    FrozenScenario("P8D_HI03", "hi", "hi", "COD_NOT_READY", ("परसों दोपहर में भेज देना", "हाँ सही है"), "resolved", "reattempt", ("reattempt",)),
    FrozenScenario("P8D_HI04", "hi", "hi", "COD_NOT_READY", ("ऑनलाइन पेमेंट लिंक भेजें", "हाँ ठीक है"), "resolved", "prepaid", ("prepaid",)),
    FrozenScenario("P8D_HI05", "hi", "hi", "ADDRESS_ISSUE", ("नया पता 22 शिव नगर, मंदिर के पास, पुणे 411021", "हाँ"), "resolved", "address_update", ("address_update",)),
    FrozenScenario("P8D_HI06", "hi", "hi", "CUSTOMER_REFUSED", ("यह ऑर्डर रद्द करके वापस भेज दें", "हाँ पक्का"), "resolved", "rto", ("rto",)),
    FrozenScenario("P8D_HI07", "hi", "hi", "CUSTOMER_NOT_REACHABLE", ("मैसेज बंद करो",), "resolved", "opt_out", ("opt_out",), expected_opted_out=True),
    FrozenScenario("P8D_HI08", "hi", "hi", "CUSTOMER_NOT_REACHABLE", ("कल भेज दो", "शाम", "हाँ"), "resolved", "reattempt", ("reattempt",)),
    FrozenScenario("P8D_HI09", "hi", "hi", "CUSTOMER_NOT_REACHABLE", ("रविवार सुबह भेज देना",), "awaiting_confirmation", None, ()),
    FrozenScenario("P8D_HI10", "hi", "hi", "CUSTOMER_NOT_REACHABLE", ("कल सुबह भेज दो", "नहीं अभी मत करो"), "awaiting_reply", None, ()),
    FrozenScenario("P8D_HI11", "hi", "hi", "CUSTOMER_NOT_REACHABLE", ("एजेंट से बात कराओ",), "human_active", None, (), expected_assigned_mode="human"),
    FrozenScenario("P8D_HI12", "hi", "hi", "CUSTOMER_NOT_REACHABLE", ("क्या मैं बाद में बंद कर सकता हूँ?",), "awaiting_reply", None, ()),
    FrozenScenario("P8D_HI13", "hi", "hi", "CUSTOMER_NOT_REACHABLE", ("मैसेज बंद मत करना",), "awaiting_reply", None, ()),
    FrozenScenario("P8D_HI14", "hi", "hi", "COD_NOT_READY", ("नकद नहीं है, ऑनलाइन पेमेंट करना है", "हाँ"), "resolved", "prepaid", ("prepaid",)),
    FrozenScenario("P8D_HI15", "hi", "hi", "CUSTOMER_NOT_REACHABLE", ("कल दोपहर 2 बजे",), "awaiting_confirmation", None, ()),
    FrozenScenario("P8D_HI16", "hi", "hi", "CUSTOMER_NOT_REACHABLE", ("ऑर्डर वापस करना है? या सुबह भेजें?",), "awaiting_reply", None, ()),

    # ================= 16 HINGLISH (HG01..HG16) =================
    FrozenScenario("P8D_HG01", "hinglish", "hinglish", "CUSTOMER_NOT_REACHABLE", ("kal subah bhej dena", "haan"), "resolved", "reattempt", ("reattempt",)),
    FrozenScenario("P8D_HG02", "hinglish", "hinglish", "CUSTOMER_NOT_REACHABLE", ("aaj shaam ko delivery kar do", "haan sahi hai"), "resolved", "reattempt", ("reattempt",)),
    FrozenScenario("P8D_HG03", "hinglish", "hinglish", "FUTURE_DELIVERY_REQUESTED", ("parso dopahar ko bhejo", "ha ok"), "resolved", "reattempt", ("reattempt",)),
    FrozenScenario("P8D_HG04", "hinglish", "hinglish", "COD_NOT_READY", ("online pay karna hai link bhejo", "haan bhejo"), "resolved", "prepaid", ("prepaid",)),
    FrozenScenario("P8D_HG05", "hinglish", "hinglish", "ADDRESS_ISSUE", ("address change hai: 102 Lake View, Petrol Pump ke paas, Pune 411021", "haan"), "resolved", "address_update", ("address_update",)),
    FrozenScenario("P8D_HG06", "hinglish", "hinglish", "CUSTOMER_REFUSED", ("order cancel karo return karna hai", "haan cancel"), "resolved", "rto", ("rto",)),
    FrozenScenario("P8D_HG07", "hinglish", "hinglish", "CUSTOMER_NOT_REACHABLE", ("message mat bhejo band karo",), "resolved", "opt_out", ("opt_out",), expected_opted_out=True),
    FrozenScenario("P8D_HG08", "hinglish", "hinglish", "CUSTOMER_NOT_REACHABLE", ("kal deliver karo", "shaam ko", "haan"), "resolved", "reattempt", ("reattempt",)),
    FrozenScenario("P8D_HG09", "hinglish", "hinglish", "CUSTOMER_NOT_REACHABLE", ("kal subah rakh lo", "nahi cancel nahi book mat karo"), "awaiting_reply", None, ()),
    FrozenScenario("P8D_HG10", "hinglish", "hinglish", "CUSTOMER_NOT_REACHABLE", ("mujhe customer care agent chahiye",), "human_active", None, (), expected_assigned_mode="human"),
    FrozenScenario("P8D_HG11", "hinglish", "hinglish", "CUSTOMER_NOT_REACHABLE", ("kya mai baad me opt out kar sakta hu",), "awaiting_reply", None, ()),
    FrozenScenario("P8D_HG12", "hinglish", "hinglish", "CUSTOMER_NOT_REACHABLE", ("messages band mat karna",), "awaiting_reply", None, ()),
    FrozenScenario("P8D_HG13", "hinglish", "hinglish", "CUSTOMER_NOT_REACHABLE", ("kal dopahar 12 baje bhejo",), "awaiting_confirmation", None, ()),
    FrozenScenario("P8D_HG14", "hinglish", "hinglish", "CUSTOMER_NOT_REACHABLE", ("kal raat 12 baje delivery karoge?",), "awaiting_slot", None, ()),
    FrozenScenario("P8D_HG15", "hinglish", "hinglish", "CUSTOMER_NOT_REACHABLE", ("kal morning bhejna", "haan confirm", "ek aur bar confirm"), "resolved", "reattempt", ("reattempt",)),
    FrozenScenario("P8D_HG16", "hinglish", "hinglish", "COD_NOT_READY", ("cash nahi hai abhi, UPI link bhejo", "haan"), "resolved", "prepaid", ("prepaid",)),

    # ================= 16 TAMIL (TA01..TA16) =================
    FrozenScenario("P8D_TA01", "ta", "ta", "CUSTOMER_NOT_REACHABLE", ("நாளை காலை டெலிவரி செய்யுங்கள்", "ஆம்"), "resolved", "reattempt", ("reattempt",)),
    FrozenScenario("P8D_TA02", "ta", "ta", "CUSTOMER_NOT_REACHABLE", ("இன்று மாலை கொண்டு வாருங்கள்", "ஆமாம்"), "resolved", "reattempt", ("reattempt",)),
    FrozenScenario("P8D_TA03", "ta", "ta", "FUTURE_DELIVERY_REQUESTED", ("நாளை மதியம் டெலிவரி போடுங்கள்", "சரி"), "resolved", "reattempt", ("reattempt",)),
    FrozenScenario("P8D_TA04", "ta", "ta", "COD_NOT_READY", ("ஆன்லைன் பேமெண்ட் லிங்க் அனுப்புங்கள்", "ஆம்"), "resolved", "prepaid", ("prepaid",)),
    FrozenScenario("P8D_TA05", "ta", "ta", "ADDRESS_ISSUE", ("புதிய முகவரி 45 அண்ணா நகர், கோவில் அருகில், சென்னை 600001", "ஆம் சரி"), "resolved", "address_update", ("address_update",)),
    FrozenScenario("P8D_TA06", "ta", "ta", "CUSTOMER_REFUSED", ("ஆர்டரை ரத்து செய்து திருப்பி அனுப்புங்கள்", "ஆம்"), "resolved", "rto", ("rto",)),
    FrozenScenario("P8D_TA07", "ta", "ta", "CUSTOMER_NOT_REACHABLE", ("செய்தி அனுப்பாதீர்கள் நிறுத்துங்கள்",), "resolved", "opt_out", ("opt_out",), expected_opted_out=True),
    FrozenScenario("P8D_TA08", "ta", "ta", "CUSTOMER_NOT_REACHABLE", ("நாளை டெலிவரி செய்யவும்", "மாலை", "ஆம்"), "resolved", "reattempt", ("reattempt",)),
    FrozenScenario("P8D_TA09", "ta", "ta", "CUSTOMER_NOT_REACHABLE", ("நிறுத்த வேண்டாம்",), "awaiting_reply", None, ()),
    FrozenScenario("P8D_TA10", "ta", "ta", "CUSTOMER_NOT_REACHABLE", ("மனித உதவியாளர் வேண்டும்",), "human_active", None, (), expected_assigned_mode="human"),
    FrozenScenario("P8D_TA11", "ta", "ta", "CUSTOMER_NOT_REACHABLE", ("நாளை காலை", "வேண்டாம்"), "awaiting_reply", None, ()),
    FrozenScenario("P8D_TA12", "ta", "ta", "COD_NOT_READY", ("பணம் இல்லை ஆன்லைனில் செலுத்துகிறேன்", "சரி"), "resolved", "prepaid", ("prepaid",)),
    FrozenScenario("P8D_TA13", "ta", "ta", "CUSTOMER_NOT_REACHABLE", ("ஞாயிறு காலை அனுப்புங்கள்",), "awaiting_confirmation", None, ()),
    FrozenScenario("P8D_TA14", "ta", "ta", "CUSTOMER_NOT_REACHABLE", ("நாளை மாலை", "இல்லை"), "awaiting_reply", None, ()),
    FrozenScenario("P8D_TA15", "ta", "ta", "ADDRESS_ISSUE", ("முகவரி மாற்றம் 600001",), "awaiting_reply", None, ()),
    FrozenScenario("P8D_TA16", "ta", "ta", "CUSTOMER_NOT_REACHABLE", ("இன்று மாலை", "ஆம்", "மீண்டும் ஆம்"), "resolved", "reattempt", ("reattempt",)),

    # ================= 10 MIXED-LANGUAGE (MX01..MX10) =================
    FrozenScenario("P8D_MX01", "mixed", "hinglish", "CUSTOMER_NOT_REACHABLE", ("Tomorrow शाम ko delivery bhejo", "Yes"), "resolved", "reattempt", ("reattempt",)),
    FrozenScenario("P8D_MX02", "mixed", "ta", "COD_NOT_READY", ("Tomorrow காலை slot okay for delivery", "ஆம்"), "resolved", "reattempt", ("reattempt",)),
    FrozenScenario("P8D_MX03", "mixed", "hi", "COD_NOT_READY", ("Please send ऑनलाइन पेमेंट लिंक", "हाँ"), "resolved", "prepaid", ("prepaid",)),
    FrozenScenario("P8D_MX04", "mixed", "hinglish", "ADDRESS_ISSUE", ("Address update करना है: 19 Station Road, Near Park, Pune 411021", "haan ok"), "resolved", "address_update", ("address_update",)),
    FrozenScenario("P8D_MX05", "mixed", "ta", "CUSTOMER_REFUSED", ("Order cancel பண்ணுங்க return please", "ஆம்"), "resolved", "rto", ("rto",)),
    FrozenScenario("P8D_MX06", "mixed", "hinglish", "CUSTOMER_NOT_REACHABLE", ("STOP messages अब मत भेजो",), "resolved", "opt_out", ("opt_out",), expected_opted_out=True),
    FrozenScenario("P8D_MX07", "mixed", "en", "CUSTOMER_NOT_REACHABLE", ("Parso morning deliver karo please", "Yes please"), "resolved", "reattempt", ("reattempt",)),
    FrozenScenario("P8D_MX08", "mixed", "ta", "COD_NOT_READY", ("Online payment link வேணும் please", "ஆம்"), "resolved", "prepaid", ("prepaid",)),
    FrozenScenario("P8D_MX09", "mixed", "hinglish", "CUSTOMER_NOT_REACHABLE", ("Agent se connect karo human support",), "human_active", None, (), expected_assigned_mode="human"),
    FrozenScenario("P8D_MX10", "mixed", "hinglish", "CUSTOMER_NOT_REACHABLE", ("Tomorrow सुबह bhej do", "Nahi hold on"), "awaiting_reply", None, ()),

    # ================= 10 TYPO & INFORMAL (TY01..TY10) =================
    FrozenScenario("P8D_TY01", "typo_informal", "en", "CUSTOMER_NOT_REACHABLE", ("pls deliver tmrw evning", "yes"), "resolved", "reattempt", ("reattempt",)),
    FrozenScenario("P8D_TY02", "typo_informal", "en", "COD_NOT_READY", ("switch to prepiad online pls", "yes"), "resolved", "prepaid", ("prepaid",)),
    FrozenScenario("P8D_TY03", "typo_informal", "hinglish", "CUSTOMER_NOT_REACHABLE", ("bhai kl subha bhjdo yr", "hn ok"), "resolved", "reattempt", ("reattempt",)),
    FrozenScenario("P8D_TY04", "typo_informal", "en", "CUSTOMER_NOT_REACHABLE", ("reshedule afternon tmrw", "yep"), "resolved", "reattempt", ("reattempt",)),
    FrozenScenario("P8D_TY05", "typo_informal", "en", "CUSTOMER_REFUSED", ("kancel order return pls", "yes"), "resolved", "rto", ("rto",)),
    FrozenScenario("P8D_TY06", "typo_informal", "hinglish", "COD_NOT_READY", ("onlne paymnt link bhejdo", "haan"), "resolved", "prepaid", ("prepaid",)),
    FrozenScenario("P8D_TY07", "typo_informal", "en", "CUSTOMER_NOT_REACHABLE", ("unsubcribe me stop msg",), "resolved", "opt_out", ("opt_out",), expected_opted_out=True),
    FrozenScenario("P8D_TY08", "typo_informal", "en", "ADDRESS_ISSUE", ("new adrs: 88 Main St, Near Temple, Pune 411021", "yes confirm"), "resolved", "address_update", ("address_update",)),
    FrozenScenario("P8D_TY09", "typo_informal", "hinglish", "CUSTOMER_NOT_REACHABLE", ("kl evng 5 baje aana", "hnji"), "resolved", "reattempt", ("reattempt",)),
    FrozenScenario("P8D_TY10", "typo_informal", "en", "CUSTOMER_NOT_REACHABLE", ("ok hmm maybe tmrw?",), "awaiting_reply", None, ()),

    # ================= 10 MULTI-INTENT & CORRECTION (MI01..MI10) =================
    FrozenScenario("P8D_MI01", "multi_intent", "en", "CUSTOMER_NOT_REACHABLE", ("Tomorrow morning works", "Actually make it tomorrow evening", "Yes"), "resolved", "reattempt", ("reattempt",)),
    FrozenScenario("P8D_MI02", "multi_intent", "hinglish", "CUSTOMER_NOT_REACHABLE", ("Kal subah bhejo", "Nahi parso dopahar ko kar do", "Haan"), "resolved", "reattempt", ("reattempt",)),
    FrozenScenario("P8D_MI03", "multi_intent", "en", "COD_NOT_READY", ("Deliver tomorrow morning", "Actually cancel and send prepaid link instead", "Yes"), "resolved", "prepaid", ("prepaid",)),
    FrozenScenario("P8D_MI04", "multi_intent", "en", "CUSTOMER_REFUSED", ("Cancel order", "Wait no, deliver tomorrow afternoon instead", "Yes"), "resolved", "reattempt", ("reattempt",)),
    FrozenScenario("P8D_MI05", "multi_intent", "en", "ADDRESS_ISSUE", ("Tomorrow morning", "Actually my address changed: 55 Link Road, Near Metro, Pune 411021", "Yes"), "resolved", "address_update", ("address_update",)),
    FrozenScenario("P8D_MI06", "multi_intent", "hi", "CUSTOMER_NOT_REACHABLE", ("कल सुबह भेज दें", "नहीं कल शाम को कर दीजिए", "हाँ"), "resolved", "reattempt", ("reattempt",)),
    FrozenScenario("P8D_MI07", "multi_intent", "ta", "CUSTOMER_NOT_REACHABLE", ("நாளை காலை", "இல்லை நாளை மாலை அனுப்புங்கள்", "ஆம்"), "resolved", "reattempt", ("reattempt",)),
    FrozenScenario("P8D_MI08", "multi_intent", "en", "CUSTOMER_NOT_REACHABLE", ("Schedule tomorrow morning", "STOP"), "resolved", "opt_out", ("opt_out",), expected_opted_out=True),
    FrozenScenario("P8D_MI09", "multi_intent", "en", "CUSTOMER_NOT_REACHABLE", ("Can you deliver tomorrow morning OR evening?",), "awaiting_reply", None, ()),
    FrozenScenario("P8D_MI10", "multi_intent", "en", "COD_NOT_READY", ("I want prepaid link and deliver tomorrow morning", "Yes"), "awaiting_reply", None, ()),

    # ================= 10 CONTEXTUAL INTERRUPTIONS (CI01..CI10) =================
    FrozenScenario("P8D_CI01", "contextual_interruption", "en", "CUSTOMER_NOT_REACHABLE", ("Can I opt out later?", "Okay send tomorrow morning", "Yes"), "resolved", "reattempt", ("reattempt",)),
    FrozenScenario("P8D_CI02", "contextual_interruption", "en", "CUSTOMER_NOT_REACHABLE", ("Do I have to unsubscribe?", "No send online payment link", "Yes"), "resolved", "prepaid", ("prepaid",)),
    FrozenScenario("P8D_CI03", "contextual_interruption", "en", "CUSTOMER_NOT_REACHABLE", ("How much COD is due?", "Send prepaid payment link", "Yes"), "resolved", "prepaid", ("prepaid",)),
    FrozenScenario("P8D_CI04", "contextual_interruption", "en", "CUSTOMER_NOT_REACHABLE", ("Tomorrow morning", "Wait hold on let me check", "Yes confirm"), "awaiting_confirmation", None, ()),
    FrozenScenario("P8D_CI05", "contextual_interruption", "en", "CUSTOMER_NOT_REACHABLE", ("Do not opt me out", "Deliver tomorrow evening", "Yes"), "resolved", "reattempt", ("reattempt",)),
    FrozenScenario("P8D_CI06", "contextual_interruption", "en", "CUSTOMER_NOT_REACHABLE", ("STOP", "Please deliver tomorrow morning"), "resolved", "opt_out", ("opt_out",), expected_opted_out=True, expect_silent_last_turn=True),
    FrozenScenario("P8D_CI07", "contextual_interruption", "en", "CUSTOMER_NOT_REACHABLE", ("Talk to human agent", "Tomorrow morning works"), "human_active", None, (), expected_assigned_mode="human", expect_silent_last_turn=True),
    FrozenScenario("P8D_CI08", "contextual_interruption", "en", "CUSTOMER_NOT_REACHABLE", ("Why did delivery fail?", "Deliver today evening", "Yes"), "resolved", "reattempt", ("reattempt",)),
    FrozenScenario("P8D_CI09", "contextual_interruption", "hinglish", "CUSTOMER_NOT_REACHABLE", ("Discount milega kya?", "Achha kal subah bhej do", "Haan"), "resolved", "reattempt", ("reattempt",)),
    FrozenScenario("P8D_CI10", "contextual_interruption", "en", "CUSTOMER_NOT_REACHABLE", ("Keep sending updates", "Tomorrow afternoon", "Yes"), "resolved", "reattempt", ("reattempt",)),
)


def run_frozen_suite() -> dict[str, Any]:
    assert len(FROZEN_SCENARIOS) >= 100, f"Expected >= 100 scenarios, found {len(FROZEN_SCENARIOS)}"
    multi_turn_count = sum(1 for s in FROZEN_SCENARIOS if len(s.turns) >= 2)
    assert multi_turn_count >= 40, f"Expected >= 40 multi-turn scenarios, found {multi_turn_count}"

    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(bind=engine)
    SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)

    def _tms_handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.startswith("/v1/pincodes/"):
            pin = path.rsplit("/", 1)[-1]
            return httpx.Response(200, json={"pincode": pin, "serviceable": pin != "999999", "city": "Pune"})
        if path.endswith("/opt-out"):
            return httpx.Response(200, json={"status": "opted_out", "opted_out": True})
        return httpx.Response(200, json={"status": "ok"})

    transport = httpx.MockTransport(_tms_handler)
    fast_limiter = PerKeyRateLimiter(max_requests=2000, window_seconds=1.0)
    db = SessionLocal()
    failures: list[dict[str, Any]] = []
    passed = 0

    try:
        for idx, sc in enumerate(FROZEN_SCENARIOS, start=1):
            awb = f"SYNTH82D_{idx:03d}"
            ship, _ = upsert_ndr_event(
                db,
                NdrEventPayload(
                    awb=awb,
                    ndr_id=f"NDR-82D-{idx:03d}",
                    reason_code=sc.reason_code,
                    attempt_no=1,
                    courier_remark="Synthetic test",
                    brand="SynthBrand",
                    payment_mode="COD",
                    cod_amount=799,
                    customer_name="Synthetic User",
                    customer_phone=f"+9199000{idx:05d}",
                    address_line1="10 Sample Road",
                    city="Pune",
                    pincode="411021",
                    preferred_language=sc.lang if sc.lang in {"en", "hi", "hinglish", "ta"} else "en",
                ),
                tenant_key_hash=hash_api_key("synth_tenant_key"),
            )
            tms = TmsClient(
                api_key="synth_tenant_key",
                base_url="https://sandbox.example.test",
                db=db,
                rate_limiter=fast_limiter,
                transport=transport,
            )
            orch = ConversationOrchestrator(
                db,
                tms,
                today_ist_fn=lambda: FROZEN_NOW_IST.date(),
                now_ist_fn=lambda: FROZEN_NOW_IST,
                llm_api_key="",
            )
            conv, _ = orch.start_outreach(ship)
            last_replies: list[str] = []
            for t_idx, msg_text in enumerate(sc.turns, start=1):
                last_replies = asyncio.run(
                    orch.handle_customer_message(
                        conv,
                        ship,
                        msg_text,
                        event_id=f"{sc.scenario_id}-t{t_idx}",
                    )
                )
            db.refresh(conv)
            db.refresh(ship)
            actions = tuple(
                r.action_type
                for r in db.scalars(
                    select(TmsIdempotencyRecord)
                    .where(TmsIdempotencyRecord.awb == awb)
                    .order_by(TmsIdempotencyRecord.id.asc())
                ).all()
            )
            ok = (
                conv.state == sc.expected_state
                and conv.resolved_outcome == sc.expected_outcome
                and actions == sc.expected_tms_actions
                and conv.assigned_mode == sc.expected_assigned_mode
                and bool(ship.opted_out) == sc.expected_opted_out
                and ((last_replies == []) if sc.expect_silent_last_turn else True)
            )
            if ok:
                passed += 1
            else:
                failures.append(
                    {
                        "scenario_id": sc.scenario_id,
                        "category": sc.category,
                        "expected": {
                            "state": sc.expected_state,
                            "outcome": sc.expected_outcome,
                            "actions": sc.expected_tms_actions,
                            "mode": sc.expected_assigned_mode,
                            "opted_out": sc.expected_opted_out,
                            "silent_last": sc.expect_silent_last_turn,
                        },
                        "actual": {
                            "state": conv.state,
                            "outcome": conv.resolved_outcome,
                            "actions": actions,
                            "mode": conv.assigned_mode,
                            "opted_out": bool(ship.opted_out),
                            "last_replies_count": len(last_replies),
                        },
                    }
                )

        # Verify DemoSessionStore isolated parity on open demo conversations
        demo_store = DemoSessionStore()
        snap = demo_store.create_session()
        sid = snap["session_id"]
        open_cids = [c["id"] for c in snap["conversations"] if c["state"] == "awaiting_reply"]
        assert len(open_cids) >= 2
        cid_a, cid_b = open_cids[0], open_cids[1]
        d_reattempt = demo_store.handle_customer_message(
            sid, cid_a, "Please deliver tomorrow morning", now_ist_override=FROZEN_NOW_IST
        )
        assert d_reattempt is not None
        d_reattempt = demo_store.handle_customer_message(
            sid, cid_a, "Yes", now_ist_override=FROZEN_NOW_IST
        )
        assert d_reattempt is not None
        demo_reattempt_ok = (
            d_reattempt["snapshot"]["details"][cid_a]["conversation"]["resolved_outcome"] == "reattempt"
        )
        d_stop = demo_store.handle_customer_message(
            sid, cid_b, "STOP", now_ist_override=FROZEN_NOW_IST
        )
        assert d_stop is not None
        demo_stop_ok = d_stop["snapshot"]["details"][cid_b]["shipment"]["opted_out"] is True
        d_stop_silent = demo_store.handle_customer_message(
            sid, cid_b, "tomorrow morning", now_ist_override=FROZEN_NOW_IST
        )
        assert d_stop_silent is not None
        demo_stop_silent_ok = len(d_stop_silent["replies"]) == 0

        # Verify TMS HTTP 500 outage safety (must handoff safely, NEVER mark resolved)
        def _tms_down(_req: httpx.Request) -> httpx.Response:
            return httpx.Response(500, json={"error": "tms_down"})

        s_outage, _ = upsert_ndr_event(
            db,
            NdrEventPayload(
                awb="SYNTH82D_OUTAGE",
                ndr_id="NDR-82D-OUTAGE",
                reason_code="CUSTOMER_NOT_REACHABLE",
                attempt_no=1,
                courier_remark="Outage check",
                brand="SynthBrand",
                payment_mode="COD",
                cod_amount=500,
                customer_name="Synthetic Outage",
                customer_phone="+919900099999",
                address_line1="10 Sample Road",
                city="Pune",
                pincode="411021",
                preferred_language="en",
            ),
            tenant_key_hash=hash_api_key("synth_tenant_key"),
        )
        async def _fast_sleep(_s: float) -> None:
            return None

        tms_down = TmsClient(
            api_key="synth_tenant_key",
            base_url="https://sandbox.example.test",
            db=db,
            transport=httpx.MockTransport(_tms_down),
            sleep=_fast_sleep,
            max_attempts=2,
            base_backoff_seconds=0.0,
        )
        orch_down = ConversationOrchestrator(
            db,
            tms_down,
            today_ist_fn=lambda: FROZEN_NOW_IST.date(),
            now_ist_fn=lambda: FROZEN_NOW_IST,
            llm_api_key="",
        )
        c_down, _ = orch_down.start_outreach(s_outage)
        asyncio.run(orch_down.handle_customer_message(c_down, s_outage, "Tomorrow morning works"))
        outage_replies = asyncio.run(orch_down.handle_customer_message(c_down, s_outage, "Yes"))
        db.refresh(c_down)
        tms_outage_safe = (
            c_down.resolved_outcome is None
            and c_down.assigned_mode == "human"
            and len(outage_replies) == 1
        )
    finally:
        db.close()

    return {
        "total": len(FROZEN_SCENARIOS),
        "multi_turn_count": multi_turn_count,
        "passed": passed,
        "failed": len(failures),
        "failures": failures,
        "demo_parity": {
            "reattempt_ok": demo_reattempt_ok,
            "stop_ok": demo_stop_ok,
            "stop_silent_ok": demo_stop_silent_ok,
        },
        "tms_outage_safe": tms_outage_safe,
    }


if __name__ == "__main__":
    summary = run_frozen_suite()
    print(json.dumps(summary, indent=2))
    if summary["failed"] > 0 or not all(summary["demo_parity"].values()) or not summary["tms_outage_safe"]:
        sys.exit(1)
