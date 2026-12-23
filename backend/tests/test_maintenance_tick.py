"""Tests for token-guarded external cron endpoint POST /api/maintenance/tick."""

from __future__ import annotations

import sys
from pathlib import Path

from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.api import maintenance_routes  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.database import (  # noqa: E402
    create_db_engine,
    get_db_session,
    get_session_factory,
    init_db,
)
from app.main import app  # noqa: E402
from app.services import scheduler  # noqa: E402


def _override_memory_db():
    engine = create_db_engine("sqlite:///:memory:")
    init_db(engine)
    session_factory = get_session_factory(engine)

    def override_db():
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    return override_db


def test_maintenance_tick_fails_closed_when_token_unset(monkeypatch) -> None:
    """When MAINTENANCE_TRIGGER_TOKEN is blank, /api/maintenance/tick must return 503."""
    monkeypatch.setenv("MAINTENANCE_TRIGGER_TOKEN", "")
    get_settings.cache_clear()
    app.dependency_overrides[get_db_session] = _override_memory_db()
    try:
        client = TestClient(app)
        resp = client.post("/api/maintenance/tick", headers={"X-Maintenance-Token": "anything"})
        assert resp.status_code == 503
    finally:
        app.dependency_overrides.clear()
        get_settings.cache_clear()


def test_maintenance_tick_rejects_missing_or_wrong_token(monkeypatch) -> None:
    """Missing or mismatched X-Maintenance-Token must return 401."""
    monkeypatch.setenv("MAINTENANCE_TRIGGER_TOKEN", "cron-secret-token-value")
    get_settings.cache_clear()
    app.dependency_overrides[get_db_session] = _override_memory_db()
    try:
        client = TestClient(app)
        r_missing = client.post("/api/maintenance/tick")
        r_wrong = client.post("/api/maintenance/tick", headers={"X-Maintenance-Token": "wrong-token"})
        assert r_missing.status_code == 401
        assert r_wrong.status_code == 401
    finally:
        app.dependency_overrides.clear()
        get_settings.cache_clear()


def test_maintenance_tick_executes_bounded_cycle_and_does_not_unlock_ops(monkeypatch) -> None:
    """Valid maintenance token executes bounded cycle and grants zero /api/ops/* access."""
    monkeypatch.setenv("MAINTENANCE_TRIGGER_TOKEN", "cron-secret-token-value")
    monkeypatch.setenv("OPS_USERNAME", "ops_admin")
    monkeypatch.setenv("OPS_PASSWORD", "supersecretpass")
    monkeypatch.setenv("TMS_BASE_URL", "https://tms.example.test")
    monkeypatch.setenv("TMS_API_KEY", "test_tms_key_123")
    get_settings.cache_clear()

    observed_max_pages: list[int | None] = []

    async def fake_poll(db, client, *, auto_outreach=False, max_pages=None):
        observed_max_pages.append(max_pages)
        return {"fetched": 1, "created": 1, "updated": 0, "outreach_sent": 1}

    def fake_reminders(db, *, now_utc=None, reminder_delay_minutes=None):
        return {"checked": 2, "reminded": 1, "escalated": 0}

    async def fake_opt_out(db, *, tms_client=None, base_url=None, transport=None):
        return {"retried": 0, "synced": 0, "failed": 0, "skipped_missing_key": 0}

    monkeypatch.setattr(scheduler, "poll_and_reconcile_ndrs", fake_poll)
    monkeypatch.setattr(scheduler, "process_no_reply_reminders", fake_reminders)
    monkeypatch.setattr(scheduler, "retry_pending_opt_outs", fake_opt_out)
    monkeypatch.setattr(maintenance_routes, "run_maintenance_cycle", scheduler.run_maintenance_cycle)

    app.dependency_overrides[get_db_session] = _override_memory_db()
    try:
        client = TestClient(app)
        resp = client.post(
            "/api/maintenance/tick",
            headers={"X-Maintenance-Token": "cron-secret-token-value"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["polling"]["outreach_sent"] == 1
        assert data["reminders"]["reminded"] == 1
        assert observed_max_pages == [4]

        # Holding the maintenance token must never grant global-admin ops console access.
        ops_resp = client.get(
            "/api/ops/metrics",
            headers={"X-Maintenance-Token": "cron-secret-token-value"},
        )
        assert ops_resp.status_code == 401
    finally:
        app.dependency_overrides.clear()
        get_settings.cache_clear()
