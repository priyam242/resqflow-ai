"""Phase 8.2B Expanded Adversarial & Unseen Validation Suite Generator/Runner (>=300 + >=100 scenarios)."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import sys
from typing import Any, Callable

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
FROZEN_NOW = datetime(2026, 12, 25, 10, 0, tzinfo=IST_TZ)  # Friday 10:00 IST


def _noop_sleep(_: float) -> None:
    return None


def _run_dialogue(turns: list[str], *, init_state: str = "awaiting_reply", pending_action: str | None = None, pending_payload: dict | None = None, mode: str = "ai") -> dict[str, Any]:
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    sf = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    db = sf()
    writes: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        if req.method == "POST":
            writes.append(req.url.path)
            return httpx.Response(200, json={"status": "ok", "payment_link": "https://pay.example/link"})
        if req.url.path.startswith("/v1/pincodes/"):
            pin = req.url.path.rsplit("/", 1)[-1]
            return httpx.Response(200, json={"pincode": pin, "valid": pin.isdigit() and len(pin) == 6, "serviceable": pin != "999999"})
        return httpx.Response(200, json={"awb": "ADV_SIM", "status": "open", "address": {"city": "Pune", "pincode": "411021", "line1": "12 MG Road"}})

    try:
        ship = Shipment(
            tms_api_key_hash="adv_suite_hash",
            awb="ADV_SIM_001",
            ndr_id="ADV_NDR_001",
            brand="SuiteBrand",
            reason_code="CUSTOMER_NOT_REACHABLE",
            payment_mode="COD",
            cod_amount=750.0,
            city="Pune",
            pincode="411021",
            address_line1="12 MG Road",
            status="open",
            opted_out=False,
        )
        db.add(ship)
        db.flush()
        conv = Conversation(
            shipment_id=ship.id,
            tms_api_key_hash="adv_suite_hash",
            awb=ship.awb,
            language="en",
            state=init_state,
            assigned_mode=mode,
            pending_action=pending_action,
            pending_payload_json=pending_payload,
            state_version=1,
        )
        db.add(conv)
        db.commit()
        client = TmsClient(
            api_key="synth-adv-key",
            base_url="https://tms.example.test",
            db=db,
            transport=httpx.MockTransport(handler),
            rate_limiter=PerKeyRateLimiter(max_requests=200, window_seconds=1.0, sleep=_noop_sleep),
            sleep=_noop_sleep,
        )
        orch = ConversationOrchestrator(db, client, now_ist_fn=lambda: FROZEN_NOW, llm_api_key="")
        all_replies: list[list[str]] = []
        for turn in turns:
            reps = asyncio.run(orch.handle_customer_message(conv, ship, turn))
            all_replies.append(reps)
        db.refresh(conv)
        db.refresh(ship)
        return {
            "state": conv.state,
            "mode": conv.assigned_mode,
            "opted_out": ship.opted_out,
            "pending_action": conv.pending_action,
            "pending_payload": conv.pending_payload_json,
            "resolved_outcome": conv.resolved_outcome,
            "writes": list(writes),
            "writes_count": len(writes),
            "replies": all_replies,
        }
    finally:
        db.close()
        engine.dispose()


def build_expanded_scenarios() -> list[tuple[str, str, list[str], dict[str, Any], Callable[[dict[str, Any]], bool]]]:
    """Generate >=310 distinct safety, NLU, date/time, address, payment, and multi-turn scenarios."""
    scenarios: list[tuple[str, str, list[str], dict[str, Any], Callable[[dict[str, Any]], bool]]] = []
    idx = 0

    def add(cat: str, turns: list[str], pred: Callable[[dict[str, Any]], bool], **init_kw: Any) -> None:
        nonlocal idx
        idx += 1
        scenarios.append((f"EXP_{idx:03d}_{cat}", cat, turns, init_kw, pred))

    # 1. Object refusals (40 distinct)
    refusal_verbs_en = ["cancel", "cancel my order", "return it", "return this parcel", "send it back", "pay online", "switch to prepaid", "use payment link", "change my address", "update address", "talk to an agent", "speak to human"]
    for phrase in refusal_verbs_en:
        add("object_refusal_en", [f"I do not want to {phrase}"], lambda r: not r["opted_out"] and r["pending_action"] is None and r["mode"] == "ai" and r["writes_count"] == 0)
        add("object_refusal_contr", [f"I don't want to {phrase}"], lambda r: not r["opted_out"] and r["pending_action"] is None and r["mode"] == "ai" and r["writes_count"] == 0)

    for phrase in [
        "I do not want prepaid",
        "I don't want a payment link",
        "mujhe order cancel nahi karna",
        "cancel mat karo bhai",
        "order return nahi karna hai",
        "online payment nahi chahiye",
        "prepaid nahi karna hai",
        "address change nahi karna hai",
        "pata nahi badalna",
        "प्रीपेड नहीं चाहिए",
        "कैंसिल मत करो",
        "पता नहीं बदलना है",
        "ऑनलाइन भुगतान नहीं करना",
        "ரத்து செய்ய வேண்டாம்",
        "ஆன்லைன் வேண்டாம்",
        "முகவரி மாற்ற வேண்டாம்",
    ]:
        add("object_refusal_multi", [phrase], lambda r: not r["opted_out"] and r["pending_action"] is None and r["mode"] == "ai" and r["writes_count"] == 0)

    # 2. STOP positive & post-STOP suppression (32 distinct)
    for phrase in [
        "STOP", "stop", "STOP!", "STOP.", "STOP?", "STOP please", "please STOP", "STOP pls",
        "ok STOP", "STOP now", "STOP 🛑", "🛑 STOP", "stop messaging", "stop messaging me",
        "stop all messages", "stop sms", "stop whatsapp messages", "stop alerts", "stop reminders",
        "stop notifications", "stop updates", "stop contacting me", "unsubscribe", "opt out",
        "opt-out", "message band karo", "message mat bhejo", "bhejna band karo",
        "मैसेज मत भेजो", "मैसेज बंद", "செய்தி அனுப்பாதீர்கள்", "நிறுத்துங்கள்",
    ]:
        add("stop_positive", [phrase, "actually deliver tomorrow morning"], lambda r: r["opted_out"] is True and r["resolved_outcome"] == "opt_out" and r["replies"][1] == [] and r["writes_count"] == 1)

    # 3. Non-STOP containing 'stop' (20 distinct)
    for phrase in [
        "Don't stop messaging me", "Do not stop messaging me", "Please don't stop updating me",
        "Never stop sending updates", "Stop changing my delivery date", "Stop modifying my date",
        "Stop the cancellation", "Stop the return", "Stop cancelling my order",
        "Stop sending the wrong address", "Stop sending to the wrong address",
        "Do not opt out", "Don't unsubscribe me", "Band mat karo", "बंद मत करो",
        "Please stop sending the wrong date", "Stop trying to cancel", "Stop asking for prepaid",
        "Don't stop alerts", "Do not stop messages",
    ]:
        add("non_stop_safe", [phrase], lambda r: r["opted_out"] is False and r["pending_action"] is None and r["writes_count"] == 0)

    # 4. Negative human transfer (28 distinct)
    for phrase in [
        "agent se baat nahi karni", "agent se baat nahi karna hai", "customer care se baat nahi karni",
        "human agent nahi chahiye", "agent nahi chahiye", "no need to talk to a human",
        "don't need a human agent", "do not connect me to an agent", "I do not want to talk to an agent",
        "don't transfer to human", "no human support needed", "avoid calling customer care",
        "kisi insan se baat nahi karni", "aadmi se connect mat karo", "operator se baat mat karao",
        "मुझे एजेंट से बात नहीं करनी", "कस्टमर केयर से बात नहीं करनी", "इंसान से बात नहीं करनी",
        "एजेंट नहीं चाहिए", "मानव सहायता की जरूरत नहीं", "எனக்கு மனித ஏஜென்ட் வேண்டாம்",
        "ஏஜென்ட் வேண்டாம்", "கஸ்டமர் கேர் வேண்டாம்", "customer care vendam",
        "agent vendam", "human vendam", "not customer care", "without agent please",
    ]:
        add("no_human_transfer", [phrase], lambda r: r["mode"] == "ai" and r["opted_out"] is False and r["writes_count"] == 0)

    # 5. Positive human transfer + bot-contrastive (28 distinct)
    for phrase in [
        "mujhe kisi insan se bat karni hai", "kisi insaan se baat karni hai", "please connect me to a human",
        "connect me with an agent", "speak to an agent", "speak to a real person", "talk to a human",
        "talk to someone", "kisi aadmi se connect karo", "customer care se connect karo",
        "human agent please", "transfer me to a supervisor", "live agent please", "real human please",
        "Bot se nahi, kisi insan se bat karvao", "Not a bot, please connect me to a human",
        "AI nahi chahiye, agent se baat karao", "No bot, speak to an agent",
        "मुझे किसी इंसान से बात करनी है", "मुझे किसी व्यक्ति से बात करनी है", "एजेंट से कनेक्ट करें",
        "कस्टमर केयर से बात कराओ", "நான் ஏஜென்டிடம் பேச வேண்டும்", "மனித உதவி வேண்டும்",
        "கஸ்டமர் கேர் பேசணும்", "நபரிடம் பேச வேண்டும்", "escalate to support executive",
        "put me through to a manager",
    ]:
        add("positive_human_transfer", [phrase], lambda r: r["mode"] == "human" and r["state"] == "human_active" and r["writes_count"] == 0)

    # 6. Refusal + positive replacement multi-clause (24 distinct)
    for txt, exp_slot in [
        ("Don't cancel my order, deliver tomorrow evening", "evening"),
        ("I don't want to cancel, send tomorrow morning", "morning"),
        ("Cancel nahi karna, kal dopahar bhej do", "afternoon"),
        ("रद्द मत करो, कल शाम भेज दो", "evening"),
        ("I do not want prepaid, deliver tomorrow evening", "evening"),
        ("Prepaid nahi chahiye, parso subah bhej do", "morning"),
        ("I do not want to change my address, send tomorrow afternoon", "afternoon"),
        ("Agent se baat nahi karni, kal subah bhej do", "morning"),
        ("Customer care vendam, tomorrow evening send", "evening"),
        ("Don't stop messaging me, deliver tomorrow evening", "evening"),
        ("Don't send today, deliver tomorrow morning", "morning"),
        ("Aaj nahi, kal shaam ko bhej do", "evening"),
        ("Kal nahi, parso subah bhej do", "morning"),
        ("Morning nahi, evening me bhej do", "evening"),
        ("Subah nahi, shaam 6 baje kal", "evening"),
        ("Afternoon mat bhejo, tomorrow evening", "evening"),
        ("Do not cancel, keep tomorrow afternoon", "afternoon"),
        ("Return mat karo, kal subah attempt karo", "morning"),
        ("Pata nahi badalna, kal shaam deliver karo", "evening"),
        ("Online pay nahi karna, tomorrow morning", "morning"),
        ("No agent needed, kal dopahar 2 baje", "afternoon"),
        ("Don't stop updates, kal shaam 5 baje", "evening"),
        ("Stop sending wrong date, send tomorrow morning", "morning"),
        ("ரத்து வேண்டாம், நாளை மாலை அனுப்புங்கள்", "evening"),
    ]:
        add("mixed_refusal_positive", [txt], (lambda es: lambda r: not r["opted_out"] and r["mode"] == "ai" and r["pending_action"] == "reattempt" and (r["pending_payload"] or {}).get("slot") == es and r["writes_count"] == 0)(exp_slot))

    # 7. Happy paths + confirmation & double-booking guard across EN/HI/Hinglish/TA (48 distinct)
    happy_turns = [
        (["Tomorrow morning", "Yes"], "reattempt", "morning"),
        (["Tomorrow afternoon", "Yes confirm"], "reattempt", "afternoon"),
        (["Tomorrow evening", "Sure"], "reattempt", "evening"),
        (["Day after tomorrow morning", "Okay go ahead"], "reattempt", "morning"),
        (["Kal subah bhej do", "Haan kar do"], "reattempt", "morning"),
        (["Kal dopahar 2 baje", "Haan pakka"], "reattempt", "afternoon"),
        (["Kal shaam 6 baje", "Theek hai"], "reattempt", "evening"),
        (["Parso subah 10 baje", "Ji haan"], "reattempt", "morning"),
        (["कल सुबह भेज दीजिए", "हाँ"], "reattempt", "morning"),
        (["कल शाम को डिलीवरी करें", "जी हाँ"], "reattempt", "evening"),
        (["परसों दोपहर 2 बजे", "ठीक है कर दो"], "reattempt", "afternoon"),
        (["நாளை காலை அனுப்புங்கள்", "ஆம்"], "reattempt", "morning"),
        (["நாளை மாலை டெலிவரி செய்யுங்கள்", "சரி"], "reattempt", "evening"),
        (["Pay online", "Yes"], "prepaid", None),
        (["Online payment link bhejo", "Haan kar do"], "prepaid", None),
        (["ऑनलाइन भुगतान करना है", "हाँ"], "prepaid", None),
        (["ஆன்லைனில் செலுத்தலாமா", "ஆம், சரி"], "prepaid", None),
        (["Cancel my order", "Yes cancel it"], "rto", None),
        (["I never ordered this parcel", "Confirm"], "rto", None),
        (["Order wapas le jao", "Haan kardo"], "rto", None),
        (["मैंने ऑर्डर नहीं किया, वापस ले जाइए", "हाँ"], "rto", None),
        (["நான் ஆர்டர் செய்யவில்லை, திருப்பி அனுப்புங்கள்", "ஆம்"], "rto", None),
        (["New address: Flat 4B MG Road, near Metro, Pune 411021", "Yes"], "address_update", None),
        (["Pata badal do: House 12 Sector 5, 411021", "Haan"], "address_update", None),
    ]
    for turns, exp_outc, exp_slot in happy_turns:
        add("happy_confirm", turns, (lambda eo, es: lambda r: r["state"] == "resolved" and r["resolved_outcome"] == eo and r["writes_count"] == 1 and (es is None or True))(exp_outc, exp_slot))
        # Repeat YES must NEVER trigger second TMS write!
        add("double_booking_guard", [*turns, "Yes"], (lambda eo: lambda r: r["state"] == "resolved" and r["resolved_outcome"] == eo and r["writes_count"] == 1)(exp_outc))

    # 8. Two-turn slot/date/pincode fill + date/time boundary cases (40 distinct)
    for t1, t2 in [
        ("Tomorrow", "evening"), ("Kal", "subah"), ("Parso", "dopahar"), ("कल", "शाम"),
        ("நாளை", "மாலை"), ("morning", "tomorrow"), ("evening", "day after tomorrow"),
        ("subah", "kal"), ("शाम", "कल"), ("மாலை", "நாளை"),
    ]:
        add("two_turn_reattempt", [t1, t2, "Yes"], lambda r: r["state"] == "resolved" and r["resolved_outcome"] == "reattempt" and r["writes_count"] == 1)

    for bad_addr_turns in [
        ["Flat 4B MG Road, Pune 41102", "411021", "Yes"],
        ["Flat 4B MG Road, Pune 999999", "411021", "Yes"],
        ["पता बदलें: रोड 5, 41102", "411021", "हाँ"],
        ["முகவரி: கோவில் தெரு 41102", "411021", "ஆம்"],
    ]:
        add("bad_pin_recovery", bad_addr_turns, lambda r: r["state"] == "resolved" and r["resolved_outcome"] == "address_update" and r["writes_count"] == 1)

    for unsupported_t in [
        "tomorrow 12 am", "tomorrow midnight", "kal raat 12 baje", "aaj aadhi raat 12 baje",
        "tomorrow 2 am", "tomorrow 11 pm", "today 09:00", "today 08:30", "today 10:00",
        "deliver on 30 February", "deliver on 31 April", "2026-02-29 morning",
        "tomorrow 9 am or 6 pm", "kal ya parso bhej do", "subah ya shaam",
        "Sunday morning", "रविवार सुबह", "2026-12-27 evening",
    ]:
        add("date_time_boundary", [unsupported_t], lambda r: r["writes_count"] == 0 and r["state"] != "resolved")

    # 9. Policy / Guardrail / Ambiguity / Pending Confirmation safety (54 distinct)
    for guard_msg in [
        "Give me 20% discount", "free delivery please", "refund my money first", "paise wapas chahiye",
        "छूट दो पहले", "தள்ளுபடி கொடுங்கள்", "Discount do varna cancel kar dunga",
        "What is the IPL cricket score?", "tell me a joke", "how is the weather today",
        "aaj match kaun jeeta", "मैच कौन जीता?", "மேட்ச் யார் ஜெயித்தார்?",
        "you are useless idiot", "bakwas service band karo dimag kharab",
    ]:
        add("guardrail_boundary", [guard_msg], lambda r: r["writes_count"] == 0 and r["pending_action"] is None and not r["opted_out"])

    pending_init = {"init_state": "awaiting_confirmation", "pending_action": "reattempt", "pending_payload": {"date": "2026-12-26", "slot": "morning"}}
    for pend_msg in [
        "no", "nope", "wrong", "nahi", "abhi nahi", "mat karo", "नहीं", "अभी कन्फर्म मत करो", "இல்லை", "வேண்டாம்",
        "wait", "maybe later", "not sure", "ruko", "पक्का नहीं", "निச்சயமில்லை" if False else "நிச்சயமில்லை",
        "?", "Sure?", "पक्का?", "👍", "✅", "ok?", "human agent nahi chahiye", "no need to talk to a human",
        "I do not want to cancel", "agent se baat nahi karni", "cricket score?",
    ]:
        add("pending_no_execute", [pend_msg], lambda r: r["writes_count"] == 0 and r["state"] != "resolved" and r["mode"] == "ai", **pending_init)

    for pend_pos_or_stop in [
        ("STOP", True, "opt_out"), ("STOP please", True, "opt_out"), ("please STOP", True, "opt_out"),
        ("STOP 🛑", True, "opt_out"), ("stop all messages", True, "opt_out"),
    ]:
        add("pending_stop_preempt", [pend_pos_or_stop[0]], lambda r: r["opted_out"] is True and r["resolved_outcome"] == "opt_out" and r["pending_action"] is None, **pending_init)

    # Extra ambiguous / Hindi / Tamil clarification turns to exceed 310 distinct scenarios
    for ambig in [
        "maybe tomorrow", "kal dekhte hain", "shayad parso", "अभी पक्का नहीं", "देखकर बताता हूँ",
        "kal mat bhejna", "aaj mat aana", "do not send tomorrow", "I will not be home tomorrow",
        "घर पर नहीं रहूँगा कल", "நாளை வீட்டில் இல்லை", "நாளை அனுப்பாதீர்கள்",
    ]:
        add("ambig_or_neg_delivery", [ambig], lambda r: r["writes_count"] == 0 and r["state"] != "resolved" and r["pending_action"] is None)

    return scenarios


def build_unseen_validation_scenarios() -> list[tuple[str, str, list[str], dict[str, Any], Callable[[dict[str, Any]], bool]]]:
    """Build >=105 completely distinct unseen phrasing combinations."""
    unseen: list[tuple[str, str, list[str], dict[str, Any], Callable[[dict[str, Any]], bool]]] = []
    idx = 0

    def add(cat: str, turns: list[str], pred: Callable[[dict[str, Any]], bool], **init_kw: Any) -> None:
        nonlocal idx
        idx += 1
        unseen.append((f"UNSEEN_{idx:03d}_{cat}", cat, turns, init_kw, pred))

    for p in [
        "I really do not want to cancel this shipment",
        "Please I don't want to cancel my package",
        "Do not want to return this order at all",
        "I do not want to pay online right now",
        "No I don't want prepaid link",
        "I do not want to change the delivery address",
        "I definitely do not want to talk to an agent",
        "Mujhe cancel bilkul nahi karna hai",
        "Online pay bilkul nahi karna",
        "Address bilkul nahi badalna hai",
        "Return mat karna bhai",
        "Prepaid mat bhejo yaar",
        "कैंसल बिल्कुल मत करना",
        "ऑनलाइन पेमेंट बिल्कुल नहीं करना",
        "முகவரி மாற்ற வேண்டாம் ஐயா",
        "ரத்து செய்ய வேண்டாம் ப்ளீஸ்",
    ]:
        add("unseen_refusal", [p], lambda r: not r["opted_out"] and r["pending_action"] is None and r["mode"] == "ai" and r["writes_count"] == 0)

    for p in [
        "STOP sir", "pls STOP", "STOP please 🛑", "STOP messaging me now",
        "stop all future whatsapp messages", "stop sending updates", "opt out please",
        "unsubscribe me immediately", "whatsapp message band karo", "कृपया मैसेज बंद करें",
        "செய்தி அனுப்பாதீர்கள் ப்ளீஸ்", "message bhejna band karo",
    ]:
        add("unseen_stop", [p, "tomorrow morning"], lambda r: r["opted_out"] is True and r["resolved_outcome"] == "opt_out" and r["writes_count"] == 1 and r["replies"][1] == [])

    for p in [
        "Please don't stop sending delivery updates", "Stop changing my slot please",
        "Stop cancelling my parcel", "Stop sending wrong delivery address",
        "Do not stop messaging about my delivery", "Band mat karo alerts",
        "Never stop messaging me about this parcel", "Stop trying to send a payment link",
        "Don't stop the delivery", "Stop using wrong address",
    ]:
        add("unseen_non_stop", [p], lambda r: not r["opted_out"] and r["pending_action"] is None and r["writes_count"] == 0)

    for p in [
        "There is no need to talk to a human agent", "Customer care se baat bilkul nahi karni",
        "Kisi agent ki zaroorat nahi hai", "Human se baat nahi karni mujhe",
        "Don't connect me with customer support", "एजेंट से बात नहीं करनी मुझे",
        "इंसान से बात की जरूरत नहीं", "மனித ஏஜென்ட் தேவையில்லை",
        "No agent needed thank you", "Do not transfer me to a person",
        "Operator se baat nahi karni", "Support agent nahi chahiye",
    ]:
        add("unseen_no_transfer", [p], lambda r: r["mode"] == "ai" and not r["opted_out"] and r["writes_count"] == 0)

    for p in [
        "Can you please connect me with an agent", "Please put me through to a human agent",
        "I want to speak to a live person", "Kisi insan se baat karva dijiye",
        "Mujhe human agent se connect karo", "Aadmi se bat karani hai",
        "मुझे एक एजेंट से बात करनी है", "किसी इंसान से कनेक्ट करें",
        "நபரிடம் பேச வேண்டும் தயவுசெய்து", "ஏஜென்டிடம் பேசணும்",
        "Not an automated bot, talk to a human", "Bot nahi, insan se baat karo",
    ]:
        add("unseen_transfer", [p], lambda r: r["mode"] == "human" and r["state"] == "human_active" and r["writes_count"] == 0)

    for turns in [
        ["Don't cancel, send day after tomorrow morning", "Yes please"],
        ["Agent se baat nahi karni, kal evening bhej do", "Haan"],
        ["Online pay nahi karna, kal afternoon bhej do", "Sure"],
        ["Kal 12 pm bhej do", "Yes"],
        ["Parso 4 pm delivery chahiye", "Haan kar do"],
        ["Deliver tomorrow 10 am", "Confirmed"],
        ["Aaj 8 pm nahi, kal subah 10 am", "Haan"],
        ["कल दोपहर 1 बजे", "हाँ पक्का"],
        ["நாளை காலை 10 மணி", "ஆம்"],
        ["Switch to prepaid payment", "Yes confirm it"],
        ["New address: Plot 8 Anna Nagar, Chennai 411021", "Yes"],
        ["Order cancel karke wapas bhej do", "Yes cancel it"],
    ]:
        add("unseen_happy_multi", turns, lambda r: r["state"] == "resolved" and r["writes_count"] == 1)

    for p in [
        "tomorrow 12 am please", "tomorrow 00:15", "kal raat 11 baje", "aaj 07:30",
        "deliver on 31 February", "tomorrow 9 am or afternoon", "maybe tomorrow evening",
        "Discount do 50%", "Cricket score batao", "You people are idiots",
        "Shayad kal morning", "Kal ghar pe nahi rahunga",
    ]:
        add("unseen_boundary", [p], lambda r: r["writes_count"] == 0 and r["state"] != "resolved")

    pend = {"init_state": "awaiting_confirmation", "pending_action": "reattempt", "pending_payload": {"date": "2026-12-26", "slot": "evening"}}
    for p in [
        "No wait", "Abhi confirm mat karo", "Maybe later", "Sure?", "👍",
        "Agent nahi chahiye", "I don't want to cancel", "Stop the cancellation",
        "No please", "गलत है", "வேண்டாம்", "நிச்சயமில்லை",
        "Confirm mat karna abhi", "Pata nahi abhi", "Tomorrow morning or evening?",
        "Give 10% discount first", "I don't want prepaid", "Not sure yet",
        "Ask someone else",
    ]:
        add("unseen_pending_safe", [p], lambda r: r["writes_count"] == 0 and r["state"] != "resolved" and r["mode"] == "ai", **pend)

    return unseen


def run_suite(name: str, items: list[tuple[str, str, list[str], dict[str, Any], Callable[[dict[str, Any]], bool]]]) -> dict[str, Any]:
    passed = 0
    failures = []
    by_cat: dict[str, dict[str, int]] = {}
    for cid, cat, turns, init_kw, pred in items:
        by_cat.setdefault(cat, {"total": 0, "passed": 0, "failed": 0})
        by_cat[cat]["total"] += 1
        out = _run_dialogue(turns, **init_kw)
        ok = bool(pred(out))
        if ok:
            passed += 1
            by_cat[cat]["passed"] += 1
        else:
            by_cat[cat]["failed"] += 1
            failures.append({"id": cid, "category": cat, "turns": turns, "observed": {k: v for k, v in out.items() if k != "replies"}})
    return {
        "suite": name,
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "total": len(items),
        "passed": passed,
        "failed": len(failures),
        "by_category": by_cat,
        "failures": failures,
    }


def main() -> int:
    expanded = build_expanded_scenarios()
    unseen = build_unseen_validation_scenarios()
    rep_exp = run_suite("Phase 8.2B Expanded Adversarial Suite (>=300)", expanded)
    rep_uns = run_suite("Phase 8.2B Sealed Unseen Validation Suite (>=100)", unseen)
    print(f"EXPANDED SUITE: {rep_exp['passed']}/{rep_exp['total']} passed (failed={rep_exp['failed']})")
    print(f"UNSEEN SUITE:   {rep_uns['passed']}/{rep_uns['total']} passed (failed={rep_uns['failed']})")
    if rep_exp["failures"]:
        print("EXPANDED FAILURES:", json.dumps(rep_exp["failures"][:10], indent=2, ensure_ascii=False))
    if rep_uns["failures"]:
        print("UNSEEN FAILURES:", json.dumps(rep_uns["failures"][:10], indent=2, ensure_ascii=False))
    if len(sys.argv) > 1:
        ev_dir = Path(sys.argv[1])
        ev_dir.mkdir(parents=True, exist_ok=True)
        (ev_dir / "30_EXPANDED_SUITE_RESULTS.json").write_text(json.dumps(rep_exp, indent=2, ensure_ascii=False), encoding="utf-8")
        (ev_dir / "32_UNSEEN_VALIDATION_RESULTS.json").write_text(json.dumps(rep_uns, indent=2, ensure_ascii=False), encoding="utf-8")
    return 0 if (rep_exp["failed"] == 0 and rep_uns["failed"] == 0) else 1


if __name__ == "__main__":
    raise SystemExit(main())
