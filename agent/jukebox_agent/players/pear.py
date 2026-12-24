"""Pear Desktop (github.com/pear-devs/pear-desktop) via its API Server plugin.

Endpoints used (from the plugin source, src/plugins/api-server, API v1):
  POST /auth/{clientId}                      -> {accessToken}  (JWT, Bearer)
  GET  /api/v1/ws?token=...                  realtime: PLAYER_INFO, VIDEO_CHANGED,
                                             PLAYER_STATE_CHANGED, POSITION_CHANGED, VOLUME_CHANGED
  GET  /api/v1/song                          current song (204 when none)
  GET  /api/v1/queue                         raw queue
  POST /api/v1/queue {videoId, insertPosition: INSERT_AFTER_CURRENT_VIDEO|INSERT_AT_END}
  PATCH /api/v1/queue {index}                jump to queue index
  POST /api/v1/next | /play | /pause
  POST /api/v1/volume {volume}               0-100
  POST /api/v1/seek-to {seconds}
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from pathlib import Path
from typing import Any

import httpx
import websockets

from .base import Emit, PlayerError

log = logging.getLogger("agent.pear")
CLIENT_ID = "party-jukebox-agent"


def _song_to_track(song: dict[str, Any], position: float | None = None, is_playing: bool | None = None) -> dict[str, Any]:
    return {
        "type": "track",
        "video_id": song.get("videoId"),
        "title": song.get("alternativeTitle") or song.get("title") or "",
        "artist": song.get("artist") or "",
        "duration": int(song.get("songDuration") or 0),
        "album": song.get("album"),
        "thumbnail": song.get("imageSrc"),
        "position": float(position if position is not None else song.get("elapsedSeconds") or 0),
        "is_playing": bool(is_playing if is_playing is not None else not song.get("isPaused", False)),
    }


def _renderer(item: dict[str, Any]) -> dict[str, Any]:
    return item.get("playlistPanelVideoRenderer") or (
        (item.get("playlistPanelVideoWrapperRenderer") or {}).get("primaryRenderer", {}).get("playlistPanelVideoRenderer")
    ) or {}


def queue_video_ids(queue: dict[str, Any]) -> tuple[list[str], int]:
    """Return (video ids in queue order, index of the selected item or -1)."""
    ids, sel = [], -1
    for i, item in enumerate(queue.get("items") or []):
        r = item.get("playlistPanelVideoRenderer") or (
            (item.get("playlistPanelVideoWrapperRenderer") or {}).get("primaryRenderer", {}).get("playlistPanelVideoRenderer")
        ) or {}
        ids.append(r.get("videoId"))
        if r.get("selected"):
            sel = i
    return ids, sel


def _len_seconds(text: str | None) -> int:
    try:
        n = 0
        for part in (text or "").split(":"):
            n = n * 60 + int(part)
        return n
    except ValueError:
        return 0


def queue_counterparts(queue: dict[str, Any], limit: int | None = None) -> list[dict[str, Any]]:
    """YouTube Music's own song <-> official video pairs from the (signed-in) queue.

    Each wrapper item carries the counterpart video plus a segmentMap saying which part of the
    song lines up with which part of the video, the same data YTM uses for its Song/Video toggle.
    With a limit, the songs around the current one come first: in a long queue the first entries are
    songs played hours ago, and the new ones (the ones the TV needs) never made the cut.
    """
    out = []
    items = queue.get("items") or []
    _, sel = queue_video_ids(queue)
    start = max(0, sel - 2)
    for item in items[start:] + items[:start][::-1]:  # then the most recently played
        if limit is not None and len(out) >= limit:
            break
        w = item.get("playlistPanelVideoWrapperRenderer")
        if not w:
            continue
        prim = (w.get("primaryRenderer") or {}).get("playlistPanelVideoRenderer") or {}
        for cp in w.get("counterpart") or []:
            cv = (cp.get("counterpartRenderer") or {}).get("playlistPanelVideoRenderer") or {}
            segs = []
            for seg in (cp.get("segmentMap") or {}).get("segment") or []:
                try:
                    segs.append([int(seg["primaryVideoStartTimeMilliseconds"]) / 1000,
                                 int(seg["counterpartVideoStartTimeMilliseconds"]) / 1000,
                                 int(seg["durationMilliseconds"]) / 1000])
                except (KeyError, ValueError, TypeError):
                    continue
            if prim.get("videoId") and cv.get("videoId") and segs:
                out.append({"video_id": prim["videoId"], "mv_id": cv["videoId"],
                            "mv_duration": _len_seconds(((cv.get("lengthText") or {}).get("runs") or [{}])[0].get("text")),
                            "segments": segs})
            break
    return out


class PearPlayer:
    name = "pear"
    RESTART = 8.0  # away longer than this, Pear was restarted (a dropped connection is back in a second or two)
    JUMP = 1.5  # seconds of disagreement before Pear's whole-second position overrides our clock

    def __init__(self, base_url: str = "http://127.0.0.1:26538", state_dir: Path | None = None):
        self.base = base_url.rstrip("/")
        self.http = httpx.AsyncClient(base_url=self.base, timeout=6.0)
        self.state_dir = state_dir or Path(".")
        self.token_file = self.state_dir / "pear_token.txt"
        self.token: str | None = self.token_file.read_text().strip() if self.token_file.exists() else None
        self.connected = False
        self._track: dict[str, Any] | None = None
        self._pos_at = time.time()
        self._lost_at: float | None = None
        self.vol: int | None = None
        self.standby = False  # another agent is running this Pear: leave its queue alone
        self._changed = asyncio.Event()
        self._last_video: str | None = None
        self._starts: list[str] = []  # songs that came on lately, in order
        self._emit: Emit | None = None
        self._q_cache: tuple[float, dict[str, Any]] | None = None
        self._pairs_task: asyncio.Task | None = None
        # One queue change at a time: overlapping inserts from retried commands each added a copy of the song.
        self._queue_lock = asyncio.Lock()

    # ----------------------------------------------------------- auth/http
    async def _auth(self) -> None:
        log.info("requesting Pear API token (approve the dialog in Pear if it appears)")
        r = await self.http.post(f"/auth/{CLIENT_ID}", timeout=120)  # user may need to click "Allow"
        if r.status_code != 200:
            raise PlayerError(f"Pear refused auth ({r.status_code}). Allow 'party-jukebox-agent' in Pear.")
        self.token = r.json()["accessToken"]
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.token_file.write_text(self.token)

    async def _req(self, method: str, path: str, **kw: Any) -> httpx.Response:
        for attempt in range(2):
            if not self.token:
                await self._auth()
            if method != "GET" and path.startswith("/queue"):
                # we're changing the queue (even a request that times out may land): forget the last read
                self._q_cache = None
            r = await self.http.request(method, f"/api/v1{path}",
                                        headers={"Authorization": f"Bearer {self.token}"}, **kw)
            if r.status_code in (401, 403) and attempt == 0:
                self.token = None
                continue
            if r.status_code >= 400:
                raise PlayerError(f"{method} {path} -> {r.status_code} {r.text[:200]}")
            return r
        raise PlayerError("auth failed")

    # ----------------------------------------------------------- run loop
    def current(self) -> dict[str, Any] | None:
        if not self._track:
            return None
        t = dict(self._track)
        if t.get("is_playing"):
            t["position"] = t["position"] + (time.time() - self._pos_at)
        return t

    async def run(self, emit: Emit) -> None:
        backoff = 1.0
        while True:
            try:
                if not self.token:
                    await self._auth()
                url = self.base.replace("http", "ws", 1) + f"/api/v1/ws?token={self.token}"
                async with websockets.connect(url, open_timeout=8, ping_interval=20, ping_timeout=20,
                                              max_size=4 * 1024 * 1024) as ws:
                    self.connected = True
                    backoff = 1.0
                    log.info("connected to Pear at %s", self.base)
                    await emit({"type": "player_status", "connected": True})
                    async for raw in ws:
                        await self._on_message(json.loads(raw), emit)
            except websockets.InvalidStatus as e:
                log.warning("Pear rejected websocket (%s); re-authenticating", e)
                self.token = None
            except (TimeoutError, OSError, httpx.HTTPError, websockets.WebSocketException, PlayerError) as e:
                if self.connected or backoff <= 1:
                    log.warning("Pear not reachable (%s). Is Pear running with the API Server plugin on?", e)
            except Exception:  # noqa: BLE001
                log.exception("unexpected Pear error")
            if self.connected:
                self.connected = False
                self._lost_at = time.time()
                await emit({"type": "player_status", "connected": False})
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 10)

    async def _on_message(self, m: dict[str, Any], emit: Emit) -> None:
        """Track the song position on our own clock.

        Measured on Pear 3.12.1: it sends no POSITION_CHANGED during normal playback (its progress-bar
        watcher no longer sees YouTube Music's updates), and positions it re-sends (PLAYER_INFO on connect,
        GET /song) can be stale. Only the song change itself is a reliable timing mark, plus whole-second
        positions on play/pause. So the clock starts at VIDEO_CHANGED and Pear's numbers only move it when
        they disagree by more than JUMP seconds (a real seek or a stall), never for rounding noise.
        """
        t, vol = m.get("type"), m.get("volume")
        if isinstance(vol, (int, float)) and int(vol) != self.vol:
            self.vol = int(vol)
            await emit({"type": "volume", "volume": self.vol})
        if t == "PLAYER_INFO" and not m.get("song"):
            self._track = self._last_video = None  # just started, nothing loaded
            await emit({"type": "empty"})
        elif t in ("PLAYER_INFO", "VIDEO_CHANGED") and m.get("song"):
            tr = _song_to_track(m["song"], m.get("position"), m.get("isPlaying", True if t == "VIDEO_CHANGED" else None))
            same = self._track is not None and self._track.get("video_id") == tr["video_id"]
            if t == "PLAYER_INFO":
                back, away = self._lost_at is not None, time.time() - (self._lost_at or time.time())
                self._lost_at = None
                if same and away < self.RESTART:
                    # A re-send for the song we're already timing: its position may be stale, but whether it's
                    # playing can be news.
                    if not back and tr["is_playing"] == self._track.get("is_playing"):
                        return
                    self._track, self._pos_at = {**self.current(), "is_playing": tr["is_playing"]}, time.time()
                    await emit(self.current())
                    return
            if t == "VIDEO_CHANGED":
                tr["is_playing"] = True
                tr["position"] = 0.0
            self._track, self._pos_at = tr, time.time()
            self._last_video = tr["video_id"]
            self._starts = [*self._starts[-20:], tr["video_id"]]
            self._changed.set()
            await emit(tr)
            self._send_pairs_soon(emit)
        elif t in ("PLAYER_STATE_CHANGED", "POSITION_CHANGED"):
            if not self._track:
                return
            own = self.current()["position"]
            playing = bool(m.get("isPlaying")) if t == "PLAYER_STATE_CHANGED" else self._track.get("is_playing", True)
            reported = m.get("position")
            pos, jumped = own, False
            if isinstance(reported, (int, float)) and reported > 0:
                guess = float(reported) + 0.5  # Pear floors to whole seconds
                if abs(guess - own) > self.JUMP:
                    pos, jumped = guess, True
            self._track["position"] = pos
            self._track["is_playing"] = playing
            self._pos_at = time.time()
            await emit({"type": "position", "position": pos, "is_playing": playing, "seeked": jumped})

    def hello_sent(self) -> None:
        """The server may have restarted and forgotten the song/video pairs."""
        if self._track and self._emit:
            self._send_pairs_soon(self._emit)

    async def _queue(self, max_age: float = 0.0) -> dict[str, Any]:
        """Pear's queue (it grows past 1 MB over a night): reuse a read younger than max_age seconds."""
        if max_age and self._q_cache and time.time() - self._q_cache[0] <= max_age:
            return self._q_cache[1]
        r = await self._req("GET", "/queue")
        q = (r.json() if r.status_code == 200 else {}) or {}
        self._q_cache = (time.time(), q)
        return q

    def _send_pairs_soon(self, emit: Emit, delay: float = 1.5) -> None:
        """Read the queue shortly after it changes and pass any new song/video pairs on."""
        if self._pairs_task and not self._pairs_task.done():
            return

        async def go() -> None:
            await asyncio.sleep(delay)
            try:
                q = await self._queue(max_age=5)
                pairs = queue_counterparts(q, limit=80)
            except Exception as e:  # noqa: BLE001 - optional extra; never break playback
                log.debug("queue read for video pairs failed: %s", e)
                return
            if pairs:  # sent whole each time: the server may have restarted and forgotten them
                await emit({"type": "video_pairs", "items": pairs})
            await self._trim_played(q)

        self._emit = emit
        self._pairs_task = asyncio.create_task(go())

    KEEP_PLAYED = 25  # songs kept before the current one in Pear's queue
    TRIM_PER_SONG = 8

    async def _trim_played(self, q: dict[str, Any]) -> None:
        """Every hand-off adds to Pear's queue and nothing leaves it: by late evening it held 239 songs (3.8 MB
        per read, ~1 s of Pear's time each) and Pear's page bogged down. Take a few already-played songs off
        the front after each song change, so it stays small."""
        ids, sel = queue_video_ids(q)
        if self.standby or sel < 0 or ids[sel] != self._last_video:
            return  # Pear's "selected" mark isn't on what's playing: don't trust the indexes
        n = min(self.TRIM_PER_SONG, sel - self.KEEP_PLAYED)
        for _ in range(max(0, n)):
            try:
                # one at a time, so a skip never waits long; under the lock, because taking a song off the
                # front moves all the others, and a skip that had just found its song would start the next one
                async with self._queue_lock:
                    await self._req("DELETE", "/queue/0")
            except Exception as e:  # noqa: BLE001 - tidy-up only
                log.debug("queue trim failed: %s", e)
                return
        if n > 0:
            self._q_cache = None

    # ----------------------------------------------------------- commands
    async def _wait_for_video(self, video_id: str, timeout: float, give_up_on_other: bool = False) -> bool:
        """Wait for video_id to start. With give_up_on_other, stop as soon as a different song starts: YouTube
        Music skipped ours (or went somewhere else), so waiting out the timeout only keeps the room waiting."""
        end = time.time() + timeout
        before = self._last_video
        while time.time() < end:
            if self._last_video == video_id:
                return True
            if give_up_on_other and self._last_video not in (before, video_id):
                return False
            self._changed.clear()
            try:
                await asyncio.wait_for(self._changed.wait(), timeout=max(0.05, end - time.time()))
            except TimeoutError:
                pass
        return self._last_video == video_id

    async def _check_inserted(self, video_id: str, wait: float = 0.0, ahead_only: bool = True) -> int | None:
        """YouTube Music inserts region-blocked songs as dead entries (no title, `unplayableText`) and then
        silently skips them, playing whatever is after. Catch that, take the dead entry out, and report it.
        Returns the entry's index (the copy right after the current song), or None if it isn't there (yet:
        an insert takes Pear about a second; `wait` re-reads until then)."""
        end = time.time() + wait
        while True:
            q = await self._queue()
            items = q.get("items") or []
            ids, sel = queue_video_ids(q)
            spots = [i for i, v in enumerate(ids) if v == video_id and (i > sel or not ahead_only)]
            # An insert lands right after the current song. A copy further down is another one (autoplay's own list
            # may hold it), so that doesn't count until the time is up.
            if sel + 1 in spots or time.time() >= end:
                break
            await asyncio.sleep(0.5)  # each read is the whole queue: don't hammer Pear while it's inserting
        if not spots:
            return None
        idx = min(spots, key=lambda i: (i <= sel, abs(i - (sel + 1))))
        rend = _renderer(items[idx])
        if rend.get("unplayableText") or not rend.get("title"):
            try:
                await self._req("DELETE", f"/queue/{idx}")
            except PlayerError as e:
                log.warning("could not remove dead queue entry %s: %s", video_id, e)
            raise PlayerError(f"unplayable: {video_id} is not available on YouTube Music here")
        return idx

    async def _already_next(self, video_id: str) -> bool:
        """Is video_id already the entry right after the current song? (A command retried after a timeout:
        Pear did the insert, it was just slow to say so.)"""
        ids, sel = queue_video_ids(await self._queue(max_age=5))
        return sel >= 0 and sel + 1 < len(ids) and ids[sel + 1] == video_id

    async def _insert_next(self, video_id: str, wait: float) -> int | None:
        """Put video_id right after the current song, unless it's there already. Returns its queue index."""
        if not await self._already_next(video_id):
            # Verified against Pear 3.12: INSERT_AT_END lands past the loaded part of a long
            # queue, so always insert right after the current item.
            await self._req("POST", "/queue", json={"videoId": video_id, "insertPosition": "INSERT_AFTER_CURRENT_VIDEO"})
            self._q_cache = None
        # Wait until the entry shows up, and never start a dead one.
        return await self._check_inserted(video_id, wait=wait)

    async def queue_next(self, video_id: str, **meta: Any) -> None:
        async with self._queue_lock:
            await self._insert_next(video_id, wait=2.0)
        self._spawn_cleanup(video_id)
        if self._emit:
            self._send_pairs_soon(self._emit)

    async def play_now(self, video_id: str, **meta: Any) -> None:
        async with self._queue_lock:
            await self._play_now(video_id)

    async def _play_now(self, video_id: str) -> None:
        idx = await self._insert_next(video_id, wait=3.0)
        before = self._last_video
        self._starts = []
        # Jump straight to it. Measured Dec 13 on Pear 3.12.1: POST /next answers 204 and does nothing, so going
        # through "next" first cost a 6 s timeout on every skip. Selecting the queue entry starts it in ~1 s.
        if idx is not None:
            await self._req("PATCH", "/queue", json={"index": idx})
        else:
            await self._jump_to(video_id)
        if not await self._wait_for_video(video_id, 8, give_up_on_other=True):
            log.warning("play_now: %s didn't start; jumping to it again", video_id)
            await self._jump_to(video_id)
            if not await self._wait_for_video(video_id, 5, give_up_on_other=True):
                await self._check_inserted(video_id, ahead_only=False)  # dead by now? then say so ("unplayable: ...")
                other = next((v for v in self._starts if v not in (before, video_id)), None)
                if other:
                    # responsive, but it played something else in its place: it skipped ours. (What's on by now
                    # says nothing: the second try may have landed back on the song that was on before.)
                    await self._take_out(video_id)
                    raise PlayerError(f"player skipped the song (it played {other})")
                raise PlayerError("player did not start the song (no response)")
        await self._req("POST", "/play")
        self._spawn_cleanup(video_id)

    async def _take_out(self, video_id: str) -> None:
        """Copies of a song that was skipped only get in the way later."""
        try:
            for _ in range(4):
                ids, sel = queue_video_ids(await self._queue())
                idx = next((i for i in range(len(ids) - 1, -1, -1) if ids[i] == video_id and i != sel), None)
                if idx is None:
                    return
                await self._req("DELETE", f"/queue/{idx}")
        except Exception as e:  # noqa: BLE001 - tidy-up only
            log.debug("could not take %s out of the queue: %s", video_id, e)
        finally:
            self._q_cache = None

    def _spawn_cleanup(self, video_id: str) -> None:
        """A song handed earlier as "next" and then started directly, or handed twice because Pear was slow to
        show it, sits in Pear's queue twice in a row: take the spare copy out so it doesn't play again."""
        async def go() -> None:
            try:
                await asyncio.sleep(1.0)
                async with self._queue_lock:
                    ids, sel = queue_video_ids(await self._queue())
                    at = next((i for i in (sel, sel + 1) if ids[i:i + 2] == [video_id, video_id]), None)
                    if sel >= 0 and at is not None:
                        await self._req("DELETE", f"/queue/{at + 1}")
                        self._q_cache = None
            except Exception as e:  # noqa: BLE001 - tidy-up only
                log.debug("queue tidy-up failed: %s", e)

        self._cleanup_task = asyncio.create_task(go())

    async def _jump_to(self, video_id: str) -> None:
        r = await self._req("GET", "/queue")
        q = r.json() if r.status_code == 200 else {}
        ids, sel = queue_video_ids(q or {})
        # The nearest copy after the current song, else the nearest before it. Not the first in the queue: one that
        # was skipped long ago would start whatever followed it then.
        spots = [i for i, v in enumerate(ids) if v == video_id]
        if not spots:
            raise PlayerError("song not found in player queue")
        await self._req("PATCH", "/queue", json={"index": min(spots, key=lambda i: (i <= sel, abs(i - sel)))})

    async def next(self) -> None:
        # POST /next is a no-op on Pear 3.12.1: select the entry after the current one instead.
        async with self._queue_lock:
            ids, sel = queue_video_ids(await self._queue())
            if 0 <= sel < len(ids) - 1 and ids[sel] == self._last_video:
                await self._req("PATCH", "/queue", json={"index": sel + 1})
            else:
                await self._req("POST", "/next")

    async def play(self) -> None:
        await self._req("POST", "/play")

    async def pause(self) -> None:
        await self._req("POST", "/pause")

    async def volume(self, volume: int) -> None:
        await self._req("POST", "/volume", json={"volume": int(volume)})

    async def seek(self, seconds: float) -> None:
        await self._req("POST", "/seek-to", json={"seconds": float(seconds)})
