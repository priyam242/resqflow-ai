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


def test_midnight_and_noon_multilingual_interpretation() -> None:
    """12 AM / midnight / raat 12 must clarify rather than mapping to evening/afternoon; 12 PM / noon maps to afternoon."""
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
        for idx, (phrase, exp_state, exp_slot, exp_writes, follow) in enumerate(
            [
                ("kal 12 am", "awaiting_slot", None, 0, []),
                ("kal raat 12 baje", "awaiting_slot", None, 0, []),
                ("kal midnight", "awaiting_slot", None, 0, []),
                ("நள்ளிரவு", "awaiting_reply", None, 0, []),
                ("kal 12 baje", "awaiting_slot", None, 0, []),
                ("kal 12 pm", "resolved", "afternoon", 1, ["yes"]),
                ("kal noon", "resolved", "afternoon", 1, ["yes"]),
                ("kal dopahar 12 baje", "resolved", "afternoon", 1, ["yes"]),
                ("நண்பகல் 12", "awaiting_date", "afternoon", 0, []),
                ("நாளை நண்பகல் 12", "resolved", "afternoon", 1, ["ஆம்"]),
            ]
        ):
            before_w = len(writes)
            ship = Shipment(
                awb=f"SYNTH_MN_{idx}",
                ndr_id=f"NDR_MN_{idx}",
                tms_api_key_hash="h_mn",
                brand="ShopFast",
                reason_code="CUSTOMER_NOT_REACHABLE",
                preferred_language="hinglish",
                city="Pune",
            )
            db.add(ship)
            db.commit()
            tms = TmsClient(
                api_key="mn-key",
                base_url="https://tms.test",
                db=db,
                transport=httpx.MockTransport(handler),
                sleep=lambda _: asyncio.sleep(0),
            )
            orch = ConversationOrchestrator(
                db,
                tms,
                now_ist_fn=lambda: datetime(2026, 12, 24, 9, 0, tzinfo=IST),
                llm_api_key="",
            )
            conv, _ = orch.start_outreach(ship)
            asyncio.run(orch.handle_customer_message(conv, ship, phrase))
            for f_turn in follow:
                asyncio.run(orch.handle_customer_message(conv, ship, f_turn))
            db.refresh(conv)
            assert conv.state == exp_state, f"{phrase}: expected {exp_state}, got {conv.state}"
            assert len(writes) - before_w == exp_writes, f"{phrase}: writes mismatch"
            if exp_slot and exp_writes > 0:
                idem = db.scalar(select(TmsIdempotencyRecord).where(TmsIdempotencyRecord.awb == ship.awb))
                assert idem is not None and idem.request_payload_json.get("slot") == exp_slot
            elif exp_slot:
                assert (conv.pending_payload_json or {}).get("slot") == exp_slot
            else:
                assert not (conv.pending_payload_json or {}).get("slot")
    finally:
        db.close()
        eng.dispose()


def test_minute_level_ist_clock_boundaries_and_midnight_transitions() -> None:
    """Frozen IST clocks enforce exact hour+minute boundaries and midnight date transitions."""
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
        cases = [
            # (now_dt, message, exp_state, exp_date)
            (datetime(2026, 12, 24, 17, 10, tzinfo=IST), "aaj 5:45 pm", "awaiting_confirmation", "2026-12-24"),
            (datetime(2026, 12, 24, 17, 46, tzinfo=IST), "aaj 5:45 pm", "awaiting_slot", "2026-12-24"),
            (datetime(2026, 12, 24, 17, 59, tzinfo=IST), "aaj 6:00 pm", "awaiting_confirmation", "2026-12-24"),
            (datetime(2026, 12, 24, 18, 0, tzinfo=IST), "aaj 6:00 pm", "awaiting_slot", "2026-12-24"),
            (datetime(2026, 12, 24, 23, 55, tzinfo=IST), "kal 9 am", "awaiting_confirmation", "2026-12-25"),
            (datetime(2026, 12, 25, 0, 5, tzinfo=IST), "aaj 9 am", "awaiting_confirmation", "2026-12-25"),
        ]
        for idx, (clk, msg, exp_st, exp_dt) in enumerate(cases):
            ship = Shipment(
                awb=f"SYNTH_CLK_{idx}",
                ndr_id=f"NDR_CLK_{idx}",
                tms_api_key_hash="h_clk",
                brand="ShopFast",
                reason_code="CUSTOMER_NOT_REACHABLE",
                preferred_language="hinglish",
                city="Pune",
            )
            db.add(ship)
            db.commit()
            tms = TmsClient(
                api_key="clk-key",
                base_url="https://tms.test",
                db=db,
                transport=httpx.MockTransport(handler),
                sleep=lambda _: asyncio.sleep(0),
            )
            orch = ConversationOrchestrator(
                db, tms, now_ist_fn=lambda dt=clk: dt, llm_api_key=""
            )
            conv, _ = orch.start_outreach(ship)
            asyncio.run(orch.handle_customer_message(conv, ship, msg))
            db.refresh(conv)
            assert conv.state == exp_st, f"clk={clk} msg={msg}: got {conv.state}"
            assert (conv.pending_payload_json or {}).get("date") == exp_dt
        assert writes == []
    finally:
        db.close()
        eng.dispose()


def test_pending_confirmation_corrections_preserve_metadata_and_require_fresh_confirm() -> None:
    """Corrections during awaiting_confirmation never inherit unresolved slots, validate elapsed times, and need fresh confirm."""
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

    def _run_seq(awb: str, clk: datetime, turns: list[str]) -> tuple[str, dict | None, int]:
        w0 = len(writes)
        ship = Shipment(
            awb=awb,
            ndr_id=f"N_{awb}",
            tms_api_key_hash="h_corr",
            brand="ShopFast",
            reason_code="CUSTOMER_NOT_REACHABLE",
            preferred_language="hinglish",
            city="Pune",
        )
        db.add(ship)
        db.commit()
        tms = TmsClient(
            api_key="corr-key",
            base_url="https://tms.test",
            db=db,
            transport=httpx.MockTransport(handler),
            sleep=lambda _: asyncio.sleep(0),
        )
        orch = ConversationOrchestrator(db, tms, now_ist_fn=lambda: clk, llm_api_key="")
        conv, _ = orch.start_outreach(ship)
        for t in turns:
            asyncio.run(orch.handle_customer_message(conv, ship, t))
        db.refresh(conv)
        return conv.state, conv.pending_payload_json, len(writes) - w0

    try:
        # 1. Pending evening + 'aaj 9 am' at 14:00 IST -> elapsed rejected, 0 writes even on 'yes'
        st1, pl1, wc1 = _run_seq("SYN_C1", datetime(2026, 12, 24, 14, 0, tzinfo=IST), ["kal evening", "aaj 9 am", "yes"])
        assert st1 == "awaiting_slot" and wc1 == 0 and (pl1 or {}).get("slot") is None

        # 2. Pending evening + 'kal 5 baje' -> must NOT inherit 'evening'; stays ambiguous awaiting_slot
        st2, pl2, wc2 = _run_seq("SYN_C2", datetime(2026, 12, 24, 10, 0, tzinfo=IST), ["kal evening", "kal 5 baje"])
        assert st2 == "awaiting_slot" and wc2 == 0 and (pl2 or {}).get("slot") is None

        # 3. Pending evening + 'kal 12 am' -> unsupported midnight, 0 writes, slot cleared
        st3, pl3, wc3 = _run_seq("SYN_C3", datetime(2026, 12, 24, 10, 0, tzinfo=IST), ["kal evening", "kal 12 am"])
        assert st3 == "awaiting_slot" and wc3 == 0 and (pl3 or {}).get("slot") is None

        # 4. Pending morning + 'aaj 5:45 pm' at 17:46 -> minute-level elapsed, 0 writes
        st4, pl4, wc4 = _run_seq("SYN_C4", datetime(2026, 12, 24, 17, 46, tzinfo=IST), ["aaj morning", "aaj 5:45 pm"])
        assert st4 == "awaiting_slot" and wc4 == 0

        # 5. Pending morning + 'aaj 5:45 pm' at 17:10 -> future valid -> requires fresh 'yes', writes 1 on 'yes'
        st5_mid, pl5_mid, wc5_mid = _run_seq("SYN_C5A", datetime(2026, 12, 24, 17, 10, tzinfo=IST), ["aaj morning", "aaj 5:45 pm"])
        assert st5_mid == "awaiting_confirmation" and wc5_mid == 0 and pl5_mid == {"date": "2026-12-24", "slot": "evening"}
        st5_fin, _, wc5_fin = _run_seq("SYN_C5B", datetime(2026, 12, 24, 17, 10, tzinfo=IST), ["aaj morning", "aaj 5:45 pm", "yes"])
        assert st5_fin == "resolved" and wc5_fin == 1

        # 6. Pending booking -> Sunday -> suggests alternative, 0 writes until fresh confirm
        st6, pl6, wc6 = _run_seq("SYN_C6", datetime(2026, 12, 24, 10, 0, tzinfo=IST), ["kal evening", "Sunday"])
        assert st6 == "awaiting_confirmation" and wc6 == 0 and (pl6 or {}).get("date") == "2026-12-26"

        # 7. Correction AFTER previously proposed Sunday alternative -> fresh confirm required, 1 write after 'yes'
        st7, _, wc7 = _run_seq("SYN_C7", datetime(2026, 12, 24, 10, 0, tzinfo=IST), ["Sunday evening", "Saturday subah", "yes"])
        assert st7 == "resolved" and wc7 == 1
    finally:
        db.close()
        eng.dispose()


def test_night_clock_and_multi_time_date_alternatives() -> None:
    """Contextual night clock (raat 9:00 / night 8:30), contrastive multi-time/weekday corrections, and alternative guards."""
    from app.intelligence.rules_engine import run_rules_engine

    ref_today = date(2026, 12, 24)

    r_raat = run_rules_engine("kal raat 9:00", state="awaiting_reply", today_ist=ref_today)
    assert r_raat is not None and r_raat.payload["date"] == "2026-12-25" and r_raat.payload["slot"] == "evening"

    r_night = run_rules_engine("tomorrow night 8:30", state="awaiting_reply", today_ist=ref_today)
    assert r_night is not None and r_night.payload["date"] == "2026-12-25" and r_night.payload["slot"] == "evening"

    r_corr1 = run_rules_engine("kal 9 am nahi 6 pm", state="awaiting_reply", today_ist=ref_today)
    assert r_corr1 is not None and r_corr1.payload["date"] == "2026-12-25" and r_corr1.payload["slot"] == "evening"

    r_corr2 = run_rules_engine("kal 7 pm nahi 9 am", state="awaiting_reply", today_ist=ref_today)
    assert r_corr2 is not None and r_corr2.payload["date"] == "2026-12-25" and r_corr2.payload["slot"] == "morning"

    r_wk = run_rules_engine("Friday nahi Saturday evening", state="awaiting_reply", today_ist=ref_today)
    assert r_wk is not None and r_wk.payload["date"] == "2026-12-26" and r_wk.payload["slot"] == "evening"

    r_alt_t = run_rules_engine("tomorrow 9 am or 6 pm", state="awaiting_reply", today_ist=ref_today)
    assert r_alt_t is not None and r_alt_t.intent == "clarify"

    r_alt_d = run_rules_engine("Friday or Saturday", state="awaiting_reply", today_ist=ref_today)
    assert r_alt_d is not None and r_alt_d.intent == "clarify"

    r_neg = run_rules_engine("shaam nahi", state="awaiting_reply", today_ist=ref_today)
    assert r_neg is not None and r_neg.intent == "clarify"


def test_independent_215_scenario_qa_suite_passes_cleanly() -> None:
    """Run the full 256-scenario independent QA suite (215 baseline + 41 targeted audit edge cases)."""
    res = run_qa_suite()
    assert res["total_scenarios"] >= 250
    assert res["multi_turn_total"] >= 60
    assert res["held_out_total"] >= 40
    assert res["unauthorized_tms_writes"] == 0
    assert res["duplicate_bookings"] == 0
    assert res["consecutive_clarify_repeats"] == 0
    assert res["failed_scenarios"] == 0, f"QA failures: {res['failures']}"
