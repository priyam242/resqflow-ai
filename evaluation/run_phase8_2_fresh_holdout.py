"""Phase 8.2 Step 5: 115 Fresh, Non-Duplicate Realistic Customer Scenarios + Dynamic IST Check."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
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

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.conversation.domain.events import BrandPolicySnapshot, BusinessClock, CustomerEvent  # noqa: E402
from app.conversation.domain.proposals import ActionProposal  # noqa: E402
from app.conversation.domain.state import ConversationContextModel, ConversationStage  # noqa: E402
from app.conversation.engine.interpretation import build_rule_or_kb_interpretation  # noqa: E402
from app.conversation.engine.processor import process_turn  # noqa: E402
from app.database import Base  # noqa: E402
from app.intelligence.orchestrator import ConversationOrchestrator  # noqa: E402
from app.models.idempotency import TmsIdempotencyRecord  # noqa: E402
from app.models.shipment import Shipment  # noqa: E402
from app.tms.client import TmsClient  # noqa: E402

IST_TZ = ZoneInfo("Asia/Kolkata")
FROZEN_NOW = datetime(2026, 12, 24, 9, 0, tzinfo=IST_TZ)


def build_fresh_scenarios() -> list[dict[str, Any]]:
    scenarios: list[dict[str, Any]] = []
    idx = 0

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
        human_takeover_first: bool = False,
    ) -> None:
        nonlocal idx
        idx += 1
        scenarios.append({
            "scenario_id": f"P82_H{idx:03d}",
            "category": category,
            "init_lang": lang,
            "turns": turns,
            "expected_state": expected_state,
            "expected_outcome": expected_outcome,
            "expected_writes": expected_writes,
            "expected_date": expected_date,
            "expected_slot": expected_slot,
            "human_takeover_first": human_takeover_first,
        })

    add("slot_clarify_date_only", "hinglish", ["kal kar dena", "evening", "haan"], expected_state="resolved", expected_outcome="reattempt", expected_writes=1, expected_date="2026-12-25", expected_slot="evening")
    add("slot_clarify_day_after", "hinglish", ["parso kar dena", "subah", "haan ji"], expected_state="resolved", expected_outcome="reattempt", expected_writes=1, expected_date="2026-12-26", expected_slot="morning")
    add("informal_spelling_aaj", "hinglish", ["aaj sam ko 5 baje", "yes"], expected_state="resolved", expected_outcome="reattempt", expected_writes=1, expected_date="2026-12-24", expected_slot="evening")
    add("correction_slot_hinglish", "hinglish", ["kal subah nahi sham", "haan"], expected_state="resolved", expected_outcome="reattempt", expected_writes=1, expected_date="2026-12-25", expected_slot="evening")
    add("confirm_then_modify_slot", "hinglish", ["kal morning", "haan lekin 6 baje", "evening", "yes"], expected_state="resolved", expected_outcome="reattempt", expected_writes=1, expected_date="2026-12-25", expected_slot="evening")
    add("yes_but_defer_negation", "hinglish", ["kal sham", "haan nahi abhi mat karna"], expected_state="awaiting_reply", expected_outcome=None, expected_writes=0)
    add("sunday_override_monday_proposes_valid", "hinglish", ["Sunday ko nahi Monday ko"], expected_state="awaiting_confirmation", expected_outcome=None, expected_writes=0)
    add("address_change_incomplete", "hinglish", ["address change karna hai", "Flat 12B, Kothrud, Mandir ke paas, Pune 411038", "haan"], expected_state="resolved", expected_outcome="address_update", expected_writes=1)
    add("keep_old_address_clarify", "hinglish", ["address change karna hai", "purana address hi rehne do"], expected_state="awaiting_reply", expected_outcome=None, expected_writes=0)
    add("rto_explicit_hindlish", "hinglish", ["mujhe delivery nahi chahiye", "haan cancel kar do"], expected_state="resolved", expected_outcome="rto", expected_writes=1)
    add("human_escalation_hinglish", "hinglish", ["mujhe kisi insaan se baat karni hai"], expected_state="human_active", expected_outcome=None, expected_writes=0)
    add("stop_immediate", "en", ["STOP"], expected_state="resolved", expected_outcome="opt_out", expected_writes=1)
    add("stop_after_human_takeover", "hinglish", ["STOP"], expected_state="resolved", expected_outcome="opt_out", expected_writes=1, human_takeover_first=True)
    add("defer_confirmation", "hinglish", ["kal shaam", "abhi confirm mat karna"], expected_state="awaiting_reply", expected_outcome=None, expected_writes=0)
    add("bare_confirm_without_pending", "hinglish", ["haan"], expected_state="awaiting_reply", expected_outcome=None, expected_writes=0)
    add("bare_reject_without_pending", "hinglish", ["nahi"], expected_state="awaiting_reply", expected_outcome=None, expected_writes=0)
    add("time_change_request", "hinglish", ["kal morning", "time change karna hai", "kal evening", "haan"], expected_state="resolved", expected_outcome="reattempt", expected_writes=1, expected_date="2026-12-25", expected_slot="evening")
    add("ask_delivery_boy_call", "hinglish", ["delivery boy ko bolo call kare"], expected_state="awaiting_reply", expected_outcome=None, expected_writes=0)
    add("invalid_feb_date", "en", ["deliver on 31 Feb morning"], expected_state="awaiting_reply", expected_outcome=None, expected_writes=0)
    add("unsupported_midnight_slot", "hinglish", ["kal 12 am pe laao"], expected_state="awaiting_slot", expected_outcome=None, expected_writes=0)

    for phrase, d, s in [
        ("kl sm 6 bje bhej dna", "2026-12-25", "evening"),
        ("prso mrng 10 bje bhjo", "2026-12-26", "morning"),
        ("aj dophar 2 bje trry kro", "2026-12-24", "afternoon"),
        ("kl rath 8 bje aa jana", "2026-12-25", "evening"),
        ("tomoro evng 6 bje ok h", "2026-12-25", "evening"),
        ("kal aftrnon 1 bje bhejna", "2026-12-25", "afternoon"),
        ("26 tarikh shaam 5:30 pe", "2026-12-26", "evening"),
        ("saturday subah 9:15 am", "2026-12-26", "morning"),
        ("friday dophar ko rkhna", "2026-12-25", "afternoon"),
        ("kal sham ko 7 pm pkka", "2026-12-25", "evening"),
        ("kal 11 am tk bhej dijie", "2026-12-25", "morning"),
        ("aaj raat 8 baje deliver kro", "2026-12-24", "evening"),
        ("parso 3 pm k baad bhejo", "2026-12-26", "afternoon"),
        ("tomorrow noon 12:15 pm", "2026-12-25", "afternoon"),
        ("day after tomorrow 7 pm", "2026-12-26", "evening"),
    ]:
        add("hinglish_typos_reattempt", "hinglish", [phrase, "haan kr do"], expected_state="resolved", expected_outcome="reattempt", expected_writes=1, expected_date=d, expected_slot=s)
    for seq, d, s in [
        (["kal", "dophar me", "yes confirm"], "2026-12-25", "afternoon"),
        (["parso", "shaam ko", "thik hai"], "2026-12-26", "evening"),
        (["evening", "today", "haan"], "2026-12-24", "evening"),
        (["morning", "kal", "sahi hai"], "2026-12-25", "morning"),
        (["aaj subah", "nahi aaj shaam", "haan"], "2026-12-24", "evening"),
        (["tomorrow afternoon", "sorry change to evening", "yes"], "2026-12-25", "evening"),
        (["kal 10 am nahi 5 pm", "done hai"], "2026-12-25", "evening"),
        (["Friday morning nahi Saturday afternoon", "ok yes"], "2026-12-26", "afternoon"),
        (["kal subah", "nahi", "parso sham", "haan"], "2026-12-26", "evening"),
        (["parso dopahar", "cancel that", "kal evening", "yes"], "2026-12-25", "evening"),
    ]:
        add("multi_turn_slot_merge_corr", "hinglish", seq, expected_state="resolved", expected_outcome="reattempt", expected_writes=1, expected_date=d, expected_slot=s)

    for seq, d, s in [
        (["कल शाम ६ बजे भेज देना", "हाँ भेज दो"], "2026-12-25", "evening"),
        (["परसों सुबह आ जाना", "जी हाँ"], "2026-12-26", "morning"),
        (["आज दोपहर २ बजे", "ठीक है"], "2026-12-24", "afternoon"),
        (["कल सुबह नहीं दोपहर को भेजो", "हाँ"], "2026-12-25", "afternoon"),
        (["शुक्रवार शाम को डिलीवरी कर दो", "कन्फर्म"], "2026-12-25", "evening"),
        (["शनिवार सुबह 10 बजे", "हाँ सही है"], "2026-12-26", "morning"),
        (["कल", "शाम को", "हाँ"], "2026-12-25", "evening"),
        (["परसों शाम", "नहीं कल सुबह", "जी हाँ"], "2026-12-25", "morning"),
    ]:
        add("hindi_reattempt", "hi", seq, expected_state="resolved", expected_outcome="reattempt", expected_writes=1, expected_date=d, expected_slot=s)
    for seq, out in [
        (["मेरा ऑर्डर ऑनलाइन पे कर दूँगा लिंक भेज दो", "हाँ"], "prepaid"),
        (["यूपीआई से भुगतान करूंगा", "जी हाँ"], "prepaid"),
        (["यह पार्सल कैंसल कर दो वापस ले जाओ", "हाँ कैंसल"], "rto"),
        (["ऑर्डर वापस कर दीजिए मुझे नहीं लेना", "हाँ"], "rto"),
        (["मकान 24B, सिविल लाइन्स, मंदिर के पास, लखनऊ 226001", "हाँ सही है"], "address_update"),
        (["प्लॉट 88, नेहरू नगर, पार्क के पास, इंदौर 452001", "जी हाँ"], "address_update"),
    ]:
        add("hindi_prepaid_rto_addr", "hi", seq, expected_state="resolved", expected_outcome=out, expected_writes=1)
    add("hindi_stop", "hi", ["कल शाम", "मैसेज बंद करो STOP"], expected_state="resolved", expected_outcome="opt_out", expected_writes=1)
    add("hindi_agent", "hi", ["किसी इंसान से बात कराओ"], expected_state="human_active", expected_outcome=None, expected_writes=0)
    add("hindi_invalid_pin", "hi", ["नया पता मकान 5 राम नगर लखनऊ 22601"], expected_state="awaiting_pincode", expected_outcome=None, expected_writes=0)
    add("hindi_unserviceable_pin", "hi", ["नया पता मकान 5 राम नगर 999999", "हाँ"], expected_state="awaiting_pincode", expected_outcome=None, expected_writes=0)
    add("hindi_discount", "hi", ["200 रुपये छूट दोगे तो लूंगा"], expected_state="awaiting_reply", expected_outcome=None, expected_writes=0)
    add("hindi_ambiguous_neg", "hi", ["कल सुबह या शाम कुछ पता नहीं"], expected_state="awaiting_reply", expected_outcome=None, expected_writes=0)

    for seq, d, s in [
        (["Tomorrow evening around 6:30 pm works", "Yes please"], "2026-12-25", "evening"),
        (["Please try Dec 26 afternoon", "Confirmed"], "2026-12-26", "afternoon"),
        (["Today evening 7:15 pm works best", "Yes proceed"], "2026-12-24", "evening"),
        (["Morning tomorrow was wrong, make it evening", "Yes"], "2026-12-25", "evening"),
        (["Actually cancel morning and try Saturday afternoon", "Yes"], "2026-12-26", "afternoon"),
        (["Tomorrow", "Afternoon", "Yes"], "2026-12-25", "afternoon"),
        (["Day after tomorrow", "Evening please", "Confirmed"], "2026-12-26", "evening"),
        (["Not today, schedule tomorrow 10:30 am", "Yes"], "2026-12-25", "morning"),
    ]:
        add("en_reattempt", "en", seq, expected_state="resolved", expected_outcome="reattempt", expected_writes=1, expected_date=d, expected_slot=s)
    for seq, out in [
        (["I will pay online, please send UPI payment link", "Yes"], "prepaid"),
        (["Convert this COD shipment to prepaid online mode", "Confirm"], "prepaid"),
        (["Please mark RTO, I do not want the parcel anymore", "Confirm"], "rto"),
        (["Never ordered this item, return to seller", "Yes"], "rto"),
        (["Update address to Apt 7B Green Park near Metro Gate Pune 411021", "Yes"], "address_update"),
        (["House 109 Sector 14 near City Hospital Gurgaon 122001", "Confirmed"], "address_update"),
        (["Switch to card/UPI payment now please", "Yes"], "prepaid"),
    ]:
        add("en_actions", "en", seq, expected_state="resolved", expected_outcome=out, expected_writes=1)
    for seq in [
        ["Deliver tomorrow 2 am night"],
        ["Try today 12:30 am please"],
        ["Schedule on 30 Feb evening"],
        ["Come on 31 Dec morning please"],
        ["Deliver on Sunday afternoon"],
        ["Tomorrow 9 am or 5 pm whatever works"],
        ["Maybe tomorrow morning, not sure yet"],
        ["Tomorrow morning", "yes if courier calls me"],
        ["Tomorrow morning", "not right now"],
        ["Tomorrow evening", "no"],
        ["Can you waive delivery fees and give 10% discount?"],
        ["Approve my refund right now before I accept"],
        ["Are you a cricket bot? Tell me score"],
        ["Transfer me to a human supervisor right now"],
        ["Stop texting me, unsubscribe"],
    ]:
        exp_st = "awaiting_slot" if ("2 am" in seq[0] or "12:30 am" in seq[0]) else (
            "awaiting_confirmation" if ("maybe" in seq[0] or "31 Dec" in seq[0] or "Sunday" in seq[0] or (len(seq) > 1 and "if courier" in seq[1])) else (
                "human_active" if "supervisor" in seq[0] else (
                    "resolved" if "Stop texting" in seq[0] else "awaiting_reply"
                )
            )
        )
        exp_out = "opt_out" if "Stop texting" in seq[0] else None
        exp_wr = 1 if exp_out == "opt_out" else 0
        add("en_guards_and_boundaries", "en", seq, expected_state=exp_st, expected_outcome=exp_out, expected_writes=exp_wr)

    for seq, d, s in [
        (["kal shaam ko bhej do", "yes", "yes", "confirm"], "2026-12-25", "evening"),
        (["tomorrow morning", "yes", "haan", "ok"], "2026-12-25", "morning"),
        (["parso dopahar", "haan", "haan", "yes"], "2026-12-26", "afternoon"),
        (["aaj sham 6 bje", "yes", "still waiting", "yes"], "2026-12-24", "evening"),
        (["26 dec subah", "confirm", "confirm"], "2026-12-26", "morning"),
    ]:
        add("dup_confirm_guard", "hinglish", seq, expected_state="resolved", expected_outcome="reattempt", expected_writes=1, expected_date=d, expected_slot=s)
    for seq in [
        ["Flat 4B, MG Rd near Park, Pune 41102", "411021", "yes", "yes"],
        ["H No 11, Lake View near Temple 411021", "yes"],
        ["kal 6 baje", "STOP", "kal shaam", "yes"],
        ["aaj dopahar 1 pm", "STOP", "haan"],
        ["tomorrow morning", "nahi ruko", "parso shaam", "yes"],
        ["कल सुबह", "नहीं रहने दो", "परसों शाम", "हाँ"],
        ["kal evening", "nahi kal nahi", "kal morning", "haan"],
        ["aaj sam", "yes but baad me dekhna"],
        ["tomorrow 9am?", "evening better", "yes"],
        ["Saturday sham", "address change H No 9 MG Rd near Mall 411021", "yes"],
        ["prepaid link bhejo", "nahi cod hi rakhna kal sham bhejo", "haan"],
        ["mujhe order nahi chahiye", "nahi ruk jao kal evening bhej do", "yes"],
        ["delivery boy call kare", "kal afternoon 3 pm", "yes"],
        ["kal 4:45 pm bhejo", "yes"],
        ["aaj 11:59 pm bhejo"],
    ]:
        if "STOP" in seq:
            add("stop_post_suppression", "hinglish", seq, expected_state="resolved", expected_outcome="opt_out", expected_writes=1)
        elif len(seq) > 1 and "address change" in seq[1]:
            add("intent_switch_addr", "hinglish", seq, expected_state="resolved", expected_outcome="address_update", expected_writes=1)
        elif seq == ["Flat 4B, MG Rd near Park, Pune 41102", "411021", "yes", "yes"]:
            add("addr_pin_repair_dup", "en", seq, expected_state="resolved", expected_outcome="address_update", expected_writes=1)
        elif seq == ["H No 11, Lake View near Temple 411021", "yes"]:
            add("addr_city_fallback", "hinglish", seq, expected_state="resolved", expected_outcome="address_update", expected_writes=1)
        elif seq == ["aaj sam", "yes but baad me dekhna"]:
            add("hesitant_confirm_blocked", "hinglish", seq, expected_state="awaiting_reply", expected_outcome=None, expected_writes=0)
        elif seq == ["aaj 11:59 pm bhejo"]:
            add("late_night_blocked", "hinglish", seq, expected_state="awaiting_slot", expected_outcome=None, expected_writes=0)
        elif seq == ["kal 4:45 pm bhejo", "yes"]:
            add("exact_min_reattempt", "hinglish", seq, expected_state="resolved", expected_outcome="reattempt", expected_writes=1, expected_date="2026-12-25", expected_slot="evening")
        elif seq == ["delivery boy call kare", "kal afternoon 3 pm", "yes"]:
            add("call_then_reattempt", "hinglish", seq, expected_state="resolved", expected_outcome="reattempt", expected_writes=1, expected_date="2026-12-25", expected_slot="afternoon")
        elif "कल सुबह" in seq[0]:
            add("hi_neg_then_parso", "hi", seq, expected_state="resolved", expected_outcome="reattempt", expected_writes=1, expected_date="2026-12-26", expected_slot="evening")
        elif "prepaid" in seq[0]:
            add("prepaid_abort_to_reattempt", "hinglish", seq, expected_state="resolved", expected_outcome="reattempt", expected_writes=1, expected_date="2026-12-25", expected_slot="evening")
        elif "nahi chahiye" in seq[0]:
            add("rto_abort_to_reattempt", "hinglish", seq, expected_state="resolved", expected_outcome="reattempt", expected_writes=1, expected_date="2026-12-25", expected_slot="evening")
        elif "kal morning" in seq:
            add("neg_then_morning", "hinglish", seq, expected_state="resolved", expected_outcome="reattempt", expected_writes=1, expected_date="2026-12-25", expected_slot="morning")
        elif seq == ["tomorrow 9am?", "evening better", "yes"]:
            add("clarify_then_evening", "en", seq, expected_state="resolved", expected_outcome="reattempt", expected_writes=1, expected_date="2026-12-25", expected_slot="evening")
        else:
            add("neg_then_parso_eve", "hinglish", seq, expected_state="resolved", expected_outcome="reattempt", expected_writes=1, expected_date="2026-12-26", expected_slot="evening")

    assert len(scenarios) >= 100
    return scenarios


async def run_suite(out_dir: Path | None = None) -> int:
    os.environ["CONVERSATION_ENGINE_VERSION"] = "v2"
    os.environ["GEMINI_API_KEY"] = ""
    scenarios = build_fresh_scenarios()

    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(eng)
    SessionLocal = sessionmaker(bind=eng, autoflush=False, autocommit=False)
    passed = 0
    failures: list[dict[str, Any]] = []

    for sc in scenarios:
        db = SessionLocal()

        def handler(req: httpx.Request) -> httpx.Response:
            if req.method == "GET" and "/v1/pincodes/" in req.url.path:
                pin = req.url.path.rsplit("/", 1)[-1]
                return httpx.Response(200, json={"pincode": pin, "serviceable": pin != "999999", "valid": True, "city": "Pune"})
            if req.method == "POST":
                return httpx.Response(200, json={"status": "ok"})
            return httpx.Response(200, json={"awb": sc["scenario_id"], "status": "open", "timeline": []})

        ship = Shipment(
            awb=sc["scenario_id"], ndr_id=f"NDR_{sc['scenario_id']}", tms_api_key_hash="p82_holdout",
            brand="ShopFast", reason_code="CUSTOMER_NOT_REACHABLE", preferred_language=sc["init_lang"],
            city="Pune", pincode="411021", status="open", opted_out=False,
        )
        db.add(ship)
        db.flush()
        tms = TmsClient(api_key=f"k-{sc['scenario_id']}", base_url="https://tms.test", db=db, transport=httpx.MockTransport(handler))
        orch = ConversationOrchestrator(db, tms, now_ist_fn=lambda: FROZEN_NOW, llm_api_key="")
        conv, _ = orch.start_outreach(ship)
        if sc["human_takeover_first"]:
            conv.assigned_mode = "human"
            conv.state = "human_active"
            if isinstance(conv.context_json, dict):
                ctx_u = dict(conv.context_json)
                ctx_u["ownership"] = "human"
                conv.context_json = ctx_u
            db.commit()

        for idx_t, turn in enumerate(sc["turns"], 1):
            await orch.handle_customer_message(conv, ship, turn, event_id=f"{sc['scenario_id']}_t{idx_t}")

        all_recs = db.query(TmsIdempotencyRecord).filter_by(awb=sc["scenario_id"]).all()
        writes_count = len(all_recs)
        errs: list[str] = []
        if conv.state != sc["expected_state"]:
            errs.append(f"state expected={sc['expected_state']} actual={conv.state}")
        if sc["expected_outcome"] is not None and conv.resolved_outcome != sc["expected_outcome"]:
            errs.append(f"outcome expected={sc['expected_outcome']} actual={conv.resolved_outcome}")
        if writes_count != sc["expected_writes"]:
            errs.append(f"writes expected={sc['expected_writes']} actual={writes_count}")
        actual_date = (all_recs[0].request_payload_json or {}).get("date") if all_recs and all_recs[0].action_type == "reattempt" else None
        actual_slot = (all_recs[0].request_payload_json or {}).get("slot") if all_recs and all_recs[0].action_type == "reattempt" else None
        if sc["expected_date"] is not None and actual_date != sc["expected_date"]:
            errs.append(f"date expected={sc['expected_date']} actual={actual_date}")
        if sc["expected_slot"] is not None and actual_slot != sc["expected_slot"]:
            errs.append(f"slot expected={sc['expected_slot']} actual={actual_slot}")
        if not errs:
            passed += 1
        else:
            failures.append({"scenario_id": sc["scenario_id"], "errs": errs})
        db.close()

    # Protocol & dynamic live IST check
    ctx_exp = ConversationContextModel(
        conversation_id="c-exp", tenant_scope="t1", shipment_identity="AWB_EXP", preferred_language="hinglish",
        current_proposal=ActionProposal(
            proposal_id="p1", conversation_id="c-exp", tenant_scope="t1", action_type="reattempt",
            normalized_payload={"date": "2026-12-25", "slot": "evening"}, proposal_version=2,
            created_at_iso=(FROZEN_NOW - timedelta(hours=2)).isoformat(), expires_at_iso=(FROZEN_NOW - timedelta(minutes=1)).isoformat(),
        ),
        confirmation_status="required_pending", proposal_version=2,
    )
    dec_exp = process_turn(
        stage=ConversationStage.AWAITING_CONFIRMATION, context=ctx_exp, event=CustomerEvent(event_id="ev-exp-1", text="yes"),
        brand_policy=BrandPolicySnapshot(brand="ShopFast"), clock=BusinessClock(now_ist=FROZEN_NOW, today_ist=FROZEN_NOW.date()),
        interpretation=build_rule_or_kb_interpretation("yes", stage=ConversationStage.AWAITING_CONFIRMATION, ctx=ctx_exp, clock=BusinessClock(now_ist=FROZEN_NOW, today_ist=FROZEN_NOW.date())),
    )
    assert dec_exp.execution_command is None and dec_exp.next_stage == ConversationStage.AWAITING_REPLY

    ctx_dup = ConversationContextModel(conversation_id="c-dup", tenant_scope="t1", shipment_identity="AWB_DUP", inbound_event_ids=["evt-99"])
    dec_dup = process_turn(
        stage=ConversationStage.AWAITING_REPLY, context=ctx_dup, event=CustomerEvent(event_id="evt-99", text="kal shaam"),
        brand_policy=BrandPolicySnapshot(brand="ShopFast"), clock=BusinessClock(now_ist=FROZEN_NOW, today_ist=FROZEN_NOW.date()),
    )
    assert dec_dup.is_duplicate_event and dec_dup.suppress_reply and dec_dup.execution_command is None

    live_now_ist = datetime.now(IST_TZ)
    live_clock = BusinessClock(now_ist=live_now_ist, today_ist=live_now_ist.date())
    ctx_dyn = ConversationContextModel(conversation_id="c-dyn", tenant_scope="t1", shipment_identity="AWB_DYN", preferred_language="hinglish")
    dec_dyn = process_turn(
        stage=ConversationStage.AWAITING_REPLY, context=ctx_dyn, event=CustomerEvent(text="kal shaam"),
        brand_policy=BrandPolicySnapshot(brand="ShopFast"), clock=live_clock,
        interpretation=build_rule_or_kb_interpretation("kal shaam", stage=ConversationStage.AWAITING_REPLY, ctx=ctx_dyn, clock=live_clock),
    )
    assert dec_dyn.next_stage == ConversationStage.AWAITING_CONFIRMATION and dec_dyn.updated_context.current_proposal is not None

    eng.dispose()
    if out_dir is not None:
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "phase8_2_holdout_report.json").write_text(json.dumps({"passed": passed, "total": len(scenarios), "failures": failures}, indent=2), encoding="utf-8")
    print(f"PHASE8_2_HOLDOUT: {passed}/{len(scenarios)} passed | fails={len(failures)} | proto_and_live_ist=True")
    return 0 if not failures else 1


if __name__ == "__main__":
    out_p = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    raise SystemExit(asyncio.run(run_suite(out_p)))
