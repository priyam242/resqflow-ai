"""Phase 8.3 tests for lightweight liveness, database readiness, and scheduler hardening."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import get_settings
from app.main import app


def test_liveness_and_readiness_endpoints(monkeypatch) -> None:
    monkeypatch.setenv("APP_ENV", "development")
    get_settings.cache_clear()
    client = TestClient(app)

    r_live = client.get("/api/health")
    assert r_live.status_code == 200
    assert r_live.json() == {"status": "ok", "service": "resqflow-ai"}

    r_ready = client.get("/api/ready")
    assert r_ready.status_code == 200
    assert r_ready.json()["status"] == "ready"

    # Simulated database failure must NEVER return fake HTTP 200 on /api/ready
    monkeypatch.setattr("app.api.health.get_engine", lambda: (_ for _ in ()).throw(RuntimeError("db down")))
    r_down = client.get("/api/ready")
    assert r_down.status_code == 503
    assert "Database readiness check failed" in r_down.json()["detail"]
    get_settings.cache_clear()


def test_validate_maintenance_response_matrix(tmp_path: Path) -> None:
    import sys

    scripts_dir = Path(__file__).resolve().parents[2] / "scripts"
    if str(scripts_dir) not in sys.path:
        sys.path.insert(0, str(scripts_dir))
    import validate_maintenance_response as vmr

    # 1. Valid response succeeds
    ok_payload = {
        "status": "ok",
        "trigger_source": "github_actions_schedule",
        "concurrency_mode": "pg_advisory_lock",
        "duration_ms": 142.5,
        "polling": {"fetched": 10, "created": 1, "existing": 9, "outreach_started": 1, "skipped": False},
        "reminders": {"checked": 20, "reminded": 2, "escalated": 1},
        "opt_out_retry": {"attempted": 0, "synced": 0, "failed": 0, "skipped_missing_key": 0},
    }
    p_ok = tmp_path / "ok.json"
    p_ok.write_text(json.dumps(ok_payload), encoding="utf-8")
    assert vmr.main([str(p_ok), "--trigger-event", "schedule"]) == 0

    # 2. Overlap advisory lock skips cleanly without error
    p_skip = tmp_path / "skip.json"
    p_skip.write_text(json.dumps({"status": "skipped_pg_advisory_lock"}), encoding="utf-8")
    assert vmr.main([str(p_skip), "--trigger-event", "schedule"]) == 0

    # 3. Unsafe transaction pooler fails closed (exit 1)
    p_pool = tmp_path / "pool.json"
    p_pool.write_text(json.dumps({"status": "skipped_unsafe_transaction_pooler_lock"}), encoding="utf-8")
    assert vmr.main([str(p_pool), "--trigger-event", "schedule"]) == 1

    # 4. Partial failure inside polling/opt_out_retry must return exit 1
    partial_fail = dict(ok_payload)
    partial_fail["opt_out_retry"] = {"attempted": 2, "synced": 1, "failed": 1, "skipped_missing_key": 0}
    p_partial = tmp_path / "partial.json"
    p_partial.write_text(json.dumps(partial_fail), encoding="utf-8")
    assert vmr.main([str(p_partial), "--trigger-event", "schedule"]) == 1

    # 5. Invalid JSON fails cleanly without traceback
    p_bad = tmp_path / "bad.json"
    p_bad.write_text("<html>502 Bad Gateway</html>", encoding="utf-8")
    assert vmr.main([str(p_bad), "--trigger-event", "schedule"]) == 1


def test_maintenance_tick_auth_fail_closed(monkeypatch) -> None:
    monkeypatch.setenv("MAINTENANCE_TRIGGER_TOKEN", "maint-secret-token-xyz")
    get_settings.cache_clear()
    client = TestClient(app)

    assert client.post("/api/maintenance/tick").status_code == 401
    assert (
        client.post(
            "/api/maintenance/tick",
            headers={"X-Maintenance-Token": "wrong-token"},
        ).status_code
        == 401
    )

    monkeypatch.setenv("MAINTENANCE_TRIGGER_TOKEN", "")
    get_settings.cache_clear()
    assert client.post("/api/maintenance/tick").status_code == 503
    get_settings.cache_clear()
