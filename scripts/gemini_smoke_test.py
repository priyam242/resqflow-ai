"""Local interactive live smoke test for ResQFlow AI's real Gemini fallback.

SAFETY GUARANTEES:
- Prompts for GEMINI_API_KEY via hidden terminal input (getpass); never accepts CLI args.
- Holds the key only in memory for this single process; never saves it to disk.
- Uses ONLY the actual app.intelligence.llm_fallback.call_gemini_fallback function.
- Sends strictly <= 4 synthetic allowlisted non-PII cue payloads (zero TMS/DB calls).
- Suppresses httpx/httpcore logs so URLs and headers cannot appear in output.
- Stops immediately on auth (401/403) or quota (429) errors.
- Reports cost as UNKNOWN unless verified against current account billing/pricing.
"""

from __future__ import annotations

import asyncio
import getpass
import logging
import os
import re
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.config import get_settings  # noqa: E402
from app.intelligence.llm_fallback import (  # noqa: E402
    MIN_LLM_CONFIDENCE,
    call_gemini_fallback,
)
from app.safety.pii import build_allowlisted_llm_representation  # noqa: E402

# 4 strictly synthetic cases (no customer data, names, phones, addresses, or AWBs).
SYNTHETIC_CASES: tuple[tuple[str, str, str, str], ...] = (
    ("case_1_en", "en", "CUSTOMER_NOT_REACHABLE", "Dispatch after sunset works fine"),
    ("case_2_hi", "hi", "CUSTOMER_NOT_REACHABLE", "अभी बाहर हूँ, बाद में कोशिश करें"),
    ("case_3_hinglish_neg", "hinglish", "FUTURE_DELIVERY_REQUESTED", "Kal mat bhejna, baad mein try karo"),
    ("case_4_ta", "ta", "CUSTOMER_NOT_REACHABLE", "நேரமில்லை, பிறகு முயற்சி செய்யுங்கள்"),
)

_HTTP_STATUS_RE = re.compile(r"HTTP (\d{3})")


class _StatusCaptureHandler(logging.Handler):
    """Capture only sanitized HTTP status codes / exception class names from llm_fallback."""

    def __init__(self) -> None:
        super().__init__()
        self.last_status: int | None = None
        self.last_error_type: str | None = None

    def reset(self) -> None:
        self.last_status = None
        self.last_error_type = None

    def emit(self, record: logging.LogRecord) -> None:
        msg = record.getMessage()
        m = _HTTP_STATUS_RE.search(msg)
        if m:
            self.last_status = int(m.group(1))
        elif "failed gracefully:" in msg:
            self.last_error_type = msg.rsplit(":", 1)[-1].strip()


async def _run_smoke(api_key: str, model: str) -> int:
    # Suppress HTTP library logs so request URLs or headers never leak.
    for noisy in ("httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.CRITICAL)

    llm_logger = logging.getLogger("app.intelligence.llm_fallback")
    llm_logger.setLevel(logging.WARNING)
    capture = _StatusCaptureHandler()
    llm_logger.addHandler(capture)

    os.environ["GEMINI_MODEL"] = model
    get_settings.cache_clear()

    print(f"Starting ResQFlow AI Gemini smoke test (model={model}, max_requests=4)")
    print("Note: Synthetic allowlisted cue payloads only. No TMS/DB calls.")
    print("-" * 72)

    total_prompt = 0
    total_output = 0
    requests_sent = 0
    any_success = False

    try:
        for case_id, lang, reason_code, sample_text in SYNTHETIC_CASES:
            allowlisted, block_reason = build_allowlisted_llm_representation(
                sample_text,
                language=lang,
                reason_code=reason_code,
                state="awaiting_reply",
            )
            if allowlisted is None:
                print(f"[{case_id}] SKIPPED_LOCAL (reason={block_reason})")
                continue

            capture.reset()
            requests_sent += 1
            start = time.perf_counter()
            result = await call_gemini_fallback(
                sample_text,
                language=lang,
                reason_code=reason_code,
                state="awaiting_reply",
                allowlisted_override=allowlisted,
                api_key_override=api_key,
            )
            elapsed_ms = round((time.perf_counter() - start) * 1000.0, 1)

            if result is not None:
                any_success = True
                total_prompt += result.prompt_tokens
                total_output += result.output_tokens
                ext = result.extracted
                unsafe_polarity = allowlisted.has_negation or allowlisted.has_uncertainty
                orch_accepted = (
                    ext.intent != "clarify"
                    and ext.confidence >= MIN_LLM_CONFIDENCE
                    and not (unsafe_polarity and ext.intent != "rto")
                )
                print(
                    f"[{case_id}] OK | {elapsed_ms}ms | schema=VALID | "
                    f"orch_accepted={orch_accepted} | "
                    f"intent={ext.intent} day_offset={ext.day_offset} slot={ext.slot} "
                    f"conf={ext.confidence:.2f} | cues={list(allowlisted.cue_tags)}"
                )
            else:
                status = capture.last_status
                err = capture.last_error_type
                if status in {401, 403}:
                    print(f"[{case_id}] AUTH_ERROR (HTTP_{status}) | {elapsed_ms}ms | stopping.")
                    return 2
                if status == 429:
                    print(f"[{case_id}] QUOTA_OR_RATE_LIMIT (HTTP_429) | {elapsed_ms}ms | stopping.")
                    return 3
                if status in {400, 404}:
                    print(
                        f"[{case_id}] MODEL_UNAVAILABLE_OR_INVALID (HTTP_{status}) | {elapsed_ms}ms | "
                        "Check available model IDs in Google AI Studio and re-run with another model."
                    )
                    return 4
                category = f"HTTP_{status}" if status else (err or "VALIDATION_OR_UNKNOWN")
                print(f"[{case_id}] FAIL ({category}) | {elapsed_ms}ms | schema=INVALID_OR_NONE")

        print("-" * 72)
        print(
            f"Summary: requests_sent={requests_sent} | prompt_tokens={total_prompt} | "
            f"output_tokens={total_output} | cost=UNKNOWN (verify current account pricing)"
        )
        return 0 if any_success else 1
    finally:
        llm_logger.removeHandler(capture)
        os.environ.pop("GEMINI_MODEL", None)
        get_settings.cache_clear()


def main() -> int:
    if len(sys.argv) > 1:
        print("Refusing CLI arguments. Run with no args and enter key via hidden prompt.")
        return 2

    default_model = os.environ.get("GEMINI_MODEL", "").strip() or "gemini-2.5-flash"
    api_key = getpass.getpass("Enter GEMINI_API_KEY (hidden, kept in memory only): ").strip()
    if not api_key:
        print("No API key entered; aborted with 0 requests sent.")
        return 1

    model = input(f"Enter GEMINI_MODEL [{default_model}]: ").strip() or default_model
    return asyncio.run(_run_smoke(api_key, model))


if __name__ == "__main__":
    raise SystemExit(main())
