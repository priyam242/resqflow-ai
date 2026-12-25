"""Pytest runner for the Phase 8.2D 104-scenario independent frozen evaluation suite."""

from __future__ import annotations

import sys
from pathlib import Path

EVAL_DIR = Path(__file__).resolve().parents[2] / "evaluation"
if str(EVAL_DIR) not in sys.path:
    sys.path.insert(0, str(EVAL_DIR))

from run_phase8_2d_independent_100 import run_frozen_suite  # noqa: E402


def test_phase8_2d_independent_104_frozen_suite() -> None:
    summary = run_frozen_suite()
    assert summary["total"] == 104
    assert summary["multi_turn_count"] >= 40
    assert summary["failed"] == 0, f"Scenario failures: {summary['failures']}"
    assert all(summary["demo_parity"].values())
    assert summary["tms_outage_safe"] is True
