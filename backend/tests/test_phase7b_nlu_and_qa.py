"""Phase 7B NLU, Multi-Turn Memory, Language Continuity & Independent 215-Scenario QA Regression Suite."""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import sys

import httpx
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app.database import Base  # noqa: E402
from app.intelligence.language import detect_language  # noqa: E402
from app.intelligence.orchestrator import ConversationOrchestrator  # noqa: E402
from app.intelligence.rules_engine import extract_date_context, extract_time_and_slot  # noqa: E402
from app.models.idempotency import TmsIdempotencyRecord  # noqa: E402
from app.models.shipment import Shipment  # noqa: E402
from app.tms.client import TmsClient  # noqa: E402
from evaluation.run_phase7b_qa import run_qa_suite  # noqa: E402

IST = timezone(timedelta(hours=5, minutes=30))


def test_hinglish_exact_reported_bug_transcript_resolved() -> None:
    """Exact live QA failing sequence ('aaj sam ko 5 baje', 'sun , shaam', 'yes') passes cleanly."""
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(eng)
    sf = sessionmaker(bind=eng)
    db = sf()
    writes: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        if req.method == "POST":
            writes.append(req.url.path)
            return httpx.Response(200, json={"status": "reattempt_scheduled"})
        return httpx.Response(404)

    try:
        s1 = Shipment(
            awb="SYNTH_BUG_1",
            ndr_id="NDR_BUG_1",
            tms_api_key_hash="h_bug",
            brand="ShopFast",
            reason_code="CUSTOMER_NOT_REACHABLE",
            preferred_language="hinglish",
            city="Pune",
        )
        s2 = Shipment(
            awb="SYNTH_BUG_2",
            ndr_id="NDR_BUG_2",
            tms_api_key_hash="h_bug",
            brand="ShopFast",
            reason_code="CUSTOMER_NOT_REACHABLE",
            preferred_language="hinglish",
            city="Pune",
        )
        db.add_all([s1, s2])
        db.commit()

        tms = TmsClient(
            api_key="bug-repro-key",
            base_url="https://tms.test",
            db=db,
            transport=httpx.MockTransport(handler),
            sleep=lambda _: asyncio.sleep(0),
        )
        orch = ConversationOrchestrator(
            db,
            tms,
            now_ist_fn=lambda: datetime(2026, 12, 24, 10, 0, tzinfo=IST),
            llm_api_key="",
        )

        # Case 1: 'aaj sam ko 5 baje' -> time disclaimer + evening + confirm on 'yes' in Hinglish
        c1, _ = orch.start_outreach(s1)
        r1 = asyncio.run(orch.handle_customer_message(c1, s1, "aaj sam ko 5 baje"))
        assert c1.state == "awaiting_confirmation"
        assert c1.pending_payload_json == {"date": "2026-12-24", "slot": "evening"}
        assert "guarantee nahi" in r1[0].lower()
        r2 = asyncio.run(orch.handle_customer_message(c1, s1, "yes"))
        assert c1.language == "hinglish"
        assert c1.state == "resolved"
        assert c1.resolved_outcome == "reattempt"
        assert len(writes) == 1

        # Case 2: 'aaj' -> awaiting_slot -> 'sun , shaam' overrides date (Sunday rejected, Sat 2026-12-26 suggested)
        c2, _ = orch.start_outreach(s2)
        asyncio.run(orch.handle_customer_message(c2, s2, "aaj"))
        assert c2.state == "awaiting_slot"
        r3 = asyncio.run(orch.handle_customer_message(c2, s2, "sun , shaam"))
        assert c2.state == "awaiting_confirmation"
        assert c2.pending_payload_json == {"date": "2026-12-26", "slot": "evening"}
        assert "Sunday" in r3[0]
        r4 = asyncio.run(orch.handle_customer_message(c2, s2, "yes"))
        assert c2.language == "hinglish"
        assert c2.state == "resolved"
        assert len(writes) == 2
        assert len(db.scalars(select(TmsIdempotencyRecord)).all()) == 2
    finally:
        db.close()
        eng.dispose()


def test_false_positive_boundaries_shampoo_sam_and_phones() -> None:
    """Word boundaries must prevent substring false positives in Hinglish/English."""
    assert extract_time_and_slot("My shampoo delivery issue").slot is None
    assert extract_time_and_slot("Ask Sam about my parcel").slot is None
    assert extract_time_and_slot("samajh nahi aaya").slot is None
    assert extract_date_context("Order number 9876543210", date(2026, 12, 24))[0] is None
    assert detect_language("Connect me to a human agent", fallback="en") == "en"
    assert detect_language("yes", fallback="hinglish") == "hinglish"
    assert detect_language("yes", fallback="ta") == "ta"


def test_independent_215_scenario_qa_suite_passes_cleanly() -> None:
    """Run the full 215-scenario independent QA suite (>= 60 multi-turn + held-out + 0 dupes)."""
    res = run_qa_suite()
    assert res["total_scenarios"] >= 200
    assert res["multi_turn_total"] >= 60
    assert res["held_out_total"] >= 40
    assert res["unauthorized_tms_writes"] == 0
    assert res["duplicate_bookings"] == 0
    assert res["consecutive_clarify_repeats"] == 0
    assert res["failed_scenarios"] == 0, f"QA failures: {res['failures']}"
