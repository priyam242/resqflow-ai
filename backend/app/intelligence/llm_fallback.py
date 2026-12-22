"""Gate 3: PII-masked external Gemini fallback with strict Pydantic validation."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field

from ..config import get_settings
from ..safety.pii import assess_external_ai_privacy, get_safe_logger, scrub_text

logger = get_safe_logger(__name__)

# Gemini Flash reference pricing (~$0.075/1M input, $0.30/1M output at ~INR 85/USD).
_USD_TO_INR = 85.0
_INPUT_USD_PER_M = 0.075
_OUTPUT_USD_PER_M = 0.30


class ExtractedIntentSchema(BaseModel):
    """Strict structured output validated from external LLM JSON."""

    model_config = ConfigDict(extra="ignore")

    intent: Literal["reattempt", "address_update", "prepaid", "rto", "clarify"]
    day_offset: int | None = Field(default=None, ge=0, le=3)
    slot: Literal["morning", "afternoon", "evening"] | None = None
    rto_reason: str | None = None
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)


@dataclass(frozen=True)
class LlmFallbackResult:
    """Validated Gate 3 result along with token usage and INR cost."""

    extracted: ExtractedIntentSchema
    prompt_tokens: int
    output_tokens: int
    cost_inr: float


def calculate_gemini_cost_inr(prompt_tokens: int, output_tokens: int) -> float:
    """Calculate estimated INR cost for a Gemini Flash API call."""
    usd = (
        (prompt_tokens / 1_000_000.0) * _INPUT_USD_PER_M
        + (output_tokens / 1_000_000.0) * _OUTPUT_USD_PER_M
    )
    return round(usd * _USD_TO_INR, 6)


async def call_gemini_fallback(
    customer_text: str,
    *,
    language: str,
    reason_code: str | None,
    state: str,
    known_name: str | None = None,
    known_address: str | None = None,
    api_key_override: str | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> LlmFallbackResult | None:
    """Call Gemini generateContent on PII-safe text and validate JSON via Pydantic.

    Enforces a fail-closed privacy check before transmitting anything externally.
    Returns None immediately if GEMINI_API_KEY is missing, privacy check blocks,
    or the call fails. Never transmits phone numbers, customer names, AWBs,
    addresses, or raw conversation history.
    """
    settings = get_settings()
    api_key = (api_key_override if api_key_override is not None else settings.GEMINI_API_KEY).strip()
    if not api_key:
        return None

    allowed, block_reason = assess_external_ai_privacy(
        customer_text,
        customer_name=known_name,
        address_line1=known_address,
        state=state,
    )
    if not allowed:
        logger.info("External AI fallback blocked by privacy filter: %s", block_reason)
        return None

    model = (settings.GEMINI_MODEL or "gemini-2.5-flash").strip()
    scrubbed_message = scrub_text(customer_text)

    system_prompt = (
        "You extract delivery recovery intent from a customer chat message into strict JSON. "
        "Allowed intents: reattempt, address_update, prepaid, rto, clarify. "
        "Allowed slots: morning, afternoon, evening. day_offset: integer 0..3 or null. "
        "Never invent links or promise discounts/refunds. Return JSON only."
    )
    user_payload = json.dumps(
        {
            "language": language,
            "ndr_reason_code": reason_code or "UNKNOWN",
            "conversation_state": state,
            "scrubbed_message": scrubbed_message,
        },
        ensure_ascii=False,
    )

    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    body = {
        "system_instruction": {"parts": [{"text": system_prompt}]},
        "contents": [{"role": "user", "parts": [{"text": user_payload}]}],
        "generationConfig": {
            "temperature": 0.0,
            "responseMimeType": "application/json",
        },
    }

    try:
        async with httpx.AsyncClient(transport=transport, timeout=10.0) as client:
            response = await client.post(
                url,
                headers={"x-goog-api-key": api_key},
                json=body,
            )
        if response.status_code >= 400:
            logger.warning("Gemini fallback returned HTTP %s", response.status_code)
            return None

        raw_json = response.json()
        text_part = (
            raw_json.get("candidates", [{}])[0]
            .get("content", {})
            .get("parts", [{}])[0]
            .get("text", "")
        )
        extracted = ExtractedIntentSchema.model_validate_json(text_part)

        usage = raw_json.get("usageMetadata", {})
        prompt_tokens = int(usage.get("promptTokenCount", 120))
        output_tokens = int(usage.get("candidatesTokenCount", 40))
        cost_inr = calculate_gemini_cost_inr(prompt_tokens, output_tokens)
        return LlmFallbackResult(
            extracted=extracted,
            prompt_tokens=prompt_tokens,
            output_tokens=output_tokens,
            cost_inr=cost_inr,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("Gemini fallback failed gracefully: %s", type(exc).__name__)
        return None
