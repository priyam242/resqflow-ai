"""Idempotency tests for NDR webhook ingestion and polling reconciliation."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import func, select

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.config import get_settings  # noqa: E402
from app.database import (  # noqa: E402
    create_db_engine,
    get_db_session,
    get_session_factory,
    init_db,
)
from app.main import app  # noqa: E402
from app.models.shipment import Shipment, ShipmentTimelineEvent  # noqa: E402
from app.services.ndr_ingestion import poll_and_reconcile_ndrs  # noqa: E402
from app.tms.client import TmsClient, hash_api_key  # noqa: E402


def _sample_ndr_payload(*, attempt_no: int = 1, ndr_id: str = "NDR-101") -> dict:
    return {
        "ndr_id": ndr_id,
        "awb": "AWB778899",
        "brand": "UrbanCraft",
        "reason_code": "CUSTOMER_NOT_REACHABLE",
        "courier_remark": "Phone switched off",
        "attempt_no": attempt_no,
        "attempted_at": "2026-12-21T10:30:00+05:30",
        "payment_mode": "COD",
        "cod_amount": 1299.0,
        "customer": {
            "name": "Rohan Verma",
            "phone": "9876543210",
            "preferred_language": "hi",
        },
        "address": {
            "line1": "45 MG Road",
            "city": "Bengaluru",
            "pincode": "560038",
        },
        "items": [{"sku": "SKU-9", "name": "Linen Shirt", "qty": 1}],
    }


def test_webhook_and_polling_ingestion_are_idempotent(monkeypatch) -> None:
    """Duplicate webhook + polling of the same NDR must yield 1 Shipment and 1 ingested event."""
    monkeypatch.setenv("TMS_WEBHOOK_ENABLED", "true")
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

    app.dependency_overrides[get_db_session] = override_db
    try:
        client = TestClient(app)
        webhook_body = {"event": "ndr.created", "data": _sample_ndr_payload()}

        resp1 = client.post("/api/webhooks/tms", json=webhook_body)
        assert resp1.status_code == 202
        assert resp1.json() == {"status": "accepted", "awb": "AWB778899", "created": True}
        # Ensure PII never echoes in webhook response.
        assert "9876543210" not in resp1.text
        assert "MG Road" not in resp1.text

        # Duplicate webhook delivery.
        resp2 = client.post("/api/webhooks/tms", json=webhook_body)
        assert resp2.status_code == 202
        assert resp2.json() == {"status": "accepted", "awb": "AWB778899", "created": False}

        # Polling reconciliation sees the exact same NDR plus one new NDR.
        def tms_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "items": [
                        _sample_ndr_payload(),
                        {
                            "ndr_id": "NDR-102",
                            "awb": "AWB778900",
                            "brand": "UrbanCraft",
                            "reason_code": "COD_NOT_READY",
                            "attempt_no": 1,
                            "payment_mode": "COD",
                            "cod_amount": 799.0,
                            "customer": {"name": "Meera", "phone": "9167021521", "preferred_language": "ta"},
                            "address": {"line1": "12 Anna Salai", "city": "Chennai", "pincode": "600002"},
                            "items": [],
                        },
                    ],
                    "next_page": None,
                },
            )

        db = session_factory()
        tms_client = TmsClient(
            api_key="local-poll-key",
            base_url="https://tms.example.test",
            db=db,
            transport=httpx.MockTransport(tms_handler),
        )
        # Match local_default webhook tenant scope for this reconciliation check.
        tms_client.key_hash = "local_default"
        summary = asyncio.run(poll_and_reconcile_ndrs(db, tms_client))
        assert summary == {"fetched": 2, "created": 1, "existing": 1}

        shipment_count = db.scalar(select(func.count()).select_from(Shipment))
        assert shipment_count == 2

        # Separate tenant with identical AWB must remain isolated (no collision).
        other_tenant_client = TmsClient(
            api_key="other-eval-tenant-key",
            base_url="https://tms.example.test",
            db=db,
            transport=httpx.MockTransport(tms_handler),
        )
        assert other_tenant_client.key_hash != hash_api_key("")
        other_summary = asyncio.run(poll_and_reconcile_ndrs(db, other_tenant_client))
        assert other_summary == {"fetched": 2, "created": 2, "existing": 0}
        assert db.scalar(select(func.count()).select_from(Shipment)) == 4

        local_shipment = db.scalar(
            select(Shipment).where(
                Shipment.tms_api_key_hash == "local_default",
                Shipment.awb == "AWB778899",
            )
        )
        assert local_shipment is not None
        awb1_events = db.scalars(
            select(ShipmentTimelineEvent).where(
                ShipmentTimelineEvent.shipment_id == local_shipment.id
            )
        ).all()
        assert len(awb1_events) == 1
        assert awb1_events[0].event_type == "ndr_ingested"
        db.close()
    finally:
        app.dependency_overrides.clear()
        get_settings.cache_clear()
