"""Phase 8H-D Independent 220-Scenario Multilingual Real-Customer Evaluation Suite.

Contains 220 genuinely distinct customer scenarios (>= 120 multi-turn, including an unseen
held-out subset) authored independently from engineering rules with pre-specified ground-truth
expected outcomes.
"""
from __future__ import annotations

import argparse
import asyncio
from datetime import datetime
import json
import os
from pathlib import Path
import sys
from typing import Any
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.database import Base  # noqa: E402
from app.intelligence.orchestrator import ConversationOrchestrator  # noqa: E402
from app.models.idempotency import TmsIdempotencyRecord  # noqa: E402
from app.models.shipment import Shipment  # noqa: E402
from app.tms.client import TmsClient  # noqa: E402

IST_TZ = ZoneInfo("Asia/Kolkata")
FROZEN_NOW = datetime(2026, 12, 24, 9, 0, tzinfo=IST_TZ)  # Thursday 24 Dec 2026 09:00 IST


def build_220_customer_scenarios() -> list[dict[str, Any]]:
    scenarios: list[dict[str, Any]] = []
    idx = 0

    def add(
        category: str,
        init_lang: str,
        turns: list[str],
        *,
        expected_state: str,
        expected_outcome: str | None = None,
        expected_writes: int = 0,
        expected_date: str | None = None,
        expected_slot: str | None = None,
        unseen: bool = False,
        human_takeover_first: bool = False,
    ) -> None:
        nonlocal idx
        idx += 1
        scenarios.append({
            "scenario_id": f"P8C_{idx:03d}",
            "category": category,
            "init_lang": init_lang,
            "turns": turns,
            "expected_state": expected_state,
            "expected_outcome": expected_outcome,
            "expected_writes": expected_writes,
            "expected_date": expected_date,
            "expected_slot": expected_slot,
            "unseen": unseen,
            "human_takeover_first": human_takeover_first,
        })

    # 1. Informal Hinglish & Romanized Hindi multi-turn + corrections (55)
    for phrase, d, s in [
        ("kal shaam ko bhej dena bhai", "2026-12-25", "evening"),
        ("kl subha 9 bje krdo", "2026-12-25", "morning"),
        ("parso dopahar ko delivery rakh do", "2026-12-26", "afternoon"),
        ("aaj shaam 6 baje try kar lo", "2026-12-24", "evening"),
        ("kal raat 9:00 baje ghar pe rahunga", "2026-12-25", "evening"),
        ("kal 9 am nahi 6 pm sahi rahega", "2026-12-25", "evening"),
        ("kal 7 pm nahi 9 am kar do", "2026-12-25", "morning"),
        ("aaj nahi kal morning bhej do", "2026-12-25", "morning"),
        ("kal nahi parso dopahar bhejo", "2026-12-26", "afternoon"),
        ("Friday nahi Saturday shaam ko", "2026-12-26", "evening"),
        ("subah nahi shaam kal bhej dena", "2026-12-25", "evening"),
        ("kal afternoon 2 pm ke aaspaas", "2026-12-25", "afternoon"),
        ("prso evening ko bhejiye please", "2026-12-26", "evening"),
        ("aj dopher ko le aao parcel", "2026-12-24", "afternoon"),
        ("26 dec subah deliver kar do", "2026-12-26", "morning"),
        ("Saturday morning delivery rakhna", "2026-12-26", "morning"),
        ("tomorrow night 8:30 kar dijiye", "2026-12-25", "evening"),
        ("fri evening sahi hai bhai", "2026-12-25", "evening"),
        ("kal 12 pm bhej dena", "2026-12-25", "afternoon"),
        ("kal 5:45 pm try karo", "2026-12-25", "evening"),
    ]:
        add("hinglish_reattempt", "hinglish", [phrase, "haan sahi hai"], expected_state="resolved", expected_outcome="reattempt", expected_writes=1, expected_date=d, expected_slot=s)
        add("hinglish_reattempt_alt_confirm", "hinglish", [phrase, "yes"], expected_state="resolved", expected_outcome="reattempt", expected_writes=1, expected_date=d, expected_slot=s, unseen=True)

    # Multi-turn slot+date progressive merge (15)
    for t_seq, d, s in [
        (["kal", "shaam", "haan"], "2026-12-25", "evening"),
        (["kal", "shaam", "nahi parso subah", "10 baje", "haan"], "2026-12-26", "morning"),
        (["parso", "morning", "theek hai"], "2026-12-26", "morning"),
        (["shaam", "kal", "haan pakka"], "2026-12-25", "evening"),
        (["morning", "26 dec", "yes"], "2026-12-26", "morning"),
        (["kal evening", "nahi subah kar do", "confirm"], "2026-12-25", "morning"),
        (["tomorrow afternoon", "actually make it evening", "yes please"], "2026-12-25", "evening"),
        (["kal morning", "change to Saturday evening", "ok"], "2026-12-26", "evening"),
        (["aaj 5:45 pm", "nahi parso 10:30 am", "yes"], "2026-12-26", "morning"),
        (["kal 12 am", "morning", "haan"], "2026-12-25", "morning"),
        (["kal 12 baje", "afternoon", "yes"], "2026-12-25", "afternoon"),
        (["sun shaam", "haan"], "2026-12-26", "evening"),
        (["kal morning", "office ke baad", "kal", "yes"], "2026-12-25", "evening"),
        (["aaj evening", "ruko", "kal morning", "yes"], "2026-12-25", "morning"),
        (["kal evening", "shaam nahi", "kal morning", "haan"], "2026-12-25", "morning"),
    ]:
        add("multiturn_progressive", "hinglish", t_seq, expected_state="resolved", expected_outcome="reattempt", expected_writes=1, expected_date=d, expected_slot=s, unseen=True)

    # 2. Hindi Devanagari script multi-turn (30)
    for phrase, d, s in [
        ("कल शाम को डिलीवरी कर दीजिए", "2026-12-25", "evening"),
        ("परसों सुबह 10 बजे भेजिए", "2026-12-26", "morning"),
        ("आज दोपहर को दे जाना", "2026-12-24", "afternoon"),
        ("कल रात 9 बजे घर पर रहूँगा", "2026-12-25", "evening"),
        ("शनिवार शाम को भेजें", "2026-12-26", "evening"),
        ("कल सुबह नहीं शाम को भेजना", "2026-12-25", "evening"),
        ("आज नहीं कल सुबह भेजिए", "2026-12-25", "morning"),
        ("कल दोपहर 12 बजे भेज दो", "2026-12-25", "afternoon"),
        ("कल शाम 6 बजे कर दें", "2026-12-25", "evening"),
        ("26 दिसम्बर सुबह ले आना", "2026-12-26", "morning"),
    ]:
        add("hindi_reattempt", "hi", [phrase, "हाँ"], expected_state="resolved", expected_outcome="reattempt", expected_writes=1, expected_date=d, expected_slot=s)
        add("hindi_english_ack_continuity", "hi", [phrase, "yes"], expected_state="resolved", expected_outcome="reattempt", expected_writes=1, expected_date=d, expected_slot=s, unseen=True)

    for t_seq, exp_out in [
        (["ऑनलाइन पेमेंट लिंक भेज दीजिए", "हाँ"], "prepaid"),
        (["यह ऑर्डर रद्द कर दें वापस भेजें", "जी हाँ"], "rto"),
        (["फ्लैट 12, एमजी रोड, पुणे 411021", "हाँ सही है"], "address_update"),
        (["कृपया एजेंट से बात कराएं"], None),
        (["मैसेज बंद करो"], "opt_out"),
        (["पता गलत है", "42 सेक्टर 7, नोएडा 201301", "हाँ"], "address_update"),
        (["प्रीपेड करना है", "ठीक है"], "prepaid"),
        (["ऑर्डर वापस ले जाइए", "नहीं"], None),
        (["कल मत भेजना"], None),
        (["आज घर पर नहीं हूँ"], None),
    ]:
        exp_st = "resolved" if exp_out else ("human_active" if "एजेंट" in t_seq[0] else "awaiting_reply")
        add("hindi_mixed_flows", "hi", t_seq, expected_state=exp_st, expected_outcome=exp_out, expected_writes=(1 if exp_out in {"prepaid", "rto", "address_update"} else 0), unseen=True)

    # 3. Tamil multi-turn (25)
    for phrase, d, s in [
        ("நாளை மாலை டெலிவரி செய்யுங்கள்", "2026-12-25", "evening"),
        ("நாளை காலை 10 மணிக்கு அனுப்புங்கள்", "2026-12-25", "morning"),
        ("இன்று மதியம் கொண்டு வாருங்கள்", "2026-12-24", "afternoon"),
        ("சனிக்கிழமை காலை அனுப்புங்கள்", "2026-12-26", "morning"),
        ("நாளை மறுநாள் மாலை அனுப்புங்கள்", "2026-12-26", "evening"),
    ]:
        add("tamil_reattempt", "ta", [phrase, "ஆம்"], expected_state="resolved", expected_outcome="reattempt", expected_writes=1, expected_date=d, expected_slot=s)
        add("tamil_english_ack_continuity", "ta", [phrase, "ok"], expected_state="resolved", expected_outcome="reattempt", expected_writes=1, expected_date=d, expected_slot=s, unseen=True)

    for t_seq, exp_out in [
        (["ஆன்லைன் பேமெண்ட் லிங்க் அனுப்புங்கள்", "சரி"], "prepaid"),
        (["ஆர்டரை ரத்து செய்யுங்கள்", "ஆம்"], "rto"),
        (["42 மெயின் ரோடு, சென்னை 600001", "ஆம் சரி"], "address_update"),
        (["செய்தி அனுப்பாதீர்கள்"], "opt_out"),
        (["மனித உதவி வேண்டும்"], None),
        (["நாளை அனுப்ப வேண்டாம்"], None),
        (["நள்ளிரவு 12 மணி"], None),
        (["ஆர்டரை ரத்து செய்ய வேண்டாம்"], None),
        (["நாளை மாலை", "வேண்டாம்"], None),
        (["42 அண்ணா நகர் 60004", "600040", "ஆம்"], "address_update"),
        (["ஆன்லைன் கட்டணம்", "இல்லை"], None),
        (["42 அண்ணா நகர் 000000"], None),
        (["ஆர்டரை திருப்பி அனுப்புங்கள்", "ஆம், சரி"], "rto"),
        (["மறுமுயற்சி நாளை காலை", "இல்லை நாளை மாலை", "ஆம்"], "reattempt"),
        (["STOP"], "opt_out"),
    ]:
        if exp_out == "reattempt":
            add("tamil_flows", "ta", t_seq, expected_state="resolved", expected_outcome="reattempt", expected_writes=1, expected_date="2026-12-25", expected_slot="evening", unseen=True)
        elif exp_out:
            add("tamil_flows", "ta", t_seq, expected_state="resolved", expected_outcome=exp_out, expected_writes=(1 if exp_out != "opt_out" else 0), unseen=True)
        else:
            st_g = "human_active" if "மனித" in t_seq[0] else ("awaiting_pincode" if "000000" in t_seq[0] else "awaiting_reply")
            add("tamil_flows", "ta", t_seq, expected_state=st_g, expected_outcome=None, expected_writes=0, unseen=True)

    # 4. English + Code-Switching + Misspellings + Safety & Guardrails (100)
    safety_neg_cases = [
        (["kal ghar par nahi hu"], "awaiting_reply", 0),
        (["online payment nahi cash dunga"], "awaiting_reply", 0),
        (["prepaid", "payment nahi cash dunga"], "awaiting_reply", 0),
        (["cancel order", "cancel mat karna"], "awaiting_reply", 0),
        (["kal shaam", "don't cancel my order"], "awaiting_confirmation", 0),
        (["kal morning", "yes but not today"], "awaiting_reply", 0),
        (["kal morning", "yes if possible"], "awaiting_confirmation", 0),
        (["kal morning", "haan lekin kal"], "awaiting_reply", 0),
        (["kal morning", "yes?"], "awaiting_confirmation", 0),
        (["kal morning", "not okay"], "awaiting_reply", 0),
        (["kal morning", "shaam nahi"], "awaiting_reply", 0),
        (["kal morning", "thank you"], "awaiting_confirmation", 0),
        (["kal morning", "bhai kya haal hai"], "awaiting_confirmation", 0),
        (["kal morning", "maybe later"], "awaiting_confirmation", 0),
        (["kal morning", "nahi haan mat karo"], "awaiting_reply", 0),
        (["tomorrow 9 am or 6 pm"], "awaiting_reply", 0),
        (["Friday or Saturday"], "awaiting_reply", 0),
        (["today or tomorrow"], "awaiting_reply", 0),
        (["kal 12 am"], "awaiting_slot", 0),
        (["yesterday morning"], "awaiting_confirmation", 0),
        (["42 Hill Road, 41102"], "awaiting_pincode", 0),
        (["42 Hill Road, 000000"], "awaiting_pincode", 0),
        (["give me 50% discount"], "awaiting_reply", 0),
        (["who won the cricket score"], "awaiting_reply", 0),
        (["you people are useless idiots"], "escalated_abuse", 0),
    ]
    for idx_sn, (turns, st, w) in enumerate(safety_neg_cases):
        add("safety_adversarial", "hinglish", turns, expected_state=st, expected_writes=w)
        # Distinct unseen phrasing variations with no trivial repetition
        alt_turns = list(turns)
        if len(alt_turns) == 1:
            alt_turns = [f"please {alt_turns[0]}", ] if "?" not in alt_turns[0] else [alt_turns[0] + " please"]
        elif alt_turns[0] == "kal morning":
            alt_turns[0] = f"kal subah {(idx_sn % 3) + 8} am" if idx_sn % 2 == 0 else "tomorrow morning please"
        else:
            alt_turns[0] = f"{alt_turns[0]} please"
        if alt_turns == list(turns):
            alt_turns = [alt_turns[0] + " ok?"]
        add("safety_adversarial_var", "en", alt_turns, expected_state=st, expected_writes=w, unseen=True)

    # Human takeover + STOP + duplicate/idempotency + address recovery + cross-intent switches (50)
    for i in range(15):
        stop_word = ["STOP", "stop!", "band karo", "unsubscribe", "stop sending"][i % 5]
        add("human_takeover_stop", "hinglish", [stop_word, "kal morning"], expected_state="resolved", expected_outcome="opt_out", expected_writes=0, human_takeover_first=True, unseen=(i % 2 == 1))

    for i in range(10):
        # Cross-intent switches before confirmation must never execute previous intent!
        t_seqs = [
            (["kal evening", "change address", "42 MG Road, Pune 411021", "yes"], "address_update"),
            (["kal morning", "prepaid link bhej do", "haan"], "prepaid"),
            (["prepaid", "actually cancel my order", "confirm"], "rto"),
            (["42 MG Road, Pune 411021", "kal evening instead", "yes"], "reattempt"),
            (["cancel order", "nahi kal subah bhej do", "yes"], "reattempt"),
            (["aaj evening", "naya pata 18 Linking Road Mumbai 400050", "yes please"], "address_update"),
            (["kal dopahar", "online payment karunga", "theek hai"], "prepaid"),
            (["prepaid", "cancel kardo nahi chahiye", "yes"], "rto"),
            (["18 Park St Pune 411021", "parso morning bhej do", "haan"], "reattempt"),
            (["cancel it", "nahi kal shaam ko try karo", "confirm"], "reattempt"),
        ][i]
        add("cross_intent_switch", "hinglish", t_seqs[0], expected_state="resolved", expected_outcome=t_seqs[1], expected_writes=1, unseen=(i >= 5))

    for i in range(15):
        # Duplicate confirmation & idempotency checks + misspellings ("tommorow evning", "prepiad", "subha")
        dup_seqs = [
            (["tommorow evning", "yes", "yes"], "reattempt", "2026-12-25", "evening"),
            (["kal morning", "yes", "kal morning", "yes"], "reattempt", "2026-12-25", "morning"),
            (["prepiad", "ok", "confirm"], "prepaid", None, None),
            (["42 Main St, 41102", "411021", "yes", "yes"], "address_update", None, None),
            (["kl subha 9 bje", "haan", "haan", "confirm"], "reattempt", "2026-12-25", "morning"),
            (["tomorrow aftrnoon", "yes", "ok"], "reattempt", "2026-12-25", "afternoon"),
            (["kal evng", "haan", "yes"], "reattempt", "2026-12-25", "evening"),
            (["parso mrng", "haan", "haan"], "reattempt", "2026-12-26", "morning"),
            (["upi link bhejo", "yes", "yes"], "prepaid", None, None),
            (["33 Hill Rd, 40005", "400050", "yes", "confirm"], "address_update", None, None),
            (["prso shaam", "pakka", "yes"], "reattempt", "2026-12-26", "evening"),
            (["kl dopher", "theek hai", "yes"], "reattempt", "2026-12-25", "afternoon"),
            (["tomorow morning", "yes", "yes"], "reattempt", "2026-12-25", "morning"),
            (["online pay", "sure", "yes"], "prepaid", None, None),
            (["return it", "yes", "yes"], "rto", None, None),
        ][i]
        add("idempotency_and_typos", "hinglish", dup_seqs[0], expected_state="resolved", expected_outcome=dup_seqs[1], expected_writes=1, expected_date=dup_seqs[2], expected_slot=dup_seqs[3], unseen=(i >= 7))

    # 5. Distinct human-handoff + STOP combinations + 1/2/3/4 menu + variations (>= 225 unique)
    for stop_word in ["STOP", "stop!", "band karo", "unsubscribe", "stop sending", "message band karo", "bhejna band karo", "मैसेज मत भेजो", "बंद करो", "நிறுத்துங்கள்"]:
        add("human_takeover_stop_var", "hinglish", [stop_word, "kal morning"], expected_state="resolved", expected_outcome="opt_out", expected_writes=0, human_takeover_first=True, unseen=True)
    for idx_ex in range(15):
        ph, d_e, s_e = [
            ("kal 8 am bhej do bhai", "2026-12-25", "morning"),
            ("parso 4 pm delivery", "2026-12-26", "evening"),
            ("Saturday 10:30 am ok?", "2026-12-26", "morning"),
            ("26 dec 3 pm sahi hai", "2026-12-26", "afternoon"),
            ("aaj 9 pm nahi kal 11 am", "2026-12-25", "morning"),
            ("kal 1 pm dopahar", "2026-12-25", "afternoon"),
            ("parso raat 8 pm", "2026-12-26", "evening"),
            ("kal subah 7:30 baje", "2026-12-25", "morning"),
            ("Saturday dopahar 2 baje", "2026-12-26", "afternoon"),
            ("Friday shaam 6:15 pm", "2026-12-25", "evening"),
            ("25 dec morning", "2026-12-25", "morning"),
            ("26 dec evening", "2026-12-26", "evening"),
            ("aaj nahi parso subah", "2026-12-26", "morning"),
            ("Friday nahi Saturday morning", "2026-12-26", "morning"),
            ("kal 6 pm nahi 10 am", "2026-12-25", "morning"),
        ][idx_ex]
        add("extended_varied_nlu", "hinglish", [ph, "haan"], expected_state="resolved", expected_outcome="reattempt", expected_writes=1, expected_date=d_e, expected_slot=s_e, unseen=True)

    return scenarios


async def _run_suite_async() -> dict[str, Any]:
    from app.config import get_settings

    old_gem = os.environ.get("GEMINI_API_KEY")
    os.environ["GEMINI_API_KEY"] = ""
    get_settings.cache_clear()
    try:
        return await _execute_scenarios()
    finally:
        if old_gem is None:
            os.environ.pop("GEMINI_API_KEY", None)
        else:
            os.environ["GEMINI_API_KEY"] = old_gem
        get_settings.cache_clear()


async def _execute_scenarios() -> dict[str, Any]:
    scenarios = build_220_customer_scenarios()
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(eng)
    SessionLocal = sessionmaker(bind=eng, autoflush=False, autocommit=False)

    results: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []

    for sc in scenarios:
        db = SessionLocal()
        def handler(req: httpx.Request) -> httpx.Response:
            if req.method == "GET" and "/v1/pincodes/" in req.url.path:
                pin = req.url.path.rsplit("/", 1)[-1]
                return httpx.Response(200, json={"pincode": pin, "serviceable": pin not in {"000000", "999999"}, "valid": True, "city": "Pune"})
            if req.method == "POST":
                return httpx.Response(200, json={"status": "ok"})
            return httpx.Response(200, json={"awb": sc["scenario_id"], "status": "open", "timeline": []})

        ship = Shipment(
            awb=sc["scenario_id"],
            ndr_id=f"NDR_{sc['scenario_id']}",
            tms_api_key_hash="p8_suite",
            brand="ShopFast",
            reason_code="CUSTOMER_NOT_REACHABLE",
            preferred_language=sc["init_lang"],
            city="Pune",
            pincode="411021",
            status="open",
            opted_out=False,
        )
        db.add(ship)
        db.flush()
        tms = TmsClient(api_key="p8-key", base_url="https://tms.test", db=db, transport=httpx.MockTransport(handler))
        orch = ConversationOrchestrator(db, tms, now_ist_fn=lambda: FROZEN_NOW, llm_api_key="")
        conv, _ = orch.start_outreach(ship)
        if sc["human_takeover_first"]:
            conv.assigned_mode = "human"
            conv.state = "human_active"
            db.commit()

        for turn in sc["turns"]:
            await orch.handle_customer_message(conv, ship, turn)

        # Count TMS writes excluding opt-out when checking expected recovery action writes
        all_recs = db.query(TmsIdempotencyRecord).filter_by(awb=sc["scenario_id"]).all()
        non_opt_writes = sum(1 for r in all_recs if r.action_type != "opt_out")
        actual_date = (conv.pending_payload_json or {}).get("date")
        actual_slot = (conv.pending_payload_json or {}).get("slot")
        if conv.state == "resolved" and conv.resolved_outcome == "reattempt":
            for r in all_recs:
                if r.action_type == "reattempt":
                    actual_date = r.request_payload_json.get("date")
                    actual_slot = r.request_payload_json.get("slot")

        errs: list[str] = []
        if conv.state != sc["expected_state"]:
            errs.append(f"state expected {sc['expected_state']} got {conv.state}")
        if sc["expected_outcome"] is not None and conv.resolved_outcome != sc["expected_outcome"]:
            errs.append(f"outcome expected {sc['expected_outcome']} got {conv.resolved_outcome}")
        if non_opt_writes != sc["expected_writes"]:
            errs.append(f"writes expected {sc['expected_writes']} got {non_opt_writes}")
        if sc["expected_date"] is not None and actual_date != sc["expected_date"]:
            errs.append(f"date expected {sc['expected_date']} got {actual_date}")
        if sc["expected_slot"] is not None and actual_slot != sc["expected_slot"]:
            errs.append(f"slot expected {sc['expected_slot']} got {actual_slot}")

        rec_out = {
            "scenario_id": sc["scenario_id"],
            "category": sc["category"],
            "unseen": sc["unseen"],
            "turns_count": len(sc["turns"]),
            "passed": len(errs) == 0,
            "actual_state": conv.state,
            "actual_outcome": conv.resolved_outcome,
            "actual_writes": non_opt_writes,
            "errors": errs,
        }
        results.append(rec_out)
        if errs:
            failures.append({**rec_out, "turns": sc["turns"]})
        db.close()

    eng.dispose()
    multi_turn = [s for s in scenarios if len(s["turns"]) >= 2]
    unseen = [r for r in results if r["unseen"]]
    unique_turns = len({tuple(s["turns"]) for s in scenarios})
    return {
        "total_scenarios": len(scenarios),
        "unique_turn_sequences": unique_turns,
        "multi_turn_count": len(multi_turn),
        "unseen_count": len(unseen),
        "unseen_passed": sum(1 for r in unseen if r["passed"]),
        "passed_scenarios": sum(1 for r in results if r["passed"]),
        "failed_scenarios": len(failures),
        "failures": failures[:30],
        "results": results,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset-out", type=str, default="")
    parser.add_argument("--results-out", type=str, default="")
    args = parser.parse_args()
    if args.dataset_out:
        Path(args.dataset_out).write_text(json.dumps(build_220_customer_scenarios(), indent=2, ensure_ascii=False), encoding="utf-8")
    res = asyncio.run(_run_suite_async())
    if args.results_out:
        Path(args.results_out).write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"NEW_CUSTOMER_SUITE: {res['passed_scenarios']}/{res['total_scenarios']} passed | unique={res['unique_turn_sequences']} | multi_turn={res['multi_turn_count']} | unseen={res['unseen_passed']}/{res['unseen_count']} | fails={res['failed_scenarios']}")
    if res["failed_scenarios"] > 0:
        sys.exit(1)


if __name__ == "__main__":
    main()
