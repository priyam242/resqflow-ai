"""Controlled Stage A Real TMS Sandbox verification script (manual execution only).

SAFETY GUARANTEES:
- Makes AT MOST ONE POST /v1/sandbox/tenants request; NEVER retries on timeout/error.
- Holds the returned API key strictly in process memory; NEVER prints it, writes it
  to disk, passes it via CLI arguments, or includes it in logs or error messages.
- Suppresses httpx/httpcore logs so Authorization headers and URLs never appear.
- After tenant creation, pauses and asks separately before running read-only checks
  (default: No). Never creates shipments, bookings, opt-outs, or any other writes.
- Prints only sanitized operational status, key SHA-256 prefix, top-level schema keys,
  and aggregate counts (never customer data, raw response bodies, or HTTP headers).
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.schemas.tms import (  # noqa: E402
    NdrFeedResponse,
    PincodeServiceabilityResponse,
    validate_indian_pincode,
)

OFFICIAL_SANDBOX_BASE_URL = "https://d2fx6o52qv8n2b.cloudfront.net"


def _suppress_http_logs() -> None:
    """Silence HTTP transport loggers so Authorization headers and URLs cannot leak."""
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.CRITICAL)


def _key_fingerprint(api_key: str) -> str:
    """Return a non-reversible SHA-256 prefix for correlation without exposing the key."""
    return hashlib.sha256(api_key.encode("utf-8")).hexdigest()[:12]


async def create_single_throwaway_tenant(
    *,
    base_url: str = OFFICIAL_SANDBOX_BASE_URL,
    tenant_name: str = "resqflow-stage-a-smoke",
    timeout_seconds: float = 10.0,
    transport: httpx.AsyncBaseTransport | None = None,
) -> tuple[str | None, str]:
    """Send at most one POST /v1/sandbox/tenants with ZERO automatic retries.

    Returns (api_key_or_None, sanitized_status_message).
    """
    _suppress_http_logs()
    clean_base = base_url.strip().rstrip("/")
    start = time.perf_counter()

    try:
        async with httpx.AsyncClient(
            base_url=clean_base,
            transport=transport,
            timeout=timeout_seconds,
        ) as client:
            response = await client.post("/v1/sandbox/tenants", json={"name": tenant_name})
    except httpx.TimeoutException as exc:
        elapsed_ms = round((time.perf_counter() - start) * 1000.0, 1)
        return (
            None,
            f"UNKNOWN_STATUS: Tenant creation timed out after {elapsed_ms}ms ({type(exc).__name__}). Do NOT retry automatically.",
        )
    except httpx.TransportError as exc:
        elapsed_ms = round((time.perf_counter() - start) * 1000.0, 1)
        return (
            None,
            f"UNKNOWN_STATUS: Transport error after {elapsed_ms}ms ({type(exc).__name__}). Do NOT retry automatically.",
        )

    elapsed_ms = round((time.perf_counter() - start) * 1000.0, 1)
    if response.status_code >= 400:
        return (
            None,
            f"ERROR: POST /v1/sandbox/tenants returned HTTP {response.status_code} ({elapsed_ms}ms). Stopping without retry.",
        )

    try:
        data = response.json()
    except Exception as exc:  # noqa: BLE001
        return (
            None,
            f"UNKNOWN_STATUS: Unclear non-JSON response on HTTP {response.status_code} ({type(exc).__name__}). Stopping without retry.",
        )

    if not isinstance(data, dict):
        return (
            None,
            f"UNKNOWN_STATUS: Unexpected JSON type ({type(data).__name__}) on HTTP {response.status_code}. Stopping without retry.",
        )

    api_key = data.get("api_key")
    if not isinstance(api_key, str) or not api_key.strip():
        return (
            None,
            f"UNKNOWN_STATUS: HTTP {response.status_code} response lacked a usable api_key field. Stopping without retry.",
        )

    clean_key = api_key.strip()
    return (
        clean_key,
        f"CREATED: HTTP {response.status_code} ({elapsed_ms}ms) | tenant_key_hash={_key_fingerprint(clean_key)} | top_keys={sorted(data.keys())}",
    )


async def run_readonly_stage_a_checks(
    api_key: str,
    *,
    base_url: str = OFFICIAL_SANDBOX_BASE_URL,
    timeout_seconds: float = 10.0,
    transport: httpx.AsyncBaseTransport | None = None,
) -> tuple[bool, list[str]]:
    """Run strictly read-only Stage A GET checks using the in-memory API key."""
    _suppress_http_logs()
    clean_base = base_url.strip().rstrip("/")
    headers = {"Authorization": f"Bearer {api_key}"}
    lines: list[str] = []
    all_ok = True

    async with httpx.AsyncClient(
        base_url=clean_base,
        transport=transport,
        timeout=timeout_seconds,
        headers=headers,
    ) as client:
        # Check 1: GET /v1/ndr (read-only)
        sample_awb: str | None = None
        try:
            r_ndr = await client.get("/v1/ndr", params={"status": "open", "page": 1, "per_page": 10})
            if r_ndr.status_code >= 400:
                all_ok = False
                lines.append(f"[GET /v1/ndr] HTTP_{r_ndr.status_code}")
            else:
                body = r_ndr.json()
                feed = NdrFeedResponse.model_validate(body)
                records = feed.records()
                if records:
                    sample_awb = records[0].awb
                lines.append(
                    f"[GET /v1/ndr] OK HTTP_{r_ndr.status_code} | records={len(records)} | next_page_present={feed.next_page is not None} | top_keys={sorted(body.keys()) if isinstance(body, dict) else []}"
                )
        except Exception as exc:  # noqa: BLE001
            all_ok = False
            lines.append(f"[GET /v1/ndr] FAIL ({type(exc).__name__})")

        # Check 2: Local malformed 5-digit pincode rejection (0 HTTP calls)
        try:
            validate_indian_pincode("41102")
            all_ok = False
            lines.append("[LOCAL_PIN_41102] FAIL (unexpectedly accepted)")
        except ValueError:
            lines.append("[LOCAL_PIN_41102] OK rejected locally (0 HTTP requests)")

        # Check 3: GET /v1/pincodes/411021 (read-only)
        try:
            valid_pin = validate_indian_pincode("411021")
            r_pin = await client.get(f"/v1/pincodes/{valid_pin}")
            if r_pin.status_code >= 400:
                all_ok = False
                lines.append(f"[GET /v1/pincodes/411021] HTTP_{r_pin.status_code}")
            else:
                p_body = r_pin.json()
                p_model = PincodeServiceabilityResponse.model_validate(p_body)
                lines.append(
                    f"[GET /v1/pincodes/411021] OK HTTP_{r_pin.status_code} | serviceable={p_model.serviceable} | top_keys={sorted(p_body.keys()) if isinstance(p_body, dict) else []}"
                )
        except Exception as exc:  # noqa: BLE001
            all_ok = False
            lines.append(f"[GET /v1/pincodes/411021] FAIL ({type(exc).__name__})")

        # Check 4: Optional GET /v1/shipments/{awb} if an open sandbox AWB was returned (schema keys only, zero PII)
        if sample_awb:
            try:
                r_ship = await client.get(f"/v1/shipments/{sample_awb}")
                if r_ship.status_code >= 400:
                    all_ok = False
                    lines.append(f"[GET /v1/shipments/<awb>] HTTP_{r_ship.status_code}")
                else:
                    s_body = r_ship.json()
                    addr_obj = s_body.get("address") if isinstance(s_body, dict) else None
                    timeline_obj = s_body.get("timeline") if isinstance(s_body, dict) else None
                    addr_keys = sorted(addr_obj.keys()) if isinstance(addr_obj, dict) else []
                    timeline_count = len(timeline_obj) if isinstance(timeline_obj, list) else None
                    lines.append(
                        f"[GET /v1/shipments/<awb>] OK HTTP_{r_ship.status_code} | top_keys={sorted(s_body.keys()) if isinstance(s_body, dict) else []} | address_keys={addr_keys} | timeline_len={timeline_count}"
                    )
            except Exception as exc:  # noqa: BLE001
                all_ok = False
                lines.append(f"[GET /v1/shipments/<awb>] FAIL ({type(exc).__name__})")
        else:
            lines.append("[GET /v1/shipments/<awb>] SKIPPED (no open NDR AWB returned)")

    return all_ok, lines


async def run_stage_a_flow(
    *,
    base_url: str = OFFICIAL_SANDBOX_BASE_URL,
    transport: httpx.AsyncBaseTransport | None = None,
    prompt_fn: Callable[[str], str] = input,
    printer: Callable[[str], None] = print,
) -> int:
    """Create at most one throwaway tenant and ask separately before read-only checks."""
    printer(f"Stage A target: {base_url} (single POST /v1/sandbox/tenants, 0 auto-retries)")
    api_key, status_line = await create_single_throwaway_tenant(
        base_url=base_url,
        transport=transport,
    )
    printer(status_line)
    if api_key is None:
        return 1

    try:
        choice = prompt_fn("Run read-only Stage A GET checks with this in-memory key? [y/N]: ")
    except EOFError:
        choice = ""

    if choice.strip().lower() not in {"y", "yes"}:
        printer("STOPPED_BY_DEFAULT: Read-only checks skipped; in-memory key discarded.")
        return 0

    ok, lines = await run_readonly_stage_a_checks(
        api_key,
        base_url=base_url,
        transport=transport,
    )
    for line in lines:
        printer(line)
    return 0 if ok else 1


def main() -> int:
    if len(sys.argv) > 1:
        print("Refusing CLI arguments. Run with no arguments.")
        return 2
    return asyncio.run(run_stage_a_flow())


if __name__ == "__main__":
    raise SystemExit(main())
