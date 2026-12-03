"""Asynchronous token-bucket rate limiter."""

from __future__ import annotations

import asyncio
import time


class RateLimiter:
    """Allows ``rate`` acquisitions per ``per`` seconds with a burst of ``burst``."""

    def __init__(self, rate: float, per: float = 1.0, burst: int | None = None) -> None:
        if rate <= 0 or per <= 0:
            raise ValueError("rate and per must be positive")
        self.capacity = float(burst if burst is not None else max(1, int(rate)))
        self.fill_rate = rate / per
        self._tokens = self.capacity
        self._updated = time.monotonic()
        self._lock = asyncio.Lock()
        self.total_wait = 0.0

    def _refill(self) -> None:
        now = time.monotonic()
        self._tokens = min(self.capacity, self._tokens + (now - self._updated) * self.fill_rate)
        self._updated = now

    async def acquire(self, tokens: float = 1.0) -> float:
        """Wait until ``tokens`` are available; returns the seconds waited."""
        waited = 0.0
        async with self._lock:
            while True:
                self._refill()
                if self._tokens >= tokens:
                    self._tokens -= tokens
                    self.total_wait += waited
                    return waited
                delay = (tokens - self._tokens) / self.fill_rate
                waited += delay
                await asyncio.sleep(delay)

    def penalize(self, seconds: float) -> None:
        """Drain the bucket after a server-side rate-limit signal such as Retry-After."""
        self._tokens = -seconds * self.fill_rate
        self._updated = time.monotonic()
