"""Gate 3: Strictly allowlisted external Gemini fallback with strict Pydantic validation."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field

from ..config import get_effective_gemini_model, get_settings
from ..safety.pii import (
    AllowlistedLlmPayload,
    build_allowlisted_llm_representation,
    get_safe_logger,
)

logger = get_safe_logger(__name__)

# Gemini Flash reference pricing (~$0.075/1M input, $0.30/1M output at ~INR 85/USD).
_USD_TO_INR = 85.0
_INPUT_USD_PER_M = 0.075
_OUTPUT_USD_PER_M = 0.30

MIN_LLM_CONFIDENCE = 0.70


class ExtractedIntentSchema(BaseModel):
    """Strict structured output validated from external LLM JSON (extra fields forbidden)."""

    model_config = ConfigDict(extra="forbid")

    intent: Literal["reattempt", "address_update", "prepaid", "rto", "clarify"]
    day_offset: int | None = Field(default=None, ge=0, le=3)
    slot: Literal["morning", "afternoon", "evening"] | None = None
    rto_reason: (
        Literal[
            "customer_requested_return",
            "refused_delivery",
            "not_ordered",
            "price_or_payment_issue",
            "other",
        ]
        | None
    ) = None
    confidence: float = Field(ge=0.0, le=1.0)


@dataclass(frozen=True)
class LlmFallbackResult:
    """Validated Gate 3 result along with token usage and INR cost."""

    extracted: ExtractedIntentSchema
    prompt_tokens: int
    output_tokens: int
    cost_inr: float
    allowlisted_payload: AllowlistedLlmPayload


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
    allowlisted_override: AllowlistedLlmPayload | None = None,
    api_key_override: str | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> LlmFallbackResult | None:
    """Call Gemini generateContent using ONLY a strictly allowlisted cue structure.

    Never transmits raw customer text, names, addresses, phone numbers,
    partial phone digits, AWBs, URLs, emails, or conversation history.
    Returns None immediately if GEMINI_API_KEY is missing, privacy check blocks,
    no safe allowlisted cues exist, or the call/validation fails.
    """
    settings = get_settings()
    api_key = (api_key_override if api_key_override is not None else settings.GEMINI_API_KEY).strip()
    if not api_key:
        return None

    if allowlisted_override is not None:
        safe_payload = allowlisted_override
    else:
        safe_payload, block_reason = build_allowlisted_llm_representation(
            customer_text,
            language=language,
            reason_code=reason_code,
            state=state,
            customer_name=known_name,
            address_line1=known_address,
        )
        if safe_payload is None:
            logger.info("External AI fallback skipped: %s", block_reason)
            return None

    model = get_effective_gemini_model(settings)

    system_prompt = (
        "You infer delivery recovery intent strictly from allowlisted non-PII cue tags. "
        "Return strict JSON with keys: intent, day_offset, slot, rto_reason, confidence. "
        "Allowed intents: reattempt, address_update, prepaid, rto, clarify. "
        "Allowed slots: morning, afternoon, evening, or null. day_offset: integer 0..3 or null. "
        "Allowed rto_reason: customer_requested_return, refused_delivery, not_ordered, "
        "price_or_payment_issue, other, or null. "
        "confidence: required float between 0.0 and 1.0 reflecting certainty. "
        "If has_negation or has_uncertainty is true, prefer clarify unless intent is clearly rto. "
        "Never invent links or promise discounts/refunds. Return JSON only."
    )
    user_payload = json.dumps(safe_payload.to_json_dict(), ensure_ascii=False)

    response_schema = {
        "type": "object",
        "properties": {
            "intent": {
                "type": "string",
                "enum": ["reattempt", "address_update", "prepaid", "rto", "clarify"],
            },
            "day_offset": {"type": "integer", "minimum": 0, "maximum": 3, "nullable": True},
            "slot": {
                "type": "string",
                "enum": ["morning", "afternoon", "evening"],
                "nullable": True,
            },
            "rto_reason": {
                "type": "string",
                "enum": [
                    "customer_requested_return",
                    "refused_delivery",
                    "not_ordered",
                    "price_or_payment_issue",
                    "other",
                ],
                "nullable": True,
            },
            "confidence": {"type": "number", "minimum": 0.0, "maximum": 1.0},
        },
        "required": ["intent", "confidence"],
    }

    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    body = {
        "system_instruction": {"parts": [{"text": system_prompt}]},
        "contents": [{"role": "user", "parts": [{"text": user_payload}]}],
        "generationConfig": {
            "temperature": 0.0,
            "responseMimeType": "application/json",
            "responseJsonSchema": response_schema,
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
            allowlisted_payload=safe_payload,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("Gemini fallback failed gracefully: %s", type(exc).__name__)
        return None
