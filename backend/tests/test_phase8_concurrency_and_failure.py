"""Phase 8H-G Concurrency, Crash Recovery, Simultaneous STOP & Failure Injection Tests."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
from zoneinfo import ZoneInfo

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.database import Base  # noqa: E402
from app.intelligence.orchestrator import ConversationOrchestrator  # noqa: E402
from app.models.idempotency import TmsIdempotencyRecord  # noqa: E402
from app.models.shipment import Shipment  # noqa: E402
from app.schemas.tms import NdrEventPayload, ReattemptRequest  # noqa: E402
from app.services.ndr_ingestion import upsert_ndr_event  # noqa: E402
from app.tms.client import TmsClient, TmsTimeoutError  # noqa: E402

IST_TZ = ZoneInfo("Asia/Kolkata")
FROZEN_NOW = datetime(2026, 12, 24, 9, 0, tzinfo=IST_TZ)


def _mem_db():
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(eng)
    return eng, sessionmaker(bind=eng, autoflush=False, autocommit=False)


@pytest.mark.asyncio
async def test_concurrent_confirmations_execute_at_most_once() -> None:
    """Simultaneous confirmation bursts share logical_action_key & produce exactly 1 TMS POST."""
    eng, SessionLocal = _mem_db()
    post_count = 0

    def handler(req: httpx.Request) -> httpx.Response:
        nonlocal post_count
        if req.method == "POST":
            post_count += 1
            return httpx.Response(200, json={"status": "ok"})
        return httpx.Response(200, json={"awb": "AWB_CC", "status": "open", "timeline": []})

    transport = httpx.MockTransport(handler)
    db_setup = SessionLocal()
    db_setup.add(Shipment(awb="AWB_CC", ndr_id="NDR_CC", tms_api_key_hash="k_cc", status="open"))
    db_setup.commit()
    db_setup.close()

    async def worker() -> None:
        db = SessionLocal()
        client = TmsClient(api_key="raw-cc", base_url="https://tms.test", db=db, transport=transport)
        req = ReattemptRequest.model_validate({"date": "2026-12-25", "slot": "morning"}, context={"today_ist": FROZEN_NOW.date()})
        await client.schedule_reattempt("AWB_CC", req)
        db.close()

    await asyncio.gather(worker(), worker(), worker())
    assert post_count == 1
    db_chk = SessionLocal()
    assert db_chk.query(TmsIdempotencyRecord).count() == 1
    db_chk.close()
    eng.dispose()


@pytest.mark.asyncio
async def test_worker_crash_before_external_post_retries_safely() -> None:
    """Expired PENDING/CLAIMED lease with attempt_count=0 recovers cleanly without reconciliation failure."""
    eng, SessionLocal = _mem_db()
    post_count = 0

    def handler(req: httpx.Request) -> httpx.Response:
        nonlocal post_count
        if req.method == "POST":
            post_count += 1
            return httpx.Response(200, json={"status": "ok"})
        return httpx.Response(200, json={"awb": "AWB_PRECRASH", "status": "open", "timeline": []})

    db = SessionLocal()
    db.add(Shipment(awb="AWB_PRECRASH", ndr_id="NDR_PC", tms_api_key_hash="c4ca4238a0b92382", status="open"))
    db.commit()

    client = TmsClient(api_key="1", base_url="https://tms.test", db=db, transport=httpx.MockTransport(handler))
    req = ReattemptRequest.model_validate({"date": "2026-12-25", "slot": "evening"}, context={"today_ist": FROZEN_NOW.date()})
    from app.tms.client import _payload_fingerprint
    payload = req.model_dump(mode="json")
    lkey = f"{client.key_hash}:AWB_PRECRASH:reattempt:{_payload_fingerprint(payload)}"

    db.add(
        TmsIdempotencyRecord(
            logical_action_key=lkey,
            idempotency_key="pre-crash-key",
            awb="AWB_PRECRASH",
            action_type="reattempt",
            endpoint="/v1/shipments/AWB_PRECRASH/reattempt",
            request_payload_json=payload,
            status="pending",
            execution_state="CLAIMED",
            lease_owner="dead-worker",
            lease_expires_at=datetime.now(timezone.utc) - timedelta(minutes=2),
            attempt_count=0,
        )
    )
    db.commit()

    res = await client.schedule_reattempt("AWB_PRECRASH", req)
    assert res["status"] == "ok"
    assert post_count == 1
    rec = db.query(TmsIdempotencyRecord).filter_by(logical_action_key=lkey).one()
    assert rec.execution_state == "SUCCEEDED"
    db.close()
    eng.dispose()


@pytest.mark.asyncio
async def test_timeout_escalates_cleanly_and_stop_blocks_followups() -> None:
    """Timeout keeps outcome unknown & escalates to human ops; subsequent STOP still succeeds immediately."""
    eng, SessionLocal = _mem_db()
    writes: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        if req.method == "POST" and req.url.path.endswith("/reattempt"):
            raise httpx.ReadTimeout("timeout", request=req)
        if req.method == "POST" and req.url.path.endswith("/opt-out"):
            writes.append("opt_out")
            return httpx.Response(200, json={"status": "opted_out"})
        return httpx.Response(200, json={"awb": "AWB_TO", "status": "open", "timeline": []})

    db = SessionLocal()
    ship = Shipment(awb="AWB_TO", ndr_id="NDR_TO", tms_api_key_hash="k_to", preferred_language="en", status="open")
    db.add(ship)
    db.flush()
    tms = TmsClient(api_key="to-key", base_url="https://tms.test", db=db, transport=httpx.MockTransport(handler), base_backoff_seconds=0.0)
    orch = ConversationOrchestrator(db, tms, now_ist_fn=lambda: FROZEN_NOW)
    conv, _ = orch.start_outreach(ship)

    await orch.handle_customer_message(conv, ship, "tomorrow morning")
    replies = await orch.handle_customer_message(conv, ship, "yes")
    assert conv.state == "human_active"
    assert conv.assigned_mode == "human"
    assert "not verify yet" in replies[0].lower() or "operations team" in replies[0].lower()

    # Now STOP arrives while human_active -> MUST execute STOP immediately!
    stop_replies = await orch.handle_customer_message(conv, ship, "STOP")
    assert ship.opted_out is True
    assert conv.resolved_outcome == "opt_out"
    assert writes == ["opt_out"]
    assert len(stop_replies) == 1
    db.close()
    eng.dispose()


def test_repeated_ndr_ingestion_is_idempotent() -> None:
    """Polling identical NDR feed twice does not duplicate Shipment rows or outreach conversations."""
    eng, SessionLocal = _mem_db()
    db = SessionLocal()
    evt = NdrEventPayload.model_validate({
        "ndr_id": "NDR_REP_1",
        "awb": "AWB_REP_1",
        "brand": "ShopFast",
        "reason_code": "COD_NOT_READY",
        "attempt_no": 1,
        "payment_mode": "cod",
        "cod_amount": 999,
        "status": "open",
        "customer": {"name": "A B", "phone": "9999990001", "preferred_language": "en"},
        "address": {"line1": "12 St", "city": "Pune", "pincode": "411021"},
    })
    s1, c1 = upsert_ndr_event(db, evt, tenant_key_hash="t_rep")
    s2, c2 = upsert_ndr_event(db, evt, tenant_key_hash="t_rep")
    assert s1.id == s2.id
    assert c1 is True and c2 is False
    assert db.query(Shipment).filter_by(awb="AWB_REP_1").count() == 1
    db.close()
    eng.dispose()
