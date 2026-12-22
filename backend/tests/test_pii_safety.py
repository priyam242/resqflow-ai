"""Tests for deterministic PII masking and safe log scrubbing."""

from __future__ import annotations

import logging
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.safety.pii import (  # noqa: E402
    get_safe_logger,
    mask_address_line1,
    mask_name,
    mask_phone,
    redact_dict,
    scrub_text,
)


def test_mask_phone_and_scrub_text() -> None:
    """Phone numbers and Bearer tokens must be scrubbed cleanly."""
    assert mask_phone("9167021521") == "******1521"
    assert mask_phone("+91 9876543210") == "******3210"
    assert mask_phone("12345") == "[PHONE_MASKED]"
    assert mask_name("Aarav Sharma") == "[NAME_REDACTED]"
    assert mask_address_line1("42 MG Road, Indiranagar") == "[ADDRESS_REDACTED]"

    raw = "Call 9876543210 with Authorization: Bearer tms_live_secret_abc123"
    scrubbed = scrub_text(raw)
    assert "9876543210" not in scrubbed
    assert "******3210" in scrubbed
    assert "tms_live_secret_abc123" not in scrubbed
    assert "[TOKEN_REDACTED]" in scrubbed


def test_redact_dict_preserves_operational_fields_and_masks_pii() -> None:
    """Operational identifiers stay visible while PII/secrets are redacted."""
    payload = {
        "awb": "AWB998877",
        "ndr_id": "NDR-55",
        "reason_code": "ADDRESS_ISSUE",
        "brand": "AcmeD2C",
        "tms_api_key": "secret-key-value",
        "customer": {
            "name": "Priya Nair",
            "phone": "9167021521",
            "preferred_language": "ta",
        },
        "address": {
            "line1": "19 MG Road",
            "city": "Bengaluru",
            "pincode": "560038",
        },
        "items": [{"sku": "SKU1", "name": "Cotton Kurta", "qty": 1}],
    }

    safe = redact_dict(payload)
    assert safe["awb"] == "AWB998877"
    assert safe["ndr_id"] == "NDR-55"
    assert safe["brand"] == "AcmeD2C"
    assert safe["address"]["city"] == "Bengaluru"
    assert safe["address"]["pincode"] == "560038"
    assert safe["items"][0]["name"] == "Cotton Kurta"

    assert safe["tms_api_key"] == "[SECRET_REDACTED]"
    assert safe["customer"]["name"] == "[NAME_REDACTED]"
    assert safe["customer"]["phone"] == "******1521"
    assert safe["address"]["line1"] == "[ADDRESS_REDACTED]"


def test_safe_logger_scrubs_emitted_log_records(caplog) -> None:
    """Logs emitted via get_safe_logger must never retain raw phone numbers or tokens."""
    logger = get_safe_logger("test.resqflow.pii")
    logger.propagate = True

    with caplog.at_level(logging.INFO):
        logger.info("Customer phone %s failed; header Bearer tok_xyz_999", "9876543210")

    joined = " ".join(rec.message for rec in caplog.records)
    assert "9876543210" not in joined
    assert "tok_xyz_999" not in joined
    assert "******3210" in joined
    assert "[TOKEN_REDACTED]" in joined
