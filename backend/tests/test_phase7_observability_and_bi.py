"""Phase 7 regression tests: real observability, BI formulas, decision traces, scheduler validator, and 2k scalability."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import time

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

from app.api.eval_routes import set_eval_tms_transport  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.database import (  # noqa: E402
    create_db_engine,
    get_db_session,
    get_session_factory,
    init_db,
)
from app.intelligence.llm_fallback import call_gemini_fallback  # noqa: E402
from app.intelligence.orchestrator import ConversationOrchestrator  # noqa: E402
from app.main import app  # noqa: E402
from app.models.conversation import Conversation, Message  # noqa: E402
from app.models.idempotency import TmsIdempotencyRecord  # noqa: E402
from app.models.shipment import Shipment  # noqa: E402
from app.models.telemetry import IntegrationHealthRecord  # noqa: E402
from app.services.telemetry import record_integration_event  # noqa: E402
from app.tms.client import TmsClient  # noqa: E402
from scripts.validate_maintenance_response import validate_maintenance_payload  # noqa: E402


def _setup_memory_app(monkeypatch):
    monkeypatch.setenv("OPS_USERNAME", "ops_p7")
    monkeypatch.setenv("OPS_PASSWORD", "OpsPhase7!2026")
    monkeypatch.setenv("APP_SECRET_KEY", "phase7-test-secret-0123456789")
    monkeypatch.setenv("TMS_BASE_URL", "https://tms.example.test")
    get_settings.cache_clear()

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
    return sf, ("ops_p7", "OpsPhase7!2026")


def test_integrations_health_requires_auth_and_never_fakes_green(monkeypatch) -> None:
    """Configured API keys without verified calls must remain configured_unverified, never healthy."""
    sf, auth = _setup_memory_app(monkeypatch)
    monkeypatch.setenv("GEMINI_API_KEY", "AIzaFakeSecretKeyShouldNeverPrint123")
    monkeypatch.setenv("TMS_API_KEY", "tms_secret_key_should_never_print")
    get_settings.cache_clear()
    try:
        client = TestClient(app)
        assert client.get("/api/ops/integrations/health").status_code == 401

        resp = client.get("/api/ops/integrations/health", auth=auth)
        assert resp.status_code == 200
        body = resp.json()

        assert "AIzaFakeSecretKeyShouldNeverPrint123" not in resp.text
        assert "tms_secret_key_should_never_print" not in resp.text
        assert body["database"]["connected"] is True
        assert body["database"]["status"] == "recently_verified"
        assert isinstance(body["database"]["latency_ms"], float)

        # Key presence alone never turns Gemini or TMS green.
        assert body["gemini"]["configured"] is True
        assert body["gemini"]["status"] == "configured_unverified"
        assert body["tms"]["read_connectivity"]["status"] == "configured_unverified"
        assert body["tms"]["write_connectivity"]["status"] == "configured_unverified"
        assert body["scheduler"]["internal_worker_enabled"] is False
        assert body["ingestion"]["webhook_enabled"] is False
    finally:
        app.dependency_overrides.clear()
        get_settings.cache_clear()


@pytest.mark.asyncio
async def test_gemini_and_stale_telemetry_accuracy(monkeypatch) -> None:
    """Gemini telemetry distinguishes healthy vs 429 vs stale (>24h) evidence truthfully."""
    sf, auth = _setup_memory_app(monkeypatch)
    monkeypatch.setenv("GEMINI_API_KEY", "fake-gemini-key")
    get_settings.cache_clear()
    db = sf()
    try:
        # 1. HTTP 429 rate-limit recorded as rate_limited
        res_429 = await call_gemini_fallback(
            "delivery later evening",
            language="en",
            reason_code="COD_NOT_READY",
            state="awaiting_reply",
            transport=httpx.MockTransport(
                lambda _req: httpx.Response(429, json={"error": "rate_limited"})
            ),
            db=db,
        )
        assert res_429 is None
        db.commit()

        client = TestClient(app)
        h1 = client.get("/api/ops/integrations/health", auth=auth).json()
        assert h1["gemini"]["status"] == "rate_limited"
        assert h1["gemini"]["rate_limited_calls"] == 1
        assert h1["gemini"]["last_error_category"] == "http_429"

        # 2. Successful call clears failure and records recently_successful
        ok_payload = {
            "candidates": [
                {
                    "content": {
                        "parts": [
                            {
                                "text": '{"intent":"reattempt","day_offset":1,"slot":"evening","rto_reason":null,"confidence":0.92}'
                            }
                        ]
                    }
                }
            ],
            "usageMetadata": {"promptTokenCount": 100, "candidatesTokenCount": 30},
        }
        res_ok = await call_gemini_fallback(
            "delivery later evening",
            language="en",
            reason_code="COD_NOT_READY",
            state="awaiting_reply",
            transport=httpx.MockTransport(lambda _req: httpx.Response(200, json=ok_payload)),
            db=db,
        )
        assert res_ok is not None
        db.commit()

        h2 = client.get("/api/ops/integrations/health", auth=auth).json()
        assert h2["gemini"]["status"] == "recently_successful"
        assert h2["gemini"]["successful_calls"] == 1
        assert h2["gemini"]["stale"] is False

        # 3. Age telemetry >24h -> must mark stale_evidence cleanly
        rec = db.get(IntegrationHealthRecord, "gemini")
        assert rec is not None
        rec.last_attempt_at = datetime.now(timezone.utc) - timedelta(hours=26)
        rec.last_success_at = datetime.now(timezone.utc) - timedelta(hours=26)
        db.commit()

        h3 = client.get("/api/ops/integrations/health", auth=auth).json()
        assert h3["gemini"]["status"] == "stale_evidence"
        assert h3["gemini"]["stale"] is True
    finally:
        db.close()
        app.dependency_overrides.clear()
        get_settings.cache_clear()


@pytest.mark.asyncio
async def test_bi_metrics_formulas_decision_explanations_and_historical_null(monkeypatch) -> None:
    """Verify BI metrics, RTO exposure range, decision traces, and historical null safety."""
    sf, auth = _setup_memory_app(monkeypatch)
    db = sf()
    try:
        # Shipment 1: Resolved reattempt with customer reply + succeeded TMS write + trace
        s1 = Shipment(
            awb="BI_AWB_1",
            ndr_id="BI_NDR_1",
            brand="VastraKart",
            reason_code="COD_NOT_READY",
            city="Pune",
            pincode="411021",
            status="open",
            tms_api_key_hash="tenant_bi",
        )
        # Shipment 2: Unresolved open at-risk shipment with historical message (NO trace)
        s2 = Shipment(
            awb="BI_AWB_2",
            ndr_id="BI_NDR_2",
            brand="PureGlow",
            reason_code="CUSTOMER_NOT_REACHABLE",
            city="Mumbai",
            pincode="400001",
            status="open",
            tms_api_key_hash="tenant_bi",
        )
        db.add_all([s1, s2])
        db.flush()

        c2 = Conversation(
            shipment_id=s2.id,
            awb=s2.awb,
            tms_api_key_hash="tenant_bi",
            language="en",
            state="awaiting_reply",
            assigned_mode="human",
        )
        db.add(c2)
        db.flush()
        db.add(
            Message(
                conversation_id=c2.id,
                sender="agent",
                text="Historical outreach prior to Phase 7 tracer.",
                intent_detected="initial_outreach",
                resolution_source="template",
            )
        )
        db.commit()

        today = datetime(2026, 12, 24, tzinfo=timezone.utc).date()

        def tms_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"status": "REATTEMPT_SCHEDULED", "awb": "BI_AWB_1"})

        tms_client = TmsClient(
            api_key="bi-key",
            base_url="https://tms.example.test",
            db=db,
            transport=httpx.MockTransport(tms_handler),
        )
        orch = ConversationOrchestrator(db, tms_client, today_ist_fn=lambda: today)
        c1, _ = orch.start_outreach(s1)
        await orch.handle_customer_message(c1, s1, "कल शाम को डिलीवरी कर देना")
        await orch.handle_customer_message(c1, s1, "हाँ")

        client = TestClient(app)
        m = client.get("/api/ops/metrics", auth=auth).json()
        assert m["total_shipments"] == 2
        assert m["contacted_count"] == 2
        assert m["customer_responded_count"] == 1
        assert m["actioned_count"] == 1
        assert m["tms_write_success_count"] == 1
        assert m["confirmed_deliveries_count"] is None
        # Only Shipment 2 remains unresolved eligible -> 1 * 150..200
        assert m["rto_exposure_eligible_count"] == 1
        assert m["rto_exposure_inr_low"] == 150
        assert m["rto_exposure_inr_high"] == 200
        assert m["recovery_milestones"]["physical_delivery_confirmed"] is None
        assert len(m["activity_trend"]) >= 1

        # Detail for c1 must carry structured decision_explanation without PII/secrets
        d1 = client.get(f"/api/ops/conversations/{c1.id}", auth=auth).json()
        agent_msgs_1 = [msg for msg in d1["messages"] if msg["sender"] == "agent"]
        assert agent_msgs_1[-1]["decision_explanation"]["intent_detected"] == "reattempt"
        assert agent_msgs_1[-1]["decision_explanation"]["tms_sync_result"] == "succeeded"
        assert agent_msgs_1[-1]["decision_explanation"]["duplicate_protection"] == "applied"
        assert "bi-key" not in str(agent_msgs_1[-1]["decision_explanation"])

        # Historical conversation c2 must return null instead of inventing explanations
        d2 = client.get(f"/api/ops/conversations/{c2.id}", auth=auth).json()
        assert d2["messages"][0]["decision_explanation"] is None
    finally:
        db.close()
        app.dependency_overrides.clear()
        get_settings.cache_clear()


def test_scheduler_validator_and_trigger_source_tracking(monkeypatch) -> None:
    """Validate GitHub Actions response checker & trustworthy X-Trigger-Source recording."""
    rc_ok, md_ok = validate_maintenance_payload(
        {
            "status": "ok",
            "trigger_source": "github_actions_schedule",
            "duration_ms": 142.5,
            "concurrency_mode": "pg_advisory_lock",
            "polling": {"fetched": 10, "created": 2, "existing": 8, "outreach_started": 2},
            "reminders": {"checked": 5, "reminded": 1, "escalated": 0},
            "opt_out_retry": {"attempted": 0, "synced": 0, "failed": 0, "skipped_missing_key": 0},
        },
        trigger_event="schedule",
    )
    assert rc_ok == 0
    assert "fetched=10" in md_ok

    rc_skip, md_skip = validate_maintenance_payload(
        {"status": "skipped_pg_advisory_lock"},
        trigger_event="schedule",
    )
    assert rc_skip == 0
    assert "Overlap Lock Active" in md_skip

    rc_pool, _ = validate_maintenance_payload(
        {"status": "skipped_unsafe_transaction_pooler_lock"},
        trigger_event="schedule",
    )
    assert rc_pool == 1

    rc_err, _ = validate_maintenance_payload(
        {
            "status": "ok",
            "polling": {"error": "TmsTransientError"},
            "reminders": {"checked": 0, "reminded": 0, "escalated": 0},
            "opt_out_retry": {"attempted": 0, "synced": 0, "failed": 0},
        },
        trigger_event="schedule",
    )
    assert rc_err == 1

    sf, auth = _setup_memory_app(monkeypatch)
    monkeypatch.setenv("MAINTENANCE_TRIGGER_TOKEN", "p7-cron-secret")
    get_settings.cache_clear()
    try:
        client = TestClient(app)
        # Spoofed/unknown trigger source must be downgraded cleanly
        r = client.post(
            "/api/maintenance/tick",
            headers={
                "X-Maintenance-Token": "p7-cron-secret",
                "X-Trigger-Source": "totally_fake_source",
            },
        )
        assert r.status_code == 200
        assert r.json()["trigger_source"] == "external_trigger_unverified"

        h = client.get("/api/ops/integrations/health", auth=auth).json()
        assert h["scheduler"]["last_trigger_source"] == "external_trigger_unverified"
    finally:
        app.dependency_overrides.clear()
        get_settings.cache_clear()


@pytest.mark.parametrize("row_count", [0, 1, 50, 250, 2000])
def test_dashboard_queue_and_metrics_scale_up_to_2000_shipments(monkeypatch, row_count: int) -> None:
    """Ensure /api/ops/conversations & /api/ops/metrics stay fast (no N+1 explosion) at 2,000 rows."""
    sf, auth = _setup_memory_app(monkeypatch)
    db = sf()
    try:
        if row_count > 0:
            ships = [
                Shipment(
                    awb=f"SCALEAWB{i:05d}",
                    ndr_id=f"SCALENDR{i:05d}",
                    brand="VastraKart",
                    reason_code="COD_NOT_READY",
                    city="Pune",
                    pincode="411021",
                    status="open" if i % 2 == 0 else "reattempt_scheduled",
                    tms_api_key_hash="scale_tenant",
                )
                for i in range(row_count)
            ]
            db.add_all(ships)
            db.flush()
            convs = [
                Conversation(
                    shipment_id=s.id,
                    awb=s.awb,
                    tms_api_key_hash="scale_tenant",
                    language="hi" if idx % 2 == 0 else "en",
                    state="awaiting_reply" if idx % 2 == 0 else "resolved",
                    resolved_outcome=None if idx % 2 == 0 else "reattempt",
                    assigned_mode="ai",
                )
                for idx, s in enumerate(ships)
            ]
            db.add_all(convs)
            db.flush()
            msgs = [
                Message(
                    conversation_id=c.id,
                    sender="agent",
                    text=f"Sample scaled outreach {idx}",
                    intent_detected="initial_outreach",
                    resolution_source="template",
                )
                for idx, c in enumerate(convs)
            ]
            db.add_all(msgs)
            db.commit()

        client = TestClient(app)
        t0 = time.perf_counter()
        q_resp = client.get("/api/ops/conversations", auth=auth)
        m_resp = client.get("/api/ops/metrics", auth=auth)
        elapsed_s = time.perf_counter() - t0

        assert q_resp.status_code == 200
        assert m_resp.status_code == 200
        assert len(q_resp.json()) == row_count
        assert m_resp.json()["total_shipments"] == row_count
        assert elapsed_s < 5.0
    finally:
        db.close()
        app.dependency_overrides.clear()
        get_settings.cache_clear()
