"""Realtime fan-out to phones, the TV and the host screen over WebSockets.

State changes are coalesced (at most ~8 pushes/second) and each client gets a
view tailored to its role. Every client has its own outbox and writer, so a phone
that stopped reading only ever delays itself.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any
from collections.abc import Callable, Iterable

from fastapi import WebSocket

log = logging.getLogger(__name__)
MAX_OUTBOX = 200  # messages waiting for one client before we give up on it
LATEST_ONLY = ("state", "pos")  # only the newest of these is worth sending


@dataclass(eq=False)
class Client:
    ws: WebSocket
    role: str  # guest | tv | host
    guest_id: str | None = None
    status: dict[str, Any] | None = None  # TVs report what they're showing (for the host)
    outbox: deque[tuple[str, str]] = field(default_factory=deque)  # (kind, text)
    wake: asyncio.Event = field(default_factory=asyncio.Event)
    writer: asyncio.Task | None = None


class Hub:
    def __init__(self, render: Callable[[Client], dict[str, Any]]):
        self.render = render
        self.clients: set[Client] = set()
        self._dirty = asyncio.Event()
        self._task: asyncio.Task | None = None
        self._closing: set[asyncio.Task] = set()

    def start(self) -> None:
        self._task = asyncio.create_task(self._loop())

    def notify(self) -> None:
        self._dirty.set()

    def count(self, role: str | None = None) -> int:
        return sum(1 for c in self.clients if role is None or c.role == role)

    def add(self, c: Client) -> None:
        self.clients.add(c)
        c.writer = asyncio.create_task(self._write(c))

    def remove(self, c: Client) -> None:
        self.clients.discard(c)
        if c.writer:
            c.writer.cancel()

    def stop(self) -> None:
        for t in (self._task, *(c.writer for c in self.clients)):
            if t:
                t.cancel()

    async def _loop(self) -> None:
        while True:
            await self._dirty.wait()
            await asyncio.sleep(0.12)  # coalesce bursts (votes!)
            self._dirty.clear()
            began = time.perf_counter()
            try:
                await self.push_state()
            except Exception:  # noqa: BLE001
                log.exception("state push failed")
            # A full house on Render's small CPU: leave most of it for votes and searches, however fast news comes.
            await asyncio.sleep(min(2.0, 4 * (time.perf_counter() - began)))

    async def push_state(self, only: Iterable[Client] | None = None) -> None:
        cache: dict[tuple[str, str | None], str] = {}
        for c in list(only) if only is not None else list(self.clients):
            key = (c.role, c.guest_id if c.role == "guest" else None)
            if key not in cache:
                try:
                    cache[key] = json.dumps({"type": "state", "state": self.render(c)}, separators=(",", ":"))
                except Exception:  # noqa: BLE001
                    log.exception("render failed for %s", c.role)
                    continue
            self._post(c, "state", cache[key])

    async def send(self, msg: dict[str, Any], roles: Iterable[str] | None = None) -> None:
        text = json.dumps(msg, separators=(",", ":"))
        roles = set(roles) if roles else None
        for c in list(self.clients):
            if roles is None or c.role in roles:
                self._post(c, str(msg.get("type")), text)

    async def send_to(self, c: Client, msg: dict[str, Any]) -> None:
        self._post(c, str(msg.get("type")), json.dumps(msg, separators=(",", ":")))

    def _post(self, c: Client, kind: str, text: str) -> None:
        if kind in LATEST_ONLY:
            for old in [m for m in c.outbox if m[0] == kind]:
                c.outbox.remove(old)
        c.outbox.append((kind, text))
        c.wake.set()
        if len(c.outbox) > MAX_OUTBOX:
            self.remove(c)  # hopelessly behind: it reconnects and starts fresh
            t = asyncio.create_task(self._close(c))
            self._closing.add(t)
            t.add_done_callback(self._closing.discard)

    async def _write(self, c: Client) -> None:
        try:
            while True:
                await c.wake.wait()
                c.wake.clear()
                while c.outbox:
                    _, text = c.outbox.popleft()
                    await asyncio.wait_for(c.ws.send_text(text), timeout=10)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - gone, or not reading any more
            self.clients.discard(c)
            await self._close(c)

    @staticmethod
    async def _close(c: Client) -> None:
        try:
            await asyncio.wait_for(c.ws.close(), timeout=5)
        except Exception:  # noqa: BLE001
            pass
