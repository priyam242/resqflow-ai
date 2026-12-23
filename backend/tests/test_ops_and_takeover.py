"""Tests for encrypted eval key recovery, Ops Console APIs, Takeover, Voice Call, Patterns & Brands."""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.api.chat_routes import set_chat_tms_transport  # noqa: E402
from app.api.eval_routes import _EVAL_TENANT_KEYS, set_eval_tms_transport  # noqa: E402
from app.api.ops_routes import set_ops_tms_transport  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.database import (  # noqa: E402
    create_db_engine,
    get_db_session,
    get_session_factory,
    init_db,
)
from app.main import app  # noqa: E402
from app.models.conversation import Conversation  # noqa: E402
from app.models.patterns import PatternCandidate  # noqa: E402
from app.models.shipment import Shipment  # noqa: E402
from app.safety.crypto import decrypt_secret, encrypt_secret  # noqa: E402


def _next_valid_non_sunday_ist() -> str:
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date()
    for offset in range(1, 4):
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
    return sf


def test_restart_safe_encrypted_eval_key_recovery(monkeypatch) -> None:
    """Clearing in-memory L1 key cache must seamlessly decrypt from DB after restart."""
    monkeypatch.setenv("EVAL_ENABLED", "true")
    monkeypatch.setenv("TMS_BASE_URL", "https://tms.example.test")
    monkeypatch.setenv("APP_SECRET_KEY", "unit-test-master-secret")
    get_settings.cache_clear()

    sf = _override_memory_db()
    valid_date = _next_valid_non_sunday_ist()
    writes: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/v1/ndr":
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "ndr_id": "NDR-ENC-1",
                            "awb": "AWB_ENC_1",
                            "reason_code": "CUSTOMER_NOT_REACHABLE",
                            "payment_mode": "COD",
                            "cod_amount": 500,
                            "customer": {"name": "Hidden Name", "phone": "9876543210", "preferred_language": "en"},
                            "address": {"line1": "Secret Street", "city": "Pune", "pincode": "411001"},
                        }
                    ],
                    "next_page": None,
                },
            )
        if request.method == "POST":
            writes.append(request.headers.get("Authorization", ""))
            return httpx.Response(200, json={"status": "reattempt_scheduled"})
        return httpx.Response(404)

    set_eval_tms_transport(httpx.MockTransport(handler))
    try:
        client = TestClient(app)
        res = client.post(
            "/api/eval/conversations",
            json={"awb": "AWB_ENC_1", "tms_api_key": "super-secret-tenant-key-99"},
        )
        assert res.status_code == 200
        cid = res.json()["conversation_id"]

        # Simulate process restart by wiping L1 memory map!
        _EVAL_TENANT_KEYS.clear()

        # Verify DB stored encrypted key and repr(conv) hides it.
        db = sf()
        conv = db.get(Conversation, cid)
        assert conv is not None
        assert conv.encrypted_tms_key
        assert "super-secret-tenant-key-99" not in conv.encrypted_tms_key
        assert "super-secret-tenant-key-99" not in repr(conv)
        assert decrypt_secret(conv.encrypted_tms_key) == "super-secret-tenant-key-99"
        db.close()

        # Subsequent turns still work using decrypted DB key.
        client.post(f"/api/eval/conversations/{cid}/messages", json={"text": f"{valid_date} morning"})
        r2 = client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "Yes, correct"})
        assert r2.status_code == 200
        assert writes == ["Bearer super-secret-tenant-key-99"]
    finally:
        _EVAL_TENANT_KEYS.clear()
        set_eval_tms_transport(None)
        app.dependency_overrides.clear()
        get_settings.cache_clear()


def test_ops_metrics_filters_masking_takeover_voice_patterns_and_brands(monkeypatch) -> None:
    """Verify real SQL metrics, PII masking, takeover/release, voice call, patterns, and brands."""
    monkeypatch.setenv("TMS_BASE_URL", "https://tms.example.test")
    monkeypatch.setenv("OPS_USERNAME", "ops-admin")
    monkeypatch.setenv("OPS_PASSWORD", "test-ops-secret-123")
    get_settings.cache_clear()

    sf = _override_memory_db()
    valid_date = _next_valid_non_sunday_ist()
    manual_writes: list[str] = []

    def tms_handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            manual_writes.append(request.url.path)
            return httpx.Response(200, json={"ok": True})
        return httpx.Response(200, json={})

    set_ops_tms_transport(httpx.MockTransport(tms_handler))
    set_chat_tms_transport(httpx.MockTransport(tms_handler))
    try:
        db = sf()
        ship = Shipment(
            awb="AWB_OPS_1",
            ndr_id="NDR_OPS_1",
            brand="FabCraft",
            reason_code="CUSTOMER_NOT_REACHABLE",
            payment_mode="COD",
            cod_amount=1499.0,
            customer_name="Ananya Iyer",
            customer_phone="9876543210",
            preferred_language="hi",
            address_line1="22 Residency Road",
            city="Bengaluru",
            pincode="560025",
            tms_api_key_hash="ops-test-hash",
        )
        db.add(ship)
        db.flush()
        conv = Conversation(
            shipment_id=ship.id,
            awb=ship.awb,
            tms_api_key_hash=ship.tms_api_key_hash,
            language="hi",
            state="awaiting_reply",
            assigned_mode="ai",
            encrypted_tms_key=encrypt_secret("ops-tenant-key"),
        )
        db.add(conv)
        cand = PatternCandidate(
            scrubbed_sample="cues hinglish ask_dispatch time_afternoon",
            proposed_pattern="cues hinglish ask_dispatch time_afternoon",
            language="hinglish",
            proposed_intent="reattempt",
            slots_json={
                "cue_tags": ["ask_dispatch", "time_afternoon"],
                "has_negation": False,
                "has_uncertainty": False,
                "allowed_states": ["awaiting_reply"],
                "day_offset": 1,
                "slot": "afternoon",
            },
            status="pending_approval",
        )
        db.add(cand)
        db.commit()
        cid = conv.id
        cand_id = cand.id
        db.close()

        client = TestClient(app)
        ops_auth = ("ops-admin", "test-ops-secret-123")

        # 1. Conversations list & PII masking check
        r_list = client.get("/api/ops/conversations?language=hi&search=560025", auth=ops_auth)
        assert r_list.status_code == 200
        assert len(r_list.json()) == 1
        assert "9876543210" not in r_list.text
        assert "22 Residency Road" not in r_list.text
        assert "Ananya Iyer" not in r_list.text
        assert r_list.json()[0]["customer_phone_masked"] == "******3210"

        # 2. Detail endpoint
        r_det = client.get(f"/api/ops/conversations/{cid}", auth=ops_auth)
        assert r_det.status_code == 200
        assert "9876543210" not in r_det.text
        assert r_det.json()["shipment"]["customer_phone_masked"] == "******3210"

        # 3. Takeover pauses AI replies -> Operator sends message + manual reattempt -> Release
        assert client.post(f"/api/ops/conversations/{cid}/takeover", auth=ops_auth).status_code == 200
        r_silent = client.post(
            f"/api/chat/{cid}/customer-reply", json={"text": "Hello?"}, auth=ops_auth
        )
        assert r_silent.status_code == 200
        assert r_silent.json()["messages"] == []

        r_op = client.post(
            f"/api/ops/conversations/{cid}/operator-message",
            json={
                "text": "Scheduled reattempt manually.",
                "action": "reattempt",
                "payload": {"date": valid_date, "slot": "morning"},
            },
            auth=ops_auth,
        )
        assert r_op.status_code == 200
        assert r_op.json()["executed_action"] == "reattempt"
        assert manual_writes == ["/v1/shipments/AWB_OPS_1/reattempt"]

        assert client.post(f"/api/ops/conversations/{cid}/release", auth=ops_auth).status_code == 200

        # 4. Voice Call fallback (works when not opted out; 409 when opted_out=True)
        r_voice = client.post(f"/api/ops/conversations/{cid}/voice-call", auth=ops_auth)
        assert r_voice.status_code == 200
        assert r_voice.json()["language"] == "hi"
        assert len(r_voice.json()["dtmf_options"]) == 4

        db2 = sf()
        s_db = db2.get(Shipment, 1)
        assert s_db is not None
        s_db.opted_out = True
        db2.commit()
        db2.close()
        assert client.post(f"/api/ops/conversations/{cid}/voice-call", auth=ops_auth).status_code == 409

        # 5. Pattern candidate approval promotes to Gate 2
        assert (
            client.post(f"/api/ops/patterns/candidates/{cand_id}/approve", auth=ops_auth).status_code
            == 200
        )
        pats = client.get("/api/ops/patterns", auth=ops_auth).json()
        assert len(pats["approved"]) == 1
        assert pats["candidates"][0]["status"] == "approved"

        # 6. BrandConfig upsert & enforcement
        r_brand = client.put(
            "/api/ops/brands/FabCraft",
            json={
                "tone": "formal",
                "allowed_actions": ["reattempt"],
                "languages": ["en", "hi"],
            },
            auth=ops_auth,
        )
        assert r_brand.status_code == 200
        assert client.get("/api/ops/brands", auth=ops_auth).json()[0]["brand"] == "FabCraft"

        # 7. Real SQL metrics separate actioned intents from unavailable confirmed rescues
        metrics = client.get("/api/ops/metrics", auth=ops_auth).json()
        assert metrics["total_shipments"] == 1
        assert metrics["actioned_count"] == 1
        assert metrics["actioned_pct"] == 100.0
        assert metrics["confirmed_deliveries_count"] is None
        assert metrics["rescued_count"] is None
        assert metrics["cost_per_confirmed_rescued_shipment_inr"] is None
        assert metrics["under_inr_10_threshold"] is None
    finally:
        set_ops_tms_transport(None)
        set_chat_tms_transport(None)
        app.dependency_overrides.clear()
        get_settings.cache_clear()
