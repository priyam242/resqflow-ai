"""Gate 1: Context-aware deterministic Python rules for multilingual intent & slot extraction."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from ..schemas.tms import SlotType, validate_ist_reattempt_date
from .confirmation import (
    classify_confirmation_reply,
    is_human_request,
    normalize_confirmation_text,
)

IST_TZ = ZoneInfo("Asia/Kolkata")

_PINCODE_TOKEN_RE = re.compile(r"\b(\d{5,6})\b")
_ISO_DATE_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")

_DELIVERY_NEGATION_RE = re.compile(
    r"(?:"
    r"\b(?:do\s+not|don't|dont|never|cannot|can't|cant|won't|wont)\b(?:\s+\w+){0,3}\s+\b(?:send|deliver|delivery|attempt|reattempt|come|today|tomorrow|morning|afternoon|evening|\d{4}-\d{2}-\d{2})\b|"
    r"\b(?:not\s+on|no\s+delivery)\b|"
    r"\b(?:(?:not\s+at\s+home|not\s+available|available\s+nahi)\s+(?:today|tomorrow|kal|aaj|rahunga|rahungi|hoon|on\s+\w+)|(?:ghar\s+pe\s+nahi|ghar\s+par\s+nahi)\s+(?:rahunga|rahungi|rahoonga|hoon|milunga)|nahi\s+rahunga|nahi\s+rahungi|nahi\s+milunga|nahi\s+aa\s+paunga)\b|"
    r"\b(?:today|tomorrow|aaj|kal|parso|morning|afternoon|evening|subah|dopahar|shaam|sham)\b[^,।;.]{0,24}\b(?:mat|na\s+(?:bhej|aana|deliver)|nahi\s+(?:bhej|aana|deliver|karna|rahunga|rahungi|milunga|hoon)|not)\b|"
    r"\b(?:mat|nahi|nahin|na)\s+(?:bhej\w*|deliver\w*|aana|aao|karna|kardo|rakhna|bhejiye)\b|"
    r"\b(?:bhej\w*|deliver\w*|delivery|aana)\s+(?:mat|nahi|nahin)\b|"
    r"(?:मत\s*(?:भेज\w*|आना|आइए|करना|करो|दीजिए)|(?:भेज\w*|डिलीवरी|आना)\s*मत)|"
    r"(?:आज|कल|परसों|सुबह|दोपहर|शाम)[^,।;.]{0,24}(?:मत|नहीं\s*(?:भेज\w*|आना|चाहिए|रहूँगा|रहूंगा|मिलूँगा))|"
    r"(?:घर पर नहीं|उपलब्ध नहीं|வீட்டில் இல்லை|இருக்க மாட்டேன்)|"
    r"(?:அனுப்பாதீர்கள்|வராதீர்கள்|பண்ணாதீர்கள்|அனுப்ப\s*வேண்டாம்)"
    r")",
    re.IGNORECASE,
)

_CONTRASTIVE_DAY_CORRECTION_RE = re.compile(
    r"(?:"
    r"(?:\b(?:kal|aaj|today|tomorrow)\b|कल|आज|நாளை)\s*,?\s*(?:\b(?:nahi|nahin|mat|not)\b|नहीं|मत|வேண்டாம்)\s*,?\s*(?:\b(?:parso|day\s+after(?:\s+tomorrow)?|tomorrow|kal)\b|परसों|कल|நாளை மறுநாள்)"
    r")",
    re.IGNORECASE,
)

_NEGATED_CANCEL_RE = re.compile(
    r"(?:"
    r"\b(?:don't|dont|do\s+not|not|never|no)\s+(?:cancel|rto)\b|"
    r"\b(?:cancel|rto)\s+(?:nahi|nahin|mat)\b|"
    r"(?:कैंसिल|रद्द)\s*(?:नहीं|मत|करने\s+के\s+लिए\s+नहीं)|"
    r"(?:ரத்து)\s*(?:செய்ய\s*)?(?:வேண்டாம்|இல்லை)"
    r")",
    re.IGNORECASE,
)

_AMBIGUOUS_DELIVERY_RE = re.compile(
    r"(?:"
    r"\b(?:maybe|not\s+sure|unsure|confused|shayad)\b|"
    r"\b(?:or\s+not|ya\s+nahi|ya\s+na)\b|"
    r"\b(?:today|tomorrow|aaj|kal|parso)\s+(?:or|ya)\s+(?:today|tomorrow|aaj|kal|parso)\b|"
    r"शायद|या नहीं|நிச்சயமில்லை"
    r")",
    re.IGNORECASE,
)

_EXPLICIT_RTO_VERB_RE = re.compile(
    r"(?:"
    r"\b(?:cancel|return|rto|wapas|never\s+ordered|didn't\s+order|did\s+not\s+order|not\s+ordered)\b|"
    r"ऑर्डर नहीं किया|वापस|रद्द|ஆர்டர் செய்யவில்லை|திருப்பி|ரத்து"
    r")",
    re.IGNORECASE,
)

_AFFIRMATIVE_EXACT = {
    "yes",
    "yes correct",
    "correct",
    "ok",
    "okay",
    "sure",
    "confirm",
    "confirmed",
    "yep",
    "yeah",
    "go ahead",
    "haan",
    "han",
    "haan sahi hai",
    "sahi hai",
    "theek hai",
    "thik hai",
    "kar do",
    "kardo",
    "haan kar do",
    "हाँ",
    "हाँ सही है",
    "सही है",
    "ठीक है",
    "बिल्कुल",
    "जी हाँ",
    "जी",
    "ஆம்",
    "ஆம் சரி",
    "சரி",
    "ஓகே",
}

_NEGATIVE_EXACT = {
    "no",
    "nope",
    "wrong",
    "nahi",
    "nahin",
    "galat",
    "नहीं",
    "गलत",
    "இல்லை",
    "தவறு",
}

_RTO_PHRASES = (
    "never ordered",
    "didn't order",
    "did not order",
    "not ordered",
    "cancel it",
    "cancel order",
    "cancel my order",
    "don't want",
    "do not want",
    "return it",
    "send it back",
    "send back",
    "rto",
    "order hi nahi kiya",
    "maine order nahi kiya",
    "order maine nahi kiya",
    "maine nahi order kiya",
    "nahi chahiye",
    "wapas le jao",
    "cancel karo",
    "cancel kardo",
    "ऑर्डर नहीं किया",
    "ऑर्डर मैंने नहीं किया",
    "मैंने ऑर्डर नहीं किया",
    "नहीं चाहिए",
    "वापस ले जाइए",
    "रद्द कर दें",
    "ஆர்டர் செய்யவில்லை",
    "வேண்டாம்",
    "திருப்பி அனுப்புங்கள்",
    "ரத்து செய்யவும்",
)

_PREPAID_PHRASES = (
    "pay online",
    "online pay",
    "online payment",
    "upi",
    "payment link",
    "prepaid",
    "prepiad",
    "link bhej",
    "ऑनलाइन भुगतान",
    "ऑनलाइन पे",
    "ஆன்லைனில் செலுத்தலாமா",
    "ஆன்லைன",
    "ஆன்லைன்",
    "பணம் செலுத்த",
)

_ADDRESS_MARKERS = (
    "address",
    "pata",
    "पता",
    "முகவரி",
    "house no",
    "flat",
    "plot",
    "sector",
    "road",
    "street",
    "avenue",
    "marg",
    "floor",
    "apt",
    "apartment",
    "gali",
    "nagar",
    "colony",
    "landmark",
    "ke paas",
    "के पास",
    "அருகில்",
    "pincode",
    "pin code",
    "पिनकोड",
    "பின்கோடு",
)

_LEADING_ADDR_PREFIX_RE = re.compile(
    r"^(?:"
    r"the address is wrong\.?\s*(?:it is|new address is)?|"
    r"address is wrong\.?\s*(?:it is)?|"
    r"my address is|"
    r"full address\s*:?|"
    r"house no(?:\.| number)? is missing\.?|"
    r"address galat hai\.?|"
    r"ghar ka number missing tha\.?|"
    r"mera address(?: hai)?|"
    r"nava? address|"
    r"naya pata|"
    r"पता गलत है[।.]?|"
    r"मेरा पता\s*:?|"
    r"முகவரி தவறு[।.]?|"
    r"என் முகவரி\s*:?"
    r")\s*",
    re.IGNORECASE,
)


@dataclass
class RuleMatch:
    """Structured output returned by Gate 1 deterministic Python rules."""

    intent: str
    payload: dict[str, Any] = field(default_factory=dict)
    validation_error: str | None = None
    suggested_date: str | None = None


def _normalize_for_match(text: str) -> str:
    norm, _ = normalize_confirmation_text(text)
    return norm


def nearest_valid_ist_date(target: date, today_ist: date) -> date:
    """Clamp target into today_ist..today_ist+3 and step forward/back off Sundays."""
    clamped = max(today_ist, min(target, today_ist + timedelta(days=3)))
    if clamped.weekday() != 6:
        return clamped
    for delta in (1, -1, 2, -2):
        candidate = clamped + timedelta(days=delta)
        if today_ist <= candidate <= today_ist + timedelta(days=3) and candidate.weekday() != 6:
            return candidate
    return today_ist


def _extract_slot(text: str) -> SlotType | None:
    lower = text.lower()
    if any(tok in lower or tok in text for tok in ("morning", "subah", "सुबह", "காலை")):
        return "morning"
    if any(tok in lower or tok in text for tok in ("afternoon", "dopahar", "दोपहर", "மதியம்")):
        return "afternoon"
    if any(tok in lower or tok in text for tok in ("evening", "evning", "evenig", "shaam", "sham", "शाम", "மாலை")):
        return "evening"
    return None


def _extract_day_offset_or_date(text: str, today_ist: date) -> tuple[date | None, bool]:
    """Return (requested_date, explicit_sunday_or_oob)."""
    lower = text.lower()

    iso_match = _ISO_DATE_RE.search(text)
    if iso_match:
        try:
            return date.fromisoformat(iso_match.group(1)), False
        except ValueError:
            pass

    if any(tok in lower or tok in text for tok in ("sunday", "ravivar", "रविवार", "ஞாயிறு")):
        days_until_sun = (6 - today_ist.weekday()) % 7
        return today_ist + timedelta(days=days_until_sun), True

    # Check multi-word "day after tomorrow" / "நாளை மறுநாள்" BEFORE "tomorrow" / "நாளை".
    if any(tok in lower or tok in text for tok in ("day after tomorrow", "day after", "parso", "परसों", "நாளை மறுநாள்")):
        return today_ist + timedelta(days=2), False
    if any(tok in lower or tok in text for tok in ("tomorrow", "tmrw", "tomorow", "kal", "कल", "நாளை")):
        return today_ist + timedelta(days=1), False
    if any(tok in lower or tok in text for tok in ("today", "aaj", "आज", "இன்று")):
        return today_ist, False
    if "in 3 days" in lower or "3 din" in lower:
        return today_ist + timedelta(days=3), False
    if "next week" in lower or "agle hafte" in lower:
        return today_ist + timedelta(days=7), True

    return None, False


def _extract_structured_address(text: str, default_city: str | None) -> dict[str, str]:
    """Extract line1, landmark, city, and pincode locally without any LLM."""
    working = text.strip()
    pincode = ""
    pin_matches = _PINCODE_TOKEN_RE.findall(working)
    if pin_matches:
        pincode = pin_matches[-1]
        working = re.sub(
            rf"(?:,?\s*(?:pincode|pin code|pin|पिनकोड|பின்கோடு)\s*(?:is|hai|:)?\s*)?\b{re.escape(pincode)}\b",
            "",
            working,
            count=1,
            flags=re.IGNORECASE,
        )

    working = _LEADING_ADDR_PREFIX_RE.sub("", working).strip(" ,.-।")

    landmark = ""
    # Pattern A: "<before> near/landmark/opp <landmark_text>"
    after_lm = re.search(
        r"(?:,?\s*(?:near|landmark\s*(?:is|:)?|opposite|opp\.?)\s+)([^,।]+)",
        working,
        re.IGNORECASE,
    )
    # Pattern B: "<before>, <landmark_text> ke paas / के पास / அருகில்"
    # Note: Tamil "அருகில்" ends with virama combining mark (\u0BCD), so \b fails; use explicit boundary lookahead.
    before_lm = re.search(
        r"(?:,\s*)?([^,।]+?)\s*(?:ke paas|के पास|அருகில்)(?=\s|,|$|[।.])",
        working,
        re.IGNORECASE,
    )

    if after_lm:
        landmark = after_lm.group(1).strip(" ,.-।")
        working = (working[: after_lm.start()] + working[after_lm.end() :]).strip(" ,.-।")
    elif before_lm:
        landmark = before_lm.group(1).strip(" ,.-।")
        working = (working[: before_lm.start()] + working[before_lm.end() :]).strip(" ,.-।")

    line1 = re.sub(r"\s{2,}", " ", working).strip(" ,.-।")
    return {
        "line1": line1 or text.strip(),
        "landmark": landmark,
        "city": (default_city or "").strip(),
        "pincode": pincode,
    }


def run_rules_engine(
    text: str,
    *,
    state: str,
    pending_action: str | None = None,
    pending_payload: dict[str, Any] | None = None,
    default_city: str | None = None,
    today_ist: date | None = None,
) -> RuleMatch | None:
    """Apply Gate 1 deterministic rules based on conversation context and message text."""
    reference_today = today_ist or datetime.now(IST_TZ).date()
    norm = _normalize_for_match(text)
    lower = text.strip().lower()

    # Context 1: Awaiting a corrected 6-digit pincode after rejecting a bad/unserviceable one.
    if state == "awaiting_pincode" and pending_payload:
        pin_tokens = _PINCODE_TOKEN_RE.findall(text)
        if pin_tokens:
            street_only_markers = (
                "house no", "flat", "plot", "sector", "road", "street", "lane", "avenue",
                "marg", "floor", "apt", "apartment", "gali", "nagar", "colony", "near", "landmark",
                "ke paas", "के पास", "அருகில்",
            )
            has_new_street = any(m in lower or m in text for m in street_only_markers)
            if has_new_street or not str(pending_payload.get("line1") or "").strip():
                addr = _extract_structured_address(text, default_city)
                addr["pincode"] = pin_tokens[-1]
                return RuleMatch(intent="address_update", payload=addr)
            merged = dict(pending_payload)
            merged["pincode"] = pin_tokens[-1]
            return RuleMatch(intent="address_update", payload=merged)

    # Extract explicit intents so inline overrides inside awaiting_confirmation work cleanly.
    slot = _extract_slot(text)
    req_date, explicit_invalid_day = _extract_day_offset_or_date(text, reference_today)
    has_contrastive_day = bool(_CONTRASTIVE_DAY_CORRECTION_RE.search(text))
    has_negated_delivery = bool(_DELIVERY_NEGATION_RE.search(text)) and not has_contrastive_day
    has_ambiguity = bool(_AMBIGUOUS_DELIVERY_RE.search(text))
    has_negated_cancel = bool(_NEGATED_CANCEL_RE.search(text))
    has_explicit_rto = bool(_EXPLICIT_RTO_VERB_RE.search(text)) and not has_negated_cancel
    has_rto = (
        (not has_negated_cancel)
        and (not (has_contrastive_day and not has_explicit_rto))
        and any(phrase in lower or phrase in text for phrase in _RTO_PHRASES)
    )
    has_prepaid = any(phrase in lower or phrase in text for phrase in _PREPAID_PHRASES)
    has_addr_marker = any(marker in lower or marker in text for marker in _ADDRESS_MARKERS)

    # Context 2: Contextual confirmation / negation / correction / clarification while awaiting_confirmation.
    # Evaluated BEFORE generic negation/ambiguity/intent rules so contextual pending state is preserved.
    if state == "awaiting_confirmation" and pending_action:
        decision = classify_confirmation_reply(
            text,
            pending_action=pending_action,
            pending_payload=pending_payload,
            extracted_slot=slot,
            extracted_date=req_date,
            has_explicit_rto=has_explicit_rto,
            has_rto=has_rto,
            has_prepaid=has_prepaid,
            has_addr_marker=has_addr_marker,
            has_negated_cancel=has_negated_cancel,
        )
        if decision.category == "HUMAN_REQUEST":
            return RuleMatch(intent="human_request")
        if decision.category == "AFFIRMATIVE":
            return RuleMatch(intent="confirm_pending")
        if decision.category == "NEGATIVE":
            return RuleMatch(intent="reject_pending")
        if decision.category == "AMBIGUOUS":
            return RuleMatch(intent="clarify_pending")
        if decision.category == "CORRECTION":
            if decision.switch_intent == "address_update":
                addr = _extract_structured_address(text, default_city)
                if not addr["pincode"] and not re.search(r"\d", text):
                    return RuleMatch(intent="request_new_address")
                return RuleMatch(intent="address_update", payload=addr)
            if decision.switch_intent == "prepaid":
                return RuleMatch(intent="prepaid", payload={"mode": "prepaid"})
            if decision.switch_intent == "rto":
                return RuleMatch(intent="rto", payload={"reason": "customer_requested_return"})
            if decision.needs_new_schedule:
                return RuleMatch(intent="request_new_schedule")
            if pending_action == "reattempt" and (decision.updated_slot is not None or decision.updated_date is not None):
                base_date_str = str((pending_payload or {}).get("date") or "")
                try:
                    base_date = decision.updated_date or (
                        date.fromisoformat(base_date_str)
                        if base_date_str
                        else nearest_valid_ist_date(reference_today + timedelta(days=1), reference_today)
                    )
                except ValueError:
                    base_date = nearest_valid_ist_date(reference_today + timedelta(days=1), reference_today)
                new_slot = decision.updated_slot or (pending_payload or {}).get("slot")
                try:
                    valid_date = validate_ist_reattempt_date(base_date, today_ist=reference_today)
                    return RuleMatch(
                        intent="reattempt",
                        payload={"date": valid_date.isoformat(), "slot": new_slot},
                    )
                except ValueError as exc:
                    suggested = nearest_valid_ist_date(base_date, reference_today)
                    return RuleMatch(
                        intent="reattempt",
                        payload={"date": suggested.isoformat(), "slot": new_slot or "morning"},
                        validation_error=str(exc) if not explicit_invalid_day else "sunday_or_out_of_range",
                        suggested_date=suggested.isoformat(),
                    )

    if is_human_request(text):
        return RuleMatch(intent="human_request")

    # Guard against negated cancellation without scheduling (e.g. "Cancel nahi karna hai").
    if has_negated_cancel and req_date is None and slot is None:
        return RuleMatch(intent="clarify")

    # Negation & ambiguity safety: check BEFORE reattempt or generic RTO triggers.
    # For example, "kal mat bhejna", "do not send tomorrow", or Tamil "நாளை அனுப்ப வேண்டாம்"
    # must ask for clarification instead of scheduling a reattempt or forcing RTO.
    if (has_negated_delivery and not has_explicit_rto) or (
        has_ambiguity and (req_date is not None or slot is not None or has_rto or has_prepaid)
    ):
        return RuleMatch(intent="clarify")

    # Tamil negation with a date/slot and "வேண்டாம்" without explicit cancel verbs or contrastive day -> clarify.
    if (
        (req_date is not None or slot is not None)
        and "வேண்டாம்" in text
        and not has_explicit_rto
        and not has_contrastive_day
    ):
        return RuleMatch(intent="clarify")

    # Context 3: Awaiting only slot when date was already captured.
    if state == "awaiting_slot" and pending_payload and slot and not req_date:
        return RuleMatch(
            intent="reattempt",
            payload={"date": pending_payload["date"], "slot": slot},
        )

    if has_rto:
        return RuleMatch(intent="rto", payload={"reason": "customer_requested_return"})

    if has_prepaid:
        return RuleMatch(intent="prepaid", payload={"mode": "prepaid"})

    if has_addr_marker or (
        state in {"awaiting_reply", "awaiting_pincode"}
        and pending_action == "address_update"
        and (bool(_PINCODE_TOKEN_RE.search(text)) or ("," in text and bool(re.search(r"\d", text))))
    ):
        addr = _extract_structured_address(text, default_city)
        return RuleMatch(intent="address_update", payload=addr)

    if req_date is not None or slot is not None:
        chosen_date = req_date or nearest_valid_ist_date(reference_today + timedelta(days=1), reference_today)
        try:
            valid_date = validate_ist_reattempt_date(chosen_date, today_ist=reference_today)
            return RuleMatch(
                intent="reattempt",
                payload={"date": valid_date.isoformat(), "slot": slot},
            )
        except ValueError as exc:
            suggested = nearest_valid_ist_date(chosen_date, reference_today)
            return RuleMatch(
                intent="reattempt",
                payload={"date": suggested.isoformat(), "slot": slot or "morning"},
                validation_error=str(exc) if not explicit_invalid_day else "sunday_or_out_of_range",
                suggested_date=suggested.isoformat(),
            )

    return None
