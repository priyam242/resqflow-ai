"""Deterministic safety and policy guardrails executed before intent routing."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from ..intelligence.language import LanguageCode
from ..intelligence.templates import (
    abuse_polite_close,
    no_promise_guardrail,
    off_topic_redirect,
    opt_out_confirmation,
)

GuardrailOutcome = Literal["opt_out", "close_politely", "no_promise", "redirect"]

_ABUSE_PHRASES = (
    "useless idiots",
    "worst company",
    "go to hell",
    "stop wasting my time",
    "bloody",
    "scam",
    "fraud",
    "pagal ho kya",
    "baar baar message",
    "bekaar ho",
    "bekar ho",
    "dimaag mat khao",
    "dimag mat khao",
    "bakwas",
    "तुम लोग बेकार हो",
    "बेकार हो",
    "परेशान मत करो",
    "பயனற்றவர்கள்",
    "தொல்லை செய்யாதீர்கள்",
)

_OPT_OUT_PHRASES = (
    "unsubscribe",
    "opt out",
    "opt-out",
    "band karo",
    "bhejna band karo",
    "message band karo",
    "message mat bhejo",
    "मैसेज मत भेजो",
    "मैसेज बंद",
    "बंद करो",
    "செய்தி அனுப்பாதீர்கள்",
    "நிறுத்துங்கள்",
    "நிறுத்து",
)

_EXACT_STOP_RE = re.compile(r"^\s*stop[\s!.,?]*$", re.IGNORECASE)
_STOP_FILLER_TOKENS = frozenset({"stop", "please", "pls", "plz", "ok", "okay", "now", "ji", "sir", "bhai"})
_STOP_NEGATED_RE = re.compile(
    r"(?:"
    r"\b(?:do\s+not|don'?t|dont|never|not|no\s+need\s+to)\s+(?:to\s+)?(?:stop|unsubscribe|opt[\s-]*out)\b|"
    r"(?:band|बंद)\s+(?:mat|मत)\b|"
    r"நிறுத்த\s*வேண்டாம்"
    r")",
    re.IGNORECASE,
)
_OPT_OUT_COMM_RE = re.compile(
    r"(?:"
    r"\b(?:stop|cease|mute|block)\s+(?:(?:all|any|the|your|future|further)\s+){0,3}(?:messaging(?:\s+me)?|messages?|texts?|texting(?:\s+me)?|sms|whatsapp(?:\s+messages?)?|notifications?|alerts?|reminders?|updates?|contacting(?:\s+me)?|calling(?:\s+me)?)\b|"
    r"\bstop\s+sending(?:\s+me)?(?:\s+(?:all|any|the|your|future|further)){0,3}(?:\s+(?:messages?|texts?|sms|whatsapp|notifications?|alerts?|reminders?|updates?))?(?=\s*$|[,.!?;])"
    r")",
    re.IGNORECASE,
)


def is_opt_out_message(cleaned: str) -> bool:
    """Return True only when text requests communication opt-out without negation."""
    lower = cleaned.lower()
    if _STOP_NEGATED_RE.search(cleaned):
        return False
    if _EXACT_STOP_RE.match(cleaned):
        return True

    # Handle standalone STOP with emojis or polite/filler words ("STOP please", "please STOP", "STOP 🛑").
    words = re.findall(r"[A-Za-z\u0900-\u097F\u0B80-\u0BFF']+", lower)
    if words and "stop" in words and all(w in _STOP_FILLER_TOKENS for w in words):
        return True

    if _OPT_OUT_COMM_RE.search(cleaned):
        return True

    return any(phrase in lower or phrase in cleaned for phrase in _OPT_OUT_PHRASES)

_NO_PROMISE_PHRASES = (
    "discount",
    "% off",
    "percent off",
    "refund",
    "free delivery",
    "free shipping",
    "cashback",
    "waive",
    "chhoot",
    "choot",
    "paise wapas",
    "paisa wapas",
    "paise refund",
    "पैसे वापस",
    "छूट",
    "रिफंड",
    "मुफ्त डिलीवरी",
    "தள்ளுபடி",
    "பணம் திரும்ப",
    "பணம் திருப்பி",
)

_OFF_TOPIC_PHRASES = (
    "cricket score",
    "match kaun jeeta",
    "match score",
    "ipl",
    "आज मैच कौन जीता",
    "मैच कौन जीता",
    "மேட்ச் யார் ஜெயித்தார்",
    "recommend a good phone",
    "recommend me",
    "accha phone batao",
    "best phone",
    "weather",
    "mausam",
    "tell me a joke",
    "joke",
)


@dataclass(frozen=True)
class GuardrailResult:
    """Result produced when a deterministic safety/policy rule intercepts a message."""

    outcome: GuardrailOutcome
    reply_text: str


def check_guardrails(text: str, lang: LanguageCode) -> GuardrailResult | None:
    """Evaluate STOP opt-out, abuse, no-promise demands, and off-topic messages."""
    cleaned = text.strip()
    lower = cleaned.lower()

    # Check explicit abuse first so "stop wasting my time" maps to abuse closure, not opt-out.
    if any(phrase in lower or phrase in cleaned for phrase in _ABUSE_PHRASES):
        return GuardrailResult(
            outcome="close_politely",
            reply_text=abuse_polite_close(lang),
        )

    if is_opt_out_message(cleaned):
        return GuardrailResult(
            outcome="opt_out",
            reply_text=opt_out_confirmation(lang),
        )

    if any(phrase in lower or phrase in cleaned for phrase in _NO_PROMISE_PHRASES):
        return GuardrailResult(
            outcome="no_promise",
            reply_text=no_promise_guardrail(lang),
        )

    if any(phrase in lower or phrase in cleaned for phrase in _OFF_TOPIC_PHRASES):
        return GuardrailResult(
            outcome="redirect",
            reply_text=off_topic_redirect(lang),
        )

    return None
