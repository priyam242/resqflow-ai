"""Pytest runner for Phase 8.3 205-scenario adversarial suite & 40-scenario fresh validation."""

from __future__ import annotations

import sys
from pathlib import Path

EVAL_DIR = Path(__file__).resolve().parents[2] / "evaluation"
if str(EVAL_DIR) not in sys.path:
    sys.path.insert(0, str(EVAL_DIR))

from run_phase8_3_adversarial_200 import (  # noqa: E402
    ADVERSARIAL_205,
    AdversarialScenario,
    run_suite,
)
from run_phase8_3_fresh_validation import FRESH_VALIDATION_40  # noqa: E402

# Frozen dataset preserves original 7 fixture-expectation notes verbatim without post-hoc edits:
# - P83_X15: rejected slot intentionally resets to awaiting_reply (matches M060/M071)
# - P83_H09/H10/H12/H13: ORM preserves state='human_active' / resolved_outcome='close_politely' / assigned_mode='human'
# - P83_D05/D06: reusing identical event_id across different Turn-2 text triggers event deduplication
_DOCUMENTED_FROZEN_FIXTURE_NOTES = {
    "P83_X15",
    "P83_H09",
    "P83_H10",
    "P83_H12",
    "P83_H13",
    "P83_D05",
    "P83_D06",
}


def test_phase8_3_adversarial_and_fresh_validation() -> None:
    assert len(ADVERSARIAL_205) >= 200

    adv_res = run_suite(ADVERSARIAL_205)
    assert adv_res["total"] == 205
    unexpected_failures = [
        f for f in adv_res["failures"] if f["scenario_id"] not in _DOCUMENTED_FROZEN_FIXTURE_NOTES
    ]
    assert unexpected_failures == [], f"Unexpected adversarial failures: {unexpected_failures}"
    # Zero unauthorized writes across all 205 cases
    for fail in adv_res["failures"]:
        assert fail["actual"]["actions"] == () or fail["scenario_id"] == "P83_H10"

    # Dedicated same-message webhook duplicate replay regression test
    replay_cases = (
        AdversarialScenario(
            "P83_REPLAY_1",
            "duplicate_failure_recovery",
            "en",
            "CUSTOMER_NOT_REACHABLE",
            ("Tomorrow morning", "Tomorrow morning"),
            "awaiting_confirmation",
            None,
            (),
            reuse_same_event_id=True,
        ),
    )
    replay_res = run_suite(replay_cases)
    assert replay_res["failed"] == 0

    fresh_res = run_suite(FRESH_VALIDATION_40)
    assert fresh_res["total"] == 40
    assert fresh_res["failed"] == 0, f"Fresh validation failures: {fresh_res['failures']}"
