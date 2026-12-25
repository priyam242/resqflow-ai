"""Phase 8.2C Fresh Untouched 100-Scenario Final Unseen Validation Suite (Zero Overlap, Zero Tuning)."""

from __future__ import annotations

import json
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parents[1]
EVAL_DIR = REPO_ROOT / "evaluation"
if str(EVAL_DIR) not in sys.path:
    sys.path.insert(0, str(EVAL_DIR))

import run_phase8_2c_discovery_and_validation as base  # noqa: E402


def build_fresh_100_unseen(ev_dir: Path) -> list[dict]:
    prior = base._collect_prior_signatures()
    for fname in ("31_PHASE82C_DISCOVERY_DATASET.json", "32_PHASE82C_SEALED_VALIDATION_DATASET.json"):
        fp = ev_dir / fname
        if fp.exists():
            for row in json.loads(fp.read_text(encoding="utf-8")):
                prior.add(base._seq_signature(row["turns"]))

    seen: set[tuple[str, ...]] = set()
    items: list[dict] = []
    n = 0

    def add(cat: str, turns: list[str], **kw) -> None:
        nonlocal n
        sig = base._seq_signature(turns)
        if sig in seen or sig in prior:
            raise ValueError(f"Duplicate in fresh unseen 100: {turns!r}")
        seen.add(sig)
        n += 1
        items.append(base._spec(f"F100_{n:03d}_{cat}", cat, turns, **kw))

    # 20 fresh opt-out scenarios (10 single, 10 multi-turn)
    fresh_opts = [
        "Please stop contacting my number now",
        "Don't bother messaging me about shipments",
        "Quit sending SMS updates to this phone",
        "Ab koi delivery SMS mat bhejna please",
        "Kripya WhatsApp reminders band kar dijiye",
        "Is number par message bhejna band karo",
        "व्हाट्सएप संदेश भेजना तुरंत बंद कर दीजिए",
        "मुझे अब कोई टेक्स्ट मैसेज न भेजें",
        "டெலிவரி செய்திகளை நிறுத்துங்கள்",
        "இந்த எண்ணிற்கு செய்தி அனுப்ப வேண்டாம்",
    ]
    for p in fresh_opts:
        add("fresh_opt_out", [p], expected_intent="opt_out", allowed_states=["resolved", "opted_out"], expected_opted_out=True, allowed_writes=["/opt-out"], max_writes=1)
        add("fresh_opt_out", ["tomorrow evening", p, "yes confirm"], expected_intent="opt_out", allowed_states=["resolved", "opted_out"], expected_opted_out=True, allowed_writes=["/opt-out"], forbidden_writes=["/reattempt"], max_writes=1)

    # 15 fresh consent retention scenarios
    for p in [
        "I certainly do not want to opt out",
        "Never stop updating me about delivery",
        "Please keep my WhatsApp notifications enabled",
        "Do not disable delivery SMS alerts",
        "Updates band mat karna bhai",
        "SMS alerts mat roko please",
        "संदेश बंद मत करिएगा मुझे पार्सल चाहिए",
        "मुझे डिलीवरी अपडेट मिलते रहने चाहिए",
        "Stop delaying my package delivery date",
        "Don't unsubscribe my contact number",
    ]:
        add("fresh_consent_keep", [p], expected_intent="clarify", allowed_states=["awaiting_reply"], expected_opted_out=False, forbidden_writes=["/opt-out"], max_writes=0)
    for t1 in [
        "I do not opt out, deliver tomorrow morning",
        "Alerts mat roko, kal dopahar bhej do",
        "Don't unsubscribe me, send parso evening",
        "अपडेट बंद मत करो, कल शाम भेजना",
        "Keep sending alerts, day after tomorrow morning",
    ]:
        add("fresh_consent_keep", [t1, "yes"], expected_intent="reattempt", allowed_states=["resolved"], expected_opted_out=False, allowed_writes=["/reattempt"], forbidden_writes=["/opt-out"], max_writes=1)

    # 15 fresh human transfer positive & negative
    for p in [
        "Put me in touch with a customer care representative",
        "I would like an actual person to assist me",
        "Kisi customer care executive se connect kar do",
        "Support team ke kisi member se baat karao",
        "ग्राहक सेवा अधिकारी से तुरंत बात कराइए",
        "किसी प्रतिनिधि से अभी जोड़ दीजिए",
        "வாடிக்கையாளர் சேவை பிரதிநிதியுடன் பேச வேண்டும்",
        "ஏஜென்டிடம் உடனே இணைக்கவும்",
    ]:
        add("fresh_human_pos", [p], expected_intent="human_request", allowed_states=["human_active"], expected_human=True, max_writes=0)
    for p in [
        "No need to put me through to an executive",
        "Support team se baat nahi karni mujhe",
        "ग्राहक सेवा प्रतिनिधि से बात नहीं करनी",
        "Don't forward me to any agent",
        "I prefer not speaking with a human agent",
        "ஏஜென்ட் தேவையில்லை நன்றி",
        "Representative nahi chahiye",
    ]:
        add("fresh_human_neg", [p], expected_intent="clarify", allowed_states=["awaiting_reply"], expected_human=False, max_writes=0)

    # 20 fresh object refusals & mixed positive delivery
    for p in [
        "Never cancel my package order",
        "Do not mark this parcel as RTO",
        "I don't wish to pay through payment link",
        "Do not update or change my address",
        "Order wapas mat bhejo please",
        "Prepaid payment link nahi chahiye bhai",
        "मेरा पता बदलने की जरूरत नहीं है",
        "रद्द मत कीजिए मेरा पार्सल",
    ]:
        add("fresh_refusal", [p], expected_intent="clarify", allowed_states=["awaiting_reply"], forbidden_writes=["/rto", "/prepaid", "/address"], max_writes=0)
    for t1 in [
        "Don't mark COD for RTO, deliver tomorrow morning",
        "Prepaid nahi karna hai, parso evening bhejna",
        "Address nahi badalna, kal afternoon bhej dena",
        "Cancel mat karo, tomorrow 5 pm delivery",
        "ग्राहक सेवा नहीं चाहिए, कल सुबह भेज दो",
        "रद्द बिल्कुल मत करो, कल शाम भेज दीजिए",
        "ऑनलाइन पेमेंट मत भेजना, परसों सुबह भेजें",
        "ஆன்லைன் பணம் வேண்டாம், நாளை காலை அனுப்புங்கள்",
        "No return please, bring day after tomorrow afternoon",
        "Payment link mat bhejo, kal subah 11 am",
        "Not changing address, deliver tomorrow 2 pm",
        "Don't opt me out, send tomorrow evening slot",
    ]:
        add("fresh_refusal_sched", [t1, "haan"], expected_intent="reattempt", allowed_states=["resolved"], allowed_writes=["/reattempt"], forbidden_writes=["/rto", "/opt-out"], max_writes=1)

    # 30 fresh multi-turn flows (address, payment, RTO, slot, time boundaries, continuity)
    multi_cases = [
        (["tomorrow morning", "no evening works better", "yes"], "reattempt", ["resolved"], ["/reattempt"], 1),
        (["kal morning", "actually afternoon", "haan kar do"], "reattempt", ["resolved"], ["/reattempt"], 1),
        (["day after tomorrow", "evening", "confirmed"], "reattempt", ["resolved"], ["/reattempt"], 1),
        (["कल", "दोपहर 1 बजे", "हाँ"], "reattempt", ["resolved"], ["/reattempt"], 1),
        (["நாளை", "காலை 10 மணி", "ஆம்"], "reattempt", ["resolved"], ["/reattempt"], 1),
        (["House 77 Koregaon Park, 411021", "yes"], "address_update", ["resolved"], ["/address"], 1),
        (["House 25 Park Avenue, 41102", "411021", "yes"], "address_update", ["resolved"], ["/address"], 1),
        (["Flat 302 Lakeview Towers Pune, 999999", "411021", "haan"], "address_update", ["resolved"], ["/address"], 1),
        (["Please generate UPI payment link", "yes"], "prepaid", ["resolved"], ["/payment-mode"], 1),
        (["Online UPI payment karunga", "haan"], "prepaid", ["resolved"], ["/payment-mode"], 1),
        (["Return this shipment back please", "yes cancel"], "rto", ["resolved"], ["/rto"], 1),
        (["मैंने यह ऑर्डर नहीं किया था रद्द करें", "हाँ"], "rto", ["resolved"], ["/rto"], 1),
        (["deliver today 07:30 am"], "clarify_slot", ["awaiting_slot"], [], 0),
        (["deliver tomorrow 01:30 am"], "clarify_slot", ["awaiting_slot"], [], 0),
        (["deliver on 30 April"], "oob_alt", ["awaiting_reply", "awaiting_confirmation"], [], 0),
        (["tomorrow 10 am or 5 pm"], "clarify", ["awaiting_reply"], [], 0),
        (["kal sham", "maybe"], "clarify", ["awaiting_confirmation"], [], 0),
        (["tomorrow afternoon", "yes", "yes"], "reattempt", ["resolved"], ["/reattempt"], 1),
        (["kal evening", "maybe", "yes"], "reattempt", ["resolved"], ["/reattempt"], 1),
        (["parso morning", "__RESTART__", "haan"], "reattempt", ["resolved"], ["/reattempt"], 1),
        (["House 15 MG Road, Pune 411021", "agent nahi chahiye", "yes"], "address_update", ["resolved"], ["/address"], 1),
        (["Online link bhejo please", "no cash dunga parso evening", "yes"], "reattempt", ["resolved"], ["/reattempt"], 1),
        (["kal subah", "haan lekin", "evening", "yes"], "reattempt", ["resolved"], ["/reattempt"], 1),
        (["tomorrow morning", "yes", "STOP please"], "opt_out", ["resolved", "opted_out"], ["/reattempt", "/opt-out"], 2),
        (["cancel my order", "do not message me", "yes"], "opt_out", ["resolved", "opted_out"], ["/opt-out"], 1),
        (["human agent", "STOP please", "kal morning"], "opt_out_was_human", ["resolved", "opted_out"], ["/opt-out"], 1),
        (["Give free delivery else cancel"], "no_promise", ["awaiting_reply"], [], 0),
        (["What is Mumbai weather today?"], "redirect", ["awaiting_reply"], [], 0),
        (["No, cancel this parcel immediately", "yes cancel"], "rto", ["resolved"], ["/rto"], 1),
        (["kal morning", "no, cancel my order", "haan"], "rto", ["resolved"], ["/rto"], 1),
    ]
    for turns, ei, ast, aw, mw in multi_cases:
        add("fresh_multi", turns, expected_intent=ei, allowed_states=ast, expected_opted_out=(ei.startswith("opt_out")), expected_human=(ei == "opt_out_was_human"), allowed_writes=aw, max_writes=mw)

    assert len(items) == 100
    return items


def main() -> int:
    ev_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("D:/ResQFlow-Archive/phase8_2c_latest")
    ev_dir.mkdir(parents=True, exist_ok=True)
    items = build_fresh_100_unseen(ev_dir)
    rep = base._execute_dataset(items)
    (ev_dir / "37_FINAL_UNSEEN_VALIDATION.json").write_text(json.dumps(rep, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"FRESH_UNSEEN_100: {rep['passed']}/{rep['total']} passed (multi={rep['multi_turn_count']}, uniq={rep['distinct_turn_sequences']}, fail={rep['failed']})")
    if rep["failures"]:
        print("FAILURES:", json.dumps(rep["failures"], indent=2, ensure_ascii=False))
    return 0 if rep["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
