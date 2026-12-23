"""Controlled Stage B Real TMS Sandbox & Evaluator integration script (manual execution only).

SAFETY GUARANTEES:
- Makes AT MOST ONE POST /v1/sandbox/tenants and AT MOST ONE POST /v1/sandbox/ndr
  with ZERO automatic retries on timeout, error, or unclear response.
- Performs AT MOST ONE logical reattempt write via the in-process FastAPI evaluator
  endpoints (/api/eval/conversations -> 2 message turns) using synthetic data only.
- Disables Gemini (GEMINI_API_KEY=""), background scheduler (BACKGROUND_WORKER_ENABLED=false),
  and webhooks (TMS_WEBHOOK_ENABLED=false).
- Keeps tenant API key in memory + a chmod-600 temporary SQLite file deleted in finally
  (note: abrupt process kill/crash could leave the temp SQLite file on disk).
- Suppresses httpx/httpcore logs and never prints keys, Authorization headers,
  raw HTTP response bodies, or customer record values.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import re
import secrets
import shutil
import stat
import sys
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import select

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import app.api.eval_routes as eval_routes  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.database import (  # noqa: E402
    create_db_engine,
    get_db_session,
    get_session_factory,
    init_db,
)
from app.main import app  # noqa: E402
from app.models.idempotency import TmsIdempotencyRecord  # noqa: E402

OFFICIAL_SANDBOX_BASE_URL = "https://d2fx6o52qv8n2b.cloudfront.net"

# Worst-case HTTP request budget from current code paths:
# - Unauthenticated sandbox tenant create: 1 attempt (no retry)
# - Sandbox synthetic NDR create: 1 attempt (no retry)
# - Eval init (/api/eval/conversations): fetch_ndr_by_awb (up to 4) + optional get_shipment (up to 4) = 8
# - Eval turn 2 (/api/eval/conversations/{id}/messages): _execute_idempotent_write with max_attempts=4
#   => up to 4 POST /reattempt + up to 4*4=16 reconciliation GET /shipments/{awb} = 20
# - Post-write read-only schema inspect GET /v1/shipments/{awb} (1 attempt, no retry) = 1
# Total worst-case across all calls = 1 + 1 + 8 + 20 + 1 = 31 (1 unauthenticated + 30 tenant-key-scoped).
STAGE_B_WORST_CASE_MAX_HTTP_REQUESTS = 31


_SHIPMENT_PATH_RE = re.compile(r"^(/v1/shipments/)([^/]+)(/.*)?$")


def _sanitize_path(path: str, redacted_awbs: set[str] | None = None) -> str:
    """Replace shipment identifiers in URL paths with {awb} so AWBs never appear in telemetry."""
    sanitized = _SHIPMENT_PATH_RE.sub(r"\1{awb}\3", path)
    if redacted_awbs:
        for awb in redacted_awbs:
            if awb:
                sanitized = sanitized.replace(awb, "{awb}")
    return sanitized


def _stderr_print(message: str) -> None:
    print(message, file=sys.stderr)


@dataclass
class HttpTelemetry:
    """In-memory sanitized HTTP trace for evaluator/TMS calls."""

    total_requests: int = 0
    counts_by_method_path: dict[str, int] = field(default_factory=dict)
    reattempt_post_attempts: int = 0
    reattempt_idempotency_key_hashes: set[str] = field(default_factory=set)
    reattempt_post_timings: list[tuple[float, float, int | None]] = field(default_factory=list)
    redacted_awbs: set[str] = field(default_factory=set)


class _TelemetryAsyncTransport(httpx.AsyncBaseTransport):
    """Wraps a real or mock AsyncBaseTransport to capture sanitized counts, hashes, and timings."""

    def __init__(self, inner: httpx.AsyncBaseTransport, telemetry: HttpTelemetry) -> None:
        self._inner = inner
        self._telemetry = telemetry

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self._telemetry.total_requests += 1
        sanitized_path = _sanitize_path(request.url.path, self._telemetry.redacted_awbs)
        key = f"{request.method} {sanitized_path}"
        self._telemetry.counts_by_method_path[key] = (
            self._telemetry.counts_by_method_path.get(key, 0) + 1
        )

        is_reattempt_post = (
            request.method == "POST" and request.url.path.endswith("/reattempt")
        )
        if is_reattempt_post:
            self._telemetry.reattempt_post_attempts += 1
            raw_idem = request.headers.get("Idempotency-Key", "")
            if raw_idem:
                self._telemetry.reattempt_idempotency_key_hashes.add(
                    hashlib.sha256(raw_idem.encode("utf-8")).hexdigest()[:16]
                )

        t_start = time.perf_counter()
        status_code: int | None = None
        try:
            response = await self._inner.handle_async_request(request)
            status_code = response.status_code
            return response
        finally:
            t_end = time.perf_counter()
            if is_reattempt_post:
                self._telemetry.reattempt_post_timings.append((t_start, t_end, status_code))

    async def aclose(self) -> None:
        await self._inner.aclose()


def _suppress_http_logs() -> None:
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.CRITICAL)


def _next_non_sunday_ist_phrase() -> tuple[str, str]:
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date()
    for offset in (1, 2, 3):
        cand = today + timedelta(days=offset)
        if cand.weekday() != 6:
            return f"{cand.isoformat()} morning", cand.isoformat()
    return f"{today.isoformat()} morning", today.isoformat()


async def _single_post(
    *,
    base_url: str,
    path: str,
    json_body: dict[str, Any],
    headers: dict[str, str] | None,
    telemetry: HttpTelemetry,
    transport: httpx.AsyncBaseTransport | None,
    timeout_seconds: float = 10.0,
) -> tuple[dict[str, Any] | None, str]:
    """Perform strictly ONE HTTP POST with zero retries; stop safely on unclear/timeout."""
    inner = transport if transport is not None else httpx.AsyncHTTPTransport()
    wrapped = _TelemetryAsyncTransport(inner, telemetry)
    start = time.perf_counter()

    safe_path = _sanitize_path(path, telemetry.redacted_awbs)
    try:
        async with httpx.AsyncClient(
            base_url=base_url.strip().rstrip("/"),
            transport=wrapped,
            timeout=timeout_seconds,
            headers=headers,
        ) as client:
            resp = await client.post(path, json=json_body)
    except httpx.TimeoutException as exc:
        ms = round((time.perf_counter() - start) * 1000.0, 1)
        return None, f"UNKNOWN_STATUS: {safe_path} timed out after {ms}ms ({type(exc).__name__}). Do NOT retry."
    except httpx.TransportError as exc:
        ms = round((time.perf_counter() - start) * 1000.0, 1)
        return None, f"UNKNOWN_STATUS: {safe_path} transport error after {ms}ms ({type(exc).__name__}). Do NOT retry."

    ms = round((time.perf_counter() - start) * 1000.0, 1)
    if resp.status_code >= 400:
        return None, f"ERROR: POST {safe_path} returned HTTP {resp.status_code} ({ms}ms). Stopped without retry."

    try:
        parsed = resp.json()
    except Exception as exc:  # noqa: BLE001
        return None, f"UNKNOWN_STATUS: POST {safe_path} returned non-JSON on HTTP {resp.status_code} ({type(exc).__name__})."

    if not isinstance(parsed, dict):
        return None, f"UNKNOWN_STATUS: POST {safe_path} returned {type(parsed).__name__} on HTTP {resp.status_code}."

    return parsed, f"HTTP_{resp.status_code} ({ms}ms)"


async def _single_get_shipment_schema(
    *,
    base_url: str,
    awb: str,
    api_key: str,
    telemetry: HttpTelemetry,
    transport: httpx.AsyncBaseTransport | None,
    timeout_seconds: float = 10.0,
) -> tuple[dict[str, Any] | None, str]:
    """Perform a single read-only GET /v1/shipments/{awb} returning sanitized key/type shape only."""
    inner = transport if transport is not None else httpx.AsyncHTTPTransport()
    wrapped = _TelemetryAsyncTransport(inner, telemetry)
    try:
        async with httpx.AsyncClient(
            base_url=base_url.strip().rstrip("/"),
            transport=wrapped,
            timeout=timeout_seconds,
            headers={"Authorization": f"Bearer {api_key}"},
        ) as client:
            resp = await client.get(f"/v1/shipments/{awb}")
    except (httpx.TimeoutException, httpx.TransportError) as exc:
        return None, f"GET_SHIPMENT_ERROR ({type(exc).__name__})"

    if resp.status_code >= 400:
        return None, f"GET_SHIPMENT_HTTP_{resp.status_code}"

    try:
        data = resp.json()
    except Exception as exc:  # noqa: BLE001
        return None, f"GET_SHIPMENT_NON_JSON ({type(exc).__name__})"

    if not isinstance(data, dict):
        return None, f"GET_SHIPMENT_UNEXPECTED_TYPE ({type(data).__name__})"

    next_attempt_val = data.get("next_attempt")
    timeline_val = data.get("timeline")
    last_entry = timeline_val[-1] if isinstance(timeline_val, list) and timeline_val else None

    shape = {
        "top_keys": sorted(data.keys()),
        "status_type": type(data.get("status")).__name__,
        "next_attempt_type": type(next_attempt_val).__name__,
        "next_attempt_keys": (
            sorted(next_attempt_val.keys()) if isinstance(next_attempt_val, dict) else None
        ),
        "timeline_len": len(timeline_val) if isinstance(timeline_val, list) else None,
        "timeline_last_type": type(last_entry).__name__ if last_entry is not None else None,
        "timeline_last_keys": (
            sorted(last_entry.keys()) if isinstance(last_entry, dict) else None
        ),
        "timeline_last_value_types": (
            {str(k): type(v).__name__ for k, v in sorted(last_entry.items())}
            if isinstance(last_entry, dict)
            else None
        ),
    }
    return shape, f"HTTP_{resp.status_code}"


def _secure_sqlite_permissions(db_path: Path) -> None:
    """Restrict local temporary SQLite file permissions where supported by the OS."""
    if db_path.exists():
        try:
            os.chmod(db_path, stat.S_IRUSR | stat.S_IWUSR)
        except OSError:
            pass


def run_stage_b_flow(
    *,
    base_url: str = OFFICIAL_SANDBOX_BASE_URL,
    transport: httpx.AsyncBaseTransport | None = None,
    printer: Callable[[str], None] = print,
    err_printer: Callable[[str], None] | None = None,
    temp_root_for_test: Path | None = None,
) -> tuple[int, dict[str, Any]]:
    """Run controlled Stage B: 1 tenant, 1 synthetic NDR, actual /api/eval/* flow, 1 logical reattempt."""
    _suppress_http_logs()
    clean_base = base_url.strip().rstrip("/")
    err_out = err_printer if err_printer is not None else _stderr_print
    telemetry = HttpTelemetry()
    tmp_dir = Path(tempfile.mkdtemp(prefix="resqflow_stageb_", dir=temp_root_for_test))
    db_path = tmp_dir / "stage_b_ephemeral.sqlite"
    engine = None

    saved_env = {
        k: os.environ.get(k)
        for k in (
            "TMS_BASE_URL",
            "EVAL_ENABLED",
            "GEMINI_API_KEY",
            "BACKGROUND_WORKER_ENABLED",
            "TMS_WEBHOOK_ENABLED",
            "APP_SECRET_KEY",
        )
    }

    report: dict[str, Any] = {
        "worst_case_max_http_requests": STAGE_B_WORST_CASE_MAX_HTTP_REQUESTS,
        "temp_dir": str(tmp_dir),
        "cleanup_completed": False,
    }

    try:
        # Step 1: One non-retrying POST /v1/sandbox/tenants
        tenant_data, tenant_status = asyncio.run(
            _single_post(
                base_url=clean_base,
                path="/v1/sandbox/tenants",
                json_body={"name": "resqflow-stage-b-smoke"},
                headers=None,
                telemetry=telemetry,
                transport=transport,
            )
        )
        printer(f"[1] POST /v1/sandbox/tenants -> {tenant_status}")
        if tenant_data is None or not isinstance(tenant_data.get("api_key"), str) or not tenant_data["api_key"].strip():
            if tenant_data is not None:
                printer("UNKNOWN_STATUS: Tenant response missing usable api_key. Stopped without retry.")
            return 1, report

        api_key = tenant_data["api_key"].strip()
        key_hash = hashlib.sha256(api_key.encode("utf-8")).hexdigest()[:12]
        printer(f"    In-memory tenant_key_hash={key_hash} (key kept in RAM & ephemeral chmod-600 SQLite)")

        # Step 2: One non-retrying POST /v1/sandbox/ndr with purely synthetic data
        ndr_data, ndr_status = asyncio.run(
            _single_post(
                base_url=clean_base,
                path="/v1/sandbox/ndr",
                json_body={
                    "reason_code": "CUSTOMER_NOT_REACHABLE",
                    "language": "en",
                    "customer_name": "Synthetic Stage B",
                },
                headers={"Authorization": f"Bearer {api_key}"},
                telemetry=telemetry,
                transport=transport,
            )
        )
        printer(f"[2] POST /v1/sandbox/ndr -> {ndr_status}")
        if ndr_data is None or not isinstance(ndr_data.get("awb"), str) or not ndr_data["awb"].strip():
            if ndr_data is not None:
                printer("UNKNOWN_STATUS: Synthetic NDR response missing usable awb. Stopped without retry.")
            return 1, report
        synthetic_awb = ndr_data["awb"].strip()
        telemetry.redacted_awbs.add(synthetic_awb)

        # Configure isolated process env: Gemini, scheduler, and webhooks strictly DISABLED.
        os.environ["TMS_BASE_URL"] = clean_base
        os.environ["EVAL_ENABLED"] = "true"
        os.environ["GEMINI_API_KEY"] = ""
        os.environ["BACKGROUND_WORKER_ENABLED"] = "false"
        os.environ["TMS_WEBHOOK_ENABLED"] = "false"
        os.environ["APP_SECRET_KEY"] = secrets.token_urlsafe(32)
        get_settings.cache_clear()

        engine = create_db_engine(f"sqlite:///{db_path.as_posix()}")
        init_db(engine)
        _secure_sqlite_permissions(db_path)
        sf = get_session_factory(engine)

        def override_db():
            db = sf()
            try:
                yield db
            finally:
                db.close()

        app.dependency_overrides[get_db_session] = override_db
        inner_eval_transport = transport if transport is not None else httpx.AsyncHTTPTransport()
        eval_routes.set_eval_tms_transport(_TelemetryAsyncTransport(inner_eval_transport, telemetry))

        client = TestClient(app)

        # Step 3: POST /api/eval/conversations
        r_create = client.post(
            "/api/eval/conversations",
            json={"awb": synthetic_awb, "tms_api_key": api_key},
        )
        if r_create.status_code != 200:
            printer(f"[3] POST /api/eval/conversations -> HTTP_{r_create.status_code} FAIL")
            return 1, report
        create_body = r_create.json()
        assert set(create_body.keys()) == {"conversation_id", "messages"}
        assert isinstance(create_body["messages"], list) and len(create_body["messages"]) == 1
        assert set(create_body["messages"][0].keys()) == {"text"}
        cid = create_body["conversation_id"]
        printer(f"[3] POST /api/eval/conversations -> HTTP_200 | shape=VALID | msgs={len(create_body['messages'])}")

        # Step 4: Turn 1 (Gate 1 date+slot request -> awaiting_confirmation, 0 writes)
        phrase, _target_iso = _next_non_sunday_ist_phrase()
        r_t1 = client.post(f"/api/eval/conversations/{cid}/messages", json={"text": phrase})
        if r_t1.status_code != 200:
            printer(f"[4] Eval Turn 1 -> HTTP_{r_t1.status_code} FAIL")
            return 1, report
        t1_body = r_t1.json()
        assert set(t1_body.keys()) == {"messages"}
        printer(
            f"[4] Eval Turn 1 -> HTTP_200 | shape=VALID | reattempt_post_attempts={telemetry.reattempt_post_attempts}"
        )

        # Step 5: Turn 2 (Confirmation -> executes TMS reattempt write synchronously before returning)
        eval_t2_start = time.perf_counter()
        r_t2 = client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "Yes, correct"})
        eval_t2_end = time.perf_counter()
        if r_t2.status_code != 200:
            printer(f"[5] Eval Turn 2 -> HTTP_{r_t2.status_code} FAIL")
            return 1, report
        t2_body = r_t2.json()
        assert set(t2_body.keys()) == {"messages"}

        # Fresh SQLAlchemy session check immediately after Turn 2 returns (BEFORE post-write GET).
        db_fresh = sf()
        try:
            idem_rows = db_fresh.scalars(
                select(TmsIdempotencyRecord).where(TmsIdempotencyRecord.awb == synthetic_awb)
            ).all()
            db_snapshot = [
                {
                    "status": row.status,
                    "http_status": row.http_status,
                    "attempt_count": row.attempt_count,
                }
                for row in idem_rows
            ]
        finally:
            db_fresh.close()

        strict_ordering_proved = False
        if telemetry.reattempt_post_timings:
            first_post_start, _first_post_end, _ = telemetry.reattempt_post_timings[0]
            _last_post_start, last_post_end, _ = telemetry.reattempt_post_timings[-1]
            strict_ordering_proved = (
                eval_t2_start < first_post_start <= last_post_end < eval_t2_end
            )

        printer(
            f"[5] Eval Turn 2 -> HTTP_200 | shape=VALID | post_attempts={telemetry.reattempt_post_attempts} "
            f"| unique_idempotency_keys={len(telemetry.reattempt_idempotency_key_hashes)} "
            f"| sync_ordering_proved={strict_ordering_proved} | fresh_db={db_snapshot}"
        )

        # Step 6: Post-write read-only inspection of next_attempt & timeline keys/types
        ship_shape, get_status = asyncio.run(
            _single_get_shipment_schema(
                base_url=clean_base,
                awb=synthetic_awb,
                api_key=api_key,
                telemetry=telemetry,
                transport=transport,
            )
        )
        printer(f"[6] Post-write GET /v1/shipments/{{awb}} -> {get_status} | shape={ship_shape}")
        printer(
            f"[SUMMARY] total_http_requests={telemetry.total_requests} "
            f"(worst_case_limit={STAGE_B_WORST_CASE_MAX_HTTP_REQUESTS}) | counts={telemetry.counts_by_method_path}"
        )

        report.update(
            {
                "strict_ordering_proved": strict_ordering_proved,
                "reattempt_post_attempts": telemetry.reattempt_post_attempts,
                "unique_idempotency_keys": len(telemetry.reattempt_idempotency_key_hashes),
                "fresh_db_snapshot": db_snapshot,
                "post_write_shipment_shape": ship_shape,
                "total_http_requests": telemetry.total_requests,
                "counts_by_method_path": telemetry.counts_by_method_path,
            }
        )
        return 0, report
    except Exception as exc:  # noqa: BLE001
        report["error_type"] = type(exc).__name__
        err_out(f"[ERROR] Stage B aborted ({type(exc).__name__})")
        return 1, report
    finally:
        eval_routes._EVAL_TENANT_KEYS.clear()
        eval_routes.set_eval_tms_transport(None)
        app.dependency_overrides.clear()
        for k, prev in saved_env.items():
            if prev is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = prev
        get_settings.cache_clear()
        if engine is not None:
            engine.dispose()
        shutil.rmtree(tmp_dir, ignore_errors=True)
        report["cleanup_completed"] = not tmp_dir.exists()
        printer(f"[CLEANUP] temp_sqlite_removed={report['cleanup_completed']}")


def main() -> int:
    if len(sys.argv) > 1:
        print("Refusing CLI arguments. Run with no arguments.")
        return 2
    try:
        code, _ = run_stage_b_flow()
        return code
    except Exception as exc:  # noqa: BLE001
        _stderr_print(f"[ERROR] Stage B aborted ({type(exc).__name__})")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
