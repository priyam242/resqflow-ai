"""TMS webhook receiver endpoint for idempotent NDR ingestion."""

from __future__ import annotations

import secrets
from typing import Any

from fastapi import APIRouter, Body, Depends, Header, HTTPException, status
from pydantic import ValidationError
from sqlalchemy.orm import Session

from ..config import get_settings
from ..database import get_db_session
from ..schemas.tms import NdrEventPayload
from ..services.ndr_ingestion import upsert_ndr_event
from ..tms.client import hash_api_key

router = APIRouter(prefix="/webhooks", tags=["webhooks"])


@router.post("/tms", status_code=status.HTTP_202_ACCEPTED)
def receive_tms_webhook(
    payload: dict[str, Any] = Body(...),
    x_webhook_secret: str = Header(default="", alias="X-Webhook-Secret"),
    db: Session = Depends(get_db_session),
) -> dict[str, Any]:
    """Ingest ndr.created webhook payloads idempotently without exposing PII.

    Disabled by default (TMS_WEBHOOK_ENABLED=false) because the TMS sandbox
    webhook registration contract does not provide cryptographic signatures.
    When enabled, optional TMS_WEBHOOK_SECRET enforces X-Webhook-Secret checks.
    """
    settings = get_settings()
    if not settings.TMS_WEBHOOK_ENABLED:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="TMS webhook receiver is disabled; use polling reconciliation.",
        )

    expected_secret = settings.TMS_WEBHOOK_SECRET.strip()
    if settings.APP_ENV.strip().lower() == "production" and not expected_secret:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="TMS_WEBHOOK_SECRET must be configured before enabling webhooks in production.",
        )
    if expected_secret:
        if not x_webhook_secret or not secrets.compare_digest(
            x_webhook_secret.encode("utf-8"),
            expected_secret.encode("utf-8"),
        ):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid webhook secret.",
            )
    raw_event = payload.get("data") or payload.get("payload") or payload
    if not isinstance(raw_event, dict):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Invalid webhook payload format.",
        )

    try:
        event = NdrEventPayload.model_validate(raw_event)
    except ValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Invalid NDR event fields in webhook payload.",
        ) from exc

    api_key = settings.TMS_API_KEY.strip()
    if settings.APP_ENV.strip().lower() == "production" and not api_key:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="TMS_API_KEY must be configured for production webhook tenant isolation.",
        )

    tenant_scope = hash_api_key(api_key)
    shipment, created = upsert_ndr_event(
        db, event, tenant_key_hash=tenant_scope, source="webhook"
    )
    return {
        "status": "accepted",
        "awb": shipment.awb,
        "created": created,
    }
