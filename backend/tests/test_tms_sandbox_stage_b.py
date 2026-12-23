"""Mocked unit tests for scripts/tms_sandbox_stage_b.py.

Never makes live network calls. Verifies:
- 1 attempt max (zero retries) on tenant and NDR creation timeouts / ambiguous responses.
- Exact worst-case HTTP request budget tracking and actual request counts.
- Idempotency-Key reuse across reattempt retries without printing any secret/key.
- Timestamp ordering (TMS POST finishes strictly before evaluator HTTP response returns)
  plus fresh-session DB check.
- Post-write next_attempt / timeline sanitized schema inspection without customer PII.
- Ephemeral SQLite file cleanup in finally.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.tms_sandbox_stage_b import (  # noqa: E402
    STAGE_B_WORST_CASE_MAX_HTTP_REQUESTS,
    run_stage_b_flow,
)


def _assert_clean_output(lines: list[str], secret_key: str, forbidden: list[str]) -> None:
    joined = "\n".join(lines)
    assert secret_key not in joined
    assert secret_key[-4:] not in joined
    assert "Authorization" not in joined
    assert "Bearer " not in joined
    assert "Idempotency-Key" not in joined
    for item in forbidden:
        assert item not in joined


def test_stage_b_happy_path_ordering_fresh_db_and_cleanup(tmp_path: Path) -> None:
    """Mocked full Stage B verifies evaluator contract, ordering, fresh DB, shape & cleanup."""
    secret_key = "tms_stageb_secret_KEY777"
    synth_awb = "SYNTH_STAGEB_AWB_001"
    outputs: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        if req.method == "POST" and req.url.path == "/v1/sandbox/tenants":
            return httpx.Response(201, json={"tenant_id": "sb-t-1", "api_key": secret_key})
        assert req.headers.get("Authorization") == f"Bearer {secret_key}"

        if req.method == "POST" and req.url.path == "/v1/sandbox/ndr":
            return httpx.Response(201, json={"awb": synth_awb, "ndr_id": "SYNTH_NDR_B1"})

        if req.method == "GET" and req.url.path == "/v1/ndr":
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "ndr_id": "SYNTH_NDR_B1",
                            "awb": synth_awb,
                            "reason_code": "CUSTOMER_NOT_REACHABLE",
                            "payment_mode": "COD",
                            "cod_amount": 500,
                            "customer": {
                                "name": "Synthetic Stage B",
                                "phone": "9876543210",
                                "preferred_language": "en",
                            },
                            "address": {
                                "line1": "10 Synth Lane",
                                "city": "Pune",
                                "pincode": "411001",
                            },
                        }
                    ],
                    "next_page": None,
                },
            )

        if req.method == "POST" and req.url.path == f"/v1/shipments/{synth_awb}/reattempt":
            return httpx.Response(200, json={"status": "reattempt_scheduled"})

        if req.method == "GET" and req.url.path == f"/v1/shipments/{synth_awb}":
            return httpx.Response(
                200,
                json={
                    "awb": synth_awb,
                    "status": "reattempt_scheduled",
                    "next_attempt": {"date": "2026-12-23", "slot": "morning"},
                    "timeline": [{"event": "reattempt_scheduled", "at": "2026-12-22T15:00:00Z"}],
                },
            )
        return httpx.Response(404)

    code, report = run_stage_b_flow(
        transport=httpx.MockTransport(handler),
        printer=outputs.append,
        temp_root_for_test=tmp_path,
    )
    assert code == 0
    assert report["worst_case_max_http_requests"] == STAGE_B_WORST_CASE_MAX_HTTP_REQUESTS
    assert report["total_http_requests"] == 5
    assert report["reattempt_post_attempts"] == 1
    assert report["unique_idempotency_keys"] == 1
    assert report["strict_ordering_proved"] is True
    assert report["fresh_db_snapshot"] == [
        {"status": "succeeded", "http_status": 200, "attempt_count": 1}
    ]
    assert report["post_write_shipment_shape"]["next_attempt_type"] == "dict"
    assert report["post_write_shipment_shape"]["next_attempt_keys"] == ["date", "slot"]
    assert report["post_write_shipment_shape"]["timeline_last_keys"] == ["at", "event"]
    assert report["counts_by_method_path"] == {
        "POST /v1/sandbox/tenants": 1,
        "POST /v1/sandbox/ndr": 1,
        "GET /v1/ndr": 1,
        "POST /v1/shipments/{awb}/reattempt": 1,
        "GET /v1/shipments/{awb}": 1,
    }
    assert synth_awb not in json.dumps(report)
    assert report["cleanup_completed"] is True
    assert not Path(report["temp_dir"]).exists()
    _assert_clean_output(
        outputs,
        secret_key,
        ["Synthetic Stage B", "9876543210", "10 Synth Lane", "reattempt_scheduled", "sb-t-1", synth_awb],
    )


def test_stage_b_reattempt_retry_reuses_same_idempotency_key_and_tracks_count(
    tmp_path: Path,
) -> None:
    """Transient HTTP 500 on first reattempt POST retries with identical Idempotency-Key."""
    secret_key = "tms_stageb_retry_KEY888"
    synth_awb = "SYNTH_STAGEB_RETRY_01"
    post_idem_headers: list[str] = []
    outputs: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        if req.method == "POST" and req.url.path == "/v1/sandbox/tenants":
            return httpx.Response(201, json={"api_key": secret_key})
        if req.method == "POST" and req.url.path == "/v1/sandbox/ndr":
            return httpx.Response(201, json={"awb": synth_awb})
        if req.method == "GET" and req.url.path == "/v1/ndr":
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "ndr_id": "NDR_RT_1",
                            "awb": synth_awb,
                            "reason_code": "CUSTOMER_NOT_REACHABLE",
                            "customer": {"name": "Synth", "phone": "9123456789", "preferred_language": "en"},
                            "address": {"line1": "1 Rd", "city": "Pune", "pincode": "411001"},
                        }
                    ],
                    "next_page": None,
                },
            )
        if req.method == "POST" and req.url.path == f"/v1/shipments/{synth_awb}/reattempt":
            post_idem_headers.append(req.headers.get("Idempotency-Key", ""))
            if len(post_idem_headers) == 1:
                return httpx.Response(500, json={"error": "transient"})
            return httpx.Response(200, json={"status": "reattempt_scheduled"})
        if req.method == "GET" and req.url.path == f"/v1/shipments/{synth_awb}":
            return httpx.Response(
                200,
                json={"awb": synth_awb, "status": "open", "next_attempt": None, "timeline": []},
            )
        return httpx.Response(404)

    code, report = run_stage_b_flow(
        transport=httpx.MockTransport(handler),
        printer=outputs.append,
        temp_root_for_test=tmp_path,
    )
    assert code == 0
    assert len(post_idem_headers) == 2
    assert post_idem_headers[0] and post_idem_headers[0] == post_idem_headers[1]
    assert report["reattempt_post_attempts"] == 2
    assert report["unique_idempotency_keys"] == 1
    assert report["strict_ordering_proved"] is True
    # 1 tenant + 1 ndr + 1 eval-get + 2 reattempt POSTs + 1 reconcile GET (on 500) + 1 final GET = 7
    assert report["total_http_requests"] == 7
    assert report["total_http_requests"] <= STAGE_B_WORST_CASE_MAX_HTTP_REQUESTS
    assert report["cleanup_completed"] is True
    _assert_clean_output(outputs, secret_key, post_idem_headers)


def test_stage_b_tenant_and_ndr_timeouts_do_not_retry_and_cleanup(tmp_path: Path) -> None:
    """Timeouts or ambiguous responses on tenant/NDR creation must stop after 1 attempt and clean up."""
    # Case 1: Tenant creation timeout (1 attempt only)
    calls_1 = 0
    out_1: list[str] = []

    def handler_tenant_timeout(req: httpx.Request) -> httpx.Response:
        nonlocal calls_1
        calls_1 += 1
        raise httpx.ReadTimeout("timeout tenant", request=req)

    c1, r1 = run_stage_b_flow(
        transport=httpx.MockTransport(handler_tenant_timeout),
        printer=out_1.append,
        temp_root_for_test=tmp_path,
    )
    assert c1 == 1
    assert calls_1 == 1
    assert r1["cleanup_completed"] is True
    assert any("UNKNOWN_STATUS" in line and "Do NOT retry" in line for line in out_1)

    # Case 2: Tenant succeeds, NDR creation returns ambiguous JSON missing awb (1 NDR attempt only)
    calls_2: list[str] = []
    out_2: list[str] = []
    secret_2 = "tms_stageb_secret_AMBIG99"

    def handler_ambig_ndr(req: httpx.Request) -> httpx.Response:
        calls_2.append(f"{req.method} {req.url.path}")
        if req.url.path == "/v1/sandbox/tenants":
            return httpx.Response(201, json={"api_key": secret_2})
        return httpx.Response(200, json={"unexpected": "missing_awb_RAW"})

    c2, r2 = run_stage_b_flow(
        transport=httpx.MockTransport(handler_ambig_ndr),
        printer=out_2.append,
        temp_root_for_test=tmp_path,
    )
    assert c2 == 1
    assert calls_2 == ["POST /v1/sandbox/tenants", "POST /v1/sandbox/ndr"]
    assert r2["cleanup_completed"] is True
    assert any("UNKNOWN_STATUS" in line for line in out_2)
    assert "missing_awb_RAW" not in "\n".join(out_2)
    assert secret_2 not in "\n".join(out_2)


def test_stage_b_sanitizes_awb_across_stdout_stderr_and_exception_paths(
    tmp_path: Path, capsys
) -> None:
    """Shipment path telemetry and exception paths must print {awb}, never the actual AWB."""
    secret_key = "tms_stageb_secret_CAP999"
    synth_awb = "SYNTH_STAGEB_SECRET_AWB_42"

    def happy_handler(req: httpx.Request) -> httpx.Response:
        if req.method == "POST" and req.url.path == "/v1/sandbox/tenants":
            return httpx.Response(201, json={"api_key": secret_key})
        if req.method == "POST" and req.url.path == "/v1/sandbox/ndr":
            return httpx.Response(201, json={"awb": synth_awb, "ndr_id": "NDR_CAP_1"})
        if req.method == "GET" and req.url.path == "/v1/ndr":
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "ndr_id": "NDR_CAP_1",
                            "awb": synth_awb,
                            "reason_code": "CUSTOMER_NOT_REACHABLE",
                            "customer": {"name": "Synth", "phone": "9876543210", "preferred_language": "en"},
                            "address": {"line1": "10 Synth", "city": "Pune", "pincode": "411001"},
                        }
                    ],
                    "next_page": None,
                },
            )
        if req.method == "POST" and req.url.path == f"/v1/shipments/{synth_awb}/reattempt":
            return httpx.Response(200, json={"status": "reattempt_scheduled"})
        if req.method == "GET" and req.url.path == f"/v1/shipments/{synth_awb}":
            return httpx.Response(
                200,
                json={
                    "awb": synth_awb,
                    "status": "reattempt_scheduled",
                    "next_attempt": {"date": "2026-12-23", "slot": "morning"},
                    "timeline": [],
                },
            )
        return httpx.Response(404)

    code_ok, report_ok = run_stage_b_flow(
        transport=httpx.MockTransport(happy_handler),
        temp_root_for_test=tmp_path,
    )
    cap_ok = capsys.readouterr()
    assert code_ok == 0
    assert synth_awb not in cap_ok.out
    assert synth_awb not in cap_ok.err
    assert secret_key not in cap_ok.out
    assert secret_key not in cap_ok.err
    assert "/v1/shipments/{awb}/reattempt" in cap_ok.out
    assert "/v1/shipments/{awb}" in cap_ok.out
    assert synth_awb not in json.dumps(report_ok)

    # Exception path: transport raises an exception containing both synth_awb and secret_key
    def exploding_handler(req: httpx.Request) -> httpx.Response:
        if req.method == "POST" and req.url.path == "/v1/sandbox/tenants":
            return httpx.Response(201, json={"api_key": secret_key})
        if req.method == "POST" and req.url.path == "/v1/sandbox/ndr":
            return httpx.Response(201, json={"awb": synth_awb, "ndr_id": "NDR_CAP_2"})
        if req.method == "GET" and req.url.path == "/v1/ndr":
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "ndr_id": "NDR_CAP_2",
                            "awb": synth_awb,
                            "reason_code": "CUSTOMER_NOT_REACHABLE",
                            "customer": {"name": "Synth", "phone": "9876543210", "preferred_language": "en"},
                            "address": {"line1": "10 Synth", "city": "Pune", "pincode": "411001"},
                        }
                    ],
                    "next_page": None,
                },
            )
        if req.method == "POST" and req.url.path == f"/v1/shipments/{synth_awb}/reattempt":
            raise RuntimeError(f"leaked /v1/shipments/{synth_awb}/reattempt key={secret_key}")
        return httpx.Response(404)

    code_err, report_err = run_stage_b_flow(
        transport=httpx.MockTransport(exploding_handler),
        temp_root_for_test=tmp_path,
    )
    cap_err = capsys.readouterr()
    assert code_err == 1
    assert report_err["cleanup_completed"] is True
    assert report_err["error_type"] == "RuntimeError"
    assert "Stage B aborted (RuntimeError)" in cap_err.err
    assert synth_awb not in cap_err.out
    assert synth_awb not in cap_err.err
    assert secret_key not in cap_err.out
    assert secret_key not in cap_err.err
    assert synth_awb not in json.dumps(report_err)
