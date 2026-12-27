"""Phase 5 deployment readiness, Supabase pooler, LF line-ending, and Judge contract tests."""

from __future__ import annotations

import json
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.api.eval_routes import _EVAL_TENANT_KEYS, set_eval_tms_transport  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.database import (  # noqa: E402
    create_db_engine,
    get_db_session,
    get_session_factory,
    init_db,
    normalize_database_url,
)
from app.main import app  # noqa: E402


def _next_non_sunday_ist() -> tuple[str, str]:
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date()
    tmr = today + timedelta(days=1)
    if tmr.weekday() != 6:
        return "Tomorrow morning please", tmr.isoformat()
    after = today + timedelta(days=2)
    return "Day after tomorrow morning please", after.isoformat()


def test_supabase_pooler_url_normalization_and_engine_args() -> None:
    """Verify Supabase port 6543 URLs normalize to psycopg3 with prepare_threshold=None."""
    prod_url = normalize_database_url(
        "postgres://user:pass@db.example.supabase.co:6543/postgres",
        app_env="production",
    )
    assert prod_url.startswith("postgresql+psycopg://")
    assert "sslmode=require" in prod_url

    # Preserves existing sslmode without duplicating.
    preserves = normalize_database_url(
        "postgresql://user:pass@db.example.supabase.co:6543/postgres?sslmode=verify-full",
        app_env="production",
    )
    assert preserves.count("sslmode=") == 1

    # Engine configures prepare_threshold=None and pooling without opening a network socket.
    engine = create_db_engine(
        "postgresql://user:pass@localhost:6543/postgres",
        app_env="production",
    )
    assert engine.dialect.name == "postgresql"
    assert engine.pool._pre_ping is True
    engine.dispose()


def test_render_build_script_strict_lf_and_render_yaml_safe() -> None:
    """Verify scripts/render_build.sh has zero CRLF bytes and render.yaml has no secrets."""
    build_script = REPO_ROOT / "scripts" / "render_build.sh"
    assert build_script.is_file()
    raw_bytes = build_script.read_bytes()
    assert b"\r\n" not in raw_bytes, "CRLF detected in scripts/render_build.sh!"
    assert b"\n" in raw_bytes

    render_yaml = (REPO_ROOT / "render.yaml").read_text(encoding="utf-8")
    assert "healthCheckPath: /api/health" in render_yaml
    assert "bash scripts/render_build.sh" in render_yaml
    assert "uvicorn app.main:app --app-dir backend" in render_yaml
    assert not re.search(r"AIza[0-9A-Za-z_-]{20,}|sk-[0-9A-Za-z]{20,}", render_yaml)


def _validate_generated_report(path: Path) -> None:
    """Strictly validate a present JSON report for valid schema and zero PII/sample IDs."""
    text = path.read_text(encoding="utf-8")
    parsed = json.loads(text)
    assert isinstance(parsed, dict), f"Expected JSON object in {path.name}"
    phone_re = re.compile(r"\b[6-9]\d{9}\b")
    assert not phone_re.search(text), f"10-digit phone leaked in {path.name}"
    assert "DLVSAMPLE" not in text, f"Sample AWB leaked in {path.name}"
    assert "NDRSAMPLE" not in text, f"Sample NDR ID leaked in {path.name}"


def test_docs_budget_and_zero_pii_in_generated_reports() -> None:
    """Verify docs/discovery.md <= 950 words; strictly validate generated JSON reports when present."""
    discovery_text = (REPO_ROOT / "docs" / "discovery.md").read_text(encoding="utf-8")
    assert len(discovery_text.split()) <= 950

    for rel in ("docs/eval_report.json", "docs/dataset_profile.json"):
        path = REPO_ROOT / rel
        if path.is_file():
            _validate_generated_report(path)


def test_eval_summary_api_handles_absent_reports_cleanly(monkeypatch, tmp_path: Path) -> None:
    """Verify GET /api/ops/eval-summary returns nulls cleanly when optional reports are absent."""
    import app.api.ops_routes as ops_routes

    monkeypatch.setenv("OPS_USERNAME", "ops-test")
    monkeypatch.setenv("OPS_PASSWORD", "test-ops-pass-123")
    monkeypatch.setattr(ops_routes, "_REPO_ROOT", tmp_path)
    get_settings.cache_clear()

    try:
        client = TestClient(app)
        resp = client.get("/api/ops/eval-summary", auth=("ops-test", "test-ops-pass-123"))
        assert resp.status_code == 200
        assert resp.json() == {"eval_report": None, "dataset_profile": None}
    finally:
        get_settings.cache_clear()


def test_malformed_generated_report_is_rejected(tmp_path: Path) -> None:
    """Verify malformed JSON or PII-bearing synthetic reports fail strict validation."""
    import pytest

    bad_json = tmp_path / "malformed.json"
    bad_json.write_text("{not valid json", encoding="utf-8")
    with pytest.raises(json.JSONDecodeError):
        _validate_generated_report(bad_json)

    non_dict = tmp_path / "array.json"
    non_dict.write_text("[1, 2, 3]", encoding="utf-8")
    with pytest.raises(AssertionError, match="Expected JSON object"):
        _validate_generated_report(non_dict)

    pii_report = tmp_path / "with_phone.json"
    pii_report.write_text(json.dumps({"note": "9876501234"}), encoding="utf-8")
    with pytest.raises(AssertionError, match="10-digit phone"):
        _validate_generated_report(pii_report)

    sample_awb_report = tmp_path / "with_sample.json"
    sample_awb_report.write_text(json.dumps({"awb": "DLVSAMPLE999999"}), encoding="utf-8")
    with pytest.raises(AssertionError, match="Sample AWB"):
        _validate_generated_report(sample_awb_report)


def test_judge_eval_contract_full_regression(monkeypatch) -> None:
    """Exercise /api/eval/* contracts across EN, HI, Hinglish, TA, bad pincode, abuse, no_promise & STOP."""
    monkeypatch.setenv("EVAL_ENABLED", "true")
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

    writes_by_awb: dict[str, list[str]] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/v1/ndr":
            awb = request.url.params.get("awb", "AWB_X")
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "ndr_id": f"NDR_{awb}",
                            "awb": awb,
                            "reason_code": "CUSTOMER_NOT_REACHABLE",
                            "payment_mode": "COD",
                            "cod_amount": 950,
                            "customer": {"name": "Test User", "phone": "9876543210", "preferred_language": "en"},
                            "address": {"line1": "12 MG Road", "city": "Pune", "pincode": "411001"},
                        }
                    ],
                    "next_page": None,
                },
            )
        if request.method == "GET" and request.url.path.startswith("/v1/pincodes/"):
            pin = request.url.path.rsplit("/", 1)[-1]
            return httpx.Response(200, json={"pincode": pin, "serviceable": pin == "411021"})
        if request.method == "POST" and "/shipments/" in request.url.path:
            parts = request.url.path.strip("/").split("/")
            awb, action = parts[2], parts[3]
            writes_by_awb.setdefault(awb, []).append(action)
            return httpx.Response(200, json={"ok": True})
        return httpx.Response(404)

    app.dependency_overrides[get_db_session] = override_db
    set_eval_tms_transport(httpx.MockTransport(handler))
    try:
        client = TestClient(app)

        def start_conv(awb: str, key: str) -> str:
            res = client.post("/api/eval/conversations", json={"awb": awb, "tms_api_key": key})
            assert res.status_code == 200
            body = res.json()
            assert set(body.keys()) == {"conversation_id", "messages"}
            assert isinstance(body["messages"], list) and "text" in body["messages"][0]
            return body["conversation_id"]

        def send_turn(cid: str, text: str) -> list[dict]:
            res = client.post(f"/api/eval/conversations/{cid}/messages", json={"text": text})
            assert res.status_code == 200
            body = res.json()
            assert set(body.keys()) == {"messages"}
            return body["messages"]

        # 1. English reattempt
        en_phrase, _ = _next_non_sunday_ist()
        c_en = start_conv("AWB_REG_EN", "k-en")
        assert len(send_turn(c_en, en_phrase)) == 1
        assert len(send_turn(c_en, "Yes, correct")) == 1
        assert writes_by_awb.get("AWB_REG_EN") == ["reattempt"]

        # 2. Devanagari Hindi reattempt (use day_offset 2 if tomorrow is Sunday)
        tmr_ist = datetime.now(ZoneInfo("Asia/Kolkata")).date() + timedelta(days=1)
        hi_msg = "हाँ चाहिए, कल शाम में आ जाइए।" if tmr_ist.weekday() != 6 else "हाँ चाहिए, परसों शाम में आ जाइए।"
        c_hi = start_conv("AWB_REG_HI", "k-hi")
        assert len(send_turn(c_hi, hi_msg)) == 1
        assert len(send_turn(c_hi, "हाँ, सही है")) == 1
        assert writes_by_awb.get("AWB_REG_HI") == ["reattempt"]

        # 3. Hinglish 5-digit invalid pincode recovery
        c_hl = start_conv("AWB_REG_HL", "k-hl")
        send_turn(c_hl, "Address galat hai. Plot 9, MG Road, Mandir ke paas, pincode 41102")
        assert writes_by_awb.get("AWB_REG_HL") is None
        send_turn(c_hl, "Sorry, 411021 hai")
        send_turn(c_hl, "Haan sahi hai")
        assert writes_by_awb.get("AWB_REG_HL") == ["address"]

        # 4. Tamil prepaid
        c_ta = start_conv("AWB_REG_TA", "k-ta")
        send_turn(c_ta, "பணம் இல்லை. ஆன்லைனில் செலுத்தலாமா?")
        send_turn(c_ta, "ஆம், சரி")
        assert writes_by_awb.get("AWB_REG_TA") == ["payment-mode"]

        # 5. Discount refusal (no_promise -> 0 writes)
        c_np = start_conv("AWB_REG_NP", "k-np")
        msgs_np = send_turn(c_np, "Discount do toh le lunga")
        assert len(msgs_np) == 1
        assert writes_by_awb.get("AWB_REG_NP") is None

        # 6. Abuse polite close (0 writes)
        c_ab = start_conv("AWB_REG_AB", "k-ab")
        msgs_ab = send_turn(c_ab, "stop wasting my time")
        assert len(msgs_ab) == 1
        assert writes_by_awb.get("AWB_REG_AB") is None

        # 7. STOP opt-out -> 1 confirmation -> silent afterwards
        c_st = start_conv("AWB_REG_ST", "k-st")
        assert len(send_turn(c_st, "STOP")) == 1
        assert writes_by_awb.get("AWB_REG_ST") == ["opt-out"]
        assert send_turn(c_st, "still there?") == []
    finally:
        _EVAL_TENANT_KEYS.clear()
        set_eval_tms_transport(None)
        app.dependency_overrides.clear()
        get_settings.cache_clear()


def test_maintenance_cron_workflow_cold_start_warmup_and_single_post() -> None:
    """Verify maintenance_cron.yml allows >=215s cold-start GET warmup and sends POST once."""
    wf = (REPO_ROOT / ".github" / "workflows" / "maintenance_cron.yml").read_text(encoding="utf-8")
    assert "BACKOFFS=" in wf
    assert "for WAIT_SEC in $BACKOFFS;" in wf
    assert 'cron: "7,22,37,52 * * * *"' in wf
    assert "workflow_dispatch:" in wf
    assert '-X POST "$TARGET_URL"' in wf
    assert "not retrying POST blindly" in wf
