"""Bulletproof async TMS client with rate limiting, retries, and idempotent write-backs."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import hashlib
import json
import random
import threading
import time
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

import httpx
from pydantic import ValidationError
from sqlalchemy import and_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models.shipment import Shipment, ShipmentTimelineEvent, utc_now
from ..models.idempotency import TmsIdempotencyRecord
from ..safety.pii import get_safe_logger, redact_dict
from ..services.telemetry import record_integration_event
from ..schemas.tms import (
    AddressUpdateRequest,
    NdrEventPayload,
    NdrFeedResponse,
    PaymentModeUpdateRequest,
    PincodeServiceabilityResponse,
    ReattemptRequest,
    RtoRequest,
    validate_indian_pincode,
)
from .rate_limiter import PerKeyRateLimiter

logger = get_safe_logger(__name__)

_TRANSIENT_STATUS_CODES = {500, 502, 503, 504}
_SHARED_RATE_LIMITER = PerKeyRateLimiter(max_requests=30, window_seconds=60.0)
_INFLIGHT_LOCKS_GUARD = threading.Lock()
_INFLIGHT_WRITE_LOCKS: dict[tuple[int, str], asyncio.Lock] = {}
_PINCODE_CACHE_TTL_SECONDS = 300.0
_PINCODE_CACHE_MAX_ENTRIES = 256
_PINCODE_CACHE: dict[tuple[str, str], tuple[float, PincodeServiceabilityResponse]] = {}


class TmsClientError(Exception):
    """Base error for TMS client failures."""


class TmsPermanentError(TmsClientError):
    """Raised on non-retryable 4xx TMS responses."""

    def __init__(self, status_code: int, detail: str = "") -> None:
        self.status_code = status_code
        super().__init__(f"TMS returned permanent HTTP {status_code}: {detail}")


class TmsTransientError(TmsClientError):
    """Raised when retries are exhausted on 429, 5xx, or network failures."""


class TmsTimeoutError(TmsTransientError):
    """Raised when TMS HTTP requests exhaust retries due to upstream timeouts."""


class PincodeNotServiceableError(TmsClientError):
    """Raised when a pincode fails format validation or TMS serviceability."""


def hash_api_key(api_key: str) -> str:
    """Return a short non-reversible SHA-256 prefix for tenant/rate-limit scoping."""
    if not api_key:
        return "local_default"
    return hashlib.sha256(api_key.encode("utf-8")).hexdigest()[:16]


def _payload_fingerprint(payload: dict[str, Any]) -> str:
    """Return deterministic SHA-256 fingerprint for an action payload."""
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def _parse_retry_after(raw_header: str | None) -> float:
    """Parse Retry-After seconds cleanly with a safe fallback."""
    if not raw_header:
        return 1.0
    try:
        return max(float(raw_header.strip()), 0.0)
    except ValueError:
        return 1.0


def _reconcile_reattempt(shipment: dict[str, Any], payload: dict[str, Any]) -> bool:
    """Check whether GET /v1/shipments/{awb} already reflects the scheduled reattempt."""
    target_date = str(payload.get("date") or "").strip()
    target_slot = str(payload.get("slot") or "").strip().lower()
    if not target_date or not target_slot:
        return False

    # Observed live sandbox shape: next_attempt: {"date": "YYYY-MM-DD", "slot": "morning|afternoon|evening"}.
    # If next_attempt is present and non-null, require an exact normalized match and never fall back
    # to timeline text matching on malformed or mismatching shapes.
    next_attempt = shipment.get("next_attempt")
    if next_attempt is not None:
        if not isinstance(next_attempt, dict):
            return False
        na_date = next_attempt.get("date")
        na_slot = next_attempt.get("slot")
        if not isinstance(na_date, str) or not isinstance(na_slot, str):
            return False
        return (
            bool(na_date.strip())
            and bool(na_slot.strip())
            and na_date.strip() == target_date
            and na_slot.strip().lower() == target_slot
        )

    ship_date = str(
        shipment.get("reattempt_date") or shipment.get("scheduled_date") or ""
    ).strip()
    ship_slot = str(
        shipment.get("slot") or shipment.get("reattempt_slot") or ""
    ).strip().lower()
    if ship_date and ship_slot and ship_date == target_date and ship_slot == target_slot:
        return True

    # A historical mention (including a failed attempt) is not a current booking.
    return False



def _norm_addr_part(val: Any) -> str:
    return " ".join(str(val or "").strip().lower().split())


def _reconcile_address(shipment: dict[str, Any], payload: dict[str, Any]) -> bool:
    """Check whether GET /v1/shipments/{awb} strictly reflects the full updated address."""
    addr = shipment.get("address")
    if not isinstance(addr, dict):
        return False

    req_pin = str(payload.get("pincode", "")).strip()
    req_city = _norm_addr_part(payload.get("city"))
    req_line1 = _norm_addr_part(payload.get("line1"))
    req_landmark = _norm_addr_part(payload.get("landmark"))

    if not req_pin or not req_city or not req_line1:
        return False

    if str(addr.get("pincode", "")).strip() != req_pin:
        return False
    if _norm_addr_part(addr.get("city")) != req_city:
        return False
    if _norm_addr_part(addr.get("line1")) != req_line1:
        return False
    if req_landmark and _norm_addr_part(addr.get("landmark")) != req_landmark:
        return False
    return True


def _reconcile_prepaid(shipment: dict[str, Any], _payload: dict[str, Any]) -> bool:
    """Check whether shipment payment_mode is already prepaid or prepaid-pending."""
    mode = str(shipment.get("payment_mode", "")).strip().lower()
    return mode in {"prepaid", "prepaid_pending", "payment_link_sent"}


def _reconcile_rto(shipment: dict[str, Any], _payload: dict[str, Any]) -> bool:
    """Check whether shipment status already reflects RTO."""
    status = str(shipment.get("status", "")).strip().lower()
    return "rto" in status


def _reconcile_opt_out(shipment: dict[str, Any], _payload: dict[str, Any]) -> bool:
    """Check whether shipment already reflects customer opt-out."""
    if shipment.get("opted_out") is True:
        return True
    status = str(shipment.get("status", "")).strip().lower()
    return "opt_out" in status or "opted_out" in status


class TmsClient:
    """Async TMS sandbox client with rate limiting, retries, and DB idempotency."""

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str | None = None,
        db: Session | None = None,
        rate_limiter: PerKeyRateLimiter | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Callable[[float], Awaitable[None]] | None = None,
        max_attempts: int = 4,
        base_backoff_seconds: float = 0.5,
    ) -> None:
        resolved_base = (base_url if base_url is not None else get_settings().TMS_BASE_URL).strip()
        self.base_url = resolved_base.rstrip("/")
        self.api_key = api_key
        self.key_hash = hash_api_key(api_key)
        self.db = db
        self.rate_limiter = rate_limiter or _SHARED_RATE_LIMITER
        self._transport = transport
        self._sleep = sleep or asyncio.sleep
        self.max_attempts = max_attempts
        self.base_backoff_seconds = base_backoff_seconds

    def _ensure_configured(self) -> None:
        if not self.base_url:
            raise ValueError("TMS_BASE_URL must be configured before calling TMS.")
        if not self.api_key:
            raise ValueError("TMS API key is required before calling protected endpoints.")

    def _build_http_client(self) -> httpx.AsyncClient:
        self._ensure_configured()
        return httpx.AsyncClient(
            base_url=self.base_url,
            transport=self._transport,
            timeout=10.0,
            headers={"Authorization": f"Bearer {self.api_key}"},
        )

    async def _request_once(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        extra_headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        await self.rate_limiter.acquire(self.key_hash)
        async with self._build_http_client() as client:
            return await client.request(
                method,
                path,
                params=params,
                json=json_body,
                headers=extra_headers,
            )

    def _backoff_with_jitter(self, attempt: int) -> float:
        base = self.base_backoff_seconds * (2**attempt)
        if self._sleep is asyncio.sleep and base > 0:
            return base * random.uniform(0.85, 1.15)
        return base

    async def _request_with_retry(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        extra_headers: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        last_error: Exception | None = None
        retries_used = 0
        t0 = time.perf_counter()
        is_read = method.upper() == "GET"
        for attempt in range(self.max_attempts):
            try:
                response = await self._request_once(
                    method,
                    path,
                    params=params,
                    json_body=json_body,
                    extra_headers=extra_headers,
                )
            except httpx.TimeoutException as exc:
                last_error = exc
                logger.warning("TMS timeout on %s %s (attempt %s)", method, path, attempt + 1)
                if attempt + 1 >= self.max_attempts:
                    if is_read:
                        record_integration_event(
                            self.db,
                            subsystem="tms_read",
                            status="failed",
                            duration_ms=(time.perf_counter() - t0) * 1000.0,
                            error_category="TmsTimeoutError",
                            retry_increment=retries_used,
                        )
                    raise TmsTimeoutError(f"TMS request timed out after {self.max_attempts} attempts") from exc
                retries_used += 1
                await self._sleep(self._backoff_with_jitter(attempt))
                continue
            except httpx.TransportError as exc:
                last_error = exc
                logger.warning("TMS transport error on %s %s (attempt %s)", method, path, attempt + 1)
                if attempt + 1 >= self.max_attempts:
                    if is_read:
                        record_integration_event(
                            self.db,
                            subsystem="tms_read",
                            status="failed",
                            duration_ms=(time.perf_counter() - t0) * 1000.0,
                            error_category=type(exc).__name__,
                            retry_increment=retries_used,
                        )
                    raise TmsTransientError(f"Transport failure after {self.max_attempts} attempts") from exc
                retries_used += 1
                await self._sleep(self._backoff_with_jitter(attempt))
                continue

            if response.status_code == 429:
                wait_seconds = _parse_retry_after(response.headers.get("Retry-After"))
                logger.warning("TMS rate limit 429 on %s %s; waiting %.2fs", method, path, wait_seconds)
                if attempt + 1 >= self.max_attempts:
                    if is_read:
                        record_integration_event(
                            self.db,
                            subsystem="tms_read",
                            status="rate_limited",
                            duration_ms=(time.perf_counter() - t0) * 1000.0,
                            error_category="http_429",
                            rate_limited=True,
                            retry_increment=retries_used,
                        )
                    raise TmsTransientError("TMS rate limit 429 persisted after retries.")
                retries_used += 1
                await self._sleep(wait_seconds)
                continue

            if response.status_code in _TRANSIENT_STATUS_CODES:
                logger.warning("TMS transient HTTP %s on %s %s", response.status_code, method, path)
                if attempt + 1 >= self.max_attempts:
                    if is_read:
                        record_integration_event(
                            self.db,
                            subsystem="tms_read",
                            status="failed",
                            duration_ms=(time.perf_counter() - t0) * 1000.0,
                            error_category=f"http_{response.status_code}",
                            retry_increment=retries_used,
                        )
                    raise TmsTransientError(
                        f"TMS returned HTTP {response.status_code} after retries."
                    )
                retries_used += 1
                await self._sleep(self._backoff_with_jitter(attempt))
                continue

            if 400 <= response.status_code < 500:
                if is_read:
                    record_integration_event(
                        self.db,
                        subsystem="tms_read",
                        status="failed",
                        duration_ms=(time.perf_counter() - t0) * 1000.0,
                        error_category=f"http_{response.status_code}",
                        retry_increment=retries_used,
                    )
                raise TmsPermanentError(response.status_code, response.text[:200])

            if is_read:
                record_integration_event(
                    self.db,
                    subsystem="tms_read",
                    status="healthy",
                    duration_ms=(time.perf_counter() - t0) * 1000.0,
                    retry_increment=retries_used,
                )
            return response.json() if response.content else {}

        raise TmsTransientError(f"Request failed: {last_error}")

    async def fetch_ndr_page(
        self, *, status: str = "open", page: int = 1, per_page: int = 50
    ) -> NdrFeedResponse:
        """Fetch one page from GET /v1/ndr."""
        data = await self._request_with_retry(
            "GET",
            "/v1/ndr",
            params={"status": status, "page": page, "per_page": per_page},
        )
        return NdrFeedResponse.model_validate(data)

    async def fetch_all_open_ndrs(
        self, *, per_page: int = 50, max_pages: int = 200
    ) -> list[NdrEventPayload]:
        """Follow next_page pagination until next_page is null/empty."""
        collected: list[NdrEventPayload] = []
        current_page: int | str = 1

        for _ in range(max_pages):
            page_num = int(current_page)
            feed = await self.fetch_ndr_page(status="open", page=page_num, per_page=per_page)
            collected.extend(feed.records())
            if feed.next_page is None or feed.next_page == "":
                break
            current_page = feed.next_page

        return collected

    async def fetch_ndr_by_awb(self, awb: str) -> list[NdrEventPayload]:
        """Lookup NDR events for a single AWB via GET /v1/ndr?awb=..."""
        data = await self._request_with_retry("GET", "/v1/ndr", params={"awb": awb})
        if isinstance(data, dict) and "awb" in data and not any(
            k in data for k in ("items", "events", "ndrs", "data", "results")
        ):
            return [NdrEventPayload.model_validate(data)]
        return NdrFeedResponse.model_validate(data).records()

    async def get_shipment(self, awb: str) -> dict[str, Any]:
        """Fetch live shipment status and timeline from GET /v1/shipments/{awb}."""
        return await self._request_with_retry("GET", f"/v1/shipments/{awb}")

    async def check_pincode(self, pincode: str) -> PincodeServiceabilityResponse:
        """Validate 6-digit pincode locally first, then query GET /v1/pincodes/{pincode}."""
        try:
            valid_pin = validate_indian_pincode(pincode)
        except ValueError as exc:
            raise PincodeNotServiceableError(str(exc)) from exc

        cache_key = (self.base_url, valid_pin)
        if self._transport is None:
            cached = _PINCODE_CACHE.get(cache_key)
            if cached is not None and (time.monotonic() - cached[0]) < _PINCODE_CACHE_TTL_SECONDS:
                return cached[1]

        data = await self._request_with_retry("GET", f"/v1/pincodes/{valid_pin}")
        try:
            parsed = PincodeServiceabilityResponse.model_validate(data)
        except ValidationError as exc:
            raise TmsClientError("Invalid pincode serviceability response from TMS.") from exc

        if self._transport is None:
            if len(_PINCODE_CACHE) >= _PINCODE_CACHE_MAX_ENTRIES:
                _PINCODE_CACHE.clear()
            _PINCODE_CACHE[cache_key] = (time.monotonic(), parsed)
        return parsed

    def _append_timeline(
        self,
        awb: str,
        event_type: str,
        actor: str,
        summary: str,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        if self.db is None:
            return
        shipment = self.db.scalar(
            select(Shipment).where(
                and_(Shipment.tms_api_key_hash == self.key_hash, Shipment.awb == awb)
            )
        )
        if shipment is None:
            return
        self.db.add(
            ShipmentTimelineEvent(
                shipment_id=shipment.id,
                awb=awb,
                event_type=event_type,
                actor=actor,
                summary=summary,
                metadata_json=redact_dict(metadata) if metadata else None,
            )
        )
        self.db.commit()

    async def _try_reconcile_shipment(
        self,
        awb: str,
        payload: dict[str, Any],
        reconcile_fn: Callable[[dict[str, Any], dict[str, Any]], bool],
        *, require_read: bool = False,
    ) -> dict[str, Any] | None:
        """Inspect GET /v1/shipments/{awb} to detect succeeded writes whose response dropped."""
        t0 = time.perf_counter()
        try:
            shipment_data = await self.get_shipment(awb)
            if not isinstance(shipment_data, dict) or not shipment_data or shipment_data.get("awb", awb) != awb:
                raise TmsTransientError("Invalid shipment read-back.")
        except TmsClientError as exc:
            record_integration_event(
                self.db,
                subsystem="tms_reconcile",
                status="failed",
                duration_ms=(time.perf_counter() - t0) * 1000.0,
                error_category=type(exc).__name__,
            )
            if require_read:
                raise TmsTransientError("Shipment check unavailable. Retry held.") from exc
            return None

        if reconcile_fn(shipment_data, payload):
            record_integration_event(
                self.db,
                subsystem="tms_reconcile",
                status="healthy",
                duration_ms=(time.perf_counter() - t0) * 1000.0,
            )
            return shipment_data
        return None

    async def _get_logical_lock(self, logical_key: str) -> asyncio.Lock:
        loop_id = id(asyncio.get_running_loop())
        cache_key = (loop_id, logical_key)
        with _INFLIGHT_LOCKS_GUARD:
            lock = _INFLIGHT_WRITE_LOCKS.get(cache_key)
            if lock is None:
                lock = asyncio.Lock()
                _INFLIGHT_WRITE_LOCKS[cache_key] = lock
            return lock

    def _select_idempotency_record(self, logical_key: str) -> TmsIdempotencyRecord | None:
        assert self.db is not None
        stmt = select(TmsIdempotencyRecord).where(
            TmsIdempotencyRecord.logical_action_key == logical_key
        )
        bind = self.db.get_bind()
        if bind is not None and bind.dialect.name == "postgresql":
            stmt = stmt.with_for_update()
        return self.db.scalar(stmt)

    async def _execute_idempotent_write(
        self,
        *,
        awb: str,
        action_type: str,
        endpoint: str,
        payload: dict[str, Any],
        reconcile_fn: Callable[[dict[str, Any], dict[str, Any]], bool],
        proposal_version: int = 0,
    ) -> dict[str, Any]:
        """Execute a POST write-back with persisted Idempotency-Key, lease recovery & reconciliation."""
        if self.db is None:
            raise ValueError("Database session is required for idempotent TMS writes.")

        prefix = f"{self.key_hash}:{awb}:{action_type}:"
        logical_key = prefix + _payload_fingerprint(payload)
        if action_type == "reattempt":
            # Operator chat text changes between attempts. Use one stable identity
            # per slot, including across workers. Preserve pre-upgrade keys.
            target = {k: payload[k] for k in ("date", "slot")}
            legacy = self.db.scalars(select(TmsIdempotencyRecord).where(
                TmsIdempotencyRecord.awb == awb,
                TmsIdempotencyRecord.action_type == action_type,
                TmsIdempotencyRecord.logical_action_key.startswith(prefix, autoescape=True),
            )).all()
            matches = [row for row in legacy if row.logical_action_key == logical_key or
                       all((row.request_payload_json or {}).get(k) == v for k, v in target.items())]
            if len(matches) > 1:
                raise TmsTransientError("Multiple records for this slot. Verify the TMS before retrying.")
            logical_key = matches[0].logical_action_key if matches else prefix + _payload_fingerprint(target)
            if not matches:
                # Persist and send identical masked notes so replay never requires raw PII.
                payload = {**payload, "note": redact_dict(payload.get("note", ""))}
        write_lock = await self._get_logical_lock(logical_key)
        lease_owner = f"worker-{uuid.uuid4().hex[:8]}"

        async with write_lock:
            record = self._select_idempotency_record(logical_key)
            now_utc = utc_now()
            was_unknown_outcome = False
            is_existing_record = record is not None
            if record is None:
                candidate = TmsIdempotencyRecord(
                    logical_action_key=logical_key,
                    idempotency_key=str(uuid.uuid4()),
                    awb=awb,
                    action_type=action_type,
                    endpoint=endpoint,
                    request_payload_json=redact_dict(payload),
                    status="pending",
                    execution_state="CLAIMED",
                    lease_owner=lease_owner,
                    lease_expires_at=now_utc + timedelta(seconds=45),
                    proposal_version=proposal_version,
                    attempt_count=0,
                )
                try:
                    with self.db.begin_nested():
                        self.db.add(candidate)
                        self.db.flush()
                    record = candidate
                    self.db.commit()
                except IntegrityError:
                    # begin_nested() already rolled back the SAVEPOINT; preserve outer caller session work.
                    record = self._select_idempotency_record(logical_key)
                    if record is None:
                        raise
                    is_existing_record = True
            if is_existing_record:
                if record.status in {"succeeded", "reconciled"} or record.execution_state == "SUCCEEDED":
                    record.execution_state = "SUCCEEDED"
                    return record.response_json or {"status": record.status, "awb": awb}
                if record.status == "failed_permanent" or record.execution_state == "PERMANENT_FAILURE":
                    record.execution_state = "PERMANENT_FAILURE"
                    raise TmsPermanentError(
                        record.http_status or 400,
                        f"Prior permanent TMS failure for {action_type} ({awb}) is not retryable.",
                    )
                if action_type == "reattempt" and record.request_payload_json:
                    # Never reuse a provider key with a different request body.
                    original = record.request_payload_json
                    if logical_key != prefix + _payload_fingerprint(original) and logical_key != prefix + _payload_fingerprint(target):
                        raise TmsTransientError("Original request unavailable. Verify the TMS before retrying.")
                    payload = original
                lease_exp = record.lease_expires_at
                if lease_exp is not None and lease_exp.tzinfo is None:
                    lease_exp = lease_exp.replace(tzinfo=timezone.utc)
                if (
                    record.execution_state in {"CLAIMED", "EXECUTING", "RECONCILING"}
                    and lease_exp is not None
                    and lease_exp > now_utc
                    and record.lease_owner != lease_owner
                ):
                    raise TmsTransientError(f"TMS write {action_type} lease held by another worker.")
                was_unknown_outcome = record.execution_state == "UNKNOWN_OUTCOME"
                record.execution_state = "CLAIMED"
                record.lease_owner = lease_owner
                record.lease_expires_at = now_utc + timedelta(seconds=45)
                self.db.commit()

            # If a prior attempt crashed, timed out, or ended UNKNOWN_OUTCOME (attempt_count > 0),
            # reconcile with TMS BEFORE any re-POST.
            if record.attempt_count > 0 or was_unknown_outcome:
                record.execution_state = "RECONCILING"
                self.db.commit()
                try:
                    reconciled = await self._try_reconcile_shipment(
                        awb, payload, reconcile_fn, require_read=action_type == "reattempt"
                    )
                except TmsTransientError:
                    record.execution_state = "UNKNOWN_OUTCOME" if was_unknown_outcome else "RETRYABLE_FAILURE"
                    record.lease_expires_at = None
                    self.db.commit()
                    raise
                if reconciled is not None:
                    record.status = "reconciled"
                    record.execution_state = "SUCCEEDED"
                    record.lease_expires_at = None
                    record.response_json = {
                        "reconciled": True,
                        "awb": awb,
                        "shipment": redact_dict(reconciled),
                    }
                    self.db.commit()
                    self._append_timeline(
                        awb,
                        f"{action_type}_reconciled",
                        "tms_reconciler",
                        f"Reconciled prior pending {action_type} via GET /v1/shipments/{awb}.",
                        {"idempotency_key": record.idempotency_key},
                    )
                    return record.response_json
                if was_unknown_outcome:
                    record.execution_state = "UNKNOWN_OUTCOME"
                    record.lease_expires_at = None
                    self.db.commit()
                    raise TmsTransientError(
                        f"Prior {action_type} write has uncertain outcome; held for manual reconciliation."
                    )

            headers = {"Idempotency-Key": record.idempotency_key}
            last_error: Exception | None = None
            write_t0 = time.perf_counter()
            write_retries = 0

            for attempt in range(self.max_attempts):
                record.attempt_count += 1
                record.execution_state = "EXECUTING"
                record.lease_expires_at = utc_now() + timedelta(seconds=45)
                self.db.commit()

                try:
                    response = await self._request_once(
                        "POST", endpoint, json_body=payload, extra_headers=headers
                    )
                except (httpx.TimeoutException, httpx.TransportError) as exc:
                    last_error = exc
                    logger.warning(
                        "Lost/timed-out TMS write for %s (%s); checking reconciliation.",
                        awb,
                        action_type,
                    )
                    record.execution_state = "RECONCILING"
                    self.db.commit()
                    reconciled = await self._try_reconcile_shipment(awb, payload, reconcile_fn)
                    if reconciled is not None:
                        record.status = "reconciled"
                        record.execution_state = "SUCCEEDED"
                        record.lease_expires_at = None
                        record.response_json = {"reconciled": True, "awb": awb, "shipment": redact_dict(reconciled)}
                        record_integration_event(
                            self.db,
                            subsystem="tms_write",
                            status="healthy",
                            duration_ms=(time.perf_counter() - write_t0) * 1000.0,
                            retry_increment=write_retries,
                            details={"last_action_type": action_type, "reconciled": True},
                        )
                        self.db.commit()
                        self._append_timeline(
                            awb,
                            f"{action_type}_reconciled",
                            "tms_reconciler",
                            f"Reconciled {action_type} via GET /v1/shipments/{awb} after lost HTTP response.",
                            {"idempotency_key": record.idempotency_key},
                        )
                        return record.response_json

                    if attempt + 1 >= self.max_attempts:
                        record.execution_state = "UNKNOWN_OUTCOME"
                        record.lease_expires_at = None
                        record_integration_event(
                            self.db,
                            subsystem="tms_write",
                            status="failed",
                            duration_ms=(time.perf_counter() - write_t0) * 1000.0,
                            error_category="TmsTimeoutError" if isinstance(exc, httpx.TimeoutException) else type(exc).__name__,
                            retry_increment=write_retries,
                            details={"last_action_type": action_type},
                            commit=True,
                        )
                        if isinstance(exc, httpx.TimeoutException):
                            raise TmsTimeoutError(
                                f"TMS write {action_type} timed out after {self.max_attempts} attempts."
                            ) from exc
                        raise TmsTransientError(
                            f"TMS write {action_type} failed after {self.max_attempts} attempts."
                        ) from exc
                    record.execution_state = "RETRYABLE_FAILURE"
                    self.db.commit()
                    write_retries += 1
                    await self._sleep(self.base_backoff_seconds * (2**attempt))
                    continue

                if response.status_code == 429:
                    wait_seconds = _parse_retry_after(response.headers.get("Retry-After"))
                    record.http_status = response.status_code
                    if attempt + 1 >= self.max_attempts:
                        record.execution_state = "RETRYABLE_FAILURE"
                        record.lease_expires_at = None
                        record_integration_event(
                            self.db,
                            subsystem="tms_write",
                            status="rate_limited",
                            duration_ms=(time.perf_counter() - write_t0) * 1000.0,
                            error_category="http_429",
                            rate_limited=True,
                            retry_increment=write_retries,
                            details={"last_action_type": action_type},
                            commit=True,
                        )
                        raise TmsTransientError("TMS write rate limited (429) after retries.")
                    record.execution_state = "RETRYABLE_FAILURE"
                    self.db.commit()
                    write_retries += 1
                    await self._sleep(wait_seconds)
                    continue

                if response.status_code in _TRANSIENT_STATUS_CODES:
                    record.execution_state = "RECONCILING"
                    self.db.commit()
                    reconciled = await self._try_reconcile_shipment(awb, payload, reconcile_fn)
                    if reconciled is not None:
                        record.status = "reconciled"
                        record.execution_state = "SUCCEEDED"
                        record.lease_expires_at = None
                        record.http_status = response.status_code
                        record.response_json = {"reconciled": True, "awb": awb, "shipment": redact_dict(reconciled)}
                        record_integration_event(
                            self.db,
                            subsystem="tms_write",
                            status="healthy",
                            duration_ms=(time.perf_counter() - write_t0) * 1000.0,
                            retry_increment=write_retries,
                            details={"last_action_type": action_type, "reconciled": True},
                        )
                        self.db.commit()
                        self._append_timeline(
                            awb,
                            f"{action_type}_reconciled",
                            "tms_reconciler",
                            f"Reconciled {action_type} after HTTP {response.status_code}.",
                            {"idempotency_key": record.idempotency_key},
                        )
                        return record.response_json

                    if attempt + 1 >= self.max_attempts:
                        record.execution_state = "RETRYABLE_FAILURE"
                        record.lease_expires_at = None
                        record.http_status = response.status_code
                        record_integration_event(
                            self.db,
                            subsystem="tms_write",
                            status="failed",
                            duration_ms=(time.perf_counter() - write_t0) * 1000.0,
                            error_category=f"http_{response.status_code}",
                            retry_increment=write_retries,
                            details={"last_action_type": action_type},
                            commit=True,
                        )
                        raise TmsTransientError(
                            f"TMS write {action_type} returned HTTP {response.status_code} after retries."
                        )
                    record.execution_state = "RETRYABLE_FAILURE"
                    self.db.commit()
                    write_retries += 1
                    await self._sleep(self.base_backoff_seconds * (2**attempt))
                    continue

                if 400 <= response.status_code < 500:
                    record.status = "failed_permanent"
                    record.execution_state = "PERMANENT_FAILURE"
                    record.lease_expires_at = None
                    record.http_status = response.status_code
                    record_integration_event(
                        self.db,
                        subsystem="tms_write",
                        status="failed",
                        duration_ms=(time.perf_counter() - write_t0) * 1000.0,
                        error_category=f"http_{response.status_code}",
                        retry_increment=write_retries,
                        details={"last_action_type": action_type},
                    )
                    self.db.commit()
                    raise TmsPermanentError(response.status_code, response.text[:200])

                parsed_body = response.json() if response.content else {"status": "ok"}
                record.status = "succeeded"
                record.execution_state = "SUCCEEDED"
                record.lease_expires_at = None
                record.http_status = response.status_code
                record.response_json = redact_dict(parsed_body)
                record_integration_event(
                    self.db,
                    subsystem="tms_write",
                    status="healthy",
                    duration_ms=(time.perf_counter() - write_t0) * 1000.0,
                    retry_increment=write_retries,
                    details={"last_action_type": action_type},
                )
                self.db.commit()
                self._append_timeline(
                    awb,
                    f"{action_type}_executed",
                    "tms_client",
                    f"Executed TMS {action_type} write-back.",
                    {"idempotency_key": record.idempotency_key, "http_status": response.status_code},
                )
                return parsed_body

            raise TmsTransientError(f"TMS write failed: {last_error}")

    async def schedule_reattempt(self, awb: str, request: ReattemptRequest) -> dict[str, Any]:
        """Schedule a validated IST non-Sunday reattempt idempotently."""
        payload = request.model_dump(mode="json")
        return await self._execute_idempotent_write(
            awb=awb,
            action_type="reattempt",
            endpoint=f"/v1/shipments/{awb}/reattempt",
            payload=payload,
            reconcile_fn=_reconcile_reattempt,
        )

    async def update_address(self, awb: str, request: AddressUpdateRequest) -> dict[str, Any]:
        """Verify pincode serviceability first, then update address idempotently."""
        pincode_status = await self.check_pincode(request.pincode)
        if not pincode_status.serviceable:
            raise PincodeNotServiceableError(
                f"Pincode {request.pincode} is not serviceable for delivery."
            )

        payload = request.model_dump(mode="json")
        return await self._execute_idempotent_write(
            awb=awb,
            action_type="address_update",
            endpoint=f"/v1/shipments/{awb}/address",
            payload=payload,
            reconcile_fn=_reconcile_address,
        )

    async def switch_to_prepaid(self, awb: str) -> dict[str, Any]:
        """Switch shipment payment mode to prepaid idempotently."""
        payload = PaymentModeUpdateRequest(mode="prepaid").model_dump(mode="json")
        return await self._execute_idempotent_write(
            awb=awb,
            action_type="prepaid",
            endpoint=f"/v1/shipments/{awb}/payment-mode",
            payload=payload,
            reconcile_fn=_reconcile_prepaid,
        )

    async def confirm_rto(self, awb: str, request: RtoRequest) -> dict[str, Any]:
        """Record confirmed RTO decision idempotently."""
        payload = request.model_dump(mode="json")
        return await self._execute_idempotent_write(
            awb=awb,
            action_type="rto",
            endpoint=f"/v1/shipments/{awb}/rto",
            payload=payload,
            reconcile_fn=_reconcile_rto,
        )

    async def record_opt_out(self, awb: str) -> dict[str, Any]:
        """Record mandatory legal STOP opt-out on TMS idempotently."""
        return await self._execute_idempotent_write(
            awb=awb,
            action_type="opt_out",
            endpoint=f"/v1/shipments/{awb}/opt-out",
            payload={},
            reconcile_fn=_reconcile_opt_out,
        )
