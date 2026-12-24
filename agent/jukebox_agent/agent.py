"""The home agent: connects out to the cloud server and drives the local player.

* Authenticated with a bearer token (AGENT_TOKEN), over wss://.
* Reconnects forever with backoff; the player connection is independent.
* Keeps the free-tier server awake with a light HTTP ping.
* Stores the server's party snapshots on disk and offers them back after a
  server restart, so the queue survives.
* Carries the party on alone, in the right order, while the cloud is unreachable.
* Can run catalogue lookups for the server from this (residential) IP.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import random
import sys
import time
from dataclasses import asdict, is_dataclass
from pathlib import Path
from typing import Any

import httpx
import websockets

from .players.base import Player, PlayerError

log = logging.getLogger("agent")
VERSION = "1.2.0"
REPLACED = 4000  # the server's close code when a newer agent connects


def _jsonable(x: Any) -> Any:
    if is_dataclass(x):
        return _jsonable(asdict(x))
    if isinstance(x, dict):
        return {k: _jsonable(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_jsonable(v) for v in x]
    return x


class Agent:
    def __init__(self, server_url: str, token: str, player: Player, state_dir: Path,
                 keepalive_seconds: float = 240, catalog: Any = None):
        self.server = server_url.rstrip("/")
        self.ws_url = self.server.replace("https://", "wss://").replace("http://", "ws://") + "/ws/agent"
        self.token = token
        self.player = player
        self.state_dir = state_dir
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.snapshot_file = self.state_dir / "snapshot.json"
        self.keepalive = keepalive_seconds
        self.standby_check = 15.0
        self.catalog = catalog
        self.ws: Any = None
        self.server_connected = False
        self._out: asyncio.Queue[str] = asyncio.Queue()  # what's still to be sent to the server
        self.replaced = False  # another agent took over: keep out of its way
        self._stop = asyncio.Event()
        self.hints: list[dict[str, Any]] = []  # what to play next, in order, if the cloud goes away
        self.clock = time.monotonic
        self._heard = 0.0  # when the server last said anything
        self._started: list[tuple[float, str]] = []  # every song that started, and when
        self._tried: dict[str, int] = {}  # songs we queued during an outage, or that failed: how often
        self._lined_up_during: str | None = None  # the song that was on when the next one was last lined up
        self._tasks: set[asyncio.Task] = set()
        self._filler: dict[str, Any] | None = None

    @property
    def next_hint(self) -> dict[str, Any] | None:
        return self.hints[0] if self.hints else None

    # ---------------------------------------------------------------- I/O
    async def emit(self, msg: dict[str, Any]) -> None:
        """Called by the player for every event; forwarded if the server is connected."""
        if msg.get("type") == "track" and (not self._started or self._started[-1][1] != msg["video_id"]):
            self._started = [*self._started[-49:], (self.clock(), msg["video_id"])]
        if self.ws is not None:  # never waits: a dying connection must not hold up the player
            self._out.put_nowait(json.dumps(msg))

    async def _write(self) -> None:
        while True:
            text = await self._out.get()
            try:
                await self.ws.send(text)
            except Exception:  # noqa: BLE001 - connection loop will notice and reconnect
                pass

    def heard_from_server(self) -> None:
        self._heard = self.clock()
        self._tried.clear()

    def played_unreported(self, now_id: str | None = None) -> list[str]:
        """Songs that started after we last heard from the server, so it may not know (a dead line takes up to
        50 s to notice). Reported at every hello until the server answers. The current song is announced
        separately. A few seconds of overlap do no harm: the server ignores songs that aren't waiting."""
        return [v for at, v in self._started if at > self._heard - 5 and v != now_id]

    def load_snapshot(self) -> dict[str, Any] | None:
        try:
            if self.snapshot_file.exists():
                return json.loads(self.snapshot_file.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            log.warning("snapshot unreadable; ignoring")
        return None

    def save_snapshot(self, data: dict[str, Any]) -> None:
        # The server leaves the (large) filler playlist out when it hasn't changed: keep the one we have.
        f = data.get("filler")
        if isinstance(f, dict) and f.get("same"):
            if self._filler is None:
                self._filler = (self.load_snapshot() or {}).get("filler")
            if self._filler is not None:
                data["filler"] = {**self._filler, "index": f.get("index", 0)}
            else:
                data.pop("filler", None)
        elif isinstance(f, dict):
            self._filler = f
        tmp = self.snapshot_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        os.replace(tmp, self.snapshot_file)

    # ---------------------------------------------------------------- run
    async def run(self) -> None:
        tasks = [asyncio.create_task(self.player.run(self.emit)), asyncio.create_task(self._server_loop()),
                 asyncio.create_task(self._keepalive_loop()), asyncio.create_task(self._autopilot_loop())]
        try:
            await self._stop.wait()
        finally:
            for t in tasks:
                t.cancel()

    def stop(self) -> None:
        self._stop.set()

    async def _autopilot_loop(self) -> None:
        """While the cloud is unreachable, queue the next song ourselves as each one is about to end. A dead line
        can take 50 s to notice, so we also step in, later, when the server should have handed one over but didn't.

        The server keeps us told what should play next (``next_hint``: the next dozen, in order), so the music
        never stops and YouTube's autoplay never takes over, even if the internet is out for a while. What
        played is reported when we reconnect, so nothing plays twice.
        """
        while True:
            await asyncio.sleep(1)
            try:
                cur = self.player.current()
                if not self.player.connected or self.replaced:
                    continue
                if not cur or not cur.get("is_playing") or not cur.get("duration"):
                    continue
                if self._lined_up_during == cur["video_id"]:
                    continue  # ours is lined up already
                done = {cur["video_id"], *self.played_unreported()}
                hint = next((h for h in self.hints if h["video_id"] not in done
                             and self._tried.get(h["video_id"], 0) < 3), None)
                if not hint:
                    continue
                lead = (5 if self.server_connected else 12) * max(1.0, getattr(self.player, "speed", 1.0) / 6)  # mock players run fast
                if cur["duration"] - cur["position"] <= lead:
                    log.warning("nothing from the server: queueing %s myself", hint.get("title"))
                    vid = hint["video_id"]
                    try:
                        await self.player.queue_next(**{k: hint.get(k) for k in ("video_id", "title", "artist", "duration", "thumbnail")})
                    except PlayerError as e:
                        # it can't play here: on to the next one. A hiccup gets a few more goes.
                        self._tried[vid] = 3 if "unplayable" in str(e) else self._tried.get(vid, 0) + 1
                        raise
                    self._tried[vid] = 3
                    self._lined_up_during = cur["video_id"]
            except Exception as e:  # noqa: BLE001
                log.warning("autopilot failed: %r", e)

    async def _keepalive_loop(self) -> None:
        async with httpx.AsyncClient(timeout=30) as http:
            while True:
                try:
                    await http.get(f"{self.server}/healthz")
                except Exception as e:  # noqa: BLE001
                    log.debug("keepalive failed: %r", e)
                await asyncio.sleep(self.keepalive)

    async def _server_loop(self) -> None:
        backoff = 1.0
        while True:
            writer: asyncio.Task | None = None
            try:
                async with websockets.connect(
                    self.ws_url, additional_headers={"Authorization": f"Bearer {self.token}"},
                    open_timeout=60,  # free-tier server may be waking up
                    ping_interval=20, ping_timeout=30, max_size=8 * 1024 * 1024,
                ) as ws:
                    # From here on nothing the player says is lost: it waits until the hello is out.
                    self.ws, self._out = ws, asyncio.Queue()
                    cur = self.player.current()
                    now_id = cur["video_id"] if cur else None
                    hello = {"type": "hello", "agent_version": VERSION, "player": self.player.name,
                             "player_connected": self.player.connected,
                             "empty": self.player.connected and cur is None, "catalog": self.catalog is not None,
                             "snapshot": self.load_snapshot(),
                             "played_offline": self.played_unreported(now_id)}
                    await ws.send(json.dumps(hello))
                    writer = asyncio.create_task(self._write())
                    self.server_connected = True
                    backoff = 1.0
                    log.info("connected to server %s", self.server)
                    if self.player.vol is not None:
                        await self.emit({"type": "volume", "volume": self.player.vol})
                    cur = self.player.current()  # as it is now, not as it was before the hello
                    if cur and self.player.connected:
                        await self.emit(cur)
                    if hasattr(self.player, "hello_sent"):
                        self.player.hello_sent()
                    async for raw in ws:
                        self.heard_from_server()
                        t = asyncio.create_task(self._handle(json.loads(raw)))
                        self._tasks.add(t)  # asyncio only keeps weak references
                        t.add_done_callback(self._tasks.discard)
            except websockets.InvalidStatus as e:
                code = getattr(e.response, "status_code", "?")
                log.error("server refused connection (%s). Check AGENT_TOKEN and SERVER_URL.", code)
                backoff = max(backoff, 10)
            except websockets.ConnectionClosed as e:
                self.replaced = e.rcvd is not None and e.rcvd.code == REPLACED
                if not self.replaced:
                    log.warning("server connection lost: %r", e)
            except (TimeoutError, OSError, websockets.WebSocketException) as e:
                log.warning("server connection lost/unavailable: %r", e)
            except Exception:  # noqa: BLE001
                log.exception("unexpected server loop error")
            finally:
                self.ws = None
                if writer:
                    writer.cancel()
                if self.server_connected and not self.replaced:
                    log.warning("disconnected from server; reconnecting")
                self.server_connected = False
            if self.replaced:
                await self._stand_by()
            await asyncio.sleep(backoff + random.random())
            backoff = min(backoff * 2, 15)

    async def _stand_by(self) -> None:
        """Two agents running (started by hand and at login, say) would keep throwing each other out."""
        log.error("another agent has taken over. Close one of the two windows. This one waits in case it's needed.")
        self.player.standby = True
        async with httpx.AsyncClient(timeout=30) as http:
            while self.replaced:
                await asyncio.sleep(self.standby_check)
                try:
                    self.replaced = bool((await http.get(f"{self.server}/healthz")).json().get("agent"))
                except (httpx.HTTPError, ValueError):
                    pass  # the server is away: the other agent has it in hand
        self.player.standby = False
        log.info("the other agent is gone: taking over")

    async def _handle(self, msg: dict[str, Any]) -> None:
        t = msg.get("type")
        if t == "cmd":
            await self._command(msg)
        elif t == "snapshot":
            try:
                self.save_snapshot(msg["data"])
            except Exception:  # noqa: BLE001
                log.exception("could not save snapshot")
        elif t == "next_hint":
            one = msg.get("track")
            self.hints = msg.get("tracks") or ([one] if one else [])
        elif t == "ping":
            await self.emit({"type": "pong", "t": msg.get("t")})
        elif t == "rpc":
            await self._rpc(msg)

    async def _command(self, msg: dict[str, Any]) -> None:
        action, args = msg.get("action"), msg.get("args") or {}
        p = self.player
        try:
            if action == "queue_next":
                cur = p.current()
                await p.queue_next(**args)
                self._lined_up_during = cur["video_id"] if cur else None
            elif action == "play_now":
                await p.play_now(**args)
            elif action == "next":
                await p.next()
            elif action == "play":
                await p.play()
            elif action == "pause":
                await p.pause()
            elif action == "volume":
                await p.volume(int(args["volume"]))
            elif action == "seek":
                await p.seek(float(args["seconds"]))
            else:
                raise PlayerError(f"unknown action {action}")
            await self.emit({"type": "ack", "id": msg.get("id"), "ok": True})
        except Exception as e:  # noqa: BLE001
            log.warning("command %s failed: %r", action, e)
            await self.emit({"type": "ack", "id": msg.get("id"), "ok": False, "error": str(e)[:300]})

    async def _rpc(self, msg: dict[str, Any]) -> None:
        if not self.catalog:
            await self.emit({"type": "rpc_result", "id": msg.get("id"), "error": "no catalog on agent"})
            return
        method = msg.get("method")
        if method not in ("search_songs", "search_videos", "get_video", "get_playlist"):
            await self.emit({"type": "rpc_result", "id": msg.get("id"), "error": "bad method"})
            return
        try:
            res = await asyncio.to_thread(getattr(self.catalog, method), *(msg.get("args") or []))
            await self.emit({"type": "rpc_result", "id": msg.get("id"), "result": _jsonable(res)})
        except Exception as e:  # noqa: BLE001
            await self.emit({"type": "rpc_result", "id": msg.get("id"), "error": str(e)[:300]})


def load_catalog() -> Any:
    """Reuse the server's YouTube Music catalogue code (same repo checkout)."""
    root = Path(__file__).resolve().parents[2] / "server"
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    try:
        from app.catalog.ytmusic import YTMusicCatalog  # type: ignore

        return YTMusicCatalog()
    except Exception as e:  # noqa: BLE001
        log.info("catalog fallback disabled: %r", e)
        return None
