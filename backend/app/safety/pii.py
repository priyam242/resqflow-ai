"""Deterministic PII masking utilities and safe logging helpers."""

from __future__ import annotations

from dataclasses import dataclass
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


ALLOWED_LLM_LANGUAGES = {"en", "hi", "hinglish", "ta"}
ALLOWED_LLM_REASON_CODES = {
    "CUSTOMER_NOT_REACHABLE",
    "ADDRESS_ISSUE",
    "FUTURE_DELIVERY_REQUESTED",
    "COD_NOT_READY",
    "CUSTOMER_REFUSED",
    "UNKNOWN",
}
ALLOWED_LLM_STATES = {
    "awaiting_reply",
    "awaiting_confirmation",
    "awaiting_pincode",
    "awaiting_slot",
    "resolved",
    "escalated_abuse",
    "escalated_no_reply",
    "human_active",
}

# Closed allowlist of semantic intent cues mapped strictly to static tag names.
# No substring of raw customer text is ever copied into the outbound payload.
_ALLOWLISTED_CUE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("ask_dispatch", re.compile(r"(?i)(?:\b(?:dispatch|send|ship|bhej\w*)\b|भेज|அனுப்பு|டெலிவரி)")),
    ("ask_reschedule", re.compile(r"(?i)(?:\b(?:reschedule|reattempt|deliver\w*|try|attempt|dubara|phir\s+se)\b|दोबारा|फिर से|மீண்டும்)")),
    ("ask_later_try", re.compile(r"(?i)(?:\b(?:later|baad\s+mein|baad\s+me|afterwards|some\s+other\s+time)\b|बाद में|பிறகு)")),
    ("ask_hold", re.compile(r"(?i)(?:\b(?:hold|pause|wait|keep|rakhna|ruk\w*|roko)\b|रुक|காத்திருக்க)")),
    ("ask_cancel_or_return", re.compile(r"(?i)(?:\b(?:cancel|return|wapas|refuse|rto)\b|रद्द|वापस|திருப்பி|ரத்து)")),
    ("not_ordered_cue", re.compile(r"(?i)(?:\b(?:never\s+ordered|didn't\s+order|did\s+not\s+order|wrong\s+order)\b|\border\b.*\bnahi\s+kiya\b|ऑर्डर.*नहीं\s*किया|ஆர்டர் செய்யவில்லை)")),
    ("ask_online_payment", re.compile(r"(?i)(?:\b(?:online|upi|prepaid|gpay|paytm|phonepe|card)\b|ऑनलाइन|ஆன்லைன்)")),
    ("ask_address_change", re.compile(r"(?i)(?:\b(?:change\s+address|shift|relocate|office\s+address)\b|पता बदल|முகவரி மாற்று)")),
    ("time_after_sunset", re.compile(r"(?i)(?:\b(?:after\s+sunset|sunset|dusk|night|raat|after\s+dark)\b|रात|இரவு)")),
    ("time_after_work", re.compile(r"(?i)(?:\b(?:after\s+work|after\s+office|office\s+ke\s+baad|shift\s+ends)\b|ऑफिस के बाद|அலுவலகம் முடிந்து)")),
    ("time_morning", re.compile(r"(?i)(?:\b(?:morning|mrng|morn|subah|subhe|subha|savere)\b|सुबह|सवेरे|காலை)")),
    ("time_afternoon", re.compile(r"(?i)(?:\b(?:afternoon|dopahar|dopaher|dopher|lunch|noon)\b|दोपहर|மதியம்)")),
    ("time_evening", re.compile(r"(?i)(?:\b(?:evening|evning|shaam|sham)\b|\b(?:sam|saam)\s+(?:ko|me|mein|\d)|\d\s*(?:baje|bje)\s*(?:sam|saam)\b|शाम|மாலை)")),
    ("day_today", re.compile(r"(?i)(?:\b(?:today|tdy|aaj|aj)\b|आज|இன்று)")),
    ("day_tomorrow", re.compile(r"(?i)(?:\b(?:tomorrow|tmrw|tmr|kal|kl)\b|कल|நாளை)")),
    ("day_day_after", re.compile(r"(?i)(?:\b(?:day\s+after|parso|prso|parson)\b|परसों|நாளை மறுநாள்)")),
    ("day_weekend", re.compile(r"(?i)(?:\b(?:weekend|saturday|shanivar|shaniwar)\b|शनिवार|சனிக்கிழமை)")),
    ("unavailable_now", re.compile(r"(?i)(?:\b(?:unavailable|not\s+available|busy|occupied|meeting|traveling|travelling|bahar|vyast)\b|व्यस्त|बाहर|நேரமில்லை|வெளியே)")),
    ("out_of_home", re.compile(r"(?i)(?:\b(?:not\s+at\s+home|out\s+of\s+station|ghar\s+pe\s+nahi|ghar\s+par\s+nahi)\b|घर पर नहीं|வீட்டில் இல்லை)")),
    ("family_member_ref", re.compile(r"(?i)(?:\b(?:brother|sister|father|mother|wife|husband|bhai|behen|papa|mummy|family)\b|भाई|बहन|पिता|माता|परिवार|சகோதரர்|குடும்பம்)")),
    ("call_me_later", re.compile(r"(?i)(?:\b(?:call\s+(?:me\s+)?later|ring\s+later|call\s+back|callback|phone\s+karna)\b|कॉल करना|பின்னர் அழை)")),
    ("payment_issue_cue", re.compile(r"(?i)(?:\b(?:no\s+cash|cash\s+nahi|paise\s+nahi|change\s+nahi|salary|payment\s+abhi\s+nahi)\b|कैश नहीं|पैसे नहीं|பணம் இல்லை)")),
    ("will_be_available", re.compile(r"(?i)(?:\b(?:available|free|rahunga|rahungi|mil\s+jayega|works\s+fine|fine|ok)\b|उपलब्ध|கிடைப்பேன்)")),
    ("defer_or_delay_cue", re.compile(r"(?i)(?:\b(?:late|delay|postpone|aage|thodi\s+late|push\s+back)\b|देर|தாமத)")),
    ("confusion_or_help_cue", re.compile(r"(?i)(?:\b(?:samajh\s+nahi|confused|explain|understand)\b|समझ\s*नहीं|புரியவில்லை)")),
    ("keep_previous_cue", re.compile(r"(?i)(?:\b(?:previous\s+request|pehle\s+(?:bola|wala)|rehne\s+do|keep\s+old)\b|पहले\s*वाला)")),
    ("order_ref_cue", re.compile(r"(?i)(?:\b(?:order|parcel|shipment|package)\b|ऑर्डर|पार्सल|ஆர்டர்|பார்சல்)")),
)

_NEGATION_CUE_RE = re.compile(
    r"(?i)(?:\b(?:not|no|don't|dont|never|cannot|can't|cant|won't|wont|mat|nahi|nahin|stop|wrong|avoid|refuse|decline)\b|नहीं|मत|இல்லை|வேண்டாம்|அனுப்பாதீர்கள்)"
)
_UNCERTAINTY_CUE_RE = re.compile(
    r"(?i)(?:\b(?:maybe|perhaps|might|unsure|not\s+sure|confused|shayad|pata\s+nahi)\b|शायद|पता नहीं|நிச்சயமில்லை)"
)

_CORE_MEANINGFUL_CUE_TAGS = {tag for tag, _ in _ALLOWLISTED_CUE_PATTERNS}
_AUXILIARY_SEMANTIC_CUE_TAGS = {
    "speech_act_question",
    "speech_act_conditional",
    "object_order",
    "mentions_phone_redacted",
    "mentions_email_redacted",
}
_MEANINGFUL_CUE_TAGS = _CORE_MEANINGFUL_CUE_TAGS
CORE_CUE_TAGS: frozenset[str] = frozenset(_CORE_MEANINGFUL_CUE_TAGS)
MEANINGFUL_CUE_TAGS: frozenset[str] = frozenset(_CORE_MEANINGFUL_CUE_TAGS | _AUXILIARY_SEMANTIC_CUE_TAGS)


@dataclass(frozen=True)
class AllowlistedLlmPayload:
    """Strictly allowlisted outbound representation containing zero raw customer text."""

    language: str
    ndr_reason_code: str
    conversation_state: str
    cue_tags: tuple[str, ...]
    has_negation: bool
    has_uncertainty: bool

    def to_json_dict(self) -> dict[str, Any]:
        return {
            "language": self.language,
            "ndr_reason_code": self.ndr_reason_code,
            "conversation_state": self.conversation_state,
            "cue_tags": list(self.cue_tags),
            "has_negation": self.has_negation,
            "has_uncertainty": self.has_uncertainty,
        }

    def canonical_signature(self) -> str:
        """Return a deterministic, PII-free pattern signature from allowlisted tags only."""
        return " ".join(["cues", self.language, *self.cue_tags])


def build_allowlisted_llm_representation(
    customer_text: str,
    *,
    language: str,
    reason_code: str | None,
    state: str,
    customer_name: str | None = None,
    address_line1: str | None = None,
) -> tuple[AllowlistedLlmPayload | None, str | None]:
    """Convert customer text into a closed-allowlist structure or fail closed.

    Never copies raw customer characters, names, addresses, phone numbers,
    partial phone digits, AWBs, URLs, emails, or conversation history.
    Returns (None, reason) when privacy checks fail or no meaningful safe cue matches.
    """
    allowed, block_reason = assess_external_ai_privacy(
        customer_text,
        customer_name=customer_name,
        address_line1=address_line1,
        state=state,
    )
    if not allowed:
        return None, block_reason or "privacy_blocked"

    cleaned = (customer_text or "").strip()
    from ..intelligence.normalization import normalize_customer_text

    norm_view = normalize_customer_text(cleaned).normalized_text
    probe_texts = (cleaned, norm_view) if norm_view and norm_view != cleaned else (cleaned,)

    matched_tags: list[str] = []
    for tag, rx in _ALLOWLISTED_CUE_PATTERNS:
        if any(rx.search(pt) for pt in probe_texts):
            matched_tags.append(tag)

    # Require at least one semantic action/object cue alongside negation/meta tags.
    if not any(tag in _MEANINGFUL_CUE_TAGS for tag in matched_tags):
        return None, "no_allowlisted_cues"

    # Encode safe speech act & referenced object cleanly inside closed cue_tags (preserving exact 6 top-level JSON keys).
    lower_probe = (norm_view or cleaned).lower()
    if "?" in cleaned or re.search(r"\b(?:what|how|why|when|where|can\s+i|could\s+i|will\s+it|kya|kaise|kab)\b|क्या|कैसे|எப்படி", lower_probe):
        matched_tags.append("speech_act_question")
    elif re.search(r"\b(?:if|only\s+if|agar|unless|until)\b", lower_probe):
        matched_tags.append("speech_act_conditional")

    if re.search(r"\b(?:order|parcel|shipment|package)\b|ऑर्डर|पार्सल|ஆர்டர்", lower_probe):
        matched_tags.append("object_order")

    # Boolean-only indicators: NEVER forward phone digits or email strings.
    if _PHONE_RE.search(cleaned) or _GENERIC_10_DIGIT_RE.search(cleaned):
        matched_tags.append("mentions_phone_redacted")
    if _EMAIL_OR_URL_RE.search(cleaned):
        matched_tags.append("mentions_email_redacted")

    safe_lang = language if language in ALLOWED_LLM_LANGUAGES else "en"
    safe_reason = (
        reason_code if reason_code in ALLOWED_LLM_REASON_CODES else "UNKNOWN"
    )
    safe_state = state if state in ALLOWED_LLM_STATES else "awaiting_reply"

    return (
        AllowlistedLlmPayload(
            language=safe_lang,
            ndr_reason_code=safe_reason,
            conversation_state=safe_state,
            cue_tags=tuple(sorted(set(matched_tags))),
            has_negation=bool(_NEGATION_CUE_RE.search(lower_probe)),
            has_uncertainty=bool(_UNCERTAINTY_CUE_RE.search(lower_probe)),
        ),
        None,
    )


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
