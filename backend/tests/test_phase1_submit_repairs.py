"""Regression tests for Phase 1 submission repairs (Auth, Eval UI/API, Neon, Gemini, Takeover)."""

from __future__ import annotations

from datetime import datetime, timedelta
import json
from pathlib import Path
import sys
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient
import httpx
import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import app.config as app_config  # noqa: E402
from app.api.ops_routes import set_ops_tms_transport  # noqa: E402
from app.config import (  # noqa: E402
    DEFAULT_GEMINI_MODEL,
    Settings,
    get_effective_gemini_model,
    get_gemini_runtime_status,
    get_settings,
)
from app.database import (  # noqa: E402
    create_db_engine,
    get_db_session,
    get_session_factory,
    init_db,
    normalize_database_url,
)
from app.main import app  # noqa: E402
from app.models.conversation import Conversation  # noqa: E402
from app.models.shipment import Shipment  # noqa: E402
from app.safety.crypto import encrypt_secret  # noqa: E402
from app.services.scheduler import _is_transaction_pooler_url, run_maintenance_cycle  # noqa: E402
from evaluation.run_eval import evaluate_dataset  # noqa: E402
from scripts import init_local_env  # noqa: E402


def _next_valid_non_sunday_ist() -> str:
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date()
    for offset in range(1, 5):
        cand = today + timedelta(days=offset)
        if cand.weekday() != 6:
            return cand.isoformat()
    return today.isoformat()


def _override_memory_db():
    engine = create_db_engine("sqlite:///:memory:")
    init_db(engine)
    sf = get_session_factory(engine)

    def _gen():
        db = sf()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db_session] = _gen
    return sf, engine


def test_env_loading_works_when_cwd_is_outside_repo_root(tmp_path: Path, monkeypatch) -> None:
    """Settings env_file is anchored to repo root and works when cwd is outside repo root."""
    assert Path(Settings.model_config["env_file"]).resolve() == Path(app_config._ENV_FILE).resolve()
    assert Path(app_config._ENV_FILE).parent.resolve() == REPO_ROOT.resolve()

    fake_env = tmp_path / ".env"
    fake_env.write_text(
        "OPS_USERNAME=cwd-ops\nOPS_PASSWORD=CwdStrong!99\nAPP_SECRET_KEY=cwd-secret-123456\n",
        encoding="utf-8",
    )
    monkeypatch.delenv("OPS_USERNAME", raising=False)
    monkeypatch.delenv("OPS_PASSWORD", raising=False)
    elsewhere = tmp_path / "subdir"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)

    s = Settings(_env_file=str(fake_env))
    assert s.OPS_USERNAME == "cwd-ops"
    assert s.OPS_PASSWORD == "CwdStrong!99"


def test_ops_auth_status_endpoint_and_fail_closed(monkeypatch) -> None:
    """Unauthenticated /api/auth/ops-status exposes boolean status only, never credentials."""
    sf, engine = _override_memory_db()
    try:
        client = TestClient(app)
        monkeypatch.delenv("OPS_USERNAME", raising=False)
        monkeypatch.delenv("OPS_PASSWORD", raising=False)
        get_settings.cache_clear()

        s1 = client.get("/api/auth/ops-status")
        assert s1.status_code == 200
        assert s1.json() == {"ops_auth_configured": False, "app_env": "development"}
        assert client.get("/api/ops/metrics").status_code == 503

        monkeypatch.setenv("OPS_USERNAME", "phase1-admin")
        monkeypatch.setenv("OPS_PASSWORD", "Phase1Admin!2026")
        get_settings.cache_clear()

        s2 = client.get("/api/auth/ops-status")
        assert s2.status_code == 200
        assert s2.json() == {"ops_auth_configured": True, "app_env": "development"}
        assert "phase1-admin" not in s2.text
        assert "Phase1Admin!2026" not in s2.text
        assert client.get("/api/ops/metrics").status_code == 401
        assert client.get("/api/ops/metrics", auth=("phase1-admin", "Phase1Admin!2026")).status_code == 200
    finally:
        app.dependency_overrides.clear()
        get_settings.cache_clear()
        engine.dispose()


def test_init_local_env_refuses_overwrite_and_prints_no_secrets(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    """scripts/init_local_env.py writes local .env cleanly, refuses overwrite, prints no secrets."""
    example = tmp_path / ".env.example"
    env_file = tmp_path / ".env"
    example.write_text(
        "APP_ENV=development\nAPP_SECRET_KEY=replace-me\nOPS_USERNAME=\nOPS_PASSWORD=\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(init_local_env, "ENV_EXAMPLE", example)
    monkeypatch.setattr(init_local_env, "ENV_FILE", env_file)
    monkeypatch.setattr("builtins.input", lambda _: "local-ops-admin")
    monkeypatch.setattr(init_local_env.getpass, "getpass", lambda _: "SecretPass!9876")

    rc1 = init_local_env.main()
    out1 = capsys.readouterr().out
    assert rc1 == 0
    assert env_file.is_file()
    content = env_file.read_text(encoding="utf-8")
    assert "OPS_USERNAME=local-ops-admin" in content
    assert "OPS_PASSWORD=SecretPass!9876" in content
    assert "APP_SECRET_KEY=replace-me" not in content
    assert "SecretPass!9876" not in out1

    rc2 = init_local_env.main()
    assert rc2 == 1
    assert env_file.read_text(encoding="utf-8") == content


def test_eval_summary_states_valid_absent_and_malformed(tmp_path: Path, monkeypatch) -> None:
    """GET /api/ops/eval-summary handles valid JSON, absent file (null), and malformed JSON (500)."""
    sf, engine = _override_memory_db()
    monkeypatch.setenv("OPS_USERNAME", "eval-ops")
    monkeypatch.setenv("OPS_PASSWORD", "EvalOps!2026")
    get_settings.cache_clear()

    import app.api.ops_routes as ops_routes_mod

    docs_dir = tmp_path / "docs"
    docs_dir.mkdir()
    monkeypatch.setattr(ops_routes_mod, "_REPO_ROOT", tmp_path)

    try:
        client = TestClient(app)
        auth = ("eval-ops", "EvalOps!2026")

        r_absent = client.get("/api/ops/eval-summary", auth=auth)
        assert r_absent.status_code == 200
        assert r_absent.json() == {"eval_report": None, "dataset_profile": None}

        (docs_dir / "eval_report.json").write_text("{not-valid-json", encoding="utf-8")
        r_bad = client.get("/api/ops/eval-summary", auth=auth)
        assert r_bad.status_code == 500

        (docs_dir / "eval_report.json").write_text(
            json.dumps(
                {
                    "total_conversations": 10,
                    "passed_conversations": 10,
                    "overall_accuracy_pct": 100.0,
                    "actioned_shipments_count": 6,
                    "confirmed_deliveries_count": None,
                    "is_simulated_offline": True,
                }
            ),
            encoding="utf-8",
        )
        r_ok = client.get("/api/ops/eval-summary", auth=auth)
        assert r_ok.status_code == 200
        assert r_ok.json()["eval_report"]["actioned_shipments_count"] == 6
        assert r_ok.json()["eval_report"]["confirmed_deliveries_count"] is None
    finally:
        app.dependency_overrides.clear()
        get_settings.cache_clear()
        engine.dispose()


def test_ops_metrics_separates_actioned_from_confirmed_deliveries(monkeypatch) -> None:
    """Ops metrics split scheduled/actioned counts from confirmed_deliveries_count (None)."""
    sf, engine = _override_memory_db()
    monkeypatch.setenv("OPS_USERNAME", "met-ops")
    monkeypatch.setenv("OPS_PASSWORD", "MetOps!2026")
    get_settings.cache_clear()

    try:
        db = sf()
        outcomes = [
            ("AWB_R1", "resolved", "reattempt", False),
            ("AWB_A1", "resolved", "address_update", False),
            ("AWB_P1", "resolved", "prepaid", False),
            ("AWB_RTO1", "resolved", "rto", False),
            ("AWB_STOP1", "opted_out", "opt_out", True),
            ("AWB_ESC1", "escalated_no_reply", None, False),
        ]
        for idx, (awb, state, outcome, opted_out) in enumerate(outcomes):
            s = Shipment(
                awb=awb,
                ndr_id=f"NDR_{idx}_{awb}",
                city="Pune",
                pincode="411001",
                opted_out=opted_out,
                tms_api_key_hash="h-met-1",
            )
            db.add(s)
            db.flush()
            c = Conversation(
                shipment_id=s.id,
                awb=awb,
                tms_api_key_hash="h-met-1",
                language="en",
                state=state,
                resolved_outcome=outcome,
                assigned_mode="human" if state == "escalated_no_reply" else "ai",
                resolved_at=datetime.now(ZoneInfo("UTC")) if state == "resolved" else None,
            )
            db.add(c)
        db.commit()
        db.close()

        client = TestClient(app)
        res = client.get("/api/ops/metrics", auth=("met-ops", "MetOps!2026"))
        assert res.status_code == 200
        body = res.json()
        assert body["total_shipments"] == 6
        assert body["actioned_count"] == 3
        assert body["scheduled_reattempts_count"] == 1
        assert body["address_updates_count"] == 1
        assert body["prepaid_conversions_count"] == 1
        assert body["rto_count"] == 1
        assert body["opted_out_count"] == 1
        assert body["human_escalated_count"] == 1
        assert body["confirmed_deliveries_count"] is None
        assert body["confirmed_delivery_rate_pct"] is None
        assert body["cost_per_confirmed_rescued_shipment_inr"] is None
        assert body["cost_per_actioned_shipment_inr"] == 0.0
    finally:
        app.dependency_overrides.clear()
        get_settings.cache_clear()
        engine.dispose()


def test_run_eval_emits_honest_actioned_and_cost_fields(tmp_path: Path) -> None:
    """evaluate_dataset reports actioned_shipments_count and None for confirmed deliveries."""
    import asyncio

    pilot_dir = tmp_path / "pilot"
    pilot_dir.mkdir()
    convs = [
        {
            "conversation_id": "SYNTH_1",
            "reason_code": "CUSTOMER_NOT_REACHABLE",
            "preferred_language": "en",
            "payment_mode": "COD",
            "cod_amount": 500,
            "gold": {"action": "reattempt"},
            "turns": [
                {"sender": "customer", "text": "Please reattempt tomorrow evening"},
                {"sender": "customer", "text": "Yes, correct"},
            ],
        },
        {
            "conversation_id": "SYNTH_2",
            "reason_code": "COD_NOT_READY",
            "preferred_language": "en",
            "payment_mode": "COD",
            "cod_amount": 700,
            "gold": {"action": "opt_out"},
            "turns": [{"sender": "customer", "text": "STOP"}],
        },
    ]
    (pilot_dir / "sample_conversations.jsonl").write_text(
        "\n".join(json.dumps(c) for c in convs) + "\n",
        encoding="utf-8",
    )
    report = asyncio.run(evaluate_dataset(pilot_dir))
    assert report["total_conversations"] == 2
    assert report["actioned_shipments_count"] == 1
    assert report["scheduled_reattempts_count"] == 1
    assert report["opt_outs_count"] == 1
    assert report["confirmed_deliveries_count"] is None
    assert report["rescued_shipments_count"] is None
    assert report["cost_per_confirmed_rescued_shipment_inr"] is None
    assert report["avg_cost_per_rescued_shipment_inr"] is None
    assert report["under_inr_10_threshold"] is None
    assert report["is_simulated_offline"] is True
    assert "Estimated Gemini API token cost" in report["ai_cost_note"]
    assert "per simulated actioned shipment only" in report["ai_cost_note"]


def test_neon_direct_and_pooler_url_normalization_and_engine_args(monkeypatch) -> None:
    """Neon direct & -pooler URLs normalize cleanly, preserve params, and configure psycopg args."""
    direct_url = (
        "postgres://neondb_owner:pass@ep-cool-sky-12345.us-east-2.aws.neon.tech/"
        "neondb?sslmode=require&channel_binding=require"
    )
    norm_direct = normalize_database_url(direct_url)
    assert norm_direct.startswith("postgresql+psycopg://")
    assert "sslmode=require" in norm_direct
    assert "channel_binding=require" in norm_direct

    pooler_url = (
        "postgresql://neondb_owner:pass@ep-cool-sky-12345-pooler.us-east-2.aws.neon.tech/"
        "neondb?sslmode=require&pgbouncer=true"
    )
    norm_pooler = normalize_database_url(pooler_url)
    assert norm_pooler.startswith("postgresql+psycopg://")
    assert "sslmode=require" in norm_pooler
    assert "pgbouncer=true" in norm_pooler

    captured: dict[str, object] = {}

    class _MockEngine:
        def dispose(self) -> None:
            pass

    mock_engine = _MockEngine()

    def fake_create_engine(url, **kwargs):
        captured["url"] = url
        captured["kwargs"] = kwargs
        return mock_engine

    monkeypatch.setattr("app.database.create_engine", fake_create_engine)
    res = create_db_engine(pooler_url)
    assert res is mock_engine
    assert captured["kwargs"]["pool_pre_ping"] is True
    assert captured["kwargs"]["pool_recycle"] == 300
    assert captured["kwargs"]["connect_args"] == {
        "prepare_threshold": None,
        "connect_timeout": 10,
    }

    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("DATABASE_URL", "sqlite:///./prod_not_allowed.db")
    monkeypatch.setenv("OPS_USERNAME", "u")
    monkeypatch.setenv("OPS_PASSWORD", "strongpass123")
    monkeypatch.setenv("APP_SECRET_KEY", "strong-app-secret-key-12345")
    get_settings.cache_clear()
    with pytest.raises(RuntimeError, match="PostgreSQL"):
        app_config.validate_runtime_settings()


def test_scheduler_fails_closed_for_neon_pooler_url(monkeypatch) -> None:
    """Neon -pooler URLs fail closed for session advisory locks; worker disabled by default."""
    monkeypatch.delenv("BACKGROUND_WORKER_ENABLED", raising=False)
    get_settings.cache_clear()
    assert get_settings().BACKGROUND_WORKER_ENABLED is False

    neon_pooler = "postgresql+psycopg://user:pass@ep-demo-pooler.us-east-2.aws.neon.tech/neondb?sslmode=require"
    assert _is_transaction_pooler_url(neon_pooler) is True
    assert _is_transaction_pooler_url("postgresql+psycopg://user:pass@ep-demo.us-east-2.aws.neon.tech/neondb") is False

    class _FakeDialect:
        name = "postgresql"

    class _FakeBind:
        dialect = _FakeDialect()
        url = neon_pooler

    class _FakeSession:
        def get_bind(self):
            return _FakeBind()

    import asyncio

    summary = asyncio.run(run_maintenance_cycle(_FakeSession()))  # type: ignore[arg-type]
    assert summary["status"] == "skipped_unsafe_transaction_pooler_lock"


def test_gemini_model_precedence_and_runtime_status_secret_free(
    tmp_path: Path, monkeypatch
) -> None:
    """GEMINI_MODEL precedence follows env > .env > default; runtime-status leaks zero secrets."""
    fake_env = tmp_path / ".env"
    fake_env.write_text(
        "GEMINI_MODEL=gemini-from-dotenv\nGEMINI_API_KEY=AIzaFakeSecretValue123456\n"
        "OPS_USERNAME=rt-ops\nOPS_PASSWORD=RtOpsSecret!99\nAPP_SECRET_KEY=RtAppSecretKey!123456\n",
        encoding="utf-8",
    )
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    s_dotenv = Settings(_env_file=str(fake_env))
    assert get_effective_gemini_model(s_dotenv) == "gemini-from-dotenv"
    assert get_gemini_runtime_status(s_dotenv)["source"] == ".env"

    monkeypatch.setenv("GEMINI_MODEL", "gemini-from-env")
    s_env = Settings(_env_file=str(fake_env))
    assert get_effective_gemini_model(s_env) == "gemini-from-env"
    assert get_gemini_runtime_status(s_env)["source"] == "env"

    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    monkeypatch.setenv("OPS_USERNAME", "rt-ops")
    monkeypatch.setenv("OPS_PASSWORD", "RtOpsSecret!99")
    monkeypatch.setenv("APP_SECRET_KEY", "RtAppSecretKey!123456")
    get_settings.cache_clear()
    assert get_effective_gemini_model() == DEFAULT_GEMINI_MODEL
    assert get_gemini_runtime_status()["source"] == "default"

    sf, engine = _override_memory_db()
    try:
        client = TestClient(app)
        assert client.get("/api/ops/runtime-status").status_code == 401
        r = client.get("/api/ops/runtime-status", auth=("rt-ops", "RtOpsSecret!99"))
        assert r.status_code == 200
        data = r.json()
        assert data["gemini_model"] == DEFAULT_GEMINI_MODEL
        assert data["gemini_model_source"] == "default"
        assert data["ops_auth_configured"] is True
        assert data["background_worker_enabled"] is False
        assert "RtOpsSecret" not in r.text
        assert "RtAppSecretKey" not in r.text
        assert "AIza" not in r.text
    finally:
        app.dependency_overrides.clear()
        get_settings.cache_clear()
        engine.dispose()


def test_manual_ops_takeover_reattempt_address_and_optout_409(monkeypatch) -> None:
    """Operator takeover supports reattempt & address_update cleanly and blocks opted-out (409)."""
    sf, engine = _override_memory_db()
    monkeypatch.setenv("OPS_USERNAME", "take-ops")
    monkeypatch.setenv("OPS_PASSWORD", "TakeOps!2026")
    monkeypatch.setenv("TMS_BASE_URL", "https://tms.example.test")
    monkeypatch.setenv("APP_SECRET_KEY", "takeover-secret-12345")
    get_settings.cache_clear()

    tms_writes: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/v1/pincodes/411021":
            return httpx.Response(200, json={"pincode": "411021", "serviceable": True, "valid": True})
        if request.method == "GET" and request.url.path == "/v1/pincodes/999999":
            return httpx.Response(200, json={"pincode": "999999", "serviceable": False, "valid": False})
        if request.method == "POST":
            tms_writes.append((request.url.path, request.headers.get("Idempotency-Key", "")))
            return httpx.Response(200, json={"ok": True})
        return httpx.Response(404, json={"detail": "not mocked"})

    set_ops_tms_transport(httpx.MockTransport(handler))
    try:
        db = sf()
        enc_key = encrypt_secret("take-tms-key", secret_key="takeover-secret-12345")
        s1 = Shipment(
            awb="AWB_TAKE_1",
            ndr_id="NDR_TAKE_1",
            city="Pune",
            pincode="411001",
            tms_api_key_hash="h-take",
        )
        s2 = Shipment(
            awb="AWB_TAKE_OPTED",
            ndr_id="NDR_TAKE_OPTED",
            city="Pune",
            pincode="411001",
            opted_out=True,
            tms_api_key_hash="h-take",
        )
        db.add_all([s1, s2])
        db.flush()
        c1 = Conversation(
            shipment_id=s1.id,
            awb="AWB_TAKE_1",
            tms_api_key_hash="h-take",
            encrypted_tms_key=enc_key,
            language="en",
            state="awaiting_reply",
            assigned_mode="ai",
        )
        c2 = Conversation(
            shipment_id=s2.id,
            awb="AWB_TAKE_OPTED",
            tms_api_key_hash="h-take",
            encrypted_tms_key=enc_key,
            language="en",
            state="opted_out",
            resolved_outcome="opt_out",
            assigned_mode="human",
        )
        db.add_all([c1, c2])
        db.commit()
        cid1, cid2 = c1.id, c2.id
        db.close()

        client = TestClient(app)
        auth = ("take-ops", "TakeOps!2026")

        assert client.post(f"/api/ops/conversations/{cid1}/takeover", auth=auth).status_code == 200

        r_re = client.post(
            f"/api/ops/conversations/{cid1}/operator-message",
            auth=auth,
            json={
                "text": "Reattempted per phone call",
                "action": "reattempt",
                "payload": {"date": _next_valid_non_sunday_ist(), "slot": "evening"},
            },
        )
        assert r_re.status_code == 200
        assert tms_writes[-1][0] == "/v1/shipments/AWB_TAKE_1/reattempt"

        r_bad_pin = client.post(
            f"/api/ops/conversations/{cid1}/operator-message",
            auth=auth,
            json={
                "text": "Bad pin check",
                "action": "address_update",
                "payload": {
                    "line1": "24 Oak Lane",
                    "landmark": "Near Temple",
                    "city": "Pune",
                    "pincode": "999999",
                },
            },
        )
        assert r_bad_pin.status_code == 422

        r_addr = client.post(
            f"/api/ops/conversations/{cid1}/operator-message",
            auth=auth,
            json={
                "text": "Updated address",
                "action": "address_update",
                "payload": {
                    "line1": "24 Oak Lane",
                    "landmark": "Near Temple",
                    "city": "Pune",
                    "pincode": "411021",
                },
            },
        )
        assert r_addr.status_code == 200
        assert tms_writes[-1][0] == "/v1/shipments/AWB_TAKE_1/address"

        # Opted-out shipment must reject manual recovery actions with 409 Conflict and 0 TMS writes.
        before_count = len(tms_writes)
        r_opt = client.post(
            f"/api/ops/conversations/{cid2}/operator-message",
            auth=auth,
            json={
                "text": "Attempt recovery",
                "action": "reattempt",
                "payload": {"date": _next_valid_non_sunday_ist(), "slot": "morning"},
            },
        )
        assert r_opt.status_code == 409
        assert len(tms_writes) == before_count
    finally:
        set_ops_tms_transport(None)
        app.dependency_overrides.clear()
        get_settings.cache_clear()
        engine.dispose()


def test_built_spa_includes_step1_to_step6_fixes() -> None:
    """Built frontend/dist bundle includes updated auth states, honest eval labels, and takeover controls."""
    dist_dir = REPO_ROOT / "frontend" / "dist" / "assets"
    if not dist_dir.is_dir():
        pytest.skip("frontend/dist/assets not built in isolated environment")
    js_files = list(dist_dir.glob("*.js"))
    assert len(js_files) >= 1
    bundle = js_files[0].read_text(encoding="utf-8")
    for expected in (
        "/api/auth/ops-status",
        "/api/ops/runtime-status",
        "Operations Authentication Not Configured",
        "Offline Simulated Evaluation",
        "Confirmed Cost / Rescue: N/A",
        "Confirmed Rescued: N/A",
        "Schedule Reattempt",
        "Update Address",
        "Confirm & Execute",
    ):
        assert expected in bundle
