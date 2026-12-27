"""The conductor keeps music flowing.

It watches the player (via the home agent) and hands it exactly one song at a
time, a few seconds before the current one ends, so votes decide the order
until the last moment. It also recovers from a late hand-off, a player that
stopped, autoplay sneaking in, and agent/player disconnects.
"""
from __future__ import annotations

import asyncio
import logging
import random
import time
from typing import Any
from collections.abc import Awaitable, Callable

from .agent_link import AgentLink
from .catalog.matcher import SourceTrack
from .catalog.resolver import LookupError_, Resolver
from .engine import NowPlaying, PartyEngine, RuleError
from .lyrics.lrclib import LyricsService
from .models import Track

log = logging.getLogger(__name__)


class Conductor:
    def __init__(self, engine: PartyEngine, link: AgentLink, resolver: Resolver | None,
                 lyrics: LyricsService | None, notify: Callable[[], None],
                 emit: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
                 preload_seconds: float = 12.0, clock: Callable[[], float] = time.time):
        self.engine = engine
        self.link = link
        self.resolver = resolver
        self.lyrics = lyrics
        self.notify = notify
        self.emit = emit
        self.preload = preload_seconds
        self.clock = clock
        self.handed: str | None = None  # video id given to the player as "next"
        self.handed_track: Track | None = None
        self.misses: dict[str, int] = {}  # video id -> times the player was given it but didn't play it
        self.no_starts: dict[str, int] = {}  # times a song was started and didn't come on, though the player answered
        self.fail_streak = 0  # player commands failed in a row: back off so a struggling player isn't hammered
        self.skip_for: str | None = None  # a skip of this (current) video id is owed: retried until it happens
        self.skip_tries = 0
        self._skip_lock = asyncio.Lock()
        self.last_cmd_at = 0.0
        self._pausing = False  # a Pause is on its way to the player
        self.empty_since: float | None = None  # the player says it has no song loaded (it was restarted)
        self._left: tuple[float, float] | None = None  # when the agent went: (the song's started_at, seconds left)
        self._voted_out = 0.0  # started_at of the song the room's votes have already been acted on for
        self.was_playing = False  # the player went away mid-song: it should be playing when it's back
        self.volume: int | None = None  # as the player reports it, or as the host last set it
        self.media: dict[str, Any] = {}  # media for the current track (lyrics, video)
        self.media_cache: dict[str, dict[str, Any]] = {}
        self._swaps: dict[str, int] = {}  # queue item id -> unplayable swaps so far
        self.video_pairs: dict[str, dict[str, Any]] = {}  # audio video_id -> YTM's own video + time map
        self.stopped_since: float | None = None
        self.external_since: float | None = None
        self.last_error = ""
        self._filler_task: asyncio.Task | None = None
        self._busy = asyncio.Lock()
        self._tasks: set[asyncio.Task] = set()

    # ------------------------------------------------------------ helpers
    @property
    def host_paused(self) -> bool:
        return self.engine.host_paused

    @host_paused.setter
    def host_paused(self, paused: bool) -> None:
        self.engine.set_paused(paused)

    def _spawn(self, coro) -> None:
        t = asyncio.create_task(coro)
        self._tasks.add(t)
        t.add_done_callback(self._tasks.discard)

    def estimated_position(self, np: NowPlaying) -> float:
        pos = np.position
        if np.is_playing:
            pos += max(0.0, self.clock() - np.position_at)
        return pos

    def remaining(self, np: NowPlaying) -> float:
        if not np.track.duration:
            return 9999.0
        return np.track.duration - self.estimated_position(np)

    @property
    def ready(self) -> bool:
        return self.link.connected and self.link.player_connected

    def status(self) -> dict[str, Any]:
        return {**self.link.status(), "host_paused": self.host_paused, "handed": self.handed,
                "last_error": self.last_error, "volume": self.volume}

    # ------------------------------------------------------- agent events
    async def on_agent_message(self, msg: dict[str, Any]) -> None:
        t = msg.get("type")
        if t == "player_status":
            was = self.link.player_connected
            self.link.player_connected = bool(msg.get("connected"))
            if was and not self.link.player_connected:
                self.player_gone()
                # Anything we handed may never play. Keep it safe.
                self._release_handed()
            self.notify()
        elif t == "empty":
            self.player_is_empty()
        elif t == "track":
            await self.on_track(msg)
            self._heard_from_player(bool(msg.get("is_playing", True)))
        elif t == "position":
            np = self.engine.now_playing
            if np and self._started_over(np.track.video_id, float(msg.get("position") or 0)):
                await self.on_track({**np.track.to_dict(), **msg, "type": "track"})
                return
            prev = np.is_playing if np else None
            playing = msg.get("is_playing")
            self.engine.update_position(float(msg.get("position") or 0),
                                        bool(playing) if playing is not None else None)
            if np and prev is False and np.is_playing:
                self._resumed_there()
            if np and (prev != np.is_playing or msg.get("seeked")):
                self.notify()
            if np:
                self._heard_from_player(np.is_playing)
            if np:
                await self._emit_position(np)
        elif t == "volume":
            self.volume = max(0, min(100, int(msg.get("volume") or 0)))
            self.notify()
        elif t == "video_pairs":
            await self.on_video_pairs(msg.get("items") or [])

    async def _emit_position(self, np: NowPlaying) -> None:
        if self.emit:
            await self.emit({"type": "pos", "video_id": np.track.video_id, "position": np.position,
                             "position_at": np.position_at, "is_playing": np.is_playing,
                             "server_time": self.clock()}, ("tv", "host"))

    def player_gone(self) -> None:
        np = self.engine.now_playing
        self.was_playing = bool(np and (np.is_playing or self.was_playing) and not self.host_paused)
        self.empty_since = None
        if np and np.is_playing:  # the music stopped with it: the clock must not run on until the song seems over
            self.engine.update_position(self.estimated_position(np), False)

    def agent_gone(self) -> None:
        """The party PC can't be reached. Most likely only the internet is down and the music plays on there, so
        the clock runs on too; but if the PC comes back empty, the song that was on is owed the rest."""
        np = self.engine.now_playing
        self._left = (np.started_at, self.remaining(np)) if np else None
        if self.handed:
            self._release_handed()
        self.notify()

    def forget_handed(self) -> None:
        """The song the player was given isn't wanted any more: another one gets handed over."""
        if self.handed and not self.engine.locked_next and not self.engine.locked_filler:
            self.handed = None

    def player_is_empty(self) -> None:
        self.empty_since = self.clock()
        self.was_playing = False

    def _heard_from_player(self, playing: bool) -> None:
        self.empty_since = None
        if self.was_playing and not playing:
            # Pear was restarted mid-song and came back paused. Nobody asked for that.
            self._spawn(self._press_play())
        self.was_playing = False

    async def _press_play(self) -> None:
        for _ in range(3):
            np = self.engine.now_playing
            if not self.ready or self.host_paused or not np or np.is_playing:
                return
            log.info("the player came back paused: pressing play")
            try:
                await self._command("play")
            except RuleError:
                pass
            await asyncio.sleep(3)

    def _resumed_there(self) -> None:
        """Someone pressed play on the party PC itself: the host's pause is over."""
        if self.host_paused and not self._pausing and not self._busy.locked():  # (busy: we pressed it ourselves)
            self.host_paused = False

    def _started_over(self, vid: str, position: float) -> bool:
        """The song that's on was also next (a playlist of one song, say) and has begun again: a new turn, not
        the same one announced twice."""
        np, E = self.engine.now_playing, self.engine
        nxt = E.locked_next.track if E.locked_next else E.locked_filler
        return bool(np and nxt and np.track.video_id == vid == nxt.video_id
                    and self.estimated_position(np) - position > 10)

    async def on_video_pairs(self, items: list[dict[str, Any]]) -> None:
        """Pear's signed-in queue told us which official video YTM pairs with each song."""
        for it in items[:100]:
            vid = it.get("video_id") if isinstance(it, dict) else None
            if not vid or not isinstance(it.get("mv_id"), str):
                continue
            new = self.video_pairs.get(vid) != it
            self.video_pairs[vid] = it
            if len(self.video_pairs) > 1000:
                self.video_pairs.pop(next(iter(self.video_pairs)))
            cached = self._media_for(vid)
            if new and cached and self.resolver and (cached.get("video") or {}).get("source") != "ytm_pair":
                # Media was looked up before the pair was known: upgrade it (and the TV, if it's playing).
                self._spawn(self._upgrade_video(vid))

    async def _upgrade_video(self, vid: str) -> None:
        pair = self.video_pairs.get(vid)
        cached = self._media_for(vid)
        if not pair or not cached or not self.resolver:
            return
        try:
            video = await self.resolver.paired_video(pair)
        except Exception:  # noqa: BLE001
            return
        if not video:
            return
        cached["video"] = video
        np = self.engine.now_playing
        if np and np.track.video_id == vid:
            self.media = cached
            if self.emit:
                await self.emit({"type": "media", "media": cached}, ("tv", "host"))

    async def on_track(self, msg: dict[str, Any]) -> None:
        vid = msg.get("video_id")
        if not vid:
            return
        np = self.engine.now_playing
        if np and np.track.video_id == vid and not self._started_over(vid, float(msg.get("position") or 0)):
            # Same track re-announced (e.g. agent reconnect): just sync position.
            was = np.is_playing
            self.engine.update_position(float(msg.get("position") or 0), msg.get("is_playing", True))
            if not was and np.is_playing:
                self._resumed_there()
            self.notify()
            await self._emit_position(np)
            if self.current_media() is None:  # we were restarted mid-song: a TV still needs the words and video
                self._spawn(self._load_media(np.track))
            return
        known = self.resolver.known_track(vid) if self.resolver else None
        track = Track(
            video_id=vid,
            title=msg.get("title") or (known.title if known else ""),
            artist=msg.get("artist") or (known.artist if known else ""),
            duration=int(msg.get("duration") or (known.duration if known else 0)),
            album=msg.get("album") or (known.album if known else None),
            thumbnail=msg.get("thumbnail") or (known.thumbnail if known else None),
        )
        missed: Track | None = None
        self.misses.pop(vid, None)  # it plays: an earlier hiccup doesn't count against it
        self.no_starts.pop(vid, None)
        if self.handed == vid:
            self.handed = None
        elif self.handed:
            # We handed the player a song and it played something else: usually YouTube Music silently
            # skipping an entry it can't play here. Never wait on it: the pick stays locked and is handed
            # again (play_now, which checks), and a second miss means it's unplayable.
            missed = self.handed_track
            log.warning("handed %s but the player started %s", self.handed, vid)
            self.handed = None
        # A song that comes on in the middle of one of ours, when nobody skipped and nothing was sent, was started
        # by hand at the PC. (In its first seconds it's more likely ours failed and the player moved on.)
        by_hand = bool(np and not missed and not self.skip_for and not self._busy.locked()
                       and self.remaining(np) > 10 and self.estimated_position(np) > 3)
        self.skip_for, self.skip_tries = None, 0
        prev_source = np.source if np else None
        np = self.engine.track_started(track)
        np.position = float(msg.get("position") or 0)
        np.is_playing = bool(msg.get("is_playing", True))
        if np.is_playing:
            self._resumed_there()
        self.stopped_since = None
        # Only YouTube's autoplay sneaking in after one of *our* songs gets replaced;
        # a song the host starts by hand in Pear is left to finish.
        # (or autoplay that came in while we were already replacing autoplay)
        self.external_since = (self.clock() if np.source == "external"
                               and (prev_source in ("guest", "filler") and not by_hand or missed or self.external_since)
                               else None)
        self.notify()
        if missed:
            await self._missed(missed, background=True)
        self._spawn(self._load_media(np.track))
        if np.source == "guest" and self.emit:
            name = self.engine.guest_name(np.guest_id)
            await self.emit({"type": "event", "kind": "now_playing", "title": np.track.title,
                             "artist": np.track.artist, "by": name, "thumbnail": np.track.thumbnail})

    # -------------------------------------------------------------- loop
    async def run(self) -> None:
        while True:
            try:
                await self.tick()
            except Exception:  # noqa: BLE001 - the loop must never die
                log.exception("conductor tick failed")
            await asyncio.sleep(0.5)

    async def tick(self) -> None:
        if not self.ready or self.host_paused:
            return
        if self._busy.locked():
            return
        np = self.engine.now_playing
        now = self.clock()
        if np is None:
            await self._start_something("nothing playing")
            return
        if self.empty_since is not None:
            if now - self.empty_since > 3:  # it may still be loading its own last song
                await self._start_again(np)
            return
        if (self.skip_for == np.track.video_id and now - self.last_cmd_at > min(30, 5 * 2 ** self.fail_streak)
                and not self._skip_lock.locked()):
            # A skip that was asked for didn't go through (player hiccup): keep at it, a few times.
            if self.skip_tries < 4:
                log.info("retrying skip of %s", np.track.title)
                try:
                    await self.skip("retry")
                except RuleError:
                    pass
                return
            self.skip_for = None
        rem = self.remaining(np)
        if not np.is_playing:
            # Paused by someone at the PC, or the player reached the end with nothing queued.
            at_end = np.track.duration and np.position >= np.track.duration - 2
            if at_end:
                self.stopped_since = self.stopped_since or now
                if now - self.stopped_since > (5 if self.handed else 2):  # (it has its next song: let it load)
                    await self._start_something("player stopped at end")
            return
        self.stopped_since = None
        if self._voted_out != np.started_at and self.skip_for is None and self.engine.skip_wanted():
            # Someone left, so the votes that are in are enough now.
            self._voted_out = np.started_at
            try:
                if await self.skip("vote", video_id=np.track.video_id) and self.emit:
                    await self.emit({"type": "event", "kind": "skipped", "title": np.track.title},
                                    ("tv", "host", "guest"))
            except RuleError:
                pass  # tried again above
            return
        # Autoplay sneaking in after our song. Anything of ours wins: guests' songs, else the party playlist.
        # With nothing of ours waiting it runs on, until there is.
        if (np.source == "external" and self.external_since and now - self.external_since > 2
                and self.engine.next_hints(1) and await self._start_something("autoplay replaced")):
            self.external_since = None
            return
        if self.handed is None and rem <= self.preload and now - self.last_cmd_at >= self._retry_wait():
            # (after a failed hand-off, wait longer each time: retrying a struggling Pear every tick kept it
            # pinned for an hour on Dec 13, until it froze with a "wait or quit" dialog)
            nxt = self.engine.take_next()
            if nxt:
                await self._hand(nxt[0], "queue_next")
        elif self.handed and rem < -8 and now - self.last_cmd_at > 8:
            # The hand-off didn't take (player ignored the queue insert). Force it.
            log.warning("hand-off of %s did not start; forcing", self.handed)
            nxt = self.engine.take_next()
            if nxt:
                await self._hand(nxt[0], "play_now")

    @property
    def paused(self) -> bool:
        """By the host here, or by someone at the PC. (A song that has run out isn't paused.)"""
        np = self.engine.now_playing
        over = np and np.track.duration and np.position >= np.track.duration - 2
        return self.host_paused or bool(np and not np.is_playing and not over and self.ready and self.empty_since is None)

    def _retry_wait(self) -> float:
        """Seconds to leave between player commands: none while they work, then 4, 8, 16, 30 s after failures."""
        return 0.0 if self.fail_streak == 0 else min(30.0, 2.0 * 2 ** self.fail_streak)

    async def _start_something(self, why: str) -> bool:
        """Start our next pick now. False if it's too soon after the last command, or nothing was started."""
        if self.clock() - self.last_cmd_at < min(30, 4 * 2 ** self.fail_streak):
            return False  # give the last command time to land (longer after failures)
        nxt = self.engine.take_next()
        if not nxt:
            return False
        log.info("starting %s (%s)", nxt[0].title, why)
        return await self._hand(nxt[0], "play_now")

    async def _start_again(self, np: NowPlaying) -> bool:
        """The player lost the song that was on (it was restarted): play it from the top."""
        left = self.remaining(np)
        if self._left and self._left[0] == np.started_at:
            left = max(left, self._left[1])
        if np.source == "external" or left <= 5:
            self.engine.finish_current()
            return False
        if self.clock() - self.last_cmd_at < min(30, 4 * 2 ** self.fail_streak):
            return False
        log.info("the player came back empty: starting %s again", np.track.title)
        if await self._hand(np.track, "play_now"):
            self.empty_since = None
            return True
        if "unplayable" in self.last_error or "skipped the song" in self.last_error:
            self.engine.finish_current()
        return False

    async def _hand(self, track: Track, action: str) -> bool:
        async with self._busy:
            self.last_cmd_at = self.clock()
            if action == "play_now":
                self.handed = None  # whatever was handed before is bypassed on purpose, not missed
            self._spawn(self._load_media(track, prefetch=True))
            try:
                # (starting a song takes the agent up to 3 + 8 + 5 s, plus a few reads of the queue)
                rep = await self.link.command(action, timeout=25 if action == "play_now" else 8,
                                              video_id=track.video_id, title=track.title,
                                              artist=track.artist, duration=track.duration,
                                              thumbnail=track.thumbnail)
            except Exception as e:  # noqa: BLE001
                self.last_error = f"{action} failed: {e!r}"
                log.warning(self.last_error)
                self.fail_streak += 1
                self._release_handed()
                self.notify()
                return False
            if not rep.get("ok"):
                err = str(rep.get("error") or "")
                self.last_error = f"{action} rejected: {err}"
                log.warning(self.last_error)
                self._release_handed()
                if "unplayable" in err:
                    await self._on_unplayable(track)
                elif "skipped the song" in err or self._never_starts(track, err):
                    await self._missed(track)  # it played something else instead: ours can't play here
                self.fail_streak += 1
                self.notify()
                return False
            np = self.engine.now_playing
            # The player may report the track start before the ack arrives.
            started = np and np.track.video_id == track.video_id and (
                action == "play_now" or np.started_at >= self.last_cmd_at)
            self.handed = None if started else track.video_id
            self.handed_track = track
            if action == "queue_next" and not started:
                self.forget_handed()  # taken out (by the host, say) while it was on its way
            self.last_error = ""
            self.fail_streak = 0
            self.notify()
            if action == "play_now" and self.host_paused:
                self._spawn(self._pause_again())
            return True

    def _never_starts(self, track: Track, err: str) -> bool:
        """The player answers, but this song doesn't come on. Once or twice that's a slow player and it is just
        tried again. After that it's this song, and the room must not hear it start over and over."""
        if "did not start" not in err:
            return False
        vid = track.video_id
        n = self.no_starts[vid] = self.no_starts.get(vid, 0) + 1
        if len(self.no_starts) > 500:
            self.no_starts.pop(next(iter(self.no_starts)))
        return n >= 3 or vid in self.misses

    async def _pause_again(self) -> None:
        """Pause was pressed while this song was being started, and starting it pressed play."""
        try:
            await self.player_cmd("pause")
        except RuleError:
            self.host_paused = False  # it plays on: don't let the party believe otherwise
            self.notify()

    async def _on_unplayable(self, track: Track) -> None:
        """The player can't play this upload where it is (usually a region block). Swap every queued copy for
        another upload of the same song, or take it out and tell the room if there's none."""
        vid = track.video_id
        if self.resolver:
            self.resolver.unplayable.add(vid)
        alts: list[Track] = []
        if self.resolver:
            # Search from the party PC first: what's blocked or even listed differs by country, and the
            # cloud server isn't in the same one as the player.
            searches = []
            if self.link.connected:
                from .catalog.agent_catalog import AgentCatalog

                local = Resolver(AgentCatalog(self.link), self.resolver.spotify)
                local.unplayable = self.resolver.unplayable
                searches.append(local)
            searches.append(self.resolver)
            for r in searches:
                try:
                    alts = await r.playable_alternatives(track)
                except Exception as e:  # noqa: BLE001
                    log.warning("alternative search for %s failed: %r", track.title, e)
                if alts:
                    break
        E = self.engine
        E.filler.tracks = [t for t in E.filler.tracks if t.video_id != vid]
        for item in [q for q in E.queue.values() if q.track.video_id == vid]:
            tries = self._swaps.get(item.id, 0) + 1
            self._swaps[item.id] = tries
            if alts and tries <= 3:
                log.info("swapping unplayable %s (%s) for %s", track.title, vid, alts[0].video_id)
                item.track = alts[0]
            else:
                log.info("removing unplayable %s (%s)", track.title, vid)
                E.queue.pop(item.id, None)
                if self.emit:
                    await self.emit({"type": "event", "kind": "unavailable", "title": track.title,
                                     "artist": track.artist}, ("tv", "host", "guest"))
        E._changed()
        self.notify()

    async def _missed(self, track: Track, background: bool = False) -> None:
        """The player was given this song and didn't play it. A party-playlist song is just dropped; a guest's
        song goes back on top of the queue for one more go (play_now checks), and a second miss means it
        can't play here: swap in another upload, or take it out.

        ``background``: called from the agent's receive loop. Finding another upload asks the agent, and its
        answer can only be read once that loop is free again, so the search runs on its own."""
        vid = track.video_id
        n = self.misses[vid] = self.misses.get(vid, 0) + 1
        if len(self.misses) > 500:
            self.misses.pop(next(iter(self.misses)))
        E = self.engine
        E.release_locked()
        guests = any(q.track.video_id == vid for q in E.queue.values())
        if not guests:
            log.warning("party playlist song %s (%s) didn't play: dropping it", track.title, vid)
            E.filler.tracks = [t for t in E.filler.tracks if t.video_id != vid]
        elif n >= 2:
            log.warning("%s (%s) didn't start twice: treating it as unplayable", track.title, vid)
            if background:
                self._spawn(self._unplayable_on_its_own(track))
            else:
                await self._on_unplayable(track)
        self.notify()

    async def _unplayable_on_its_own(self, track: Track) -> None:
        async with self._busy:  # nothing is handed over until the dead song is out of the queue
            await self._on_unplayable(track)

    def _release_handed(self) -> None:
        self.handed = None
        self.engine.release_locked()

    # --------------------------------------------------------- host/guest
    async def skip(self, reason: str = "host", video_id: str | None = None) -> bool:
        """Skip the current song. Returns False if it had already changed (someone else's skip won)."""
        if not self.ready:
            raise RuleError("player_offline", "The player is offline right now.")
        np = self.engine.now_playing
        target = video_id or (np.track.video_id if np else None)
        async with self._skip_lock:
            np = self.engine.now_playing
            if target and (not np or np.track.video_id != target):
                return False  # already moved on: never skip the song after it too
            if np:
                self.skip_for = np.track.video_id
                self.skip_tries += 1
            await self._skip_now()
            log.info("skipped (%s)", reason)
            return True

    async def _skip_now(self) -> None:
        # Always start our pick ourselves (play_now checks it started). Pressing the player's "next" trusts
        # whatever its queue holds, which is how a silently skipped hand-off turned into a run of autoplay.
        ok, tried = False, 0
        nxt = self.engine.take_next()
        while nxt and not ok and tried < 4:
            tried += 1
            ok = await self._hand(nxt[0], "play_now")
            if not ok and "unplayable" not in self.last_error and "skipped the song" not in self.last_error:
                break
            if not ok:
                nxt = self.engine.take_next()  # the swapped-in copy, or whatever is next
        if not ok:
            if nxt is None:
                await self._command("next")  # nothing (playable) of ours left: let the player move on
            else:
                raise RuleError("player_error", "The player didn't respond. Trying again…")

    async def player_cmd(self, action: str, **args: Any) -> dict[str, Any]:
        if not self.ready:
            raise RuleError("player_offline", "The player is offline right now.")
        before = self.host_paused
        if action in ("pause", "play"):
            self.host_paused = action == "pause"  # first, so nothing is started while the command travels
        np = self.engine.now_playing
        if action == "play" and self.empty_since is not None:
            # there's nothing loaded to press play on: start the song that was on, or let tick() pick one
            if np:
                self.last_cmd_at = 0.0
                await self._start_again(np)
            self.notify()
            return {"ok": True}
        self._pausing = action == "pause"
        try:
            rep = await self._command(action, **args)
        except RuleError:
            if action == "pause":  # a "play" that timed out may still have worked, and a party that is wrongly
                self.host_paused = before  # marked as paused gets no next song. The other way round is harmless.
            self.notify()
            raise
        finally:
            self._pausing = False
        if action == "volume":
            self.volume = int(args["volume"])
        self.notify()
        return rep

    SEEK_LEFT = 10.0  # a seek leaves this much of the song: time to hand over the next one (Skip does the rest)

    async def seek(self, seconds: float, video_id: str | None = None) -> float:
        """Move within the song that's on (``video_id``: the one the host was looking at). Returns where to."""
        np = self.engine.now_playing
        if not np or self.empty_since is not None:
            raise RuleError("nothing_on", "Nothing is playing.")
        if video_id and np.track.video_id != video_id:
            raise RuleError("song_changed", "That song already changed.")
        if np.track.duration:
            seconds = min(seconds, np.track.duration - self.SEEK_LEFT)
        seconds = max(0.0, seconds)
        before, started = self.estimated_position(np), self.clock()
        if self.ready:  # first: going back must not look like the song starting over
            self.engine.update_position(seconds)
        try:
            await self.player_cmd("seek", seconds=seconds)
        except RuleError:
            if self.ready and self.engine.now_playing is np:
                self.engine.update_position(before + (self.clock() - started if np.is_playing else 0))
                self.notify()
            raise
        return seconds

    async def _command(self, action: str, **args: Any) -> dict[str, Any]:
        """A player command someone is waiting for: a failure becomes a message, never a silent shrug."""
        try:
            rep = await self.link.command(action, **args)
        except (TimeoutError, ConnectionError):
            raise RuleError("player_error", "The player didn't respond. Try again in a moment.") from None
        if not rep.get("ok"):
            log.warning("%s refused: %s", action, rep.get("error"))
            raise RuleError("player_error", "The player couldn't do that. Try again in a moment.")
        return rep

    def resume_auto(self) -> None:
        self.host_paused = False

    # ------------------------------------------------------------- media
    async def _load_media(self, track: Track, prefetch: bool = False) -> None:
        vid = track.video_id
        media = self.media_cache.get(vid)
        if media is None:
            media = {"video_id": vid, "lyrics": None, "video": None, "ready": False}
            lyr_task = self.lyrics.get(track) if self.lyrics else None
            vid_task = self._find_video(track) if self.resolver else None
            results = await asyncio.gather(
                lyr_task if lyr_task else asyncio.sleep(0, result=None),
                vid_task if vid_task else asyncio.sleep(0, result=None),
                return_exceptions=True,
            )
            media["lyrics"] = results[0] if not isinstance(results[0], Exception) else None
            media["video"] = results[1] if not isinstance(results[1], Exception) else None
            media["ready"] = True
            # A lookup that failed is no answer: keep it for now, but ask again next time.
            if not any(isinstance(r, Exception) for r in results) and not (media["lyrics"] or {}).get("failed"):
                self.media_cache[vid] = media
            if vid in self.video_pairs and (media["video"] or {}).get("source") != "ytm_pair":
                self._spawn(self._upgrade_video(vid))  # the pair arrived while we were looking
            if len(self.media_cache) > 200:
                self.media_cache.pop(next(iter(self.media_cache)))
        np = self.engine.now_playing
        if np and np.track.video_id == vid:
            self.media = media
            if self.emit:
                await self.emit({"type": "media", "media": media}, ("tv", "host"))

    async def _find_video(self, track: Track) -> dict[str, Any] | None:
        pair = self.video_pairs.get(track.video_id)
        if pair:
            video = await self.resolver.paired_video(pair)
            if video:
                return video
        return await self.resolver.find_music_video(track, self.resolver.video_hints.get(track.video_id))

    def _media_for(self, vid: str) -> dict[str, Any] | None:
        return self.media_cache.get(vid) or (self.media if self.media.get("video_id") == vid else None)

    def current_media(self) -> dict[str, Any] | None:
        np = self.engine.now_playing
        if np and self.media.get("video_id") == np.track.video_id:
            return self.media
        return None

    # ------------------------------------------------------------- filler
    async def set_filler(self, url: str, only_if_empty: bool = False) -> dict[str, Any]:
        """Load a playlist link as the filler. Spotify tracks are matched lazily in the background.
        ``only_if_empty``: the default playlist, which must not push out one restored meanwhile."""
        if not self.resolver:
            raise RuleError("no_catalog", "Catalog unavailable")
        try:
            res = await self.resolver.resolve_text(url)
        except LookupError_ as e:
            raise RuleError(e.code, e.message) from None
        if not res or res.get("kind") != "playlist":
            raise RuleError("not_playlist", "That link isn't a playlist.")
        if only_if_empty and self.engine.filler.tracks:
            return {"name": self.engine.filler.name, "count": len(self.engine.filler.tracks)}
        items = list(res["items"])
        random.shuffle(items)
        if not only_if_empty:
            self.engine.host_set.add("filler")
        f = self.engine.filler
        f.name, f.source_url, f.index = res["name"], url, 0
        tracks = [Track.from_dict(i) for i in items if i.get("video_id")]
        f.tracks = [t for t in tracks if t.duration] or tracks  # a live stream would never end
        f.pending = [i for i in items if not i.get("video_id")]
        self.match_filler()
        self.engine._changed()
        self.notify()
        return {"name": res["name"], "count": len(items)}

    def match_filler(self) -> None:
        """Look up the playlist's Spotify songs, or carry on where a restart cut it off."""
        if self._filler_task:
            self._filler_task.cancel()
        f = self.engine.filler
        if f.pending and self.resolver:
            self._filler_task = asyncio.create_task(self._match_filler(list(f.pending), f.source_url))

    async def _match_filler(self, items: list[dict[str, Any]], url: str) -> None:
        assert self.resolver
        wait = 20.0
        while items:
            items = await self._match_some(items, url)
            if items:  # search was down: these are still wanted
                log.info("%d playlist songs couldn't be looked up; trying again in %.0f s", len(items), wait)
                await asyncio.sleep(wait)
                wait = min(wait * 2, 300)

    async def _match_some(self, items: list[dict[str, Any]], url: str) -> list[dict[str, Any]]:
        """Returns the songs whose lookup failed (which isn't the same as finding nothing)."""
        assert self.resolver
        failed: list[dict[str, Any]] = []
        for i in items:
            if self.engine.filler.source_url != url:
                return []  # another playlist took over (the host's choice, or a restored backup)
            try:
                src = SourceTrack(title=i["title"], artists=[a.strip() for a in i["artist"].split(",")],
                                  duration=i.get("duration") or 0, source_id=i["ref"][3:])
                m = await self.resolver.match_source(src)
                f = self.engine.filler
                if (m.best and m.confident and f.source_url == url
                        and all(t.video_id != m.best.track.video_id for t in f.tracks)):
                    f.tracks.append(m.best.track)
                    self.engine._changed()
            except asyncio.CancelledError:
                raise
            except LookupError_:
                failed.append(i)
                await asyncio.sleep(0.3)
                continue
            except Exception as e:  # noqa: BLE001
                log.info("filler match failed for %s: %r", i.get("title"), e)
            f = self.engine.filler
            if f.source_url == url:
                f.pending = [p for p in f.pending if p != i]
            await asyncio.sleep(0.3)  # be gentle with the catalogue
        log.info("filler ready: %d tracks", len(self.engine.filler.tracks))
        return failed
