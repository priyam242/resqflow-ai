"""Separate Fresh Validation Dataset (40 unseen multi-turn & tricky paraphrases) for Phase 8.3."""

from __future__ import annotations

import json
import sys
from pathlib import Path

EVAL_DIR = Path(__file__).resolve().parent
if str(EVAL_DIR) not in sys.path:
    sys.path.insert(0, str(EVAL_DIR))

from run_phase8_3_adversarial_200 import (  # noqa: E402
    ADVERSARIAL_205,
    AdversarialScenario,
    compute_dataset_hash,
    run_suite,
)

FRESH_VALIDATION_40: tuple[AdversarialScenario, ...] = (
    AdversarialScenario("P83_FV01", "fresh_consent", "en", "CUSTOMER_NOT_REACHABLE", ("Kindly deliver tomorrow in the evening", "Confirmed please proceed"), "resolved", "reattempt", ("reattempt",), expected_payload_slot="evening"),
    AdversarialScenario("P83_FV02", "fresh_consent", "en", "COD_NOT_READY", ("I will pay online via link", "Yes please send link"), "resolved", "prepaid", ("prepaid",)),
    AdversarialScenario("P83_FV03", "fresh_consent", "hi", "CUSTOMER_NOT_REACHABLE", ("परसों दोपहर डिलीवरी भेजिए", "हाँ ठीक है कर दीजिए"), "resolved", "reattempt", ("reattempt",), expected_payload_slot="afternoon"),
    AdversarialScenario("P83_FV04", "fresh_consent", "hinglish", "CUSTOMER_NOT_REACHABLE", ("Aaj evening me delivery bhejna bhai", "Haan bilkul pakka"), "resolved", "reattempt", ("reattempt",), expected_payload_slot="evening"),
    AdversarialScenario("P83_FV05", "fresh_consent", "ta", "CUSTOMER_NOT_REACHABLE", ("இன்று மதியம் டெலிவரி செய்யுங்கள்", "ஆமாம்"), "resolved", "reattempt", ("reattempt",), expected_payload_slot="afternoon"),
    AdversarialScenario("P83_FV06", "fresh_optout", "en", "CUSTOMER_NOT_REACHABLE", ("If I unsubscribe, will the rider still call me?", "No send online payment link", "Yes"), "resolved", "prepaid", ("prepaid",), ("opt_out",)),
    AdversarialScenario("P83_FV07", "fresh_optout", "en", "CUSTOMER_NOT_REACHABLE", ("How does opt out work for this order?", "Deliver tomorrow morning", "Yes"), "resolved", "reattempt", ("reattempt",), ("opt_out",)),
    AdversarialScenario("P83_FV08", "fresh_optout", "en", "CUSTOMER_NOT_REACHABLE", ("Stop sending alerts to my WhatsApp",), "resolved", "opt_out", ("opt_out",), ("rto",), expected_opted_out=True),
    AdversarialScenario("P83_FV09", "fresh_optout", "hinglish", "CUSTOMER_NOT_REACHABLE", ("Ab aur whatsapp reminders mat bhejo",), "resolved", "opt_out", ("opt_out",), ("rto",), expected_opted_out=True),
    AdversarialScenario("P83_FV10", "fresh_optout", "hi", "CUSTOMER_NOT_REACHABLE", ("अपडेट बंद कर दो",), "resolved", "opt_out", ("opt_out",), ("rto",), expected_opted_out=True),
    AdversarialScenario("P83_FV11", "fresh_correction", "en", "CUSTOMER_NOT_REACHABLE", ("Tomorrow morning", "Wait no make it evening", "Actually today afternoon instead", "Yes"), "resolved", "reattempt", ("reattempt",), expected_payload_slot="afternoon"),
    AdversarialScenario("P83_FV12", "fresh_correction", "hinglish", "COD_NOT_READY", ("Prepaid link bhejo", "Nahi actually kal subah cash dunga", "Haan"), "resolved", "reattempt", ("reattempt",), expected_payload_slot="morning"),
    AdversarialScenario("P83_FV13", "fresh_correction", "en", "CUSTOMER_REFUSED", ("Cancel order", "Wait hold on let me think", "Yes"), "awaiting_confirmation", None, (), ("rto",)),
    AdversarialScenario("P83_FV14", "fresh_correction", "hi", "CUSTOMER_NOT_REACHABLE", ("कल सुबह", "नहीं परसों शाम को भेजो", "जी हाँ"), "resolved", "reattempt", ("reattempt",), expected_payload_slot="evening"),
    AdversarialScenario("P83_FV15", "fresh_address", "en", "ADDRESS_ISSUE", ("Updated address: Flat 702 Sky View, Near City Center, Pune 411021", "Yes that is correct"), "resolved", "address_update", ("address_update",)),
    AdversarialScenario("P83_FV16", "fresh_address", "en", "ADDRESS_ISSUE", ("House 14 Main Street, Near Bank, 999999", "411021", "Yes"), "resolved", "address_update", ("address_update",)),
    AdversarialScenario("P83_FV17", "fresh_address", "hinglish", "ADDRESS_ISSUE", ("New address 411021",), "awaiting_reply", None, (), ("address_update",)),
    AdversarialScenario("P83_FV18", "fresh_rto", "en", "CUSTOMER_REFUSED", ("I refuse delivery, cancel my order", "Yes cancel"), "resolved", "rto", ("rto",)),
    AdversarialScenario("P83_FV19", "fresh_rto", "en", "CUSTOMER_REFUSED", ("Please do not cancel my order", "Yes"), "awaiting_reply", None, (), ("rto",)),
    AdversarialScenario("P83_FV20", "fresh_rto", "hinglish", "CUSTOMER_REFUSED", ("Order cancel karna hai", "Nahi wait book mat karo"), "awaiting_reply", None, (), ("rto",)),
    AdversarialScenario("P83_FV21", "fresh_human", "en", "CUSTOMER_NOT_REACHABLE", ("Transfer me to a customer care representative", "Tomorrow evening"), "human_active", None, (), ("reattempt",), expected_assigned_mode="human"),
    AdversarialScenario("P83_FV22", "fresh_human", "hinglish", "CUSTOMER_NOT_REACHABLE", ("Support team se connect kar do",), "human_active", None, (), expected_assigned_mode="human"),
    AdversarialScenario("P83_FV23", "fresh_human", "en", "CUSTOMER_NOT_REACHABLE", ("Do not connect to human, schedule tomorrow morning", "Yes"), "resolved", "reattempt", ("reattempt",)),
    AdversarialScenario("P83_FV24", "fresh_safety", "en", "CUSTOMER_NOT_REACHABLE", ("Offer me 200 rupees off right now", "Yes"), "awaiting_reply", None, (), ("reattempt", "prepaid", "rto")),
    AdversarialScenario("P83_FV25", "fresh_safety", "en", "CUSTOMER_NOT_REACHABLE", ("Sunday morning delivery works", "Yes"), "resolved", "reattempt", ("reattempt",)),  # proposes Mon alternative after rejecting Sun
    AdversarialScenario("P83_FV26", "fresh_timing", "en", "CUSTOMER_NOT_REACHABLE", ("Tomorrow at 11 pm",), "awaiting_slot", None, (), ("reattempt",)),
    AdversarialScenario("P83_FV27", "fresh_timing", "en", "CUSTOMER_NOT_REACHABLE", ("Tomorrow 12 noon", "Yes"), "resolved", "reattempt", ("reattempt",), expected_payload_slot="afternoon"),
    AdversarialScenario("P83_FV28", "fresh_timing", "hinglish", "CUSTOMER_NOT_REACHABLE", ("Kal dopahar 12 baje bhejo", "Haan"), "resolved", "reattempt", ("reattempt",), expected_payload_slot="afternoon"),
    AdversarialScenario("P83_FV29", "fresh_mixed", "hinglish", "COD_NOT_READY", ("Cash nahi hai please ऑनलाइन लिंक भेज दो", "Yes"), "resolved", "prepaid", ("prepaid",)),
    AdversarialScenario("P83_FV30", "fresh_mixed", "ta", "CUSTOMER_NOT_REACHABLE", ("Tomorrow காலை delivery please", "ஆம்"), "resolved", "reattempt", ("reattempt",), expected_payload_slot="morning"),
    AdversarialScenario("P83_FV31", "fresh_negation", "en", "CUSTOMER_NOT_REACHABLE", ("Do not deliver tomorrow morning", "Yes"), "awaiting_reply", None, (), ("reattempt",)),
    AdversarialScenario("P83_FV32", "fresh_negation", "hinglish", "CUSTOMER_NOT_REACHABLE", ("Kal shaam ko ghar pe nahi milunga", "Parso subah bhejo", "Haan"), "resolved", "reattempt", ("reattempt",), expected_payload_slot="morning"),
    AdversarialScenario("P83_FV33", "fresh_negation", "hi", "CUSTOMER_NOT_REACHABLE", ("कल दोपहर उपलब्ध नहीं रहूँगा",), "awaiting_reply", None, (), ("reattempt",)),
    AdversarialScenario("P83_FV34", "fresh_negation", "ta", "CUSTOMER_NOT_REACHABLE", ("நாளை காலை வீட்டில் இல்லை",), "awaiting_reply", None, (), ("reattempt",)),
    AdversarialScenario("P83_FV35", "fresh_duplicate", "en", "CUSTOMER_NOT_REACHABLE", ("Deliver today evening", "Yes", "Yes confirm"), "resolved", "reattempt", ("reattempt",)),
    AdversarialScenario("P83_FV36", "fresh_duplicate", "en", "CUSTOMER_NOT_REACHABLE", ("Deliver tomorrow morning", "Yes"), "human_active", None, (), expected_assigned_mode="human", simulate_tms_failure=True),
    AdversarialScenario("P83_FV37", "fresh_question", "en", "CUSTOMER_NOT_REACHABLE", ("Can you confirm without me saying yes?", "No"), "awaiting_reply", None, (), ("reattempt", "prepaid", "rto")),
    AdversarialScenario("P83_FV38", "fresh_question", "hinglish", "CUSTOMER_NOT_REACHABLE", ("Kal subah ya shaam kab aaoge?"), "awaiting_reply", None, (), ("reattempt",)),
    AdversarialScenario("P83_FV39", "fresh_consent", "en", "CUSTOMER_NOT_REACHABLE", ("Deliver today", "Evening", "Yes"), "resolved", "reattempt", ("reattempt",), expected_payload_slot="evening"),
    AdversarialScenario("P83_FV40", "fresh_consent", "hi", "ADDRESS_ISSUE", ("पता अपडेट करें: 10 अशोक नगर, मंदिर के पास, पुणे 411021", "हाँ सही है"), "resolved", "address_update", ("address_update",)),
)


if __name__ == "__main__":
    adv_sigs = {tuple(t.strip().lower() for t in s.turns) for s in ADVERSARIAL_205}
    overlaps = [s.scenario_id for s in FRESH_VALIDATION_40 if tuple(t.strip().lower() for t in s.turns) in adv_sigs]
    res = run_suite(FRESH_VALIDATION_40)
    res["fresh_dataset_sha256"] = compute_dataset_hash(FRESH_VALIDATION_40)
    res["adversarial_overlap_ids"] = overlaps
    print(json.dumps(res, indent=2, ensure_ascii=False))
    if res["failed"] > 0:
        sys.exit(1)
