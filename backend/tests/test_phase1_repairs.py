"""Regression tests for Phase 1 Audit Repairs (FIX 1 through FIX 5).

Uses only synthetic data, isolated SQLite databases, and mocked HTTP transports.
"""

from __future__ import annotations

import asyncio
import json
import logging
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

import app.config as config_mod  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.database import (  # noqa: E402
    create_db_engine,
    get_db_session,
    get_session_factory,
    init_db,
    normalize_database_url,
)
from app.intelligence.llm_fallback import call_gemini_fallback  # noqa: E402
from app.intelligence.orchestrator import ConversationOrchestrator  # noqa: E402
from app.main import app  # noqa: E402
from app.models.conversation import Conversation  # noqa: E402
from app.models.patterns import PatternCandidate  # noqa: E402
from app.models.shipment import Shipment, ShipmentTimelineEvent  # noqa: E402
from app.safety.crypto import encrypt_secret  # noqa: E402
from app.safety.pii import get_safe_logger  # noqa: E402
from app.services.reminders import process_no_reply_reminders  # noqa: E402
from app.tms.client import TmsClient  # noqa: E402


def _make_memory_session():
    engine = create_db_engine("sqlite:///:memory:")
    init_db(engine)
    return get_session_factory(engine)


def _seed_shipment(db, *, awb: str = "AWB_FIX_1", lang: str = "en", reason: str = "CUSTOMER_NOT_REACHABLE") -> Shipment:
    ship = Shipment(
        awb=awb,
        ndr_id=f"NDR_{awb}",
        brand="TestBrand",
        reason_code=reason,
        payment_mode="COD",
        cod_amount=500.0,
        customer_name="Priya Sharma",
        customer_phone="9876501234",
        preferred_language=lang,
        address_line1="42 MG Crescent",
        city="Pune",
        pincode="411001",
        tms_api_key_hash="test-tenant-hash",
    )
    db.add(ship)
    db.commit()
    db.refresh(ship)
    return ship


def _next_non_sunday_phrase() -> tuple[str, str]:
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date()
    tmr = today + timedelta(days=1)
    if tmr.weekday() != 6:
        return "kal subah bhejna", tmr.isoformat()
    return "parso subah bhejna", (today + timedelta(days=2)).isoformat()


# ---------------------------------------------------------------------------
# FIX 1: Negation and Confirmation Safety
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "negated_text",
    [
        "kal mat bhejna",
        "do not send tomorrow",
        "don't deliver in the morning",
        "parso delivery mat karna",
        "कल मत भेजना",
        "कल डिलीवरी मत करना",
        "நாளை அனுப்பாதீர்கள்",
        "நாளை அனுப்ப வேண்டாம்",
        "maybe tomorrow or not",
        "kal ya parso shayad",
    ],
)
def test_fix1_negation_and_ambiguity_do_not_schedule_or_write(negated_text: str) -> None:
    """Negated or ambiguous delivery messages must ask clarification and trigger 0 TMS writes."""
    sf = _make_memory_session()
    db = sf()
    writes: list[str] = []

    def tms_handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            writes.append(request.url.path)
        return httpx.Response(200, json={"ok": True})

    try:
        ship = _seed_shipment(db, awb="AWB_NEG_1")
        tms = TmsClient(
            api_key="k-neg",
            base_url="https://tms.example.test",
            db=db,
            transport=httpx.MockTransport(tms_handler),
        )
        orch = ConversationOrchestrator(db, tms)
        conv, _ = orch.start_outreach(ship)

        res = asyncio.run(orch.handle_customer_message(conv, ship, negated_text))
        assert len(res) == 1
        assert writes == []
        assert conv.pending_action is None
        assert conv.state == "awaiting_reply"
    finally:
        db.close()


def test_fix1_positive_request_and_confirmation_context_preserved() -> None:
    """Positive requests work via confirmation state, while yes/no in wrong states stay safe."""
    sf = _make_memory_session()
    db = sf()
    writes: list[str] = []

    def tms_handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            writes.append(request.url.path)
        return httpx.Response(200, json={"status": "reattempt_scheduled"})

    try:
        ship = _seed_shipment(db, awb="AWB_POS_1", lang="hinglish")
        tms = TmsClient(
            api_key="k-pos",
            base_url="https://tms.example.test",
            db=db,
            transport=httpx.MockTransport(tms_handler),
        )
        orch = ConversationOrchestrator(db, tms)
        conv, _ = orch.start_outreach(ship)

        # Saying "Yes" before anything is proposed must NOT execute any TMS write.
        r_early_yes = asyncio.run(orch.handle_customer_message(conv, ship, "haan"))
        assert len(r_early_yes) == 1
        assert writes == []
        assert conv.state == "awaiting_reply"

        # Valid positive Hinglish request enters awaiting_confirmation with 0 writes so far.
        pos_phrase, _ = _next_non_sunday_phrase()
        asyncio.run(orch.handle_customer_message(conv, ship, pos_phrase))
        assert conv.state == "awaiting_confirmation"
        assert conv.pending_action == "reattempt"
        assert writes == []

        # Rejecting in awaiting_confirmation clears pending action without writing.
        asyncio.run(orch.handle_customer_message(conv, ship, "nahi"))
        assert writes == []
        assert conv.pending_action is None
        assert conv.state == "awaiting_reply"

        # Re-propose and confirm executes exactly one TMS reattempt write.
        asyncio.run(orch.handle_customer_message(conv, ship, pos_phrase))
        assert conv.state == "awaiting_confirmation"
        asyncio.run(orch.handle_customer_message(conv, ship, "haan sahi hai"))
        assert writes == ["/v1/shipments/AWB_POS_1/reattempt"]
        assert conv.resolved_outcome == "reattempt"
    finally:
        db.close()


# ---------------------------------------------------------------------------
# FIX 2: STOP Must Suppress Messages Even If TMS Fails
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("failure_mode", ["http_500", "timeout"])
def test_fix2_stop_persists_when_tms_fails_and_survives_restart(tmp_path: Path, failure_mode: str) -> None:
    """STOP must persist local opt-out, suppress messages/reminders across restart, and record failed TMS sync."""
    db_path = tmp_path / f"stop_{failure_mode}.sqlite"
    db_url = f"sqlite:///{db_path.as_posix()}"

    engine1 = create_db_engine(db_url)
    init_db(engine1)
    sf1 = get_session_factory(engine1)
    db1 = sf1()

    def failing_tms_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/opt-out"):
            if failure_mode == "http_500":
                return httpx.Response(500, json={"error": "upstream_error"})
            raise httpx.ReadTimeout("TMS timed out", request=request)
        return httpx.Response(200, json={"ok": True})

    try:
        ship = _seed_shipment(db1, awb=f"AWB_STOP_{failure_mode}")
        tms1 = TmsClient(
            api_key="k-stop",
            base_url="https://tms.example.test",
            db=db1,
            transport=httpx.MockTransport(failing_tms_handler),
            sleep=lambda _: asyncio.sleep(0),
        )
        orch1 = ConversationOrchestrator(db1, tms1)
        conv, _ = orch1.start_outreach(ship)
        conv_id = conv.id
        ship_id = ship.id

        stop_res = asyncio.run(orch1.handle_customer_message(conv, ship, "STOP"))
        assert len(stop_res) == 1
    finally:
        db1.close()
        engine1.dispose()

    # Simulate process restart using a brand-new engine & session on the persisted DB file.
    engine2 = create_db_engine(db_url)
    sf2 = get_session_factory(engine2)
    db2 = sf2()
    outbound_attempts: list[str] = []

    def tracking_handler(request: httpx.Request) -> httpx.Response:
        outbound_attempts.append(f"{request.method} {request.url.path}")
        return httpx.Response(200, json={"ok": True})

    try:
        persisted_ship = db2.get(Shipment, ship_id)
        persisted_conv = db2.get(Conversation, conv_id)
        assert persisted_ship is not None
        assert persisted_conv is not None
        assert persisted_ship.opted_out is True
        assert persisted_ship.status == "opted_out_sync_pending"
        assert persisted_conv.resolved_outcome == "opt_out"
        assert persisted_conv.state == "resolved"

        timeline_types = [
            ev.event_type
            for ev in db2.scalars(
                select(ShipmentTimelineEvent).where(ShipmentTimelineEvent.shipment_id == ship_id)
            ).all()
        ]
        assert "opt_out_tms_sync_pending" in timeline_types
        assert "opt_out_recorded" not in timeline_types

        # Future messages, repeated STOP, and reminders must all remain suppressed.
        tms2 = TmsClient(
            api_key="k-stop",
            base_url="https://tms.example.test",
            db=db2,
            transport=httpx.MockTransport(tracking_handler),
        )
        orch2 = ConversationOrchestrator(db2, tms2)
        follow_up = asyncio.run(orch2.handle_customer_message(persisted_conv, persisted_ship, "Actually deliver tomorrow"))
        repeat_stop = asyncio.run(orch2.handle_customer_message(persisted_conv, persisted_ship, "STOP"))
        assert follow_up == []
        assert repeat_stop == []
        assert persisted_ship.opted_out is True
        assert outbound_attempts == []

        persisted_conv.updated_at = datetime.now(ZoneInfo("UTC")) - timedelta(hours=3)
        db2.commit()
        rem_stats = process_no_reply_reminders(db2, reminder_delay_minutes=1)
        assert rem_stats == {"reminded": 0, "escalated": 0}
    finally:
        db2.close()
        engine2.dispose()


# ---------------------------------------------------------------------------
# FIX 3: Fail-Closed Privacy Before External AI & Pattern Storage
# ---------------------------------------------------------------------------


def test_fix3_fail_closed_privacy_blocks_address_name_phone_and_allows_safe_text(
    monkeypatch, caplog
) -> None:
    """Sensitive free-text/history/name must not reach Gemini or PatternCandidate; safe text still reaches mocked Gemini."""
    monkeypatch.setenv("GEMINI_API_KEY", "fake-gemini-key")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-2.5-flash")
    get_settings.cache_clear()

    sf = _make_memory_session()
    db = sf()
    captured_gemini_payloads: list[dict] = []

    def gemini_handler(request: httpx.Request) -> httpx.Response:
        captured_gemini_payloads.append(json.loads(request.content.decode("utf-8")))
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
                                            "date": _next_non_sunday_phrase()[1],
                                            "slot": "evening",
                                            "confidence": 0.9,
                                        }
                                    )
                                }
                            ]
                        }
                    }
                ],
                "usageMetadata": {"promptTokenCount": 50, "candidatesTokenCount": 20},
            },
        )

    def tms_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"ok": True})

    try:
        ship = _seed_shipment(db, awb="AWB_PRIV_1")
        tms = TmsClient(
            api_key="k-priv",
            base_url="https://tms.example.test",
            db=db,
            transport=httpx.MockTransport(tms_handler),
        )
        llm_transport = httpx.MockTransport(gemini_handler)
        orch = ConversationOrchestrator(
            db,
            tms,
            llm_api_key="fake-gemini-key",
            llm_transport=llm_transport,
        )
        conv, _ = orch.start_outreach(ship)

        # 1. Free-text address/number/name/split-phone/email messages must NOT call Gemini or create PatternCandidate.
        sensitive_inputs = [
            "Please deliver to 42 MG Crescent instead",
            "Give it to Priya Sharma at 18B Lakeview",
            "Call my alt number 98765 01234",
            "Send to email test.user@example.com",
        ]
        for msg in sensitive_inputs:
            res = asyncio.run(orch.handle_customer_message(conv, ship, msg))
            assert len(res) == 1

        assert captured_gemini_payloads == []
        assert db.scalars(select(PatternCandidate)).all() == []

        # Standard 10-digit phone in benign text must never reach Gemini or PatternCandidate unmasked.
        asyncio.run(orch.handle_customer_message(conv, ship, "Try calling 9876501234 later"))
        all_payloads_text = json.dumps(captured_gemini_payloads)
        assert "9876501234" not in all_payloads_text
        for cand in db.scalars(select(PatternCandidate)).all():
            assert "9876501234" not in cand.scrubbed_sample
        captured_gemini_payloads.clear()

        # 2. Direct call_gemini_fallback must also fail closed on address/phone/name inputs.
        blocked_direct = asyncio.run(
            call_gemini_fallback(
                "Drop it at B-14 Oakwood Park near station",
                language="en",
                reason_code="ADDRESS_ISSUE",
                state="awaiting_reply",
                api_key_override="fake-gemini-key",
                transport=llm_transport,
            )
        )
        assert blocked_direct is None
        assert captured_gemini_payloads == []

        # 3. Safe non-sensitive ambiguous utterance SHOULD reach mocked Gemini, with ZERO PII or history in payload.
        with caplog.at_level(logging.INFO):
            safe_res = asyncio.run(
                orch.handle_customer_message(conv, ship, "Brother is busy right now, try later")
            )
        assert len(safe_res) == 1
        assert len(captured_gemini_payloads) == 1
        serialized_payload = json.dumps(captured_gemini_payloads[0])
        assert "9876501234" not in serialized_payload
        assert "Priya Sharma" not in serialized_payload
        assert "42 MG Crescent" not in serialized_payload
        assert "AWB_PRIV_1" not in serialized_payload
        assert "18B Lakeview" not in serialized_payload

        # Ensure safe logger scrubs any accidental tokens/phones.
        logger = get_safe_logger("resqflow.test_priv")
        logger.warning("Failed contacting 9876501234 with Bearer secret-token-abc")
        combined_logs = " ".join(rec.getMessage() for rec in caplog.records)
        assert "9876501234" not in combined_logs
        assert "secret-token-abc" not in combined_logs
    finally:
        db.close()
        get_settings.cache_clear()


# ---------------------------------------------------------------------------
# FIX 4: Protect Operations Routes & Separate Roles & Configurable Webhooks
# ---------------------------------------------------------------------------


def test_fix4_ops_auth_role_separation_and_webhook_config(monkeypatch) -> None:
    """Ops reads/writes fail closed without creds and reject invalid creds; eval & chat stay distinct."""
    sf = _make_memory_session()

    def override_db():
        db = sf()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db_session] = override_db
    try:
        db = sf()
        ship = _seed_shipment(db, awb="AWB_AUTH_1")
        conv = Conversation(
            shipment_id=ship.id,
            awb=ship.awb,
            tms_api_key_hash=ship.tms_api_key_hash,
            language="en",
            state="awaiting_reply",
            assigned_mode="ai",
            encrypted_tms_key=encrypt_secret("tenant-auth-key"),
        )
        db.add(conv)
        db.commit()
        cid = conv.id
        db.close()

        client = TestClient(app)

        # 1. Missing configured ops credentials -> fail closed (503) on reads and writes.
        monkeypatch.delenv("OPS_USERNAME", raising=False)
        monkeypatch.delenv("OPS_PASSWORD", raising=False)
        get_settings.cache_clear()
        assert client.get("/api/ops/metrics").status_code == 503
        assert client.post(f"/api/ops/conversations/{cid}/takeover").status_code == 503

        # 2. Configured ops credentials -> missing or invalid creds rejected with 401, valid creds succeed.
        monkeypatch.setenv("OPS_USERNAME", "ops-lead")
        monkeypatch.setenv("OPS_PASSWORD", "StrongOpsPass!2026")
        monkeypatch.setenv("EVAL_ENABLED", "true")
        monkeypatch.setenv("TMS_BASE_URL", "https://tms.example.test")
        get_settings.cache_clear()

        assert client.get("/api/ops/metrics").status_code == 401
        assert client.get("/api/ops/conversations").status_code == 401
        assert client.post(f"/api/ops/conversations/{cid}/takeover").status_code == 401
        assert client.get("/api/ops/metrics", auth=("ops-lead", "wrong-pass")).status_code == 401
        assert client.get("/api/ops/metrics", auth=("wrong-user", "StrongOpsPass!2026")).status_code == 401

        assert client.get("/api/ops/metrics", auth=("ops-lead", "StrongOpsPass!2026")).status_code == 200
        assert client.post(
            f"/api/ops/conversations/{cid}/takeover",
            auth=("ops-lead", "StrongOpsPass!2026"),
        ).status_code == 200
        assert client.post(
            f"/api/ops/conversations/{cid}/release",
            auth=("ops-lead", "StrongOpsPass!2026"),
        ).status_code == 200

        # 3. Customer chat simulator requires ops auth (UUID alone is not authorization).
        assert client.post(f"/api/chat/{cid}/customer-reply", json={"text": "Hello"}).status_code == 401
        r_chat = client.post(
            f"/api/chat/{cid}/customer-reply",
            json={"text": "Hello"},
            auth=("ops-lead", "StrongOpsPass!2026"),
        )
        assert r_chat.status_code == 200

        # 4. Eval endpoint contract works WITHOUT ops credentials.
        from app.api.eval_routes import _EVAL_TENANT_KEYS, set_eval_tms_transport

        def eval_tms_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "ndr_id": "NDR_EVAL_AUTH",
                            "awb": "AWB_EVAL_AUTH",
                            "reason_code": "CUSTOMER_NOT_REACHABLE",
                            "payment_mode": "COD",
                            "cod_amount": 300,
                            "customer": {"name": "Eval User", "phone": "9123456789", "preferred_language": "en"},
                            "address": {"line1": "1 Test Rd", "city": "Pune", "pincode": "411001"},
                        }
                    ],
                    "next_page": None,
                },
            )

        set_eval_tms_transport(httpx.MockTransport(eval_tms_handler))
        try:
            r_eval = client.post(
                "/api/eval/conversations",
                json={"awb": "AWB_EVAL_AUTH", "tms_api_key": "eval-key"},
            )
            assert r_eval.status_code == 200
            assert set(r_eval.json().keys()) == {"conversation_id", "messages"}
        finally:
            _EVAL_TENANT_KEYS.clear()
            set_eval_tms_transport(None)

        # 5. Webhook configurable behavior: disabled by default (503), optional secret when enabled.
        webhook_body = {
            "event": "ndr.created",
            "data": {
                "ndr_id": "NDR_WH_1",
                "awb": "AWB_WH_1",
                "reason_code": "CUSTOMER_NOT_REACHABLE",
                "payment_mode": "COD",
                "cod_amount": 400,
                "customer": {"name": "WH User", "phone": "9123456780", "preferred_language": "en"},
                "address": {"line1": "10 Main Rd", "city": "Pune", "pincode": "411001"},
            },
        }
        assert client.post("/api/webhooks/tms", json=webhook_body).status_code == 503

        monkeypatch.setenv("TMS_WEBHOOK_ENABLED", "true")
        monkeypatch.setenv("TMS_WEBHOOK_SECRET", "wh-shared-secret")
        get_settings.cache_clear()
        assert client.post("/api/webhooks/tms", json=webhook_body).status_code == 401
        assert client.post(
            "/api/webhooks/tms",
            json=webhook_body,
            headers={"X-Webhook-Secret": "wrong"},
        ).status_code == 401
        assert client.post(
            "/api/webhooks/tms",
            json=webhook_body,
            headers={"X-Webhook-Secret": "wh-shared-secret"},
        ).status_code == 202
    finally:
        app.dependency_overrides.clear()
        get_settings.cache_clear()


# ---------------------------------------------------------------------------
# FIX 5: Production Configuration Must Fail Safely
# ---------------------------------------------------------------------------


def test_fix5_production_config_fails_closed_while_local_dev_works(monkeypatch) -> None:
    """Production must refuse ephemeral SQLite, missing/default APP_SECRET_KEY, and missing OPS creds."""
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("APP_SECRET_KEY", raising=False)
    monkeypatch.delenv("OPS_USERNAME", raising=False)
    monkeypatch.delenv("OPS_PASSWORD", raising=False)
    get_settings.cache_clear()

    validate_fn = getattr(config_mod, "validate_runtime_settings", None)
    assert validate_fn is not None, "validate_runtime_settings is not implemented"

    with pytest.raises(RuntimeError):
        validate_fn(get_settings())

    with pytest.raises(RuntimeError):
        normalize_database_url("", app_env="production")

    with pytest.raises(RuntimeError):
        normalize_database_url("sqlite:///./resqflow_local.db", app_env="production")

    with pytest.raises(RuntimeError):
        encrypt_secret("secret-value")

    # Known placeholder secret must also fail in production.
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:pass@localhost:5432/resqflow")
    monkeypatch.setenv("APP_SECRET_KEY", "replace-with-local-random-secret")
    monkeypatch.setenv("OPS_USERNAME", "ops-admin")
    monkeypatch.setenv("OPS_PASSWORD", "ProdOpsStrongPass!99")
    get_settings.cache_clear()

    with pytest.raises(RuntimeError):
        validate_fn(get_settings())

    with pytest.raises(RuntimeError):
        encrypt_secret("secret-value")

    # Valid production configuration passes cleanly.
    monkeypatch.setenv("APP_SECRET_KEY", "a-real-random-production-secret-32chars")
    get_settings.cache_clear()
    validate_fn(get_settings())

    # Startup lifespan must also reject unsafe production config.
    monkeypatch.setenv("DATABASE_URL", "")
    get_settings.cache_clear()
    with pytest.raises(RuntimeError):
        with TestClient(app):
            pass

    # Local development still boots health endpoint cleanly with zero external credentials.
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("APP_SECRET_KEY", raising=False)
    get_settings.cache_clear()
    with TestClient(app) as client:
        r_health = client.get("/api/health")
        assert r_health.status_code == 200
        assert r_health.json() == {"status": "ok", "service": "resqflow-ai"}
