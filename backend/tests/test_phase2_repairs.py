"""Phase 2 repair regression tests: chat auth, tenant isolation, write races, address reconciliation & orchestrator negation.

Note: SQLite tests verify in-process asyncio locking, IntegrityError recovery, and
reconciliation logic ONLY; PostgreSQL row-level SELECT FOR UPDATE locking cannot be
proved with SQLite.
"""

from __future__ import annotations

import asyncio
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.api.eval_routes import _EVAL_TENANT_KEYS, set_eval_tms_transport  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.database import (  # noqa: E402
    create_db_engine,
    get_db_session,
    get_session_factory,
    init_db,
)
from app.intelligence.orchestrator import ConversationOrchestrator  # noqa: E402
from app.main import app  # noqa: E402
from app.models.conversation import Conversation, Message  # noqa: E402
from app.models.idempotency import TmsIdempotencyRecord  # noqa: E402
from app.models.shipment import Shipment, ShipmentTimelineEvent  # noqa: E402
from app.safety.crypto import encrypt_secret  # noqa: E402
from app.schemas.tms import AddressUpdateRequest, ReattemptRequest  # noqa: E402
from app.services.reminders import process_no_reply_reminders  # noqa: E402
from app.services.scheduler import retry_pending_opt_outs, run_maintenance_cycle  # noqa: E402
from app.tms.client import TmsClient, _reconcile_address, hash_api_key  # noqa: E402


def _next_non_sunday_date():
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date()
    cand = today + timedelta(days=1)
    return cand if cand.weekday() != 6 else (today + timedelta(days=2))


def test_chat_simulator_protected_while_eval_preserved(monkeypatch) -> None:
    """UUID alone must not authorize /api/chat/*; /api/eval/* remains independent."""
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
    set_eval_tms_transport(
        httpx.MockTransport(
            lambda req: httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "ndr_id": "NDR_EV_ISO",
                            "awb": "AWB_EV_ISO",
                            "reason_code": "CUSTOMER_NOT_REACHABLE",
                            "payment_mode": "COD",
                            "cod_amount": 400,
                            "customer": {"name": "Test", "phone": "9123456789", "preferred_language": "en"},
                            "address": {"line1": "1 Rd", "city": "Pune", "pincode": "411001"},
                        }
                    ],
                    "next_page": None,
                },
            )
        )
    )
    try:
        db = sf()
        ship = Shipment(
            awb="AWB_CHAT_AUTH",
            ndr_id="NDR_CHAT_AUTH",
            brand="BrandX",
            reason_code="CUSTOMER_NOT_REACHABLE",
            city="Pune",
            pincode="411001",
            tms_api_key_hash="tenant-chat",
        )
        db.add(ship)
        db.flush()
        conv = Conversation(
            shipment_id=ship.id,
            awb=ship.awb,
            tms_api_key_hash=ship.tms_api_key_hash,
            language="en",
            state="awaiting_reply",
            assigned_mode="ai",
        )
        db.add(conv)
        db.commit()
        cid = conv.id
        db.close()

        client = TestClient(app)

        # Unconfigured ops creds -> fail closed (503)
        monkeypatch.delenv("OPS_USERNAME", raising=False)
        monkeypatch.delenv("OPS_PASSWORD", raising=False)
        monkeypatch.setenv("EVAL_ENABLED", "true")
        monkeypatch.setenv("TMS_BASE_URL", "https://tms.example.test")
        get_settings.cache_clear()
        assert client.post(f"/api/chat/{cid}/customer-reply", json={"text": "hi"}).status_code == 503

        # Configured ops creds -> missing/wrong rejected (401), valid succeeds (200)
        monkeypatch.setenv("OPS_USERNAME", "ops-user")
        monkeypatch.setenv("OPS_PASSWORD", "OpsPass!2026")
        get_settings.cache_clear()
        assert client.post(f"/api/chat/{cid}/customer-reply", json={"text": "hi"}).status_code == 401
        assert (
            client.post(
                f"/api/chat/{cid}/customer-reply",
                json={"text": "hi"},
                auth=("ops-user", "wrong"),
            ).status_code
            == 401
        )
        assert (
            client.post(
                f"/api/chat/{cid}/customer-reply",
                json={"text": "hi"},
                auth=("ops-user", "OpsPass!2026"),
            ).status_code
            == 200
        )

        # Eval endpoint remains unaffected without ops credentials
        ev = client.post(
            "/api/eval/conversations",
            json={"awb": "AWB_EV_ISO", "tms_api_key": "eval-tenant-k"},
        )
        assert ev.status_code == 200
        assert set(ev.json().keys()) == {"conversation_id", "messages"}
    finally:
        _EVAL_TENANT_KEYS.clear()
        set_eval_tms_transport(None)
        app.dependency_overrides.clear()
        get_settings.cache_clear()


def test_tenant_isolation_for_same_awb_and_prod_webhook(monkeypatch) -> None:
    """Two tenants sharing the same AWB stay isolated across ledger, timeline, and ops detail."""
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
    monkeypatch.setenv("OPS_USERNAME", "ops-iso")
    monkeypatch.setenv("OPS_PASSWORD", "OpsIsoPass!2026")
    get_settings.cache_clear()

    try:
        db = sf()
        h1 = hash_api_key("tenant-key-1")
        h2 = hash_api_key("tenant-key-2")
        s1 = Shipment(awb="SHARED_AWB_1", ndr_id="NDR_T1", city="Pune", pincode="411001", tms_api_key_hash=h1)
        s2 = Shipment(awb="SHARED_AWB_1", ndr_id="NDR_T2", city="Delhi", pincode="110001", tms_api_key_hash=h2)
        db.add_all([s1, s2])
        db.flush()

        c1 = Conversation(shipment_id=s1.id, awb="SHARED_AWB_1", tms_api_key_hash=h1, language="en", state="awaiting_reply", assigned_mode="ai")
        c2 = Conversation(shipment_id=s2.id, awb="SHARED_AWB_1", tms_api_key_hash=h2, language="en", state="awaiting_reply", assigned_mode="ai")
        db.add_all([c1, c2])

        rec1 = TmsIdempotencyRecord(
            logical_action_key=f"{h1}:SHARED_AWB_1:reattempt:aaa",
            idempotency_key="idem-t1",
            awb="SHARED_AWB_1",
            action_type="reattempt",
            endpoint="/v1/shipments/SHARED_AWB_1/reattempt",
            request_payload_json={},
            status="succeeded",
        )
        rec2 = TmsIdempotencyRecord(
            logical_action_key=f"{h2}:SHARED_AWB_1:rto:bbb",
            idempotency_key="idem-t2",
            awb="SHARED_AWB_1",
            action_type="rto",
            endpoint="/v1/shipments/SHARED_AWB_1/rto",
            request_payload_json={},
            status="succeeded",
        )
        db.add_all([rec1, rec2])
        db.commit()
        cid1, cid2 = c1.id, c2.id

        # _append_timeline must NOT fall back to local_default when tenant key has no shipment.
        local_ship = Shipment(awb="ONLY_LOCAL", ndr_id="NDR_LOC", city="Pune", pincode="411001", tms_api_key_hash="local_default")
        db.add(local_ship)
        db.commit()
        other_client = TmsClient(api_key="unrelated-key", base_url="https://tms.example.test", db=db)
        other_client._append_timeline("ONLY_LOCAL", "test_ev", "actor", "should not attach")
        assert db.scalars(select(ShipmentTimelineEvent).where(ShipmentTimelineEvent.shipment_id == local_ship.id)).all() == []
        db.close()

        client = TestClient(app)
        auth = ("ops-iso", "OpsIsoPass!2026")

        d1 = client.get(f"/api/ops/conversations/{cid1}", auth=auth).json()
        d2 = client.get(f"/api/ops/conversations/{cid2}", auth=auth).json()
        assert [r["idempotency_key"] for r in d1["idempotency_records"]] == ["idem-t1"]
        assert [r["idempotency_key"] for r in d2["idempotency_records"]] == ["idem-t2"]

        assert len(client.get(f"/api/ops/conversations?tenant_key_hash={h1}", auth=auth).json()) == 1
        assert client.get(f"/api/ops/metrics?tenant_key_hash={h1}", auth=auth).json()["total_shipments"] == 1

        # Production webhook without TMS_WEBHOOK_SECRET (or TMS_API_KEY) must fail closed (503).
        monkeypatch.setenv("APP_ENV", "production")
        monkeypatch.setenv("TMS_WEBHOOK_ENABLED", "true")
        monkeypatch.delenv("TMS_WEBHOOK_SECRET", raising=False)
        monkeypatch.setenv("TMS_API_KEY", "prod-tms-key")
        get_settings.cache_clear()
        wh_payload = {
            "data": {
                "ndr_id": "NDR_PROD_WH",
                "awb": "AWB_PROD_WH",
                "reason_code": "CUSTOMER_NOT_REACHABLE",
                "payment_mode": "COD",
                "cod_amount": 300,
                "customer": {"name": "Test", "phone": "9123456789"},
                "address": {"line1": "1 Rd", "city": "Pune", "pincode": "411001"},
            }
        }
        assert client.post("/api/webhooks/tms", json=wh_payload).status_code == 503

        monkeypatch.setenv("TMS_WEBHOOK_SECRET", "prod-wh-secret")
        monkeypatch.delenv("TMS_API_KEY", raising=False)
        get_settings.cache_clear()
        assert (
            client.post(
                "/api/webhooks/tms",
                json=wh_payload,
                headers={"X-Webhook-Secret": "prod-wh-secret"},
            ).status_code
            == 503
        )
    finally:
        app.dependency_overrides.clear()
        get_settings.cache_clear()


def test_concurrent_idempotent_writes_and_pending_reconciliation(tmp_path: Path) -> None:
    """Concurrent writes on separate sessions fire only 1 POST; pending record reconciles before re-POST."""
    db_path = tmp_path / "concurrent_idem.sqlite"
    engine = create_db_engine(f"sqlite:///{db_path.as_posix()}")
    init_db(engine)
    sf = get_session_factory(engine)

    post_keys: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            post_keys.append(request.headers.get("Idempotency-Key", ""))
            return httpx.Response(200, json={"status": "scheduled"})
        return httpx.Response(404)

    db1 = sf()
    db2 = sf()
    try:
        req = ReattemptRequest(date=_next_non_sunday_date(), slot="morning", note="race test")
        c1 = TmsClient(api_key="k-race", base_url="https://tms.example.test", db=db1, transport=httpx.MockTransport(handler))
        c2 = TmsClient(api_key="k-race", base_url="https://tms.example.test", db=db2, transport=httpx.MockTransport(handler))

        async def run_both():
            return await asyncio.gather(
                c1.schedule_reattempt("AWB_RACE_1", req),
                c2.schedule_reattempt("AWB_RACE_1", req),
            )

        r1, r2 = asyncio.run(run_both())
        assert r1 == r2
        assert len(post_keys) == 1
    finally:
        db1.close()
        db2.close()
        engine.dispose()

    # Verify pre-existing pending record with attempt_count >= 1 reconciles via GET before re-POSTing.
    mem_engine = create_db_engine("sqlite:///:memory:")
    init_db(mem_engine)
    mem_sf = get_session_factory(mem_engine)
    db3 = mem_sf()
    writes_after_pending: list[str] = []
    target_date = _next_non_sunday_date()

    def pending_handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/v1/shipments/AWB_PEND_1":
            return httpx.Response(
                200,
                json={"awb": "AWB_PEND_1", "reattempt_date": target_date.isoformat(), "slot": "evening"},
            )
        if request.method == "POST":
            writes_after_pending.append(request.url.path)
            return httpx.Response(200, json={"ok": True})
        return httpx.Response(404)

    try:
        req2 = ReattemptRequest(date=target_date, slot="evening", note="pending check")
        c3 = TmsClient(api_key="k-pend", base_url="https://tms.example.test", db=db3, transport=httpx.MockTransport(pending_handler))
        from app.tms.client import _payload_fingerprint

        lkey = f"{c3.key_hash}:AWB_PEND_1:reattempt:{_payload_fingerprint(req2.model_dump(mode='json'))}"
        db3.add(
            TmsIdempotencyRecord(
                logical_action_key=lkey,
                idempotency_key="idem-pend-1",
                awb="AWB_PEND_1",
                action_type="reattempt",
                endpoint="/v1/shipments/AWB_PEND_1/reattempt",
                request_payload_json={},
                status="pending",
                attempt_count=1,
            )
        )
        db3.commit()
        res = asyncio.run(c3.schedule_reattempt("AWB_PEND_1", req2))
        assert res["reconciled"] is True
        assert writes_after_pending == []
    finally:
        db3.close()
        mem_engine.dispose()


def test_address_reconciliation_requires_line1_and_landmark_match() -> None:
    """Same city+pincode with different or missing line1/landmark must NOT falsely reconcile."""
    payload = {
        "line1": "Plot 9, MG Road",
        "landmark": "Near City Temple",
        "city": "Pune",
        "pincode": "411021",
    }
    assert _reconcile_address({}, payload) is False
    assert _reconcile_address({"address": {"city": "Pune", "pincode": "411021"}}, payload) is False
    assert (
        _reconcile_address(
            {"address": {"line1": "Plot 9, MG Road", "city": "Pune", "pincode": "411021"}},
            payload,
        )
        is False
    )
    assert (
        _reconcile_address(
            {"address": {"line1": "Old House 1", "landmark": "Near City Temple", "city": "Pune", "pincode": "411021"}},
            payload,
        )
        is False
    )
    assert (
        _reconcile_address(
            {"address": {"line1": "Plot 9, MG Road", "landmark": "Opposite Bus Stand", "city": "Pune", "pincode": "411021"}},
            payload,
        )
        is False
    )
    assert (
        _reconcile_address(
            {"address": {"line1": "  plot 9,   mg road ", "landmark": "near city temple", "city": "pune", "pincode": "411021"}},
            payload,
        )
        is True
    )


def test_integrity_error_savepoint_preserves_unrelated_session_work(tmp_path: Path) -> None:
    """IntegrityError on concurrent idempotency insert must NOT discard unrelated pending session objects."""
    db_path = tmp_path / "savepoint_idem.sqlite"
    engine = create_db_engine(f"sqlite:///{db_path.as_posix()}")
    init_db(engine)
    sf = get_session_factory(engine)

    db_seed = sf()
    db_caller = sf()
    try:
        ship = Shipment(awb="AWB_SP_1", ndr_id="NDR_SP_1", city="Pune", pincode="411001", tms_api_key_hash=hash_api_key("k-sp"))
        db_seed.add(ship)
        db_seed.flush()
        conv = Conversation(shipment_id=ship.id, awb="AWB_SP_1", tms_api_key_hash=ship.tms_api_key_hash, language="en", state="awaiting_reply", assigned_mode="human")
        db_seed.add(conv)
        db_seed.commit()
        cid = conv.id

        req = ReattemptRequest(date=_next_non_sunday_date(), slot="morning", note="savepoint")
        from app.tms.client import _payload_fingerprint

        lkey = f"{hash_api_key('k-sp')}:AWB_SP_1:reattempt:{_payload_fingerprint(req.model_dump(mode='json'))}"
        # Pre-insert succeeded record in another session so db_caller hits IntegrityError if it races,
        # OR pre-insert pending record in db_seed while db_caller has an uncommitted Message.
        db_seed.add(
            TmsIdempotencyRecord(
                logical_action_key=lkey,
                idempotency_key="idem-sp-1",
                awb="AWB_SP_1",
                action_type="reattempt",
                endpoint="/v1/shipments/AWB_SP_1/reattempt",
                request_payload_json={},
                status="succeeded",
                response_json={"status": "already_done"},
            )
        )
        # Keep a pending Message in db_caller BEFORE calling _execute_idempotent_write;
        # force _select_idempotency_record to return None once so insert hits IntegrityError.
        pending_msg = Message(conversation_id=cid, sender="ops", text="Preserved note", resolution_source="human")
        db_caller.add(pending_msg)
        db_seed.commit()

        client = TmsClient(
            api_key="k-sp",
            base_url="https://tms.example.test",
            db=db_caller,
            transport=httpx.MockTransport(lambda _r: httpx.Response(200, json={"ok": True})),
        )
        orig_select = client._select_idempotency_record
        calls = {"n": 0}

        def racy_select(key: str):
            calls["n"] += 1
            if calls["n"] == 1:
                return None  # Simulate race where row appeared between SELECT and INSERT
            return orig_select(key)

        client._select_idempotency_record = racy_select  # type: ignore[method-assign]
        res = asyncio.run(client.schedule_reattempt("AWB_SP_1", req))
        assert res == {"status": "already_done"}

        # Unrelated pending Message must still be present and committable!
        db_caller.commit()
        saved = db_caller.scalars(select(Message).where(Message.conversation_id == cid)).all()
        assert len(saved) == 1
        assert saved[0].text == "Preserved note"
    finally:
        db_seed.close()
        db_caller.close()
        engine.dispose()


def test_orchestrator_actual_path_negation_guard_and_immediate_stop() -> None:
    """Actual orchestrator path blocks Hinglish negation (0 writes) and persists immediate STOP without confirmation."""
    writes: list[str] = []

    def tms_handler(req: httpx.Request) -> httpx.Response:
        if req.method == "POST":
            writes.append(req.url.path)
        return httpx.Response(200, json={"ok": True})

    def gemini_reattempt(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "text": json.dumps(
                                        {
                                            "intent": "reattempt",
                                            "day_offset": 1,
                                            "slot": "morning",
                                            "confidence": 0.95,
                                        }
                                    )
                                }
                            ]
                        }
                    }
                ]
            },
        )

    engine = create_db_engine("sqlite:///:memory:")
    init_db(engine)
    db = get_session_factory(engine)()
    try:
        ship = Shipment(awb="AWB_ORCH_NEG", ndr_id="NDR_ORCH_NEG", city="Pune", pincode="411001", tms_api_key_hash="h-orch")
        db.add(ship)
        db.commit()
        db.refresh(ship)

        tms = TmsClient(api_key="k-orch", base_url="https://tms.example.test", db=db, transport=httpx.MockTransport(tms_handler))
        orch = ConversationOrchestrator(db, tms, llm_api_key="dummy-key", llm_transport=httpx.MockTransport(gemini_reattempt))
        conv, _ = orch.start_outreach(ship)

        # Even if Hinglish negation reaches Gate 3 and Gemini returns reattempt@0.95,
        # orchestrator rejects booking -> clarify, pending_action=None, 0 TMS writes.
        asyncio.run(orch.handle_customer_message(conv, ship, "No, baad mein try karo"))
        assert conv.pending_action is None
        assert conv.state == "awaiting_reply"
        assert writes == []

        # STOP is immediate without confirmation.
        asyncio.run(orch.handle_customer_message(conv, ship, "STOP"))
        assert ship.opted_out is True
        assert conv.resolved_outcome == "opt_out"
        assert writes == ["/v1/shipments/AWB_ORCH_NEG/opt-out"]
    finally:
        db.close()
        engine.dispose()


def test_maintenance_cycle_retries_pending_opt_out_and_reconciles_ndrs(monkeypatch) -> None:
    """Maintenance cycle runs reminders, NDR polling, and pending STOP TMS retries safely."""
    engine = create_db_engine("sqlite:///:memory:")
    init_db(engine)
    sf = get_session_factory(engine)
    db = sf()

    opt_out_calls: list[str] = []
    tms_mode = {"fail": True}

    def handler(req: httpx.Request) -> httpx.Response:
        if req.method == "GET" and req.url.path == "/v1/ndr":
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "ndr_id": "NDR_POLL_M1",
                            "awb": "AWB_POLL_M1",
                            "reason_code": "CUSTOMER_NOT_REACHABLE",
                            "payment_mode": "COD",
                            "cod_amount": 499,
                            "customer": {"name": "Test User", "phone": "9123456789", "preferred_language": "en"},
                            "address": {"line1": "10 Rd", "city": "Pune", "pincode": "411001"},
                        }
                    ],
                    "next_page": None,
                },
            )
        if req.method == "POST" and req.url.path.endswith("/opt-out"):
            opt_out_calls.append(req.headers.get("Idempotency-Key", ""))
            if tms_mode["fail"]:
                return httpx.Response(500, json={"error": "still_down"})
            return httpx.Response(200, json={"opted_out": True})
        return httpx.Response(404)

    async def noop_sleep(_: float) -> None:
        return None

    try:
        key_hash = hash_api_key("k-maint")
        ship = Shipment(
            awb="AWB_PEND_STOP",
            ndr_id="NDR_PEND_STOP",
            city="Pune",
            pincode="411001",
            status="opted_out_sync_pending",
            opted_out=True,
            tms_api_key_hash=key_hash,
        )
        db.add(ship)
        db.commit()
        db.refresh(ship)

        client = TmsClient(
            api_key="k-maint",
            base_url="https://tms.example.test",
            db=db,
            transport=httpx.MockTransport(handler),
            sleep=noop_sleep,
        )

        # Pass 1: TMS /opt-out still returns 500 -> local opted_out remains True & status pending.
        res1 = asyncio.run(run_maintenance_cycle(db, tms_client=client))
        assert res1["status"] == "ok"
        assert res1["polling"] == {
            "fetched": 1,
            "created": 1,
            "existing": 0,
            "outreach_started": 1,
        }
        assert res1["opt_out_retry"] == {
            "attempted": 1,
            "synced": 0,
            "failed": 1,
            "skipped_missing_key": 0,
        }
        db.refresh(ship)
        assert ship.opted_out is True
        assert ship.status == "opted_out_sync_pending"

        # Pass 2: TMS recovers -> retry_pending_opt_outs syncs and transitions to opted_out.
        tms_mode["fail"] = False
        res2 = asyncio.run(retry_pending_opt_outs(db, client))
        assert res2 == {"attempted": 1, "synced": 1, "failed": 0, "skipped_missing_key": 0}
        db.refresh(ship)
        assert ship.opted_out is True
        assert ship.status == "opted_out"
        events = [
            e.event_type
            for e in db.scalars(
                select(ShipmentTimelineEvent).where(ShipmentTimelineEvent.shipment_id == ship.id)
            ).all()
        ]
        assert "opt_out_recorded" in events
    finally:
        db.close()
        engine.dispose()


def test_metrics_distinguish_unavailable_from_zero_and_exclude_no_reply_from_resolved(
    monkeypatch,
) -> None:
    """No-reply escalations are not resolved; empty metrics return None instead of misleading 0."""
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
    monkeypatch.setenv("OPS_USERNAME", "ops-met")
    monkeypatch.setenv("OPS_PASSWORD", "OpsMetrics!2026")
    get_settings.cache_clear()

    try:
        client = TestClient(app)
        auth = ("ops-met", "OpsMetrics!2026")

        # Empty DB: rates, median, cost_per_rescued, and confirmed deliveries must be None (unavailable).
        m0 = client.get("/api/ops/metrics", auth=auth).json()
        assert m0["total_shipments"] == 0
        assert m0["contact_rate_pct"] is None
        assert m0["actioned_pct"] is None
        assert m0["median_time_to_resolve_minutes"] is None
        assert m0["cost_per_rescued_shipment_inr"] is None
        assert m0["under_inr_10_threshold"] is None
        assert m0["confirmed_deliveries_count"] is None
        assert m0["confirmed_delivery_rate_pct"] is None

        # Escalated no_reply must NOT set resolved_at or increment resolved_count.
        db = sf()
        s = Shipment(awb="AWB_NR_M", ndr_id="NDR_NR_M", city="Pune", pincode="411001", tms_api_key_hash="h-met")
        db.add(s)
        db.flush()
        c = Conversation(
            shipment_id=s.id,
            awb="AWB_NR_M",
            tms_api_key_hash="h-met",
            language="en",
            state="awaiting_reply",
            assigned_mode="ai",
            reminder_sent=True,
        )
        db.add(c)
        db.commit()
        c.started_at = c.started_at - timedelta(hours=3)
        db.commit()

        rem = process_no_reply_reminders(db, now_utc=datetime.now(ZoneInfo("UTC")), reminder_delay_minutes=30)
        assert rem == {"reminded": 0, "escalated": 1}
        db.refresh(c)
        assert c.state == "escalated_no_reply"
        assert c.resolved_at is None
        db.close()

        m1 = client.get("/api/ops/metrics", auth=auth).json()
        assert m1["total_shipments"] == 1
        assert m1["resolved_count"] == 0
        assert m1["human_escalated_count"] == 1
        assert m1["median_time_to_resolve_minutes"] is None
        assert m1["confirmed_deliveries_count"] is None
    finally:
        app.dependency_overrides.clear()
        get_settings.cache_clear()


def test_built_spa_serves_updated_auth_and_honest_labels() -> None:
    """Verify frontend source has updated auth/labels, and built dist/ serves them when present."""
    repo_root = Path(__file__).resolve().parents[2]
    app_tsx = (repo_root / "frontend" / "src" / "App.tsx").read_text(encoding="utf-8")
    api_ts = (repo_root / "frontend" / "src" / "api.ts").read_text(encoding="utf-8")
    assert "Global-Admin Operations Console" in app_tsx
    assert "Actioned / Scheduled" in app_tsx
    assert "/api/chat" in api_ts
    assert "resqflow_ops_basic_auth" in api_ts

    dist_dir = repo_root / "frontend" / "dist"
    if (dist_dir / "index.html").is_file():
        js_files = list((dist_dir / "assets").glob("*.js"))
        assert len(js_files) >= 1
        bundle_text = js_files[0].read_text(encoding="utf-8")
        assert "Global-Admin Operations Console" in bundle_text
        assert "Actioned / Scheduled" in bundle_text
        assert "/api/chat" in bundle_text
        assert "resqflow_ops_basic_auth" in bundle_text

        client = TestClient(app)
        r = client.get("/")
        assert r.status_code == 200
        assert "text/html" in r.headers.get("content-type", "")


def test_opt_out_retry_uses_exact_tenant_key_and_skips_missing_key(monkeypatch) -> None:
    """Eval/sandbox tenants use their own encrypted_tms_key; missing keys are skipped, never cross-used."""
    monkeypatch.setenv("TMS_BASE_URL", "https://tms.example.test")
    monkeypatch.setenv("TMS_API_KEY", "global-default-key")
    get_settings.cache_clear()

    engine = create_db_engine("sqlite:///:memory:")
    init_db(engine)
    db = get_session_factory(engine)()

    seen_auth_by_awb: dict[str, str] = {}

    def handler(req: httpx.Request) -> httpx.Response:
        if req.method == "POST" and req.url.path.endswith("/opt-out"):
            awb = req.url.path.split("/")[3]
            seen_auth_by_awb[awb] = req.headers.get("Authorization", "")
            return httpx.Response(200, json={"opted_out": True})
        return httpx.Response(404)

    try:
        # Tenant A (eval-created): has encrypted_tms_key on Conversation.
        s_a = Shipment(
            awb="AWB_TA_STOP",
            ndr_id="NDR_TA_STOP",
            city="Pune",
            pincode="411001",
            status="opted_out_sync_pending",
            opted_out=True,
            tms_api_key_hash=hash_api_key("eval-tenant-key-A"),
        )
        # Tenant B: no encrypted_tms_key and hash != global-default-key -> MUST be skipped.
        s_b = Shipment(
            awb="AWB_TB_NOKEY",
            ndr_id="NDR_TB_NOKEY",
            city="Pune",
            pincode="411001",
            status="opted_out_sync_pending",
            opted_out=True,
            tms_api_key_hash=hash_api_key("missing-tenant-key-B"),
        )
        db.add_all([s_a, s_b])
        db.flush()
        db.add(
            Conversation(
                shipment_id=s_a.id,
                awb=s_a.awb,
                tms_api_key_hash=s_a.tms_api_key_hash,
                language="en",
                state="resolved",
                resolved_outcome="opt_out",
                encrypted_tms_key=encrypt_secret("eval-tenant-key-A"),
            )
        )
        db.commit()

        summary = asyncio.run(
            retry_pending_opt_outs(db, transport=httpx.MockTransport(handler))
        )
        assert summary == {
            "attempted": 1,
            "synced": 1,
            "failed": 0,
            "skipped_missing_key": 1,
        }
        assert seen_auth_by_awb == {"AWB_TA_STOP": "Bearer eval-tenant-key-A"}
        db.refresh(s_a)
        db.refresh(s_b)
        assert s_a.status == "opted_out"
        assert s_b.status == "opted_out_sync_pending"
        assert s_b.opted_out is True
    finally:
        db.close()
        engine.dispose()
        get_settings.cache_clear()


def test_scheduler_fails_closed_on_supabase_transaction_pooler() -> None:
    """Session advisory locks are unsafe on PgBouncer port 6543; worker must fail closed."""
    from app.services.scheduler import _is_transaction_pooler_url

    assert _is_transaction_pooler_url("postgresql+psycopg://u:p@aws-0-ap-south-1.pooler.supabase.com:6543/postgres") is True
    assert _is_transaction_pooler_url("postgresql+psycopg://u:p@db.example.supabase.co:5432/postgres") is False

    class _FakeDialect:
        name = "postgresql"

    class _FakeBind:
        dialect = _FakeDialect()
        url = "postgresql+psycopg://user:pass@aws-0-ap-south-1.pooler.supabase.com:6543/postgres"

    class _FakeSession:
        def get_bind(self):
            return _FakeBind()

    res = asyncio.run(run_maintenance_cycle(_FakeSession()))  # type: ignore[arg-type]
    assert res["status"] == "skipped_unsafe_transaction_pooler_lock"


def test_ops_and_chat_fail_clearly_without_tms_base_url(monkeypatch) -> None:
    """Ops TMS actions and chat simulator require explicit TMS_BASE_URL (no hardcoded URL fallback)."""
    import app.api.chat_routes as chat_routes
    import app.api.eval_routes as eval_routes
    import app.api.ops_routes as ops_routes
    from app.database import get_db_session
    from app.main import app
    from fastapi.testclient import TestClient

    monkeypatch.setenv("TMS_BASE_URL", "")
    monkeypatch.setenv("TMS_API_KEY", "test-ops-key")
    monkeypatch.setenv("OPS_USERNAME", "ops")
    monkeypatch.setenv("OPS_PASSWORD", "test-ops-pass")
    monkeypatch.setenv("EVAL_ENABLED", "true")
    get_settings.cache_clear()

    engine = create_db_engine("sqlite:///:memory:")
    init_db(engine)
    sf = get_session_factory(engine)
    db = sf()
    ship = Shipment(
        awb="AWB_NO_URL_1",
        ndr_id="NDR_NO_URL_1",
        city="Pune",
        pincode="411001",
        status="open",
        tms_api_key_hash=hash_api_key("test-ops-key"),
    )
    db.add(ship)
    db.flush()
    conv = Conversation(
        shipment_id=ship.id,
        awb=ship.awb,
        tms_api_key_hash=ship.tms_api_key_hash,
        language="en",
        state="awaiting_reply",
    )
    db.add(conv)
    db.commit()
    cid = conv.id
    db.close()

    def override_db():
        s = sf()
        try:
            yield s
        finally:
            s.close()

    outbound_calls: list[str] = []

    def fail_if_called(req: httpx.Request) -> httpx.Response:
        outbound_calls.append(str(req.url))
        return httpx.Response(500)

    mock_transport = httpx.MockTransport(fail_if_called)
    app.dependency_overrides[get_db_session] = override_db
    chat_routes.set_chat_tms_transport(mock_transport)
    ops_routes.set_ops_tms_transport(mock_transport)
    eval_routes.set_eval_tms_transport(mock_transport)

    try:
        client = TestClient(app)
        ops_auth = ("ops", "test-ops-pass")

        # 1. Chat simulator requires explicit TMS_BASE_URL
        r_chat = client.post(
            f"/api/chat/{cid}/customer-reply",
            json={"text": "tomorrow morning"},
            auth=ops_auth,
        )
        assert r_chat.status_code == 503
        assert "TMS_BASE_URL" in r_chat.json()["detail"]

        # 2. Ops sandbox bootstrap requires explicit TMS_BASE_URL
        r_boot = client.post("/api/ops/sandbox/bootstrap", auth=ops_auth)
        assert r_boot.status_code == 503
        assert "TMS_BASE_URL" in r_boot.json()["detail"]

        # 3. Ops manual TMS write requires explicit TMS_BASE_URL (while note-only message still works)
        r_action = client.post(
            f"/api/ops/conversations/{cid}/operator-message",
            json={"text": "Switching to prepaid", "action": "prepaid"},
            auth=ops_auth,
        )
        assert r_action.status_code == 503
        assert "TMS_BASE_URL" in r_action.json()["detail"]

        r_note = client.post(
            f"/api/ops/conversations/{cid}/operator-message",
            json={"text": "Operator internal note"},
            auth=ops_auth,
        )
        assert r_note.status_code == 200

        # 4. Eval endpoint contract preserved and fails closed cleanly with 503 (0 outbound requests)
        r_eval = client.post(
            "/api/eval/conversations",
            json={"awb": "AWB_EVAL_NO_URL", "tms_api_key": "eval-key"},
        )
        assert r_eval.status_code == 503
        assert "TMS_BASE_URL" in r_eval.json()["detail"]
        assert outbound_calls == []
    finally:
        chat_routes.set_chat_tms_transport(None)
        ops_routes.set_ops_tms_transport(None)
        eval_routes.set_eval_tms_transport(None)
        app.dependency_overrides.clear()
        engine.dispose()
        get_settings.cache_clear()
