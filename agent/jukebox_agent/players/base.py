"""Player backend interface. Pear Desktop and the mock player both implement it."""
from __future__ import annotations

from typing import Any, Protocol
from collections.abc import Awaitable, Callable

# Normalised events a player emits (sent to the server as-is):
#   {"type": "player_status", "connected": bool}
#   {"type": "empty"}  connected, but no song is loaded (just started)
#   {"type": "track", "video_id", "title", "artist", "duration", "album", "thumbnail", "position", "is_playing"}
#   {"type": "volume", "volume": int}
#   {"type": "position", "position": float, "is_playing": bool, "seeked"?: bool}
Emit = Callable[[dict[str, Any]], Awaitable[None]]


class PlayerError(Exception):
    pass


class Player(Protocol):
    name: str
    connected: bool
    vol: int | None  # 0-100, once known
    standby: bool  # another agent is in charge: leave the queue alone

    async def run(self, emit: Emit) -> None:
        """Connect, keep reconnecting forever, and emit normalised events."""

    def current(self) -> dict[str, Any] | None:
        """The last known 'track' event (with up-to-date position), if any."""

    async def queue_next(self, video_id: str, **meta: Any) -> None: ...

    async def play_now(self, video_id: str, **meta: Any) -> None: ...

    async def next(self) -> None: ...

    async def play(self) -> None: ...

    async def pause(self) -> None: ...

    async def volume(self, volume: int) -> None: ...

    async def seek(self, seconds: float) -> None: ...
