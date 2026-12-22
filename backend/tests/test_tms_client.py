"""Deterministic tests for async TMS client, rate limiter, validators, and idempotency."""

from __future__ import annotations

import asyncio
import json
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import pytest
from pydantic import ValidationError
from sqlalchemy import select

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.database import create_db_engine, get_session_factory, init_db  # noqa: E402
from app.models.idempotency import TmsIdempotencyRecord  # noqa: E402
from app.models.shipment import Shipment, ShipmentTimelineEvent  # noqa: E402
from app.schemas.tms import (  # noqa: E402
    AddressUpdateRequest,
    ReattemptRequest,
    validate_ist_reattempt_date,
)
from app.tms.client import (  # noqa: E402
    PincodeNotServiceableError,
    TmsClient,
    hash_api_key,
)
from app.tms.rate_limiter import PerKeyRateLimiter  # noqa: E402


def _make_memory_db():
    engine = create_db_engine("sqlite:///:memory:")
    init_db(engine)
    return get_session_factory(engine)()


def _next_valid_non_sunday_ist() -> date:
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date()
    for offset in range(0, 4):
        candidate = today + timedelta(days=offset)
        if candidate.weekday() != 6:
            return candidate
    raise AssertionError("No non-Sunday date found in 4-day window.")


def test_pagination_until_next_page_is_null() -> None:
    """Client must follow next_page until null and collect all NDR records."""

    def handler(request: httpx.Request) -> httpx.Response:
        page = request.url.params.get("page")
        if page == "1":
            return httpx.Response(
                200,
                json={
                    "items": [{"ndr_id": "N1", "awb": "AWB1", "reason_code": "CUSTOMER_NOT_REACHABLE"}],
                    "next_page": 2,
                },
            )
        return httpx.Response(
            200,
            json={
                "items": [{"ndr_id": "N2", "awb": "AWB2", "reason_code": "ADDRESS_ISSUE"}],
                "next_page": None,
            },
        )

    client = TmsClient(
        api_key="test-key",
        base_url="https://tms.example.test",
        transport=httpx.MockTransport(handler),
    )
    records = asyncio.run(client.fetch_all_open_ndrs())
    assert [r.awb for r in records] == ["AWB1", "AWB2"]


def test_http_429_honors_retry_after_and_500_uses_backoff() -> None:
    """Client must sleep for Retry-After on 429 and exponential backoff on 500."""
    sleep_calls: list[float] = []
    attempt_counter = {"n": 0}

    async def fake_sleep(seconds: float) -> None:
        sleep_calls.append(seconds)

    def handler(_request: httpx.Request) -> httpx.Response:
        attempt_counter["n"] += 1
        if attempt_counter["n"] == 1:
            return httpx.Response(429, headers={"Retry-After": "3"}, json={"error": "slow down"})
        if attempt_counter["n"] == 2:
            return httpx.Response(500, json={"error": "transient"})
        return httpx.Response(200, json={"awb": "AWB100", "status": "open"})

    client = TmsClient(
        api_key="test-key-429",
        base_url="https://tms.example.test",
        transport=httpx.MockTransport(handler),
        sleep=fake_sleep,
        base_backoff_seconds=0.5,
    )
    shipment = asyncio.run(client.get_shipment("AWB100"))
    assert shipment["awb"] == "AWB100"
    assert sleep_calls == [3.0, 1.0]


def test_rate_limiter_enforces_30_requests_per_minute_per_key() -> None:
    """31st request within 60s for the same key must wait; another key is unaffected."""
    now = {"t": 100.0}
    waits: list[float] = []

    async def fake_sleep(duration: float) -> None:
        waits.append(duration)
        now["t"] += duration

    limiter = PerKeyRateLimiter(
        max_requests=30,
        window_seconds=60.0,
        clock=lambda: now["t"],
        sleep=fake_sleep,
    )

    async def scenario() -> None:
        for _ in range(30):
            await limiter.acquire("key_a")
        assert waits == []
        # 31st request for key_a must block for full window remainder (60.0s).
        await limiter.acquire("key_a")
        assert len(waits) == 1
        assert waits[0] == pytest.approx(60.0)
        # Different key_b is isolated and succeeds immediately without sleeping.
        await limiter.acquire("key_b")
        assert len(waits) == 1

    asyncio.run(scenario())


def test_pincode_validation_rejects_5_digit_locally_and_blocks_unserviceable() -> None:
    """5-digit pincode must fail without TMS calls; unserviceable 6-digit blocks address write."""
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(f"{request.method} {request.url.path}")
        if request.url.path == "/v1/pincodes/999999":
            return httpx.Response(200, json={"pincode": "999999", "serviceable": False})
        return httpx.Response(200, json={"ok": True})

    # 5-digit pincode fails deterministically at schema level (0 TMS calls).
    with pytest.raises(ValidationError):
        AddressUpdateRequest(line1="12 Cross", city="Pune", pincode="41102")

    db = _make_memory_db()
    client = TmsClient(
        api_key="test-key-pin",
        base_url="https://tms.example.test",
        db=db,
        transport=httpx.MockTransport(handler),
    )

    with pytest.raises(PincodeNotServiceableError):
        asyncio.run(client.check_pincode("41102"))
    assert calls == []

    # Unserviceable 6-digit pincode checks GET /v1/pincodes/999999 and blocks POST /address.
    req = AddressUpdateRequest(line1="12 Cross", city="Remote", pincode="999999")
    with pytest.raises(PincodeNotServiceableError):
        asyncio.run(client.update_address("AWB200", req))
    assert calls == ["GET /v1/pincodes/999999"]
    db.close()


def test_ist_reattempt_date_validator_rejects_sundays_past_and_far_future() -> None:
    """Deterministic IST validator must reject past dates, > +3 days, and Sundays."""
    monday = date(2026, 12, 21)  # Monday
    assert validate_ist_reattempt_date(monday, today_ist=monday) == monday
    assert validate_ist_reattempt_date(date(2026, 12, 24), today_ist=monday) == date(2026, 12, 24)

    with pytest.raises(ValueError, match="past"):
        validate_ist_reattempt_date(date(2026, 12, 20), today_ist=monday)

    with pytest.raises(ValueError, match="3 days"):
        validate_ist_reattempt_date(date(2026, 12, 25), today_ist=monday)

    # Sunday inside the +3-day window (Thursday Dec 24 -> Sunday Dec 27) must be rejected.
    thursday = date(2026, 12, 24)
    sunday = date(2026, 12, 27)
    with pytest.raises(ValueError, match="Sundays"):
        validate_ist_reattempt_date(sunday, today_ist=thursday)


def test_lost_response_reconciliation_and_no_double_booking() -> None:
    """If POST succeeds on TMS but response times out, GET reconciles without re-POSTing."""
    post_calls: list[dict[str, str]] = []
    valid_date = _next_valid_non_sunday_ist()
    valid_date_str = valid_date.isoformat()

    db = _make_memory_db()
    db.add(Shipment(awb="AWB_LOST_1", status="open", tms_api_key_hash=hash_api_key("test-key-reconcile")))
    db.commit()

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == "/v1/shipments/AWB_LOST_1/reattempt":
            post_calls.append(
                {
                    "idempotency_key": request.headers.get("Idempotency-Key", ""),
                    "body": request.content.decode("utf-8"),
                }
            )
            # Server persisted the change, then network timed out before client got response.
            raise httpx.ReadTimeout("Simulated socket drop after TMS write")

        if request.method == "GET" and request.url.path == "/v1/shipments/AWB_LOST_1":
            return httpx.Response(
                200,
                json={
                    "awb": "AWB_LOST_1",
                    "status": "reattempt_scheduled",
                    "reattempt_date": valid_date_str,
                    "slot": "morning",
                },
            )

        return httpx.Response(404)

    async def noop_sleep(_: float) -> None:
        return None

    client = TmsClient(
        api_key="test-key-reconcile",
        base_url="https://tms.example.test",
        db=db,
        transport=httpx.MockTransport(handler),
        sleep=noop_sleep,
    )

    req = ReattemptRequest(date=valid_date, slot="morning", note="Customer confirmed")
    result = asyncio.run(client.schedule_reattempt("AWB_LOST_1", req))

    assert result["reconciled"] is True
    assert len(post_calls) == 1  # Never re-POSTed after reconciliation!

    record = db.scalar(
        select(TmsIdempotencyRecord).where(TmsIdempotencyRecord.awb == "AWB_LOST_1")
    )
    assert record is not None
    assert record.status == "reconciled"
    assert record.idempotency_key == post_calls[0]["idempotency_key"]

    timeline = db.scalars(
        select(ShipmentTimelineEvent).where(ShipmentTimelineEvent.awb == "AWB_LOST_1")
    ).all()
    assert any(ev.event_type == "reattempt_reconciled" for ev in timeline)

    # Duplicate call for exact same logical action returns cached result with 0 extra POSTs.
    cached = asyncio.run(client.schedule_reattempt("AWB_LOST_1", req))
    assert cached["reconciled"] is True
    assert len(post_calls) == 1
    db.close()


def test_retry_reuses_exact_same_idempotency_key_when_not_yet_applied() -> None:
    """When POST fails transiently before server write, retry must reuse the same Idempotency-Key."""
    seen_keys: list[str] = []
    valid_date = _next_valid_non_sunday_ist()
    db = _make_memory_db()

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            seen_keys.append(request.headers.get("Idempotency-Key", ""))
            if len(seen_keys) == 1:
                return httpx.Response(503, json={"error": "unavailable"})
            return httpx.Response(200, json={"status": "reattempt_scheduled"})

        if request.method == "GET":
            # Not yet applied on TMS after the 503.
            return httpx.Response(200, json={"awb": "AWB_RETRY_1", "status": "open"})

        return httpx.Response(404)

    async def noop_sleep(_: float) -> None:
        return None

    client = TmsClient(
        api_key="test-key-retry",
        base_url="https://tms.example.test",
        db=db,
        transport=httpx.MockTransport(handler),
        sleep=noop_sleep,
    )

    req = ReattemptRequest(date=valid_date, slot="evening")
    res = asyncio.run(client.schedule_reattempt("AWB_RETRY_1", req))
    assert res["status"] == "reattempt_scheduled"
    assert len(seen_keys) == 2
    assert seen_keys[0] == seen_keys[1]
    assert seen_keys[0] != ""

    # Confirm second call does zero POSTs.
    asyncio.run(client.schedule_reattempt("AWB_RETRY_1", req))
    assert len(seen_keys) == 2
    db.close()
