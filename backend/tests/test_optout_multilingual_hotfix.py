"""Regression matrix for EN/HI/Hinglish informational, negative, conditional, and explicit opt-out safety."""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from app.conversation.adapters.demo_repository import DemoSessionStore


def _run_turns(*messages: str) -> dict:
    store = DemoSessionStore()
    sid = store.create_session()["session_id"]
    clock = datetime(2026, 12, 25, 10, 0, tzinfo=ZoneInfo("Asia/Kolkata"))
    cid = "demo-hinglish-5"
    res = None
    for msg in messages:
        res = store.handle_customer_message(sid, cid, msg, now_ist_override=clock)
    assert res is not None
    return res["snapshot"]["details"][cid]


_NON_OPTOUT_KEEP_CASES = [
    # English informational & conditional questions
    "Can I opt out later?",
    "Do I have to unsubscribe?",
    "What if I opt out?",
    "What happens if I opt out later?",
    "If I unsubscribe will my order be delivered?",
    "Will I still get my package if I opt out?",
    "How does unsubscribe work?",
    "When can I opt out?",
    # Hinglish informational & conditional questions
    "kya main baad mein opt out kar sakta hoon?",
    "kya mujhe unsubscribe karna zaroori hai?",
    "opt out karne se kya hoga?",
    "agar main unsubscribe karu toh delivery hogi kya?",
    # Hindi informational & conditional questions
    "क्या मैं बाद में opt out कर सकता हूँ?",
    "क्या मुझे अनसब्सक्राइब करना ज़रूरी है?",
    "ऑप्ट आउट करने से क्या होगा?",
    "अगर मैं मैसेज बंद करूं तो डिलीवरी मिलेगी क्या?",
    # English, Hinglish, and Hindi consent-retention negations
    "Please don't opt me out",
    "Never unsubscribe me from delivery updates",
    "No need to opt out",
    "mujhe opt out nahi karna hai",
    "mujhe unsubscribe mat karna",
    "updates band mat karna",
    "मुझे ऑप्ट आउट नहीं करना है",
    "कृपया मेरे मैसेज बंद मत कीजिए",
]


@pytest.mark.parametrize("text", _NON_OPTOUT_KEEP_CASES)
def test_multilingual_opt_out_info_and_negation_preserves_consent(text: str) -> None:
    """Informational/conditional questions and negations must never opt out, yet immediate STOP afterwards still works."""
    before = _run_turns(text)
    assert not before["shipment"]["opted_out"]
    assert not before["idempotency_records"]

    after_stop = _run_turns(text, "STOP")
    assert after_stop["shipment"]["opted_out"]
    assert after_stop["conversation"]["resolved_outcome"] == "opt_out"


_CONDITIONAL_PENDING_NO_BOOKING = [
    "yes only if I do not have to opt out",
    "haan but unsubscribe mat karna",
    "yes if I can still opt out later",
    "haan lekin agar opt out karna ho toh kaise karu?",
    "हाँ लेकिन अभी कन्फर्म मत करना",
    "yes wait I might opt out later",
]


@pytest.mark.parametrize("text", _CONDITIONAL_PENDING_NO_BOOKING)
def test_conditional_opt_out_remarks_do_not_book_or_opt_out(text: str) -> None:
    """Conditional opt-out caveats on pending confirmation must neither book nor opt out."""
    detail = _run_turns("kal morning", text)
    assert not detail["shipment"]["opted_out"]
    assert not detail["idempotency_records"]
    assert detail["conversation"]["state"] in {"awaiting_confirmation", "awaiting_reply"}

    # Even if the customer replies 'yes' to the resulting deferral/clarification prompt,
    # it must not confirm the deferred reattempt blindly.
    if detail["conversation"]["state"] == "awaiting_reply":
        follow_up = _run_turns("kal morning", text, "yes")
        assert not follow_up["shipment"]["opted_out"]
        assert not follow_up["idempotency_records"]


_EXPLICIT_OPTOUT_CASES = [
    "STOP",
    "STOP please",
    "Please opt me out right now",
    "Unsubscribe me immediately",
    "mujhe opt out kar do",
    "abhi unsubscribe karo",
    "ab msg mat bhejna",
    "कृपया मुझे अब कोई संदेश मत भेजो",
]


@pytest.mark.parametrize("text", _EXPLICIT_OPTOUT_CASES)
def test_explicit_multilingual_opt_out_honored_immediately(text: str) -> None:
    """Explicit EN/HI/Hinglish opt-out requests must execute immediately and block later booking attempts."""
    detail = _run_turns("kal morning", text, "yes")
    assert detail["shipment"]["opted_out"]
    assert detail["conversation"]["resolved_outcome"] == "opt_out"
    assert [r["action_type"] for r in detail["idempotency_records"]] == ["opt_out"]


@pytest.mark.parametrize("question", [
    'How do I unsubscribe from SMS?',
    'Will I lose tracking if I opt out?',
    'Does opting out cancel the delivery?',
    'Where is the unsubscribe button?',
    'Is it mandatory to unsubscribe?',
    'What is opt out?',
    'Can I unsubscribe after delivery?',
    'Please explain how to opt out',
    'What happens when I unsubscribe?',
    'Is there an opt out option?',
    'I am not sure whether to unsubscribe',
    "I haven't decided whether to opt out",
    'unsubscribe ka matlab kya hai?',
    'opt out karne se delivery cancel hogi kya?',
    'अगर मैं unsubscribe करूँ तो क्या होगा?',
    'मुझे opt out नहीं करना है',
])
def test_optout_mention_is_not_a_shipment_command(question: str) -> None:
    detail = _run_turns(question)
    assert not detail["shipment"]["opted_out"]
    assert not detail["idempotency_records"]
    assert detail["conversation"].get("pending_action") != "rto"
    assert _run_turns(question, "STOP")["shipment"]["opted_out"]


@pytest.mark.parametrize("text", [
    "How do I unsubscribe from SMS?", "What is opt out?", "How can I stop receiving messages?",
    "Please tell me how to stop messages", "Does opting out cancel the delivery?",
])
def test_preference_question_cannot_confirm_an_old_booking(text: str) -> None:
    assert not _run_turns("kal morning", text, "yes")["idempotency_records"]
    assert _run_turns("kal morning", text, "kal evening", "yes")["conversation"]["resolved_outcome"] == "reattempt"


@pytest.mark.parametrize("text", [
    "Please unsubscribe me, thank you", "Unsubscribe my number", "Please unsubscribe, thanks",
    "Can you unsubscribe me?", "Could you please opt me out?",
    "क्या आप मैसेज बंद कर सकते हैं?",
])
def test_direct_requests_with_polite_language(text: str) -> None:
    assert _run_turns("kal morning", text, "yes")["shipment"]["opted_out"]


@pytest.mark.parametrize("text", [
    "क्या मैं मैसेज बंद कर सकता हूँ?",
    "संदेश बंद करने से डिलीवरी रुकेगी क्या?",
])
def test_hindi_message_stop_questions_preserve_consent(text: str) -> None:
    detail = _run_turns(text)
    assert not detail["shipment"]["opted_out"]
    assert not detail["idempotency_records"]
    assert _run_turns(text, "STOP")["shipment"]["opted_out"]


def test_preference_question_during_pending_rto_defers_rto() -> None:
    detail = _run_turns("cancel order", "What is opt out?", "yes")
    assert not detail["shipment"]["opted_out"]
    assert not detail["idempotency_records"]
    reconfirmed = _run_turns("cancel order", "What is opt out?", "cancel order", "yes")
    assert reconfirmed["conversation"]["resolved_outcome"] == "rto"

