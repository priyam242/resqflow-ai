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
    ShipmentResponse,
    validate_ist_reattempt_date,
)
from app.tms.client import (  # noqa: E402
    PincodeNotServiceableError,
    TmsClient,
    _reconcile_reattempt,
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


def test_reconcile_reattempt_observed_next_attempt_exact_and_malformed() -> None:
    """Reattempt reconciliation matches exact normalized next_attempt.{date,slot} and rejects malformed."""
    payload = {"date": "2026-12-23", "slot": "morning"}

    # Exact & whitespace/case-normalized match on observed sandbox shape
    assert _reconcile_reattempt(
        {"next_attempt": {"date": "2026-12-23", "slot": "morning"}}, payload
    ) is True
    assert _reconcile_reattempt(
        {"next_attempt": {"date": " 2026-12-23 ", "slot": " Morning "}}, payload
    ) is True

    # Schema preserves observed next_attempt dict cleanly
    parsed = ShipmentResponse.model_validate(
        {
            "awb": "SYNTH_NA_1",
            "status": "reattempt_scheduled",
            "next_attempt": {"date": "2026-12-23", "slot": "morning"},
            "timeline": [],
        }
    )
    assert parsed.next_attempt == {"date": "2026-12-23", "slot": "morning"}

    # Mismatching date or slot -> False (even if timeline mentions target date/slot)
    assert _reconcile_reattempt(
        {
            "next_attempt": {"date": "2026-12-24", "slot": "morning"},
            "timeline": [{"event": "2026-12-23 morning"}],
        },
        payload,
    ) is False
    assert _reconcile_reattempt(
        {"next_attempt": {"date": "2026-12-23", "slot": "evening"}}, payload
    ) is False

    # Malformed / unknown shapes -> False
    malformed_cases = [
        {"next_attempt": "2026-12-23 morning"},
        {"next_attempt": ["2026-12-23", "morning"]},
        {"next_attempt": 12345},
        {"next_attempt": {}},
        {"next_attempt": {"date": "2026-12-23"}},
        {"next_attempt": {"slot": "morning"}},
        {"next_attempt": {"date": None, "slot": "morning"}},
        {"next_attempt": {"date": 20261223, "slot": "morning"}},
        {"next_attempt": {"date": "", "slot": "morning"}},
        {"next_attempt": {"date": "2026-12-23", "slot": ""}},
        {"next_attempt": {"date": "2026-12-23T00:00:00", "slot": "morning"}},
        # Also reject empty payload even if shipment has next_attempt=None + timeline
        {"next_attempt": None, "timeline": [{"note": "2026-12-23 morning"}]},
    ]
    for ship in malformed_cases[:-1]:
        assert _reconcile_reattempt(ship, payload) is False
    assert _reconcile_reattempt(malformed_cases[-1], {"date": "", "slot": ""}) is False


def test_lost_response_reconciles_via_observed_next_attempt_and_retries_only_when_unapplied() -> None:
    """Lost response reconciles via next_attempt.{date,slot} with 1 POST; unapplied triggers retry with same key."""
    valid_date = _next_valid_non_sunday_ist()
    valid_date_str = valid_date.isoformat()

    async def noop_sleep(_: float) -> None:
        return None

    # Scenario A: POST response lost after TMS saved next_attempt -> 1 POST only, reconciled=True
    db_a = _make_memory_db()
    db_a.add(Shipment(awb="AWB_NA_LOST", status="open", tms_api_key_hash=hash_api_key("key-na-a")))
    db_a.commit()
    posts_a: list[str] = []

    def handler_a(req: httpx.Request) -> httpx.Response:
        if req.method == "POST":
            posts_a.append(req.headers.get("Idempotency-Key", ""))
            raise httpx.ReadTimeout("socket drop after server commit", request=req)
        if req.method == "GET":
            return httpx.Response(
                200,
                json={
                    "awb": "AWB_NA_LOST",
                    "status": "reattempt_scheduled",
                    "next_attempt": {"date": valid_date_str, "slot": "afternoon"},
                    "timeline": [],
                },
            )
        return httpx.Response(404)

    client_a = TmsClient(
        api_key="key-na-a",
        base_url="https://tms.example.test",
        db=db_a,
        transport=httpx.MockTransport(handler_a),
        sleep=noop_sleep,
    )
    res_a = asyncio.run(
        client_a.schedule_reattempt("AWB_NA_LOST", ReattemptRequest(date=valid_date, slot="afternoon"))
    )
    assert res_a["reconciled"] is True
    assert len(posts_a) == 1
    rec_a = db_a.scalar(select(TmsIdempotencyRecord).where(TmsIdempotencyRecord.awb == "AWB_NA_LOST"))
    assert rec_a is not None
    assert rec_a.status == "reconciled"
    assert rec_a.idempotency_key == posts_a[0]
    db_a.close()

    # Scenario B: POST #1 lost AND GET returns next_attempt=None (not applied) -> retries with same Idempotency-Key
    db_b = _make_memory_db()
    db_b.add(Shipment(awb="AWB_NA_RETRY", status="open", tms_api_key_hash=hash_api_key("key-na-b")))
    db_b.commit()
    posts_b: list[str] = []

    def handler_b(req: httpx.Request) -> httpx.Response:
        if req.method == "POST":
            posts_b.append(req.headers.get("Idempotency-Key", ""))
            if len(posts_b) == 1:
                raise httpx.ReadTimeout("timeout before server write", request=req)
            return httpx.Response(200, json={"status": "reattempt_scheduled"})
        if req.method == "GET":
            return httpx.Response(
                200,
                json={"awb": "AWB_NA_RETRY", "status": "open", "next_attempt": None, "timeline": []},
            )
        return httpx.Response(404)

    client_b = TmsClient(
        api_key="key-na-b",
        base_url="https://tms.example.test",
        db=db_b,
        transport=httpx.MockTransport(handler_b),
        sleep=noop_sleep,
    )
    res_b = asyncio.run(
        client_b.schedule_reattempt("AWB_NA_RETRY", ReattemptRequest(date=valid_date, slot="afternoon"))
    )
    assert res_b["status"] == "reattempt_scheduled"
    assert len(posts_b) == 2
    assert posts_b[0] and posts_b[0] == posts_b[1]
    rec_b = db_b.scalar(select(TmsIdempotencyRecord).where(TmsIdempotencyRecord.awb == "AWB_NA_RETRY"))
    assert rec_b is not None
    assert rec_b.status == "succeeded"
    assert rec_b.attempt_count == 2
    db_b.close()


@pytest.mark.parametrize("applied", [True, False])
def test_retry_after_four_500s_reuses_original_reattempt_across_operator_notes(applied):
    from app.tms.client import TmsTransientError
    db = _make_memory_db()
    day = _next_valid_non_sunday_ist()
    calls, writes = [], []
    awb = "SYNTH_RECOVERY"
    db.add(Shipment(awb=awb, status="open", tms_api_key_hash=hash_api_key("recovery")))
    db.commit()

    def handler(req):
        calls.append(req.method)
        if req.method == "POST":
            writes.append((req.headers["Idempotency-Key"], req.content))
            if len(writes) <= 4:
                return httpx.Response(500)
            return httpx.Response(200, json={"status": "reattempt_scheduled"})
        target = {"date": day.isoformat(), "slot": "afternoon"}
        return httpx.Response(200, json={"awb": awb, "next_attempt":
            target if applied and calls.count("GET") > 4 else None})

    client = TmsClient(api_key="recovery", db=db, base_url="https://tms.test",
                       base_backoff_seconds=0, transport=httpx.MockTransport(handler))
    def run(note):
        req = ReattemptRequest(date=day, slot="afternoon", note=note)
        return asyncio.run(client.schedule_reattempt(awb, req))

    with pytest.raises(TmsTransientError):
        run("Customer confirmed via ResQFlow AI")
    assert calls == ["POST", "GET"] * 4
    run("Different operator reply")
    assert calls[8] == "GET"
    assert len(writes) == (4 if applied else 5)
    assert len(set(writes)) == 1
    run("Another operator reply")
    assert len(writes) == (4 if applied else 5)
    assert db.query(TmsIdempotencyRecord).one().execution_state == "SUCCEEDED"
    db.close()


def test_failed_timeline_mention_does_not_confirm_a_reattempt():
    target = {"date": "2026-12-28", "slot": "afternoon"}
    assert not _reconcile_reattempt({"next_attempt": None, "timeline": [
        {"event": "failed", **target}]}, target)


def test_legacy_ai_500_operator_retry_blocks_wrong_slot_and_failed_reads(monkeypatch):
    from app.api import ops_routes
    from app.models.conversation import Conversation, Message
    from app.tms.client import _payload_fingerprint
    from fastapi import HTTPException
    db = _make_memory_db()
    awb, tenant = "LEGACY_500", hash_api_key("legacy")
    ship = Shipment(awb=awb, status="open", tms_api_key_hash=tenant)
    db.add(ship)
    db.flush()
    slot = {"date": _next_valid_non_sunday_ist().isoformat(), "slot": "afternoon"}
    original = {**slot, "note": "Customer confirmed via ResQFlow AI"}
    conv = Conversation(shipment_id=ship.id, awb=awb, tms_api_key_hash=tenant,
                        state="human_active", assigned_mode="human", pending_action="reattempt",
                        pending_payload_json=slot)
    db.add(conv)
    db.add(TmsIdempotencyRecord(
        logical_action_key=f"{tenant}:{awb}:reattempt:{_payload_fingerprint(original)}",
        idempotency_key="legacy-key", awb=awb, action_type="reattempt",
        endpoint=f"/v1/shipments/{awb}/reattempt", request_payload_json=original,
        status="pending", execution_state="RETRYABLE_FAILURE", http_status=500, attempt_count=4))
    db.commit()
    calls = []

    def handler(req):
        calls.append(req.method)
        if len(calls) == 1:
            return httpx.Response(500)
        return httpx.Response(200, json={"awb": awb, "next_attempt": slot})

    client = TmsClient(api_key="legacy", db=db, base_url="https://tms.test",
                       max_attempts=1, transport=httpx.MockTransport(handler))
    monkeypatch.setattr(ops_routes, "_resolve_tms_client", lambda *_: client)

    def retry(value):
        body = ops_routes.OperatorMessageRequest(text="Slot verified", action="reattempt",
                                                 payload={**slot, "slot": value, "note": "Ops reply"})
        return asyncio.run(ops_routes.send_operator_message(conv.id, body, db))

    with pytest.raises(HTTPException) as conflict:
        retry("morning")
    assert conflict.value.status_code == 409 and not calls
    with pytest.raises(HTTPException) as failure:
        retry("afternoon")
    assert failure.value.status_code == 502 and calls == ["GET"]
    db.rollback()
    assert db.query(Message).count() == 0 and conv.pending_action == "reattempt"
    retry("afternoon")
    assert calls == ["GET", "GET"]
    assert db.query(Message).count() == 1 and conv.pending_action is None
    assert db.query(TmsIdempotencyRecord).one().status == "reconciled"
    db.close()
