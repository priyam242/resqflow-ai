"""Deterministic PII masking utilities and safe logging helpers."""

from __future__ import annotations

import logging
import re
from typing import Any

# Matches optional +91/91 prefix followed by a 10-digit Indian mobile number.
_PHONE_RE = re.compile(r"(?<!\d)(?:\+?91[\s-]?)?([6-9]\d{5})(\d{4})(?!\d)")
# Matches generic standalone 10-digit numeric strings as fallback phone mask.
_GENERIC_10_DIGIT_RE = re.compile(r"(?<!\d)(\d{6})(\d{4})(?!\d)")
# Matches email addresses.
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
# Matches Bearer tokens in logs or error headers.
_BEARER_RE = re.compile(r"(?i)(Bearer\s+)([A-Za-z0-9._\-]+)")

# Conservative fail-closed heuristics to avoid leaking free-text addresses, phones, or names to external AI.
_DIGIT_SEQUENCE_RE = re.compile(r"(?:\d[\s\-./]*){5,}")
_UNIT_OR_STREET_NO_RE = re.compile(
    r"\b(?:\d{1,4}[/-][A-Za-z0-9]+|[A-Za-z]-?\d{1,4}|\d{1,4}[A-Za-z]?)\s+[A-Z][a-z]{2,}"
)
_EMAIL_OR_URL_RE = re.compile(r"(?i)(?:[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}|https?://|www\.)")
_NAME_DECLARATION_RE = re.compile(
    r"(?:\b(?:my name is|i am|this is|deliver to|give it to|ask for|mera naam|naam hai)\b|मेरा नाम|என் பெயர்)",
    re.IGNORECASE,
)
_ADDRESS_OR_LOCATION_HINTS = (
    "road",
    "rd",
    "street",
    "lane",
    "avenue",
    "crescent",
    "park",
    "lakeview",
    "heights",
    "tower",
    "plaza",
    "plot",
    "flat",
    "house",
    "h.no",
    "hno",
    "floor",
    "apt",
    "apartment",
    "sector",
    "block",
    "phase",
    "colony",
    "nagar",
    "vihar",
    "enclave",
    "chowk",
    "bazaar",
    "marg",
    "gali",
    "mohalla",
    "mandir",
    "masjid",
    "temple",
    "station",
    "near",
    "opp",
    "opposite",
    "behind",
    "landmark",
    "pincode",
    "pin code",
    "address",
    "pata",
    "पता",
    "गली",
    "मकान",
    "रोड",
    "नगर",
    "कॉलोनी",
    "पास",
    "முகவரி",
    "தெரு",
    "நகர்",
    "சாலை",
    "அருகில்",
)
_SENSITIVE_TOKEN_STOPWORDS = {
    "the",
    "and",
    "for",
    "near",
    "road",
    "street",
    "city",
    "india",
    "home",
    "work",
    "send",
    "please",
    "deliver",
    "delivery",
    "order",
}

_SECRET_KEYS = {
    "authorization",
    "tms_api_key",
    "api_key",
    "gemini_api_key",
    "token",
    "password",
    "ops_password",
    "app_secret_key",
    "secret",
    "database_url",
}
_PHONE_KEYS = {"phone", "customer_phone", "mobile", "contact_number"}
_ADDRESS_LINE_KEYS = {"line1", "address_line1", "street", "raw_address"}
_NAME_KEYS = {"customer_name", "recipient_name"}


def mask_phone(phone: str | None) -> str:
    """Mask a phone number, keeping at most the last 4 digits."""
    if not phone:
        return ""
    digits = re.sub(r"\D", "", str(phone))
    if len(digits) >= 10:
        return f"******{digits[-4:]}"
    return "[PHONE_MASKED]"


def mask_name(name: str | None) -> str:
    """Redact a personal customer name."""
    if not name or not str(name).strip():
        return ""
    return "[NAME_REDACTED]"


def mask_address_line1(line1: str | None) -> str:
    """Redact a street-level address line."""
    if not line1 or not str(line1).strip():
        return ""
    return "[ADDRESS_REDACTED]"


def scrub_text(text: str) -> str:
    """Scrub phone numbers, emails, and Bearer tokens from free-form text."""
    if not text:
        return text
    cleaned = _BEARER_RE.sub(r"\1[TOKEN_REDACTED]", text)
    cleaned = _PHONE_RE.sub(r"******\2", cleaned)
    cleaned = _GENERIC_10_DIGIT_RE.sub(r"******\2", cleaned)
    cleaned = _EMAIL_RE.sub("[EMAIL_REDACTED]", cleaned)
    return cleaned


def assess_external_ai_privacy(
    text: str,
    *,
    customer_name: str | None = None,
    address_line1: str | None = None,
    state: str | None = None,
) -> tuple[bool, str | None]:
    """Fail-closed privacy filter before sending customer text to external AI or pattern KB.

    Returns (True, None) only when text has no detectable phone, email, pincode,
    address/location indicator, personal name cue, or known shipment PII token.
    Heuristic checks cannot prove unstructured text is PII-free, so ambiguous
    personal/location phrasing is blocked conservatively.
    """
    cleaned = (text or "").strip()
    if not cleaned:
        return False, "empty_text"
    if state == "awaiting_pincode":
        return False, "address_collection_state"
    if len(cleaned) > 200:
        return False, "text_too_long_for_safe_vetting"

    # Check emails/URLs on raw text first before scrub_text replaces emails.
    if _EMAIL_OR_URL_RE.search(cleaned):
        return False, "email_or_url_detected"

    # Deterministically mask exact 10-digit phones (******XXXX) and Bearer tokens first;
    # any remaining >=5-digit run (pincodes, split/unmasked numbers, door nos.) fails closed.
    scrubbed = scrub_text(cleaned)
    lower = scrubbed.lower()
    if _DIGIT_SEQUENCE_RE.search(scrubbed):
        return False, "numeric_identifier_or_pincode_detected"
    if _UNIT_OR_STREET_NO_RE.search(scrubbed):
        return False, "street_or_unit_pattern_detected"
    if _NAME_DECLARATION_RE.search(scrubbed):
        return False, "personal_name_cue_detected"
    if any(
        re.search(rf"(?<!\w){re.escape(marker)}(?!\w)", lower)
        if marker.isascii()
        else (marker in scrubbed)
        for marker in _ADDRESS_OR_LOCATION_HINTS
    ):
        return False, "address_or_location_hint_detected"

    # Cross-check against known shipment customer_name / address_line1 tokens (>= 3 chars).
    known_tokens: set[str] = set()
    for field_val in (customer_name or "", address_line1 or ""):
        for tok in re.findall(r"[A-Za-z\u0900-\u097F\u0B80-\u0BFF]{3,}", field_val.lower()):
            if tok not in _SENSITIVE_TOKEN_STOPWORDS:
                known_tokens.add(tok)
    if known_tokens:
        msg_tokens = set(re.findall(r"[A-Za-z\u0900-\u097F\u0B80-\u0BFF]{3,}", lower))
        if known_tokens & msg_tokens:
            return False, "matches_known_shipment_pii"

    return True, None


def redact_dict(data: Any, *, parent_key: str = "") -> Any:
    """Return a deep-copied structure with PII and secrets safely masked."""
    if isinstance(data, dict):
        redacted: dict[str, Any] = {}
        for key, value in data.items():
            key_lower = str(key).lower()
            if key_lower in _SECRET_KEYS:
                redacted[key] = "[SECRET_REDACTED]" if value else ""
            elif key_lower in _PHONE_KEYS:
                redacted[key] = mask_phone(str(value) if value is not None else None)
            elif key_lower in _ADDRESS_LINE_KEYS:
                redacted[key] = mask_address_line1(
                    str(value) if value is not None else None
                )
            elif key_lower in _NAME_KEYS or (
                key_lower == "name" and parent_key.lower() == "customer"
            ):
                redacted[key] = mask_name(str(value) if value is not None else None)
            else:
                redacted[key] = redact_dict(value, parent_key=key_lower)
        return redacted

    if isinstance(data, list):
        return [redact_dict(item, parent_key=parent_key) for item in data]

    if isinstance(data, str):
        return scrub_text(data)

    return data


class PIIScrubbingFilter(logging.Filter):
    """Logging filter that scrubs phone numbers and Bearer tokens from log records."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            rendered = record.getMessage()
            record.msg = scrub_text(rendered)
            record.args = ()
        return True


def get_safe_logger(name: str) -> logging.Logger:
    """Return a logger configured with automatic PII and Bearer token scrubbing."""
    logger = logging.getLogger(name)
    if not any(isinstance(flt, PIIScrubbingFilter) for flt in logger.filters):
        logger.addFilter(PIIScrubbingFilter())
    return logger
