"""Regression checks for the optional single-worker catch-up path."""
import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock

from app.services import scheduler


def test_fallback_window_and_missing_heartbeat():
    now = datetime.now(timezone.utc)
    db = Mock()
    for last, expected in [(None, True), (now - timedelta(minutes=15), True),
                           (now - timedelta(minutes=14), False), (now.replace(tzinfo=None), False)]:
        db.get.return_value = SimpleNamespace(last_success_at=last)
        assert scheduler._maintenance_due(db, now) is expected
    db.get.return_value = None
    assert scheduler._maintenance_due(db, now)


def test_fresh_cycle_skips_all_side_effects(monkeypatch):
    db = Mock()
    db.get_bind.return_value.dialect.name = "sqlite"
    db.get.return_value.last_success_at = datetime.now(timezone.utc)
    monkeypatch.setattr(scheduler, "get_settings", lambda: SimpleNamespace(MAINTENANCE_TRIGGER_TOKEN="configured"))
    result = asyncio.run(scheduler.run_maintenance_cycle(db, trigger_source="internal_worker"))
    assert result == {"status": "skipped_recent_success"}
    db.scalars.assert_not_called()
    db.commit.assert_not_called()


def test_catchup_recovers_from_session_error(monkeypatch):
    stop = asyncio.Event()
    waits = []
    async def tick(waiter, timeout):
        waiter.close()
        waits.append(timeout)
        raise asyncio.TimeoutError()
    async def cycle(db, trigger_source):
        assert trigger_source == "internal_worker"
        stop.set()
    from contextlib import nullcontext
    factory = Mock(side_effect=[RuntimeError("offline"), nullcontext(object())])
    monkeypatch.setattr(scheduler, "get_session_factory", lambda: factory)
    monkeypatch.setattr(scheduler, "get_settings", lambda: SimpleNamespace(
        MAINTENANCE_TRIGGER_TOKEN="configured", BACKGROUND_POLL_INTERVAL_SECONDS=300))
    monkeypatch.setattr(scheduler, "run_maintenance_cycle", cycle)
    monkeypatch.setattr(asyncio, "wait_for", tick)
    asyncio.run(scheduler.background_maintenance_loop(stop))
    assert waits == [60, 300]
