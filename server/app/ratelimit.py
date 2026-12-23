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
        self._calls = 0

    def allow(self, kind: str, key: str, per_minute: float, burst: float | None = None) -> bool:
        burst = burst if burst is not None else per_minute
        now = self.clock()
        b = self._b.get((kind, key))
        if b is None:
            b = self._b[(kind, key)] = _Bucket(burst, now)
        self._calls += 1
        if self._calls % 500 == 0:
            self._gc(now)
        b.tokens = min(burst, b.tokens + (now - b.updated) * per_minute / 60.0)
        b.updated = now
        if b.tokens >= 1:
            b.tokens -= 1
            return True
        return False

    def has(self, kind: str, key: str, per_minute: float, burst: float) -> bool:
        """Would the next one be allowed? Doesn't use it up."""
        b = self._b.get((kind, key))
        return b is None or min(burst, b.tokens + (self.clock() - b.updated) * per_minute / 60.0) >= 1

    def _gc(self, now: float) -> None:
        for k in [k for k, b in self._b.items() if now - b.updated > 600]:
            del self._b[k]


# kind -> (per minute, burst). Everyone at a party shares the home's one public address, so limits per
# address (``*_ip``) are sized for a full house; the tight ones are per guest.
LIMITS = {
    "search": (40, 15),
    "resolve": (20, 8),
    "add": (8, 6),
    "vote": (90, 30),
    "skip": (12, 6),
    "react": (30, 8),  # emoji reactions
    "join_ip": (120, 60),
    "search_ip": (900, 300),
    "resolve_ip": (300, 100),
    "add_ip": (240, 120),
    "ws_ip": (400, 150),  # phones, the TV and the host all reconnecting at once
    "pin_ip": (8, 5),  # host PIN attempts
    "pin_wrong": (20, 20),  # wrong PINs from everywhere together
}
