"""Offline acceptance tests using only the demo session."""
from datetime import datetime
from zoneinfo import ZoneInfo
import pytest
from app.conversation.adapters.demo_repository import DemoSessionStore

def turns(*messages):
    store = DemoSessionStore()
    sid = store.create_session()["session_id"]
    clock = datetime(2026, 12, 25, 10, tzinfo=ZoneInfo("Asia/Kolkata"))
    cid = "demo-hinglish-5"
    for msg in messages:
        response = store.handle_customer_message(sid, cid, msg, now_ist_override=clock)
    return response["snapshot"]["details"][cid]

@pytest.mark.parametrize("question", ["How do I opt out?", "What happens if I unsubscribe?", "How can I unsubscribe from updates?",
    "Can I opt out later?", "Do I have to unsubscribe?", "Could we opt-out from updates later?",
    "May I unsubscribe at any time?", "Is it possible to unsubscribe?", "Do we need to opt out?",
    "When can I unsubscribe?", "Will it be possible to opt out in the future?"])
def test_information_only(question):
    info = turns(question)
    assert not info["shipment"]["opted_out"]
    assert not info["idempotency_records"]
    assert turns(question, "STOP")["shipment"]["opted_out"]

@pytest.mark.parametrize("later", ["maybe later", "yes but baad me dekhna"])
def test_deferred_confirmation(later):
    assert not turns("kal morning", later, "yes")["idempotency_records"]
    assert turns("kal morning", later, "kal evening", "yes")["conversation"]["resolved_outcome"] == "reattempt"
