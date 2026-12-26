"""Use the same isolated dialogue runner and mock TMS as the differential suites."""
from pathlib import Path
import sys
import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "evaluation"))
from run_phase8_2b_adversarial_suite import _run_dialogue


@pytest.mark.parametrize("text", [
    "cancle my order mat karna", "please cancle the order reminder only",
    "cancl the order nahi karna hai", "cancle my order notifications, keep the delivery",
    "cancle my order? no thanks", "please cancel my order updates only",
    "please cancel the order if I am not home tomorrow",
])
def test_no_return_for_conflicting_intent(text):
    assert _run_dialogue([text])["pending_action"] != "rto"
    assert not _run_dialogue([text, "yes"])["writes"]


@pytest.mark.parametrize("pause", ["yes but wait until I call", "yes, actually keep the order",
                                    "haan lekin ruk jao", "yes if delivery is delayed again"])
def test_pause_invalidates_return(pause):
    assert not _run_dialogue(["Cancel the order", pause, "yes"])["writes"]


@pytest.mark.parametrize("text,action", [
    ("2026-12-26 evening", "reattempt"), ("Cancel the order", "rto"),
    ("इस ऑर्डर को रद्द कर दीजिए", "rto"), ("Send payment link", "prepaid"),
])
def test_review_then_confirm(text, action):
    review = _run_dialogue([text])
    assert not review["writes"] and review["pending_action"] == action
    assert not _run_dialogue([text, "no", "yes"])["writes"]
    assert len(_run_dialogue([text, "yes", "yes"])["writes"]) == 1


def test_no_longer_want_messages_is_opt_out_only():
    r = _run_dialogue(["I no longer wish to receive your messages", "yes"])
    assert r["opted_out"] and len(r["writes"]) == 1 and r["writes"][0].endswith("/opt-out")


@pytest.mark.parametrize("lang", ["en", "hi", "hinglish", "ta"])
def test_guided_messages_do_not_instruct_typing_across_languages(lang):
    from datetime import date, datetime
    from zoneinfo import ZoneInfo
    from app.conversation.domain.events import BrandPolicySnapshot, BusinessClock, CustomerEvent
    from app.conversation.domain.selection import CustomerSelection
    from app.conversation.domain.state import ConversationContextModel, ConversationStage
    from app.conversation.engine.processor import process_turn

    now_ist = datetime(2026, 12, 26, 10, 0, tzinfo=ZoneInfo("Asia/Kolkata"))
    clock = BusinessClock(now_ist=now_ist, today_ist=now_ist.date())
    forbidden_substrings = ("reply 'yes'", "'हाँ' लिख", "'haan sahi hai' likh", "பதிலளிக்கவும்", "reply 'agent'", "'agent' लिखें", "'agent' likhein")

    for choice, extra, policy in [
        ("schedule", {"day": date(2026, 12, 28), "slot": "evening"}, BrandPolicySnapshot(brand="Test")),
        ("prepaid", {}, BrandPolicySnapshot(brand="Test")),
        ("return", {}, BrandPolicySnapshot(brand="Test")),
        ("return", {}, BrandPolicySnapshot(brand="Test", allow_rto=False)),
        ("address", {}, BrandPolicySnapshot(brand="Test")),
        ("agent", {}, BrandPolicySnapshot(brand="Test")),
        ("stop", {}, BrandPolicySnapshot(brand="Test")),
    ]:
        ctx = ConversationContextModel(
            conversation_id="g1", tenant_scope="t1", shipment_identity="S1", preferred_language=lang  # type: ignore[arg-type]
        )
        sel = CustomerSelection(revision=1, choice=choice, **extra)
        text, interp = sel.interpret(
            revision=1, state="awaiting_reply", pending=None, owner="ai", resolved=None,
            today=clock.today_ist, language=lang,
        )
        dec = process_turn(
            stage=ConversationStage.AWAITING_REPLY,
            context=ctx,
            event=CustomerEvent(text=text, detected_language=lang, now_utc=now_ist),  # type: ignore[arg-type]
            clock=clock,
            brand_policy=policy,
            interpretation=interp,
        )
        msg = (dec.response_text or "").lower()
        for bad in forbidden_substrings:
            assert bad not in msg, f"Guided {choice} ({lang}) told customer to type: {dec.response_text!r}"
        if dec.next_stage == ConversationStage.AWAITING_CONFIRMATION and dec.proposed_action:
            dec_rej = process_turn(
                stage=dec.next_stage,
                context=dec.updated_context,
                event=CustomerEvent(text="No", detected_language=lang, now_utc=now_ist),  # type: ignore[arg-type]
                clock=clock,
                brand_policy=policy,
                interpretation=CustomerSelection(
                    revision=dec.updated_context.state_version, choice="decline", target=dec.proposed_action.action_type
                ).interpret(
                    revision=dec.updated_context.state_version, state="awaiting_confirmation",
                    pending=dec.proposed_action.action_type, owner="ai", resolved=None,
                    today=clock.today_ist, language=lang,
                )[1],
            )
            rej_msg = (dec_rej.response_text or "").lower()
            for bad in forbidden_substrings:
                assert bad not in rej_msg, f"Guided decline ({lang}) told customer to type: {dec_rej.response_text!r}"


@pytest.mark.parametrize("turns", [
    ["cancl order mt krna", "yes"],
    ["ordr cancel mat kro please send tomorow", "yes"],
    ["कैंसल मत कीजिए", "हाँ"],
    ["रद्द मत करो, कल शाम?", "हाँ"],
    ["ரத்து செய்ய வேண்டாம்", "ஆம்"],
    ["cancel?", "no thanks"],
    ["cancel notification updates only please"],
])
def test_unseen_negation_typo_language_switch_and_ambiguous_cancel_no_rto(turns):
    res = _run_dialogue(turns)
    assert not any(w.endswith("/rto") for w in res["writes"]), f"Unexpected RTO on {turns}: {res}"
