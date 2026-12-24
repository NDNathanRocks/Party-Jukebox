"""A mock player that behaves like Pear (queue, next, position ticks) without any audio.

Used for development, tests and the party simulation. ``speed`` makes songs play
faster than real time; ``chaos`` randomly drops the "player connection".
"""
from __future__ import annotations

import asyncio
import logging
import random
import time
from typing import Any

from .base import Emit, PlayerError

log = logging.getLogger("agent.mock")


class MockPlayer:
    name = "mock"

    def __init__(self, speed: float = 1.0, chaos: float = 0.0, autoplay: bool = True, seed: int | None = None):
        self.speed = speed
        self.chaos = chaos  # probability per second of a simulated disconnect
        self.autoplay = autoplay
        self.unplayable: set[str] = set()  # ids that behave like region-blocked songs in Pear
        # ids YouTube Music accepts into the queue but then silently skips (a region block that only
        # shows when the song's turn comes); play_now can't start them either
        self.silent_dead: set[str] = set()
        self.fail_next_commands = 0  # make the next N play_now/next commands fail (a hiccup)
        self.rng = random.Random(seed)
        self.connected = False
        self.queue: list[dict[str, Any]] = []  # tracks after the current one
        self.cur: dict[str, Any] | None = None
        self.pos = 0.0
        self.playing = False
        self.vol: int | None = 70
        self.standby = False
        self._emit: Emit | None = None
        self._down_until = 0.0
        self.log: list[tuple[float, str, str]] = []  # (time, event, video_id)

    def current(self) -> dict[str, Any] | None:
        if not self.cur:
            return None
        return {"type": "track", **self.cur, "position": self.pos, "is_playing": self.playing}

    def _require(self) -> None:
        if not self.connected:
            raise PlayerError("mock player offline")

    async def run(self, emit: Emit) -> None:
        self._emit = emit
        self.connected = True
        await emit({"type": "player_status", "connected": True})
        await emit(self.current() or {"type": "empty"})
        tick = 0.25
        last = time.monotonic()
        last_pos_emit = 0.0
        while True:
            await asyncio.sleep(tick)
            now = time.monotonic()
            dt = (now - last) * self.speed
            last = now
            if self.chaos and self.connected and self.rng.random() < self.chaos * tick:
                self.connected = False
                self._down_until = now + self.rng.uniform(2, 8)
                log.warning("mock: simulated player disconnect")
                await emit({"type": "player_status", "connected": False})
                continue
            if not self.connected:
                if now >= self._down_until:
                    self.connected = True
                    log.warning("mock: player back")
                    await emit({"type": "player_status", "connected": True})
                    await emit(self.current() or {"type": "empty"})
                continue
            if self.cur and self.playing:
                self.pos += dt
                if self.pos >= self.cur["duration"]:
                    await self._advance()
                elif now - last_pos_emit >= 1.0 / max(1.0, min(self.speed, 4.0)):
                    last_pos_emit = now
                    await emit({"type": "position", "position": round(self.pos, 2), "is_playing": True})

    async def _advance(self) -> None:
        if self.cur:
            self.log.append((time.time(), "end", self.cur["video_id"]))
        while self.queue and self.queue[0]["video_id"] in self.silent_dead:
            self.queue.pop(0)  # YouTube Music skips the dead entry without a word
        if self.queue:
            self.cur = self.queue.pop(0)
        elif self.autoplay and self.cur:
            # imitate YouTube Music radio: play some unrelated track
            n = self.rng.randint(1000, 9999)
            self.cur = {"video_id": f"auto{n:07d}", "title": f"Autoplay {n}", "artist": "Radio", "duration": 180,
                        "album": None, "thumbnail": None}
        else:
            self.cur = None
            self.playing = False
            if self._emit:
                await self._emit({"type": "position", "position": self.pos, "is_playing": False})
            return
        self.pos = 0.0
        self.playing = True
        self.log.append((time.time(), "start", self.cur["video_id"]))
        if self._emit:
            await self._emit(self.current())

    @staticmethod
    def _meta(video_id: str, meta: dict[str, Any]) -> dict[str, Any]:
        return {"video_id": video_id, "title": meta.get("title") or video_id, "artist": meta.get("artist") or "",
                "duration": int(meta.get("duration") or 200), "album": None, "thumbnail": meta.get("thumbnail")}

    def _check_playable(self, video_id: str) -> None:
        if video_id in self.unplayable:
            raise PlayerError(f"unplayable: {video_id} is not available on YouTube Music here")

    async def queue_next(self, video_id: str, **meta: Any) -> None:
        self._require()
        self._check_playable(video_id)
        if self.queue and self.queue[0]["video_id"] == video_id:
            return  # already lined up (the Pear player checks this too)
        self.queue.insert(0, self._meta(video_id, meta))

    def _hiccup(self) -> None:
        if self.fail_next_commands > 0:
            self.fail_next_commands -= 1
            raise PlayerError("player did not respond")

    async def play_now(self, video_id: str, **meta: Any) -> None:
        self._require()
        self._hiccup()
        self._check_playable(video_id)
        self.queue.insert(0, self._meta(video_id, meta))
        await self._advance()
        if video_id in self.silent_dead:
            raise PlayerError(f"player skipped the song (it played {self.cur and self.cur['video_id']})")

    async def next(self) -> None:
        self._require()
        self._hiccup()
        await self._advance()

    async def play(self) -> None:
        self._require()
        if self.cur:
            self.playing = True
            if self._emit:
                await self._emit({"type": "position", "position": self.pos, "is_playing": True})

    async def pause(self) -> None:
        self._require()
        self.playing = False
        if self._emit:
            await self._emit({"type": "position", "position": self.pos, "is_playing": False})

    async def volume(self, volume: int) -> None:
        self._require()
        self.vol = volume

    async def seek(self, seconds: float) -> None:
        self._require()
        self.pos = seconds
        if self._emit:
            await self._emit({"type": "position", "position": self.pos, "is_playing": self.playing, "seeked": True})
