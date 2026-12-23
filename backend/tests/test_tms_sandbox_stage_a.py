"""Mocked unit tests for scripts/tms_sandbox_stage_a.py.

Verifies:
- At most 1 POST /v1/sandbox/tenants (no automatic retries on timeout/errors/unclear responses).
- Default "No" pause before read-only checks.
- Explicit "y" runs read-only GET checks only (zero shipment POST/writes).
- Zero leakage of API keys, Authorization headers, raw HTTP responses, or customer PII.
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import httpx

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.tms_sandbox_stage_a import (  # noqa: E402
    OFFICIAL_SANDBOX_BASE_URL,
    run_stage_a_flow,
)


def _assert_sanitized(lines: list[str], secret_key: str, raw_customer_bits: list[str]) -> None:
    joined = "\n".join(lines)
    assert secret_key not in joined
    assert secret_key[-4:] not in joined
    assert "Authorization" not in joined
    assert "Bearer " not in joined
    for item in raw_customer_bits:
        assert item not in joined


def test_stage_a_success_default_no_skips_reads_and_leaks_nothing() -> None:
    """Default prompt answer 'No' creates 1 tenant, makes 0 GETs, and never prints key/body."""
    requests_seen: list[tuple[str, str]] = []
    secret_key = "tms_live_throwaway_secret_XYZ987"
    outputs: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        requests_seen.append((req.method, req.url.path))
        return httpx.Response(
            201,
            json={"tenant_id": "t-1", "name": "resqflow-stage-a-smoke", "api_key": secret_key},
        )

    code = asyncio.run(
        run_stage_a_flow(
            base_url=OFFICIAL_SANDBOX_BASE_URL,
            transport=httpx.MockTransport(handler),
            prompt_fn=lambda _q: "",  # Default -> No
            printer=outputs.append,
        )
    )
    assert code == 0
    assert requests_seen == [("POST", "/v1/sandbox/tenants")]
    assert any("CREATED:" in line for line in outputs)
    assert any("STOPPED_BY_DEFAULT" in line for line in outputs)
    _assert_sanitized(outputs, secret_key, ["t-1"])


def test_stage_a_success_explicit_yes_runs_readonly_checks_only() -> None:
    """Explicit 'y' sends 1 POST + read-only GETs only and prints zero customer PII or raw bodies."""
    requests_seen: list[tuple[str, str]] = []
    secret_key = "tms_live_throwaway_secret_ABC654"
    outputs: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        requests_seen.append((req.method, req.url.path))
        if req.method == "POST" and req.url.path == "/v1/sandbox/tenants":
            return httpx.Response(200, json={"tenant_id": "t-2", "api_key": secret_key})
        assert req.headers.get("Authorization") == f"Bearer {secret_key}"
        if req.method == "GET" and req.url.path == "/v1/ndr":
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "ndr_id": "NDR_SENSITIVE_1",
                            "awb": "AWB_STAGE_A_1",
                            "reason_code": "CUSTOMER_NOT_REACHABLE",
                            "payment_mode": "COD",
                            "cod_amount": 450,
                            "customer": {
                                "name": "Secret Customer Name",
                                "phone": "9876543210",
                                "preferred_language": "en",
                            },
                            "address": {
                                "line1": "Secret Street 99",
                                "city": "Pune",
                                "pincode": "411021",
                            },
                        }
                    ],
                    "next_page": None,
                },
            )
        if req.method == "GET" and req.url.path == "/v1/pincodes/411021":
            return httpx.Response(200, json={"pincode": "411021", "serviceable": True, "city": "Pune"})
        if req.method == "GET" and req.url.path == "/v1/shipments/AWB_STAGE_A_1":
            return httpx.Response(
                200,
                json={
                    "awb": "AWB_STAGE_A_1",
                    "status": "open",
                    "address": {"line1": "Secret Street 99", "landmark": "Hidden Mandir", "city": "Pune", "pincode": "411021"},
                    "timeline": [{"event": "ndr_created"}],
                },
            )
        return httpx.Response(404)

    code = asyncio.run(
        run_stage_a_flow(
            base_url=OFFICIAL_SANDBOX_BASE_URL,
            transport=httpx.MockTransport(handler),
            prompt_fn=lambda _q: "y",
            printer=outputs.append,
        )
    )
    assert code == 0
    assert requests_seen == [
        ("POST", "/v1/sandbox/tenants"),
        ("GET", "/v1/ndr"),
        ("GET", "/v1/pincodes/411021"),
        ("GET", "/v1/shipments/AWB_STAGE_A_1"),
    ]
    _assert_sanitized(
        outputs,
        secret_key,
        [
            "Secret Customer Name",
            "9876543210",
            "Secret Street 99",
            "Hidden Mandir",
            "AWB_STAGE_A_1",
            "NDR_SENSITIVE_1",
            "t-2",
        ],
    )


def test_stage_a_timeout_does_not_retry_and_reports_unknown() -> None:
    """Timeout on POST /v1/sandbox/tenants must stop after 1 request (0 retries)."""
    post_count = 0
    outputs: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        nonlocal post_count
        post_count += 1
        raise httpx.ReadTimeout("simulated timeout", request=req)

    code = asyncio.run(
        run_stage_a_flow(
            transport=httpx.MockTransport(handler),
            prompt_fn=lambda _q: "y",
            printer=outputs.append,
        )
    )
    assert code == 1
    assert post_count == 1
    assert any("UNKNOWN_STATUS" in line and "Do NOT retry" in line for line in outputs)


def test_stage_a_http_error_and_unclear_response_stop_safely() -> None:
    """HTTP error or missing/non-JSON api_key must stop after 1 request without leaking body."""
    # Case 1: HTTP 500 with sensitive raw body text
    post_calls_1 = 0
    out_1: list[str] = []

    def handler_500(_req: httpx.Request) -> httpx.Response:
        nonlocal post_calls_1
        post_calls_1 += 1
        return httpx.Response(500, text="INTERNAL_RAW_ERROR_DETAIL_SECRET")

    code_1 = asyncio.run(
        run_stage_a_flow(transport=httpx.MockTransport(handler_500), printer=out_1.append)
    )
    assert code_1 == 1
    assert post_calls_1 == 1
    assert any("HTTP 500" in line for line in out_1)
    assert "INTERNAL_RAW_ERROR_DETAIL_SECRET" not in "\n".join(out_1)

    # Case 2: 200 OK non-JSON unclear response
    post_calls_2 = 0
    out_2: list[str] = []

    def handler_bad_json(_req: httpx.Request) -> httpx.Response:
        nonlocal post_calls_2
        post_calls_2 += 1
        return httpx.Response(200, text="<html>unexpected gateway</html>")

    code_2 = asyncio.run(
        run_stage_a_flow(transport=httpx.MockTransport(handler_bad_json), printer=out_2.append)
    )
    assert code_2 == 1
    assert post_calls_2 == 1
    assert any("UNKNOWN_STATUS" in line for line in out_2)
    assert "<html>" not in "\n".join(out_2)

    # Case 3: 200 OK JSON missing api_key
    post_calls_3 = 0
    out_3: list[str] = []

    def handler_no_key(_req: httpx.Request) -> httpx.Response:
        nonlocal post_calls_3
        post_calls_3 += 1
        return httpx.Response(200, json={"tenant_id": "t-missing", "raw_blob": json.dumps({"x": 1})})

    code_3 = asyncio.run(
        run_stage_a_flow(transport=httpx.MockTransport(handler_no_key), printer=out_3.append)
    )
    assert code_3 == 1
    assert post_calls_3 == 1
    assert any("UNKNOWN_STATUS" in line for line in out_3)
    assert "t-missing" not in "\n".join(out_3)
