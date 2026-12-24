"""Server side of the home-agent connection.

The agent on the party PC connects *out* to ``/ws/agent`` with a bearer token.
Messages are JSON objects with a ``type`` field. See docs/PROTOCOL.md.
"""
from __future__ import annotations

import asyncio
import itertools
import logging
import time
from typing import Any

from fastapi import WebSocket

log = logging.getLogger(__name__)


class AgentLink:
    def __init__(self) -> None:
        self.ws: WebSocket | None = None
        self.agent_info: dict[str, Any] = {}
        self.player_connected = False
        self.last_seen = 0.0
        self.connected_at = 0.0
        self._ids = itertools.count(1)
        self._pending: dict[int, asyncio.Future] = {}
        self._send_lock = asyncio.Lock()

    @property
    def connected(self) -> bool:
        return self.ws is not None

    def status(self) -> dict[str, Any]:
        return {
            "agent": self.connected,
            "player": self.connected and self.player_connected,
            "player_kind": self.agent_info.get("player"),
            "last_seen": self.last_seen,
            "connected_at": self.connected_at,
        }

    async def attach(self, ws: WebSocket, hello: dict[str, Any]) -> None:
        if self.ws is not None:
            try:
                await self.ws.close(code=4000, reason="replaced by a newer agent connection")
            except Exception:  # noqa: BLE001
                pass
        self._drop_pending()
        self.ws = ws
        self.agent_info = hello
        self.player_connected = bool(hello.get("player_connected"))
        self.connected_at = self.last_seen = time.time()

    def _drop_pending(self) -> None:
        """Answers that can't come any more: their connection is gone."""
        for fut in self._pending.values():
            if not fut.done():
                fut.set_exception(ConnectionError("agent disconnected"))
        self._pending.clear()

    def detach(self, ws: WebSocket) -> None:
        if self.ws is ws:
            self.ws = None
            self.player_connected = False
            self._drop_pending()

    async def send(self, msg: dict[str, Any]) -> bool:
        ws = self.ws
        if ws is None:
            return False
        try:
            async with self._send_lock:
                await ws.send_json(msg)
            return True
        except Exception as e:  # noqa: BLE001
            log.warning("send to agent failed: %r", e)
            return False

    async def request(self, msg: dict[str, Any], timeout: float = 6.0) -> dict[str, Any]:
        """Send a message that expects a reply carrying the same ``id``."""
        if self.ws is None:
            raise ConnectionError("agent offline")
        rid = next(self._ids)
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self._pending[rid] = fut
        try:
            if not await self.send({**msg, "id": rid}):
                raise ConnectionError("agent offline")
            return await asyncio.wait_for(fut, timeout)
        finally:
            self._pending.pop(rid, None)

    async def command(self, action: str, timeout: float = 8.0, **args: Any) -> dict[str, Any]:
        return await self.request({"type": "cmd", "action": action, "args": args}, timeout=timeout)

    def resolve_reply(self, msg: dict[str, Any]) -> None:
        fut = self._pending.get(msg.get("id"))  # type: ignore[arg-type]
        if fut and not fut.done():
            fut.set_result(msg)
