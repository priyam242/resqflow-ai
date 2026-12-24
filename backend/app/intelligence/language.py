"""Dynamic multilingual language detection and continuity across turns."""

from __future__ import annotations

import re
from typing import Literal

from ..models.patterns import BrandConfig

LanguageCode = Literal["en", "hi", "hinglish", "ta"]
SUPPORTED_LANGUAGES: set[str] = {"en", "hi", "hinglish", "ta"}

_DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")
_TAMIL_RE = re.compile(r"[\u0B80-\u0BFF]")
_LATIN_WORD_RE = re.compile(r"[A-Za-z]+")

_HINGLISH_MARKERS = {
    "haan",
    "haa",
    "han",
    "nahi",
    "nahin",
    "pakka",
    "bilkul",
    "theek",
    "thik",
    "sahi",
    "dijiye",
    "kardo",
    "krdo",
    "karo",
    "karna",
    "krna",
    "ruko",
    "abhi",
    "bhai",
    "bhaiya",
    "yahi",
    "kal",
    "kl",
    "parso",
    "prso",
    "parson",
    "aaj",
    "aj",
    "subah",
    "subhe",
    "subha",
    "savere",
    "dopahar",
    "dopher",
    "shaam",
    "sham",
    "saam",
    "baje",
    "bje",
    "galat",
    "ghar",
    "paas",
    "lunga",
    "loonga",
    "dunga",
    "doonga",
    "milunga",
    "milungi",
    "rahunga",
    "rahungi",
    "ana",
    "aana",
    "baad",
    "lekin",
    "chahiye",
    "hai",
    "hain",
    "hu",
    "hoon",
    "bhej",
    "bhejo",
    "bhejna",
    "wapas",
    "mat",
    "kyun",
    "pagal",
    "bekaar",
    "bekar",
    "dimaag",
    "dimag",
    "pehle",
    "toh",
    "le",
    "jao",
    "aao",
    "pata",
    "mera",
    "meri",
    "baar",
    "accha",
    "achha",
    "batao",
    "kaun",
    "jeeta",
    "band",
    "khao",
    "tha",
    "thi",
    "pe",
    "mein",
    "ke",
    "ka",
    "ki",
    "ko",
    "se",
    "ho",
    "kya",
    "kr",
    "kar",
    "karo",
    "de",
    "kab",
    "milega",
    "saman",
    "dikhao",
    "samajh",
    "raat",
    "aadhi",
    "adhi",
}

# Short confirmations / day / time / neutral tokens that should preserve established language.
_LANGUAGE_NEUTRAL_TOKENS = {
    "yes",
    "no",
    "ok",
    "okay",
    "done",
    "confirm",
    "confirmed",
    "sure",
    "yep",
    "yeah",
    "nope",
    "correct",
    "cancel",
    "stop",
    "thanks",
    "thank",
    "thankyou",
    "fine",
    "right",
    "good",
    "hm",
    "hmm",
    "hmmm",
    "k",
    "kk",
    "plz",
    "pls",
    "please",
    "am",
    "pm",
    "morning",
    "afternoon",
    "evening",
    "today",
    "tomorrow",
    "noon",
    "midday",
    "midnight",
    "mon",
    "tue",
    "tues",
    "wed",
    "thu",
    "thur",
    "thurs",
    "fri",
    "sat",
    "sun",
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
    "sunday",
    "cash",
    "cod",
    "prepaid",
    "upi",
    "online",
}

_EXPLICIT_SWITCH_EN_RE = re.compile(r"\b(?:english|eng)\b.*\b(?:please|mein|me|reply|speak)\b|\b(?:speak|reply)\s+in\s+english\b", re.IGNORECASE)
_EXPLICIT_SWITCH_HI_RE = re.compile(r"\b(?:hindi)\b.*\b(?:please|mein|me|reply|speak)\b|हिंदी\s*में", re.IGNORECASE)
_EXPLICIT_SWITCH_TA_RE = re.compile(r"\b(?:tamil)\b.*\b(?:please|reply|speak)\b|தமிழ்", re.IGNORECASE)


def resolve_initial_language(
    preferred_language: str | None,
    brand_config: BrandConfig | None = None,
) -> LanguageCode:
    """Resolve initial outreach language from NDR metadata and optional BrandConfig."""
    normalized = (preferred_language or "").strip().lower()
    allowed = SUPPORTED_LANGUAGES
    if brand_config and isinstance(brand_config.languages_json, list) and brand_config.languages_json:
        allowed = {str(lang).strip().lower() for lang in brand_config.languages_json} & SUPPORTED_LANGUAGES
        if not allowed:
            allowed = SUPPORTED_LANGUAGES

    if normalized in allowed:
        return normalized  # type: ignore[return-value]
    if "en" in allowed:
        return "en"
    return sorted(allowed)[0]  # type: ignore[return-value]


def detect_language(
    text: str,
    *,
    fallback: str | None = None,
) -> LanguageCode:
    """Detect English, Hindi, Hinglish, or Tamil while preserving established continuity on short replies."""
    raw = text or ""
    if _EXPLICIT_SWITCH_TA_RE.search(raw):
        return "ta"
    if _EXPLICIT_SWITCH_HI_RE.search(raw) and _DEVANAGARI_RE.search(raw):
        return "hi"
    if _EXPLICIT_SWITCH_EN_RE.search(raw):
        return "en"

    if _DEVANAGARI_RE.search(raw):
        return "hi"
    if _TAMIL_RE.search(raw):
        return "ta"

    words = {w.lower() for w in _LATIN_WORD_RE.findall(raw)}
    valid_fallback = (
        fallback.lower() if fallback and fallback.lower() in SUPPORTED_LANGUAGES else None
    )

    if not words:
        return valid_fallback or "en"  # type: ignore[return-value]

    if words & _HINGLISH_MARKERS:
        return "hinglish"

    # Contextual "sam ko" / "sam me" indicates Hinglish without treating name "Sam" as Hinglish.
    if re.search(r"\b(?:sam|sham)\s+(?:ko|me|mein)\b", raw, re.IGNORECASE):
        return "hinglish"

    # Preserve existing conversation language for short/neutral acknowledgements ("yes", "ok", "confirm", "sun").
    if valid_fallback and words.issubset(_LANGUAGE_NEUTRAL_TOKENS):
        return valid_fallback  # type: ignore[return-value]

    # Single bare word fallback preservation unless customer writes substantive multi-word English.
    if valid_fallback and len(words) <= 1 and valid_fallback in {"hinglish", "hi", "ta"}:
        if words & _LANGUAGE_NEUTRAL_TOKENS:
            return valid_fallback  # type: ignore[return-value]

    return "en"
