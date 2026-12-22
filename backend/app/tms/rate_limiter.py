"""Async per-API-key sliding-window rate limiter (30 requests/minute)."""

from __future__ import annotations

import asyncio
import time
from collections import deque
from collections.abc import Awaitable, Callable


class PerKeyRateLimiter:
    """Enforces <= max_requests per window_seconds independently for each API key."""

    def __init__(
        self,
        *,
        max_requests: int = 30,
        window_seconds: float = 60.0,
        clock: Callable[[], float] | None = None,
        sleep: Callable[[float], Awaitable[None]] | None = None,
    ) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._clock = clock or time.monotonic
        self._sleep = sleep or asyncio.sleep
        self._timestamps: dict[str, deque[float]] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    async def acquire(self, key_scope: str) -> None:
        """Wait if necessary until a request slot is available for key_scope."""
        lock = self._locks.setdefault(key_scope, asyncio.Lock())
        timestamps = self._timestamps.setdefault(key_scope, deque())

        async with lock:
            while True:
                now = self._clock()
                cutoff = now - self.window_seconds
                while timestamps and timestamps[0] <= cutoff:
                    timestamps.popleft()

                if len(timestamps) < self.max_requests:
                    timestamps.append(now)
                    return

                wait_duration = max((timestamps[0] + self.window_seconds) - now, 0.001)
                await self._sleep(wait_duration)
