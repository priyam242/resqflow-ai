"""Dynamic multilingual language detection for English, Hindi, Hinglish, and Tamil."""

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
    "karo",
    "karna",
    "ruko",
    "abhi",
    "bhai",
    "bhaiya",
    "yahi",
    "kal",
    "parso",
    "aaj",
    "subah",
    "dopahar",
    "shaam",
    "sham",
    "galat",
    "ghar",
    "paas",
    "lunga",
    "loonga",
    "chahiye",
    "hai",
    "hain",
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
}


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
    """Detect English, Devanagari Hindi, Hinglish, or Tamil script dynamically."""
    if _DEVANAGARI_RE.search(text):
        return "hi"
    if _TAMIL_RE.search(text):
        return "ta"

    words = {w.lower() for w in _LATIN_WORD_RE.findall(text)}
    if not words:
        if fallback and fallback.lower() in SUPPORTED_LANGUAGES:
            return fallback.lower()  # type: ignore[return-value]
        return "en"

    if words & _HINGLISH_MARKERS:
        return "hinglish"

    return "en"
