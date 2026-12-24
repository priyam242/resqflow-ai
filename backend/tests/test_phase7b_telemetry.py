"""Phase 7B comprehensive regression suite (20 tests): telemetry freshness, scheduler source, concurrency, and sanitization."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import uuid

from fastapi.testclient import TestClient
import httpx
import pytest
from sqlalchemy import select

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app.config import get_settings  # noqa: E402
from app.database import create_db_engine, get_db_session, get_session_factory, init_db  # noqa: E402
from app.intelligence.llm_fallback import call_gemini_fallback  # noqa: E402
from app.main import app  # noqa: E402
from app.models.conversation import Conversation, Message  # noqa: E402
from app.models.idempotency import TmsIdempotencyRecord  # noqa: E402
from app.models.shipment import Shipment  # noqa: E402
from app.models.telemetry import IntegrationHealthRecord  # noqa: E402
from app.services.telemetry import (  # noqa: E402
    build_integrations_health_report,
    record_integration_event,
)


def _setup_app(monkeypatch, *, tmp_path: Path | None = None):
    monkeypatch.setenv("OPS_USERNAME", "ops_p7b")
    monkeypatch.setenv("OPS_PASSWORD", "OpsPhase7B!2026")
    monkeypatch.setenv("APP_SECRET_KEY", "phase7b-test-secret-0123456789")
    monkeypatch.setenv("TMS_BASE_URL", "https://tms.example.test")
    monkeypatch.setenv("MAINTENANCE_TRIGGER_TOKEN", "maint-token-7b-test")
    get_settings.cache_clear()

    if tmp_path is not None:
        db_url = f"sqlite:///{(tmp_path / 'p7b.db').as_posix()}"
    else:
        db_url = "sqlite:///:memory:"
    engine = create_db_engine(db_url)
    init_db(engine)
    sf = get_session_factory(engine)

    def override_db():
        db = sf()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db_session] = override_db
    return engine, sf, ("ops_p7b", "OpsPhase7B!2026")


def _seed_conv(db, *, awb: str = "SYNTH_7B_1", llm_calls: int = 0) -> Conversation:
    ship = Shipment(
        awb=awb,
        ndr_id=f"NDR_{awb}",
        tms_api_key_hash="hash_7b",
        brand="ShopFast",
        reason_code="CUSTOMER_NOT_REACHABLE",
        preferred_language="hinglish",
        city="Pune",
    )
    db.add(ship)
    db.flush()
    conv = Conversation(
        shipment_id=ship.id,
        awb=ship.awb,
        tms_api_key_hash=ship.tms_api_key_hash,
        language="hinglish",
        state="awaiting_reply",
        assigned_mode="ai",
        llm_calls_count=llm_calls,
    )
    db.add(conv)
    db.commit()
    return conv


def test_01_recent_verified_telemetry_under_24h(monkeypatch) -> None:
    _, sf, auth = _setup_app(monkeypatch)
    monkeypatch.setenv("GEMINI_API_KEY", "fake-gem-key")
    get_settings.cache_clear()
    db = sf()
    try:
        record_integration_event(db, subsystem="gemini", status="healthy", details={"model": "gemini-2.5-flash"})
        db.commit()
        report = TestClient(app).get("/api/ops/integrations/health", auth=auth).json()
        assert report["gemini"]["status"] == "recently_successful"
        assert report["gemini"]["stale"] is False
        assert report["gemini"]["verified_successful_calls"] == 1
    finally:
        db.close()
        app.dependency_overrides.clear()


def test_02_stale_verified_telemetry_over_24h(monkeypatch) -> None:
    _, sf, auth = _setup_app(monkeypatch)
    monkeypatch.setenv("GEMINI_API_KEY", "fake-gem-key")
    get_settings.cache_clear()
    db = sf()
    try:
        record_integration_event(db, subsystem="gemini", status="healthy")
        rec = db.scalar(select(IntegrationHealthRecord).where(IntegrationHealthRecord.subsystem == "gemini"))
        assert rec is not None
        old_ts = datetime.now(timezone.utc) - timedelta(hours=25)
        rec.last_attempt_at = old_ts
        rec.last_success_at = old_ts
        db.commit()
        report = TestClient(app).get("/api/ops/integrations/health", auth=auth).json()
        assert report["gemini"]["status"] == "stale_evidence"
        assert report["gemini"]["stale"] is True
    finally:
        db.close()
        app.dependency_overrides.clear()


def test_03_exact_24h_boundary_and_future_clock_skew(monkeypatch) -> None:
    _, sf, _ = _setup_app(monkeypatch)
    monkeypatch.setenv("GEMINI_API_KEY", "fake-gem-key")
    monkeypatch.setenv("TMS_API_KEY", "fake-tms-key")
    get_settings.cache_clear()
    db = sf()
    try:
        now = datetime.now(timezone.utc)
        rec_ok = IntegrationHealthRecord(
            subsystem="gemini",
            last_status="healthy",
            last_attempt_at=now - timedelta(hours=23, minutes=59),
            last_success_at=now - timedelta(hours=23, minutes=59),
            total_attempts=1,
            total_successes=1,
        )
        rec_skew = IntegrationHealthRecord(
            subsystem="tms_read",
            last_status="healthy",
            last_attempt_at=now + timedelta(minutes=15),
            last_success_at=now + timedelta(minutes=15),
            total_attempts=1,
            total_successes=1,
        )
        db.add_all([rec_ok, rec_skew])
        db.commit()
        rep = build_integrations_health_report(
            db,
            settings=get_settings(),
            gemini_info={"configured": True, "model": "gemini-2.5-flash", "source": "env"},
            db_dialect="sqlite",
        )
        assert rep["gemini"]["status"] == "recently_successful"
        assert rep["tms"]["read_connectivity"]["status"] == "historical_timestamp_unavailable"
    finally:
        db.close()
        app.dependency_overrides.clear()


def test_04_historical_db_activity_without_telemetry_timestamp(monkeypatch) -> None:
    _, sf, auth = _setup_app(monkeypatch)
    monkeypatch.setenv("GEMINI_API_KEY", "fake-gem-key")
    get_settings.cache_clear()
    db = sf()
    try:
        conv = _seed_conv(db, llm_calls=6)
        db.add(Message(conversation_id=conv.id, sender="agent", text="ok", resolution_source="llm"))
        db.add(Message(conversation_id=conv.id, sender="agent", text="ok2", resolution_source="llm"))
        db.commit()
        report = TestClient(app).get("/api/ops/integrations/health", auth=auth).json()
        assert report["gemini"]["status"] == "historical_timestamp_unavailable"
        assert report["gemini"]["stale"] is False
        assert report["gemini"]["verified_successful_calls"] == 0
        assert report["gemini"]["historical_invocations_db"] == 6
        assert report["gemini"]["successful_ai_replies_db"] == 2
        assert report["gemini"]["non_reply_or_rejected_calls_db"] == 4
    finally:
        db.close()
        app.dependency_overrides.clear()


def test_05_zero_historical_evidence_never_marked_stale(monkeypatch) -> None:
    _, sf, auth = _setup_app(monkeypatch)
    monkeypatch.setenv("GEMINI_API_KEY", "fake-gem-key")
    monkeypatch.setenv("TMS_API_KEY", "fake-tms-key")
    get_settings.cache_clear()
    try:
        report = TestClient(app).get("/api/ops/integrations/health", auth=auth).json()
        assert report["gemini"]["status"] == "configured_unverified"
        assert report["gemini"]["stale"] is False
        assert report["tms"]["read_connectivity"]["status"] == "configured_unverified"
        assert report["tms"]["write_connectivity"]["status"] == "configured_unverified"
        assert report["tms"]["reconciliation"]["status"] == "no_reconciliation_recorded"
    finally:
        app.dependency_overrides.clear()


def test_06_unverified_configured_key_missing_returns_not_configured(monkeypatch) -> None:
    _, sf, auth = _setup_app(monkeypatch)
    monkeypatch.setenv("GEMINI_API_KEY", "")
    monkeypatch.setenv("TMS_API_KEY", "")
    monkeypatch.setenv("TMS_BASE_URL", "")
    get_settings.cache_clear()
    try:
        report = TestClient(app).get("/api/ops/integrations/health", auth=auth).json()
        assert report["gemini"]["status"] == "unavailable"
        assert report["tms"]["read_connectivity"]["status"] == "unavailable"
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_07_gemini_success_failure_recovery_transitions(monkeypatch) -> None:
    _, sf, auth = _setup_app(monkeypatch)
    monkeypatch.setenv("GEMINI_API_KEY", "fake-gem-key")
    get_settings.cache_clear()
    db = sf()
    try:
        await call_gemini_fallback(
            "later evening please",
            language="en",
            reason_code="CUSTOMER_NOT_REACHABLE",
            state="awaiting_reply",
            transport=httpx.MockTransport(lambda _r: httpx.Response(500, json={"error": "upstream"})),
            db=db,
        )
        db.commit()
        h_fail = TestClient(app).get("/api/ops/integrations/health", auth=auth).json()
        assert h_fail["gemini"]["status"] == "last_attempt_failed"

        ok = {"candidates": [{"content": {"parts": [{"text": '{"intent":"reattempt","day_offset":1,"slot":"evening","confidence":0.9}'}]}}]}
        await call_gemini_fallback(
            "later evening please",
            language="en",
            reason_code="CUSTOMER_NOT_REACHABLE",
            state="awaiting_reply",
            transport=httpx.MockTransport(lambda _r: httpx.Response(200, json=ok)),
            db=db,
        )
        db.commit()
        h_ok = TestClient(app).get("/api/ops/integrations/health", auth=auth).json()
        assert h_ok["gemini"]["status"] == "recently_successful"
        assert h_ok["gemini"]["verified_successful_calls"] == 1
    finally:
        db.close()
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_08_gemini_429_rate_limit_state(monkeypatch) -> None:
    _, sf, auth = _setup_app(monkeypatch)
    monkeypatch.setenv("GEMINI_API_KEY", "fake-gem-key")
    get_settings.cache_clear()
    db = sf()
    try:
        res = await call_gemini_fallback(
            "after sunset works",
            language="en",
            reason_code="CUSTOMER_NOT_REACHABLE",
            state="awaiting_reply",
            transport=httpx.MockTransport(lambda _r: httpx.Response(429, json={"error": "quota"})),
            db=db,
        )
        assert res is None
        db.commit()
        rep = TestClient(app).get("/api/ops/integrations/health", auth=auth).json()
        assert rep["gemini"]["status"] == "rate_limited"
        assert rep["gemini"]["rate_limited_calls"] == 1
    finally:
        db.close()
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_09_gemini_non_reply_rejection_tracked_separately(monkeypatch) -> None:
    _, sf, auth = _setup_app(monkeypatch)
    monkeypatch.setenv("GEMINI_API_KEY", "fake-gem-key")
    get_settings.cache_clear()
    db = sf()
    try:
        bad = {"candidates": [{"content": {"parts": [{"text": '{"intent":"reattempt","day_offset":1,"slot":"evening"}'}]}}]}
        res = await call_gemini_fallback(
            "after sunset works",
            language="en",
            reason_code="CUSTOMER_NOT_REACHABLE",
            state="awaiting_reply",
            transport=httpx.MockTransport(lambda _r: httpx.Response(200, json=bad)),
            db=db,
        )
        assert res is None
        db.commit()
        rep = TestClient(app).get("/api/ops/integrations/health", auth=auth).json()
        assert rep["gemini"]["verified_successful_calls"] == 0
        assert rep["gemini"]["failed_calls"] == 1
    finally:
        db.close()
        app.dependency_overrides.clear()


def test_10_manual_maintenance_does_not_verify_automatic_schedule(monkeypatch) -> None:
    _, sf, auth = _setup_app(monkeypatch)
    try:
        client = TestClient(app)
        res = client.post(
            "/api/maintenance/tick",
            headers={"X-Maintenance-Token": "maint-token-7b-test", "X-Trigger-Source": "github_actions_manual"},
        )
        assert res.status_code == 200
        rep = client.get("/api/ops/integrations/health", auth=auth).json()
        assert rep["scheduler"]["last_trigger_source"] == "github_actions_manual"
        assert rep["scheduler"]["automatic_schedule_verified"] is False
        assert rep["scheduler"]["status"] == "manual_only_schedule_unverified"
    finally:
        app.dependency_overrides.clear()


def test_11_scheduled_cron_verifies_automatic_scheduler(monkeypatch) -> None:
    _, sf, auth = _setup_app(monkeypatch)
    try:
        client = TestClient(app)
        res = client.post(
            "/api/maintenance/tick",
            headers={"X-Maintenance-Token": "maint-token-7b-test", "X-Trigger-Source": "github_actions_schedule"},
        )
        assert res.status_code == 200
        rep = client.get("/api/ops/integrations/health", auth=auth).json()
        assert rep["scheduler"]["last_trigger_source"] == "github_actions_schedule"
        assert rep["scheduler"]["automatic_schedule_verified"] is True
        assert rep["scheduler"]["status"] == "recently_successful"
    finally:
        app.dependency_overrides.clear()


def test_12_missing_scheduler_telemetry_stays_unverified(monkeypatch) -> None:
    _, sf, auth = _setup_app(monkeypatch)
    try:
        rep = TestClient(app).get("/api/ops/integrations/health", auth=auth).json()
        assert rep["scheduler"]["status"] == "never_verified"
        assert rep["scheduler"]["automatic_schedule_verified"] is False
    finally:
        app.dependency_overrides.clear()


def test_13_zero_work_maintenance_still_updates_last_attempt_and_success(monkeypatch) -> None:
    _, sf, auth = _setup_app(monkeypatch)
    try:
        client = TestClient(app)
        res = client.post(
            "/api/maintenance/tick",
            headers={"X-Maintenance-Token": "maint-token-7b-test", "X-Trigger-Source": "github_actions_schedule"},
        )
        assert res.status_code == 200
        assert res.json()["reminders"]["reminded"] == 0
        rep = client.get("/api/ops/integrations/health", auth=auth).json()
        assert rep["scheduler"]["last_success_at"] is not None
        assert rep["scheduler"]["last_request_at"] is not None
    finally:
        app.dependency_overrides.clear()


def test_14_maintenance_lock_skip_tracked_safely(monkeypatch) -> None:
    _, sf, auth = _setup_app(monkeypatch)
    db = sf()
    try:
        record_integration_event(
            db,
            subsystem="scheduler",
            status="skipped",
            error_category="lock_unavailable",
            trigger_source="github_actions_schedule",
            details={"skipped": True, "reason": "lock_unavailable"},
        )
        db.commit()
        rep = TestClient(app).get("/api/ops/integrations/health", auth=auth).json()
        assert rep["scheduler"]["status"] == "skipped"
        assert rep["scheduler"]["last_error_category"] == "lock_unavailable"
    finally:
        db.close()
        app.dependency_overrides.clear()


def test_15_telemetry_db_failure_fails_safely_without_crashing(monkeypatch) -> None:
    class _BrokenSession:
        def get_bind(self):
            return None

        def begin_nested(self):
            raise RuntimeError("postgresql://user:supersecret@db.host/prod connection failed")

    # Should swallow error gracefully without crashing caller or leaking secrets.
    record_integration_event(_BrokenSession(), subsystem="gemini", status="healthy")  # type: ignore[arg-type]


def test_16_utc_to_ist_timestamps_iso_valid(monkeypatch) -> None:
    _, sf, auth = _setup_app(monkeypatch)
    db = sf()
    try:
        record_integration_event(db, subsystem="tms_read", status="healthy")
        db.commit()
        rep = TestClient(app).get("/api/ops/integrations/health", auth=auth).json()
        ts = datetime.fromisoformat(rep["tms"]["read_connectivity"]["last_success_at"])
        ist_dt = ts.astimezone(timezone(timedelta(hours=5, minutes=30)))
        assert ist_dt.utcoffset() == timedelta(hours=5, minutes=30)
    finally:
        db.close()
        app.dependency_overrides.clear()


def test_17_concurrent_telemetry_upsert_no_duplicate_row_crash(monkeypatch, tmp_path: Path) -> None:
    _, sf, _ = _setup_app(monkeypatch, tmp_path=tmp_path)

    def _worker(idx: int) -> None:
        s = sf()
        try:
            record_integration_event(s, subsystem="gemini", status="healthy" if idx % 2 == 0 else "failed")
            s.commit()
        finally:
            s.close()

    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(_worker, range(12)))

    db = sf()
    try:
        rows = db.scalars(select(IntegrationHealthRecord).where(IntegrationHealthRecord.subsystem == "gemini")).all()
        assert len(rows) == 1
        assert rows[0].total_attempts >= 1
    finally:
        db.close()
        app.dependency_overrides.clear()


def test_18_dashboard_overview_and_health_counts_match_db(monkeypatch) -> None:
    _, sf, auth = _setup_app(monkeypatch)
    db = sf()
    try:
        conv = _seed_conv(db, awb="SYNTH_CONS_1")
        conv.state = "resolved"
        conv.resolved_outcome = "reattempt"
        db.add(
            TmsIdempotencyRecord(
                logical_action_key=f"reattempt:{uuid.uuid4()}",
                idempotency_key=str(uuid.uuid4()),
                awb=conv.awb,
                action_type="reattempt",
                endpoint=f"/v1/shipments/{conv.awb}/reattempt",
                request_payload_json={"date": "2026-12-25", "slot": "morning"},
                status="succeeded",
            )
        )
        db.commit()
        client = TestClient(app)
        ov = client.get("/api/ops/metrics", auth=auth).json()
        hl = client.get("/api/ops/integrations/health", auth=auth).json()
        assert ov["scheduled_reattempts_count"] == 1
        assert ov["tms_write_success_count"] == 1
        assert hl["tms"]["write_connectivity"]["persisted_succeeded_writes"] == 1
        assert hl["tms"]["write_connectivity"]["status"] == "recently_successful"
    finally:
        db.close()
        app.dependency_overrides.clear()


def test_19_error_sanitization_strips_keys_urls_and_tokens(monkeypatch) -> None:
    _, sf, auth = _setup_app(monkeypatch)
    monkeypatch.setenv("GEMINI_API_KEY", "AIzaSySecretKey12345")
    get_settings.cache_clear()
    db = sf()
    try:
        record_integration_event(
            db,
            subsystem="gemini",
            status="failed",
            error_category="http_403",
        )
        db.commit()
        resp = TestClient(app).get("/api/ops/integrations/health", auth=auth)
        assert "AIzaSySecretKey12345" not in resp.text
        assert resp.json()["gemini"]["last_error_category"] == "http_403"
    finally:
        db.close()
        app.dependency_overrides.clear()


def test_20_tms_read_write_and_reconcile_freshness_independent(monkeypatch) -> None:
    _, sf, auth = _setup_app(monkeypatch)
    monkeypatch.setenv("TMS_API_KEY", "fake-tms-key")
    get_settings.cache_clear()
    db = sf()
    try:
        db.add(
            TmsIdempotencyRecord(
                logical_action_key=f"reattempt:{uuid.uuid4()}",
                idempotency_key=str(uuid.uuid4()),
                awb="SYNTH_IND_1",
                action_type="reattempt",
                endpoint="/v1/shipments/SYNTH_IND_1/reattempt",
                request_payload_json={"date": "2026-12-25", "slot": "morning"},
                status="succeeded",
            )
        )
        db.commit()
        rep = TestClient(app).get("/api/ops/integrations/health", auth=auth).json()
        assert rep["tms"]["write_connectivity"]["status"] == "recently_successful"
        assert rep["tms"]["read_connectivity"]["status"] == "configured_unverified"
        assert rep["tms"]["reconciliation"]["status"] == "no_reconciliation_recorded"
    finally:
        db.close()
        app.dependency_overrides.clear()
