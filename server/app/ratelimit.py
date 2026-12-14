"""Tiny in-memory token-bucket rate limiter (single instance, so memory is fine)."""
from __future__ import annotations

import time
from dataclasses import dataclass


@dataclass
class _Bucket:
    tokens: float
    updated: float


class RateLimiter:
    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self._b: dict[tuple[str, str], _Bucket] = {}

    def allow(self, kind: str, key: str, per_minute: float, burst: float | None = None) -> bool:
        burst = burst if burst is not None else per_minute
        now = self.clock()
        b = self._b.get((kind, key))
        if b is None:
            b = self._b[(kind, key)] = _Bucket(burst, now)
        b.tokens = min(burst, b.tokens + (now - b.updated) * per_minute / 60.0)
        b.updated = now
        if b.tokens >= 1:
            b.tokens -= 1
            return True
        if len(self._b) > 50_000:
            self._gc(now)
        return False

    def _gc(self, now: float) -> None:
        for k in [k for k, b in self._b.items() if now - b.updated > 600]:
            del self._b[k]


# kind -> (per minute, burst)
LIMITS = {
    "join": (6, 6),
    "search": (40, 15),
    "resolve": (20, 8),
    "add": (8, 6),
    "vote": (90, 30),
    "skip": (12, 6),
    "pin": (8, 5),  # host PIN attempts per IP
    "ws": (30, 10),
    "react": (30, 8),  # emoji reactions per guest
}
