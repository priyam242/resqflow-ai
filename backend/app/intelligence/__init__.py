"""Multilingual 3-gate Adaptive Intelligence engine package."""

from .language import LanguageCode, detect_language, resolve_initial_language
from .orchestrator import ConversationOrchestrator

__all__ = [
    "ConversationOrchestrator",
    "LanguageCode",
    "detect_language",
    "resolve_initial_language",
]
