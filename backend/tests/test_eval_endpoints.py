"""Tests for env-guarded /api/eval/* judge endpoints and multi-tenant isolation."""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import func, select

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.api.eval_routes import set_eval_tms_transport  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.database import (  # noqa: E402
    create_db_engine,
    get_db_session,
    get_session_factory,
    init_db,
)
from app.main import app  # noqa: E402
from app.models.shipment import Shipment  # noqa: E402


def _next_valid_day_phrase_and_date() -> tuple[str, str]:
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date()
    tomorrow = today + timedelta(days=1)
    if tomorrow.weekday() != 6:
        return "Tomorrow morning please", tomorrow.isoformat()
    day_after = today + timedelta(days=2)
    return "Day after tomorrow morning please", day_after.isoformat()


def test_eval_endpoints_blocked_when_eval_disabled(monkeypatch) -> None:
    """When EVAL_ENABLED=false, /api/eval/* must return HTTP 404."""
    monkeypatch.setenv("EVAL_ENABLED", "false")
    get_settings.cache_clear()

    client = TestClient(app)
    r1 = client.post("/api/eval/conversations", json={"awb": "DLVSAMPLE100000", "tms_api_key": "k1"})
    r2 = client.post("/api/eval/conversations/abc/messages", json={"text": "hello"})
    assert r1.status_code == 404
    assert r2.status_code == 404
    get_settings.cache_clear()


def test_eval_endpoints_end_to_end_and_multi_tenant_isolation(monkeypatch) -> None:
    """Two different tms_api_key tenants sharing AWB DLVSAMPLE100000 must stay completely isolated."""
    monkeypatch.setenv("EVAL_ENABLED", "true")
    monkeypatch.setenv("TMS_BASE_URL", "https://tms.example.test")
    get_settings.cache_clear()

    engine = create_db_engine("sqlite:///:memory:")
    init_db(engine)
    session_factory = get_session_factory(engine)

    def override_db():
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    tenant_writes: dict[str, list[str]] = {"Bearer key-alpha": [], "Bearer key-beta": []}

    def tms_handler(request: httpx.Request) -> httpx.Response:
        auth = request.headers.get("Authorization", "")
        if request.method == "GET" and request.url.path == "/v1/ndr":
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "ndr_id": "NDRSAMPLE00001",
                            "awb": "DLVSAMPLE100000",
                            "brand": "DemoD2C",
                            "reason_code": "CUSTOMER_NOT_REACHABLE",
                            "payment_mode": "COD",
                            "cod_amount": 899,
                            "customer": {"name": "Test User", "phone": "9876543210", "preferred_language": "en"},
                            "address": {"line1": "10 MG Road", "city": "Bengaluru", "pincode": "560038"},
                        }
                    ],
                    "next_page": None,
                },
            )
        if request.method == "POST" and "/reattempt" in request.url.path:
            tenant_writes[auth].append(request.content.decode("utf-8"))
            return httpx.Response(200, json={"status": "reattempt_scheduled"})
        if request.method == "POST" and "/opt-out" in request.url.path:
            tenant_writes[auth].append("opt_out")
            return httpx.Response(200, json={"opted_out": True})
        return httpx.Response(404)

    app.dependency_overrides[get_db_session] = override_db
    set_eval_tms_transport(httpx.MockTransport(tms_handler))
    try:
        client = TestClient(app)
        phrase, expected_date = _next_valid_day_phrase_and_date()

        # Tenant Alpha runs reattempt flow on DLVSAMPLE100000
        c_alpha = client.post(
            "/api/eval/conversations",
            json={"awb": "DLVSAMPLE100000", "tms_api_key": "key-alpha"},
        )
        assert c_alpha.status_code == 200
        alpha_id = c_alpha.json()["conversation_id"]
        assert len(c_alpha.json()["messages"]) == 1

        # Tenant Beta starts on the EXACT SAME AWB DLVSAMPLE100000 and opts out
        c_beta = client.post(
            "/api/eval/conversations",
            json={"awb": "DLVSAMPLE100000", "tms_api_key": "key-beta"},
        )
        assert c_beta.status_code == 200
        beta_id = c_beta.json()["conversation_id"]
        assert alpha_id != beta_id

        m_alpha_1 = client.post(f"/api/eval/conversations/{alpha_id}/messages", json={"text": phrase})
        assert expected_date in m_alpha_1.json()["messages"][0]["text"]

        m_alpha_2 = client.post(f"/api/eval/conversations/{alpha_id}/messages", json={"text": "Yes, correct"})
        assert m_alpha_2.status_code == 200
        assert len(tenant_writes["Bearer key-alpha"]) == 1
        assert json.loads(tenant_writes["Bearer key-alpha"][0])["date"] == expected_date

        # Tenant Beta sends STOP, then extra message returns empty []
        m_beta_1 = client.post(f"/api/eval/conversations/{beta_id}/messages", json={"text": "STOP"})
        assert len(m_beta_1.json()["messages"]) == 1
        assert tenant_writes["Bearer key-beta"] == ["opt_out"]

        m_beta_2 = client.post(f"/api/eval/conversations/{beta_id}/messages", json={"text": "hello?"})
        assert m_beta_2.json() == {"messages": []}

        # Verify 2 separate tenant-scoped Shipment rows exist for DLVSAMPLE100000
        db = session_factory()
        assert db.scalar(select(func.count()).select_from(Shipment)) == 2
        db.close()
    finally:
        set_eval_tms_transport(None)
        app.dependency_overrides.clear()
        get_settings.cache_clear()
