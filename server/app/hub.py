"""Realtime fan-out to phones, the TV and the host screen over WebSockets.

State changes are coalesced (at most ~8 pushes/second) and each client gets a
view tailored to its role. Slow or dead sockets are dropped, never awaited forever.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable

from fastapi import WebSocket

log = logging.getLogger(__name__)


@dataclass(eq=False)
class Client:
    ws: WebSocket
    role: str  # guest | tv | host
    guest_id: str | None = None
    connected_at: float = field(default_factory=time.time)
    last_version: int = -1
    status: dict[str, Any] | None = None  # TVs report what they're showing (for the host)


class Hub:
    def __init__(self, render: Callable[[Client], dict[str, Any]]):
        self.render = render
        self.clients: set[Client] = set()
        self._dirty = asyncio.Event()
        self._task: asyncio.Task | None = None

    def start(self) -> None:
        self._task = asyncio.create_task(self._loop())

    def notify(self) -> None:
        self._dirty.set()

    def count(self, role: str | None = None) -> int:
        return sum(1 for c in self.clients if role is None or c.role == role)

    def add(self, c: Client) -> None:
        self.clients.add(c)

    def remove(self, c: Client) -> None:
        self.clients.discard(c)

    async def _loop(self) -> None:
        while True:
            await self._dirty.wait()
            await asyncio.sleep(0.12)  # coalesce bursts (votes!)
            self._dirty.clear()
            try:
                await self.push_state()
            except Exception:  # noqa: BLE001
                log.exception("state push failed")

    async def push_state(self, only: Iterable[Client] | None = None) -> None:
        targets = list(only) if only is not None else list(self.clients)
        cache: dict[tuple[str, str | None], str] = {}
        sends = []
        for c in targets:
            key = (c.role, c.guest_id if c.role == "guest" else None)
            if key not in cache:
                try:
                    cache[key] = json.dumps({"type": "state", "state": self.render(c)}, separators=(",", ":"))
                except Exception:  # noqa: BLE001
                    log.exception("render failed for %s", c.role)
                    continue
            sends.append(self._send_text(c, cache[key]))
        if sends:
            await asyncio.gather(*sends)

    async def send(self, msg: dict[str, Any], roles: Iterable[str] | None = None) -> None:
        text = json.dumps(msg, separators=(",", ":"))
        roles = set(roles) if roles else None
        await asyncio.gather(*(self._send_text(c, text) for c in list(self.clients)
                               if roles is None or c.role in roles))

    async def send_to(self, c: Client, msg: dict[str, Any]) -> None:
        await self._send_text(c, json.dumps(msg, separators=(",", ":")))

    async def _send_text(self, c: Client, text: str) -> None:
        try:
            await asyncio.wait_for(c.ws.send_text(text), timeout=5)
        except Exception:  # noqa: BLE001 - a dead phone must not slow anyone else down
            self.clients.discard(c)
            try:
                await c.ws.close()
            except Exception:  # noqa: BLE001
                pass
