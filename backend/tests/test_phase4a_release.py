"""Phase 4A release verification tests: honest null rescue metrics, turn-by-turn eval invariants, and polling/reminder scheduling."""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import sys

from fastapi.testclient import TestClient
import httpx
from sqlalchemy import func, select

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app.config import get_settings  # noqa: E402
from app.database import create_db_engine, get_db_session, get_session_factory, init_db  # noqa: E402
from app.intelligence.orchestrator import ConversationOrchestrator  # noqa: E402
from app.main import app  # noqa: E402
from app.models.conversation import Conversation, Message  # noqa: E402
from app.models.shipment import Shipment, ShipmentTimelineEvent  # noqa: E402
from app.services.scheduler import run_maintenance_cycle  # noqa: E402
from app.tms.client import TmsClient  # noqa: E402
from app.tms.rate_limiter import PerKeyRateLimiter  # noqa: E402
from evaluation.run_eval import evaluate_dataset  # noqa: E402


async def _noop_sleep(_: float) -> None:
    return None


def _fast_limiter() -> PerKeyRateLimiter:
    return PerKeyRateLimiter(max_requests=1000, window_seconds=1.0, sleep=_noop_sleep)


def test_phase4a_honest_null_rescue_metrics_and_no_inr10_claim(tmp_path: Path, monkeypatch) -> None:
    """Confirmed rescue metrics, rescue cost, and INR 10 target remain null when delivery data is absent."""
    engine = create_db_engine("sqlite:///:memory:")
    init_db(engine)
    sf = get_session_factory(engine)

    def override_db():
        db = sf()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db_session] = override_db
    monkeypatch.setenv("OPS_USERNAME", "p4a-ops")
    monkeypatch.setenv("OPS_PASSWORD", "Phase4aOps!2026")
    get_settings.cache_clear()

    try:
        db = sf()
        s = Shipment(awb="P4A_AWB_1", ndr_id="P4A_NDR_1", city="Pune", pincode="411001", tms_api_key_hash="p4a-h")
        db.add(s)
        db.flush()
        db.add(
            Conversation(
                shipment_id=s.id,
                awb="P4A_AWB_1",
                tms_api_key_hash="p4a-h",
                language="en",
                state="resolved",
                resolved_outcome="reattempt",
                assigned_mode="ai",
                resolved_at=datetime.now(timezone.utc),
            )
        )
        db.commit()
        db.close()

        client = TestClient(app)
        m = client.get("/api/ops/metrics", auth=("p4a-ops", "Phase4aOps!2026")).json()
        assert m["actioned_count"] == 1
        assert m["cost_per_actioned_shipment_inr"] == 0.0
        assert m["confirmed_deliveries_count"] is None
        assert m["rescued_count"] is None
        assert m["rescued_pct"] is None
        assert m["cost_per_rescued_shipment_inr"] is None
        assert m["cost_per_confirmed_rescued_shipment_inr"] is None
        assert m["under_inr_10_threshold"] is None
        assert m["inr_10_target_status"] == "UNVERIFIED_NO_CONFIRMED_DELIVERY_OR_OPS_COST"

        pilot_dir = tmp_path / "pilot"
        pilot_dir.mkdir()
        (pilot_dir / "sample_conversations.jsonl").write_text(
            json.dumps(
                {
                    "conversation_id": "P4A_SYN_1",
                    "reason_code": "CUSTOMER_NOT_REACHABLE",
                    "preferred_language": "en",
                    "gold": {"action": "reattempt"},
                    "turns": [
                        {"sender": "customer", "text": "Tomorrow evening works"},
                        {"sender": "customer", "text": "Yes"},
                    ],
                }
            )
            + "\n",
            encoding="utf-8",
        )
        rep = asyncio.run(evaluate_dataset(pilot_dir, reference_monday=date(2026, 12, 21)))
        assert rep["actioned_shipments_count"] == 1
        assert rep["cost_per_actioned_shipment_inr"] == 0.0
        assert rep["confirmed_deliveries_count"] is None
        assert rep["confirmed_rescued_shipments_count"] is None
        assert rep["rescued_shipments_count"] is None
        assert rep["avg_cost_per_rescued_shipment_inr"] is None
        assert rep["cost_per_confirmed_rescued_shipment_inr"] is None
        assert rep["under_inr_10_threshold"] is None
        assert rep["inr_10_target_status"] == "UNVERIFIED_OFFLINE_NO_DELIVERY_OR_OPS_COST"
    finally:
        app.dependency_overrides.clear()
        get_settings.cache_clear()
        engine.dispose()


def test_phase4a_turn_by_turn_window_oob_sunday_slot_ambiguity_and_missing_confirm() -> None:
    """Prove intermediate states, 0 pre-confirm writes, and strict confirmation gating."""
    fixed_wed = date(2026, 12, 23)  # +1 Thu 24, +2 Fri 25, +3 Sat 26, Sunday Dec 27 prohibited
    engine = create_db_engine("sqlite:///:memory:")
    init_db(engine)
    sf = get_session_factory(engine)

    def run_case(awb: str, turns: list[str]):
        db = sf()
        writes: list[tuple[str, dict]] = []

        def handler(req: httpx.Request) -> httpx.Response:
            if req.method == "POST":
                writes.append((req.url.path, json.loads(req.content.decode("utf-8") or "{}")))
            return httpx.Response(200, json={"ok": True})

        tms = TmsClient(
            api_key="p4a-turn-key",
            base_url="https://tms.example.test",
            db=db,
            rate_limiter=_fast_limiter(),
            transport=httpx.MockTransport(handler),
            sleep=_noop_sleep,
        )
        s = Shipment(awb=awb, ndr_id=f"NDR_{awb}", city="Pune", pincode="411001", tms_api_key_hash=tms.key_hash)
        db.add(s)
        db.commit()
        orch = ConversationOrchestrator(db, tms, today_ist_fn=lambda: fixed_wed)
        conv, _ = orch.start_outreach(s)
        trace = []
        for t in turns:
            replies = asyncio.run(orch.handle_customer_message(conv, s, t))
            trace.append((conv.state, conv.resolved_outcome, len(writes), replies[0] if replies else ""))
        db.close()
        return trace, writes

    try:
        # 1. window_oob ("Deliver next week please") -> rejects >+3d, proposes Sat Dec 26 (morning), confirms on Turn 2
        tr_oob, wr_oob = run_case("P4A_OOB", ["Deliver next week please", "Yes"])
        assert tr_oob[0][0] == "awaiting_confirmation" and tr_oob[0][2] == 0
        assert tr_oob[1][0] == "resolved" and tr_oob[1][1] == "reattempt"
        assert len(wr_oob) == 1 and wr_oob[0][1]["date"] == "2026-12-26"

        # 2. sunday_reject -> rejects Sun Dec 27, proposes Sat Dec 26, confirms on Turn 2
        tr_sun, wr_sun = run_case("P4A_SUN", ["Send on Sunday morning please", "Yes"])
        assert tr_sun[0][0] == "awaiting_confirmation" and tr_sun[0][2] == 0
        assert tr_sun[1][0] == "resolved" and tr_sun[1][1] == "reattempt"
        assert len(wr_sun) == 1 and date.fromisoformat(wr_sun[0][1]["date"]).weekday() != 6

        # 3. slot_ambiguity -> asks slot (awaiting_slot, 0 writes) -> sets slot (awaiting_confirmation, 0 writes) -> writes on Yes
        tr_slot, wr_slot = run_case("P4A_SLOT", ["Send tomorrow", "Evening", "Yes"])
        assert tr_slot[0][0] == "awaiting_slot" and tr_slot[0][2] == 0
        assert tr_slot[1][0] == "awaiting_confirmation" and tr_slot[1][2] == 0
        assert tr_slot[2][0] == "resolved" and tr_slot[2][1] == "reattempt"
        assert len(wr_slot) == 1 and wr_slot[0][1]["slot"] == "evening"

        # 4. Missing confirmation -> remains awaiting_confirmation with 0 TMS writes!
        tr_noconf, wr_noconf = run_case("P4A_NOCONF", ["Deliver tomorrow evening"])
        assert tr_noconf[0][0] == "awaiting_confirmation" and tr_noconf[0][1] is None
        assert wr_noconf == []
    finally:
        engine.dispose()


def test_phase4a_scheduler_polling_auto_outreach_no_duplicates_and_rate_isolation(tmp_path: Path) -> None:
    """Verify run_maintenance_cycle starts 1 outreach per new NDR, deduplicates re-polls, and preserves rate quotas."""
    db_path = tmp_path / "sched_p4a.sqlite"
    url = f"sqlite:///{db_path.as_posix()}"
    eng1 = create_db_engine(url)
    init_db(eng1)
    sf1 = get_session_factory(eng1)
    db1 = sf1()

    shared_limiter = PerKeyRateLimiter(max_requests=30, window_seconds=60.0, sleep=_noop_sleep)

    def tms_handler(req: httpx.Request) -> httpx.Response:
        if req.method == "GET" and req.url.path == "/v1/ndr":
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "ndr_id": "NDR_POLL_1",
                            "awb": "AWB_POLL_1",
                            "reason_code": "CUSTOMER_NOT_REACHABLE",
                            "customer": {"preferred_language": "en"},
                            "address": {"city": "Pune", "pincode": "411001"},
                        },
                        {
                            "ndr_id": "NDR_POLL_2",
                            "awb": "AWB_POLL_2",
                            "reason_code": "COD_NOT_READY",
                            "customer": {"preferred_language": "hi"},
                            "address": {"city": "Delhi", "pincode": "110001"},
                        },
                    ],
                    "next_page": None,
                },
            )
        return httpx.Response(200, json={"ok": True})

    t_base = datetime.now(timezone.utc)
    try:
        tms_worker = TmsClient(
            api_key="worker-tenant-key",
            base_url="https://tms.example.test",
            db=db1,
            rate_limiter=shared_limiter,
            transport=httpx.MockTransport(tms_handler),
            sleep=_noop_sleep,
        )

        # Cycle 1: Polls 2 new NDRs and starts 1 initial outreach conversation each!
        res1 = asyncio.run(
            run_maintenance_cycle(db1, tms_client=tms_worker, now_utc=t_base, reminder_delay_minutes=60)
        )
        assert res1["polling"] == {"fetched": 2, "created": 2, "existing": 0, "outreach_started": 2}
        assert db1.scalar(select(func.count()).select_from(Conversation)) == 2
        assert db1.scalar(select(func.count()).select_from(Message).where(Message.sender == "agent")) == 2

        # Cycle 2 (duplicate poll 5m later): 0 new shipments, 0 duplicate outreach, 0 reminders yet!
        res2 = asyncio.run(
            run_maintenance_cycle(
                db1, tms_client=tms_worker, now_utc=t_base + timedelta(minutes=5), reminder_delay_minutes=60
            )
        )
        assert res2["polling"] == {"fetched": 2, "created": 0, "existing": 2, "outreach_started": 0}
        assert res2["reminders"] == {"reminded": 0, "escalated": 0}
        assert db1.scalar(select(func.count()).select_from(Conversation)) == 2

        # Simulate STOP on AWB_POLL_1 and Human Takeover on AWB_POLL_2 before +70m reminder pass
        c1 = db1.scalar(select(Conversation).where(Conversation.awb == "AWB_POLL_1"))
        s1 = db1.scalar(select(Shipment).where(Shipment.awb == "AWB_POLL_1"))
        c2 = db1.scalar(select(Conversation).where(Conversation.awb == "AWB_POLL_2"))
        assert c1 and s1 and c2
        s1.opted_out = True
        c1.state = "resolved"
        c1.resolved_outcome = "opt_out"
        c2.assigned_mode = "human"
        c2.state = "human_active"
        db1.commit()

        # Cycle 3 (+70m): BOTH suppressed (STOP & human takeover) -> 0 reminders!
        res3 = asyncio.run(
            run_maintenance_cycle(
                db1, tms_client=tms_worker, now_utc=t_base + timedelta(minutes=70), reminder_delay_minutes=60
            )
        )
        assert res3["reminders"] == {"reminded": 0, "escalated": 0}

        # Verify separate judge key bucket in PerKeyRateLimiter is completely uncontended by worker key
        judge_client = TmsClient(
            api_key="separate-judge-key",
            base_url="https://tms.example.test",
            db=db1,
            rate_limiter=shared_limiter,
            transport=httpx.MockTransport(tms_handler),
            sleep=_noop_sleep,
        )
        assert judge_client.key_hash != tms_worker.key_hash
        assert len(shared_limiter._timestamps.get(judge_client.key_hash, [])) == 0
    finally:
        db1.close()
        eng1.dispose()
