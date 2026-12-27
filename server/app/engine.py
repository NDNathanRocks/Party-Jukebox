"""The party rules engine: pure, synchronous, clock-injectable.

No I/O lives here, which keeps every rule unit-testable. The ``Conductor``
(conductor.py) drives the engine from player events; the API layer calls the
guest/host operations below.
"""
from __future__ import annotations

import secrets
import time
import unicodedata
from dataclasses import dataclass, field
from typing import Any
from collections.abc import Callable

from .models import CHRISTMAS_HITS, Guest, QueueItem, Rules, Track
from .textnorm import song_key

MAX_NAME_LEN = 24
MAX_QUEUE_TOTAL = 300  # hard safety cap on the whole queue
HISTORY_KEEP = 200
RECENT_SHOWN = 10  # "just played" on phones
UNDO_SECONDS = 60  # how long a song a guest took out can be put back
MAX_GUESTS = 500  # far more than a house holds; past it, idle names without songs make room


def clean_name(name: str) -> str:
    """Drop control, zero-width and text-direction characters (keeping the joiner emoji are built with)."""
    kept = "".join(c for c in (name or "") if c == "\u200d" or c.isspace() or unicodedata.category(c) not in ("Cc", "Cf", "Co", "Cs"))
    return " ".join(kept.split())[:MAX_NAME_LEN].strip("\u200d ")


class RuleError(Exception):
    """A friendly, user-facing refusal. ``code`` is stable for the frontend."""

    def __init__(self, code: str, message: str, **extra: Any):
        super().__init__(message)
        self.code = code
        self.message = message
        self.extra = extra


@dataclass
class NowPlaying:
    track: Track
    source: str  # "guest" | "filler" | "external"
    guest_id: str | None = None
    item_id: str | None = None
    started_at: float = 0.0
    position: float = 0.0
    position_at: float = 0.0  # server clock when position was reported
    is_playing: bool = True
    score: int = 0  # the votes it had when its turn came
    archived: bool = False  # already in the history (songs were played after it while we were out of touch)

    def to_dict(self) -> dict[str, Any]:
        return {
            "track": self.track.to_dict(),
            "source": self.source,
            "guest_id": self.guest_id,
            "item_id": self.item_id,
            "started_at": self.started_at,
            "position": self.position,
            "position_at": self.position_at,
            "is_playing": self.is_playing,
            "score": self.score,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> NowPlaying:
        return cls(
            track=Track.from_dict(d["track"]),
            source=d["source"],
            guest_id=d.get("guest_id"),
            item_id=d.get("item_id"),
            started_at=d.get("started_at", 0.0),
            position=d.get("position", 0.0),
            position_at=d.get("position_at", 0.0),
            is_playing=d.get("is_playing", True),
            score=d.get("score", 0),
        )


@dataclass
class Filler:
    name: str = ""
    source_url: str = ""
    tracks: list[Track] = field(default_factory=list)
    index: int = 0
    pending: list[dict[str, Any]] = field(default_factory=list)  # Spotify songs still to be looked up

    def next_track(self) -> Track | None:
        if not self.tracks:
            return None
        t = self.tracks[self.index % len(self.tracks)]
        self.index = (self.index + 1) % len(self.tracks)
        return t

    def peek(self) -> Track | None:
        return self.tracks[self.index % len(self.tracks)] if self.tracks else None

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "source_url": self.source_url, "index": self.index,
                "tracks": [t.to_dict() for t in self.tracks], "pending": self.pending}

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Filler:
        return cls(name=d.get("name", ""), source_url=d.get("source_url", ""),
                   index=d.get("index", 0), tracks=[Track.from_dict(t) for t in d.get("tracks", [])],
                   pending=list(d.get("pending") or []))


@dataclass
class HistoryEntry:
    track: Track
    guest_id: str | None
    source: str
    played_at: float
    score: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {"track": self.track.to_dict(), "guest_id": self.guest_id,
                "source": self.source, "played_at": self.played_at, "score": self.score}

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> HistoryEntry:
        return cls(Track.from_dict(d["track"]), d.get("guest_id"), d.get("source", "guest"), d["played_at"],
                   d.get("score", 0))


def _same_song(a: Track, b: Track) -> bool:
    return a.video_id == b.video_id or song_key(a.title, a.artist) == song_key(b.title, b.artist)


class PartyEngine:
    def __init__(self, clock: Callable[[], float] = time.time, rules: Rules | None = None):
        self.clock = clock
        self.rules = rules or Rules()
        self.guests: dict[str, Guest] = {}
        self.queue: dict[str, QueueItem] = {}
        self.now_playing: NowPlaying | None = None
        self.locked_next: QueueItem | None = None  # already handed to the player
        self.locked_next_source: str | None = None
        self.locked_filler: Track | None = None
        self.history: list[HistoryEntry] = []
        self.skip_votes: set[str] = set()
        self.filler = Filler()
        self.fallback_url: str = ""
        self.show_fallback: bool = False
        self.announcement: str = ""
        self.host_paused = False
        self._removed: dict[str, tuple[float, QueueItem]] = {}  # what guests just took out, for Undo
        self._ordered: tuple[int, list[QueueItem]] = (-1, [])  # the order at that version: every phone asks for it
        self._views: dict[bool, tuple[int, list[dict[str, Any]]]] = {}  # the same for what they're shown
        self.version = 0  # bumps on every state change; used by clients and snapshots
        self.host_set: set[str] = set()  # what the host changed since we started: see recover()
        self.save_version = 0  # the last change worth backing up right away: anything but a vote

    # ------------------------------------------------------------------ guests
    def touch(self, guest_id: str) -> Guest:
        g = self.guests.get(guest_id)
        if not g:
            raise RuleError("unknown_guest", "We lost track of you. Please pick your name again.")
        if g.banned:
            raise RuleError("banned", "The host has removed you from the jukebox.")
        g.last_seen = self.clock()
        return g

    def join(self, name: str, guest_id: str | None = None) -> Guest:
        name = clean_name(name)
        if not name:
            raise RuleError("bad_name", "Pick a name so people know who added what.")
        now = self.clock()
        if guest_id and guest_id in self.guests:
            g = self.guests[guest_id]
            if g.banned:
                raise RuleError("banned", "The host has removed you from the jukebox.")
            g.name = name
            g.last_seen = now
        else:
            self._make_room()
            g = Guest(id=guest_id or secrets.token_urlsafe(12), name=name, joined_at=now, last_seen=now)
            self.guests[g.id] = g
        self._changed()
        return g

    def _make_room(self) -> None:
        if len(self.guests) < MAX_GUESTS:
            return
        busy = {q.guest_id for q in self._all_pending()}
        idle = [g for g in self.guests.values() if g.id not in busy and not g.banned and not g.muted]
        if not idle:
            raise RuleError("full", "The party is full right now. Try again in a bit.")
        del self.guests[min(idle, key=lambda g: g.last_seen).id]

    def active_guest_ids(self) -> set[str]:
        cutoff = self.clock() - self.rules.active_window_seconds
        return {g.id for g in self.guests.values() if g.last_seen >= cutoff and not g.banned}

    # ------------------------------------------------------------------- queue
    def waiting_for(self, guest_id: str) -> list[QueueItem]:
        items = [q for q in self.queue.values() if q.guest_id == guest_id]
        return sorted(items, key=lambda q: q.added_at)

    def _recently_played_keys(self) -> tuple[set[str], set[str]]:
        cutoff = self.clock() - self.rules.recent_played_block_minutes * 60
        ids, keys = set(), set()
        for h in self.history:
            if h.played_at >= cutoff and h.source == "guest":
                ids.add(h.track.video_id)
                keys.add(song_key(h.track.title, h.track.artist))
        return ids, keys

    def check_can_add(self, guest_id: str, track: Track, as_host: bool = False) -> None:
        g = self.touch(guest_id) if not as_host else self.guests.get(guest_id)
        if not as_host:
            assert g is not None
            if g.muted:
                raise RuleError("muted", "The host has paused your requests for now. You can still vote!")
            if self.rules.adds_paused:
                raise RuleError("adds_paused", "The host has paused new requests for a moment. Try again soon!")
            mine = self.waiting_for(guest_id)
            if len(mine) >= self.rules.max_waiting_per_guest:
                raise RuleError(
                    "limit",
                    f"You already have {len(mine)} songs waiting (the limit is "
                    f"{self.rules.max_waiting_per_guest}). Once one plays you can add another.",
                )
        if not track.duration:  # it would never end, so nothing could follow it
            raise RuleError("live", "That looks like a live stream. Pick a song instead.")
        if track.duration > self.rules.max_song_seconds:
            mins = self.rules.max_song_seconds // 60
            raise RuleError("too_long", f"That one's a bit long for a party. Songs up to {mins} minutes, please.")
        if len(self.queue) >= MAX_QUEUE_TOTAL:
            raise RuleError("queue_full", "The queue is packed! Try again in a few songs.")
        key = song_key(track.title, track.artist)
        for q in self._all_pending():
            if q.track.video_id == track.video_id or song_key(q.track.title, q.track.artist) == key:
                if q.guest_id == guest_id:
                    raise RuleError("duplicate_queued", f"You've already added \"{q.track.title}\". It's in the queue.",
                                    item_id=q.id)
                who = self.guests.get(q.guest_id)
                by = f" by {who.name}" if who else ""
                raise RuleError("duplicate_queued",
                                f"Great minds! \"{q.track.title}\" is already in the queue{by}. Give it a vote instead.",
                                item_id=q.id)
        np = self.now_playing
        if np and (np.track.video_id == track.video_id or song_key(np.track.title, np.track.artist) == key):
            raise RuleError("duplicate_playing", f"\"{track.title}\" is playing right now!")
        ids, keys = self._recently_played_keys()
        if track.video_id in ids or key in keys:
            raise RuleError("duplicate_recent", f"\"{track.title}\" played not long ago. Let's give it a rest for a bit.")

    def _all_pending(self) -> list[QueueItem]:
        items = list(self.queue.values())
        if self.locked_next:
            items.append(self.locked_next)
        return items

    def add(self, guest_id: str, track: Track, as_host: bool = False) -> QueueItem:
        self.check_can_add(guest_id, track, as_host=as_host)
        item = QueueItem(id=secrets.token_urlsafe(8), track=track, guest_id=guest_id, added_at=self.clock())
        up = self.locked_filler
        if up and _same_song(up, track):
            # The playlist is about to play this very song: now it's this guest's. Queued as well, it would
            # follow itself.
            item.track, self.locked_next, self.locked_filler = up, item, None
        else:
            self.queue[item.id] = item
        self._changed()
        return item

    def remove(self, item_id: str, guest_id: str | None = None, as_host: bool = False) -> QueueItem:
        item = self.queue.get(item_id)
        if not item:
            raise RuleError("not_found", "That song isn't in the queue any more.")
        if not as_host and item.guest_id != guest_id:
            raise RuleError("not_yours", "You can only remove songs you added.")
        del self.queue[item_id]
        if not as_host:
            now = self.clock()
            self._removed = {k: v for k, v in self._removed.items() if now - v[0] < UNDO_SECONDS}
            self._removed[item_id] = (now, item)
        self._changed()
        return item

    def undo_remove(self, item_id: str, guest_id: str) -> QueueItem:
        """Put a song back exactly as it was: its place in line and its votes."""
        at, item = self._removed.get(item_id, (0.0, None))
        if not item or item.guest_id != guest_id or self.clock() - at >= UNDO_SECONDS:
            raise RuleError("not_found", "It's too late to undo that. You can add the song again.")
        self.check_can_add(guest_id, item.track)
        del self._removed[item_id]
        self.queue[item.id] = item
        self._changed()
        return item

    def vote(self, guest_id: str, item_id: str, value: int) -> QueueItem:
        g = self.touch(guest_id)
        item = self.queue.get(item_id)
        if not item:
            raise RuleError("not_found", "That song has already started or was removed.")
        if value < 0 and not self.rules.allow_downvotes:
            raise RuleError("no_downvotes", "Downvotes are switched off tonight. Only good vibes!")
        item.up.discard(g.id)
        item.down.discard(g.id)
        if value > 0:
            item.up.add(g.id)
        elif value < 0:
            item.down.add(g.id)
        self._changed(save_now=False)
        return item

    def ordered_queue(self) -> list[QueueItem]:
        """Votes order the queue; ties go to the earlier add; host pins go first, and so does a song the player
        had already been given.

        Fairness: of any ``fairness_window`` songs in a row a single guest gets at most
        ``fairness_max_in_window``, and never two in a row, while someone else is waiting. Songs that just
        played count too: otherwise whoever is first would be first again after every song. Votes may still
        win: a song can follow another by the same guest if it has more votes than that one had. The order
        depends only on whose songs came before and on the votes, so what's shown is what will play.
        """
        if self._ordered[0] != self.version:
            self._ordered = (self.version, self._order())
        return list(self._ordered[1])

    def _turns(self, n: int) -> list[tuple[str | None, int]]:
        """Who had the last n songs, and with how many votes, up to the one already handed to the player
        (None: nobody's)."""
        turns = [(h.guest_id if h.source == "guest" else None, h.score) for h in self.history[-n:]]
        if self.now_playing:
            turns.append((self.now_playing.guest_id, self.now_playing.score))
        if self.locked_next:
            turns.append((self.locked_next.guest_id, self.locked_next.score))
        elif self.locked_filler:
            turns.append((None, 0))
        return turns

    def _order(self) -> list[QueueItem]:
        def put_first(q: QueueItem) -> float:
            return max(q.pinned_at or 0, q.next_at or 0)

        pinned = sorted((q for q in self.queue.values() if put_first(q)), key=lambda q: -put_first(q))  # latest on top
        rest = sorted((q for q in self.queue.values() if not put_first(q)), key=lambda q: (-q.score, q.added_at))
        out: list[QueueItem] = list(pinned)
        others, cap = self.rules.fairness_window - 1, self.rules.fairness_max_in_window
        turns = self._turns(max(1, others)) + [(q.guest_id, q.score) for q in pinned]
        while rest:
            prev, votes = turns[-1] if turns else (None, 0)
            recent = [g for g, _ in turns[-others:]] if others else []
            fair = [q for q in rest if recent.count(q.guest_id) < cap]
            pick = next((q for q in fair if q.guest_id != prev), None)
            if pick and fair[0].score > max(pick.score, votes):
                pick = fair[0]
            if not pick and fair and fair[0].score > votes:
                pick = fair[0]  # only the last one's own songs are left within the limit: votes may win here too
            pick = pick or next((q for q in rest if q.guest_id != prev), rest[0])
            out.append(pick)
            rest.remove(pick)
            turns.append((pick.guest_id, pick.score))
        return out

    # ---------------------------------------------------------------- skipping
    def skip_needed(self) -> int:
        active = max(1, len(self.active_guest_ids()))
        return min(active, int(active * self.rules.skip_threshold) + 1)

    def vote_skip(self, guest_id: str, on: bool = True) -> bool:
        """Returns True if the vote pushed the current song over the line."""
        g = self.touch(guest_id)
        if not self.now_playing:
            raise RuleError("nothing_playing", "Nothing is playing right now.")
        if on:
            self.skip_votes.add(g.id)
        else:
            self.skip_votes.discard(g.id)
        self._changed(save_now=False)
        return self.skip_wanted()

    def skip_wanted(self) -> bool:
        votes = len(self.skip_votes & self.active_guest_ids())
        return bool(self.now_playing) and 0 < votes >= self.skip_needed()

    # ------------------------------------------------------------- host tools
    def move_to_top(self, item_id: str) -> None:
        item = self.queue.get(item_id)
        if not item:
            raise RuleError("not_found", "That song isn't in the queue any more.")
        item.pinned_at = self.clock()
        self._changed()

    def set_muted(self, guest_id: str, muted: bool) -> None:
        g = self.guests.get(guest_id)
        if not g:
            raise RuleError("unknown_guest", "No such guest.")
        g.muted = muted
        self.host_set.add(f"muted:{guest_id}")
        self._changed()

    def set_banned(self, guest_id: str, banned: bool) -> None:
        g = self.guests.get(guest_id)
        if not g:
            raise RuleError("unknown_guest", "No such guest.")
        g.banned = banned
        self.host_set.add(f"banned:{guest_id}")
        if banned:
            for q in list(self.queue.values()):
                if q.guest_id == guest_id:
                    del self.queue[q.id]
            if self.locked_next and self.locked_next.guest_id == guest_id:
                self.locked_next = None
            for q in self.queue.values():
                q.up.discard(guest_id)
                q.down.discard(guest_id)
            self.skip_votes.discard(guest_id)
        self._changed()

    def update_rules(self, patch: dict[str, Any]) -> None:
        self.rules.update(patch)
        if not self.rules.allow_downvotes:
            for q in self._all_pending():
                q.down.clear()  # nobody could take theirs back
        self.host_set.update(f"rule:{k}" for k in patch)
        self._changed()

    def announce(self, text: str) -> None:
        self.announcement = text.strip()
        self.host_set.add("announcement")
        self._changed()

    def set_paused(self, paused: bool) -> None:
        if paused != self.host_paused:
            self.host_paused = paused
            self.host_set.add("paused")
            self._changed()

    def set_fallback(self, show: bool, url: str | None = None) -> None:
        """The backup plan: a QR code on the TV for a shared playlist."""
        if url is not None:
            self.fallback_url = url.strip()
        self.show_fallback = show
        self.host_set.add("fallback")
        self._changed()

    # ----------------------------------------------------- player hand-offs
    def take_next(self) -> tuple[Track, str, QueueItem | None] | None:
        """Pick the next track for the player and lock it out of voting.

        Returns (track, source, item). Guest queue first, then filler.
        Idempotent: once locked, the same choice is returned until consumed.
        """
        if self.locked_next:
            return self.locked_next.track, "guest", self.locked_next
        if self.locked_filler:
            return self.locked_filler, "filler", None
        np = self.now_playing
        for item in self.ordered_queue():
            del self.queue[item.id]
            if np and np.track.video_id == item.track.video_id:
                self._changed()
                continue  # it's on right now: that was its turn
            item.next_at = None
            self.locked_next = item
            self._changed()
            return item.track, "guest", item
        t = self._pick_filler()
        if t is None:
            return None
        self.locked_filler = t
        self._changed()
        return t, "filler", None

    def _pick_filler(self) -> Track | None:
        """The next playlist song that isn't on now and that no guest just had; failing that, the next one."""
        ids, keys = self._recently_played_keys()
        np = self.now_playing
        spare: int | None = None
        n = len(self.filler.tracks)
        for i in range(n):
            t = self.filler.tracks[(self.filler.index + i) % n]
            if np and np.track.video_id == t.video_id and n > 1:
                continue
            if t.video_id in ids or song_key(t.title, t.artist) in keys:
                spare = i if spare is None else spare
                continue
            self.filler.index = (self.filler.index + i + 1) % n
            return t
        if spare is None:
            return None
        t = self.filler.tracks[(self.filler.index + spare) % n]
        self.filler.index = (self.filler.index + spare + 1) % n
        return t

    def release_locked(self) -> None:
        """Put a locked-but-not-started guest song back into the queue. It's still the next one."""
        if self.locked_next:
            self.locked_next.next_at = self.clock()
            self.queue[self.locked_next.id] = self.locked_next
            self.locked_next = None
        self.locked_filler = None
        self._changed()

    def track_started(self, track: Track) -> NowPlaying:
        """Player reports a new track. Match it against what we handed over."""
        now = self.clock()
        if self.now_playing:
            self._archive(self.now_playing, now)
        if self.locked_next and self.locked_next.track.video_id == track.video_id:
            item = self.locked_next
            self.locked_next = None
            item.track.duration = track.duration or item.track.duration  # the player knows how long its copy is
            np = NowPlaying(track=item.track, source="guest", guest_id=item.guest_id, item_id=item.id,
                            started_at=now, position_at=now, score=item.score)
        elif self.locked_filler and self.locked_filler.video_id == track.video_id:
            np = NowPlaying(track=self.locked_filler, source="filler", started_at=now, position_at=now)
            self.locked_filler = None
            np.track.duration = np.track.duration or track.duration
        else:
            # Something we didn't pick (host used the player directly, or autoplay).
            queued = next((q for q in self.queue.values() if q.track.video_id == track.video_id), None)
            filler = next((t for t in self.filler.tracks if t.video_id == track.video_id), None)
            if queued:
                del self.queue[queued.id]
                np = NowPlaying(track=queued.track, source="guest", guest_id=queued.guest_id, item_id=queued.id,
                                started_at=now, position_at=now, score=queued.score)
            elif filler:
                # the agent played the filler on its own while the cloud was unreachable
                if self.filler.peek() and self.filler.peek().video_id == filler.video_id:
                    self.filler.next_track()
                np = NowPlaying(track=filler, source="filler", started_at=now, position_at=now)
            else:
                np = NowPlaying(track=track, source="external", started_at=now, position_at=now)
        self.now_playing = np
        self.skip_votes.clear()
        self._changed()
        return np

    def finish_current(self) -> None:
        """The current song is over, or can't go on, and nothing has started yet."""
        if self.now_playing:
            self._archive(self.now_playing, self.clock())
            self.now_playing = None
            self.skip_votes.clear()
            self._changed()

    def _archive(self, np: NowPlaying, now: float) -> None:
        if np.archived:
            return
        np.archived = True
        if np.is_playing and np.track.duration:  # in an old backup it ended long ago
            now = min(now, np.position_at + max(0.0, np.track.duration - np.position))
        self.history.append(HistoryEntry(np.track, np.guest_id, np.source, now, np.score))
        if len(self.history) > HISTORY_KEEP:
            self.history = self.history[-HISTORY_KEEP:]

    def update_position(self, position: float, is_playing: bool | None = None) -> None:
        if self.now_playing:
            # (below zero: the song's video is on, and the song in it hasn't begun)
            self.now_playing.position = max(-600.0, float(position))
            self.now_playing.position_at = self.clock()
            if is_playing is not None:
                self.now_playing.is_playing = is_playing

    # ------------------------------------------------------------ views
    def guest_name(self, guest_id: str | None) -> str | None:
        if not guest_id:
            return None
        g = self.guests.get(guest_id)
        return g.name if g else None

    def item_view(self, q: QueueItem, host: bool = False) -> dict[str, Any]:
        t = q.track
        d = {
            "id": q.id,
            "video_id": t.video_id,
            "title": t.title,
            "artist": t.artist,
            "duration": t.duration,
            "thumbnail": t.thumbnail,
            "added_by": self.guest_name(q.guest_id),
            "score": q.score,
            "up": len(q.up),
            "down": len(q.down),
            "pinned": q.pinned_at is not None,
        }
        if host:
            d["guest_id"] = q.guest_id
        return d

    def _queue_views(self, host: bool) -> list[dict[str, Any]]:
        """What everyone sees of the queue, built once per change and not once per phone."""
        at, views = self._views.get(host, (-1, []))
        if at != self.version:
            views = [self.item_view(q, host) for q in self.ordered_queue()]
            self._views[host] = (self.version, views)
        return views

    def public_state(self, viewer: str | None = None, host: bool = False) -> dict[str, Any]:
        np = self.now_playing
        active = self.active_guest_ids()
        items, up_next = self.ordered_queue(), list(self._queue_views(host))
        if self.locked_next:
            items.insert(0, self.locked_next)
            up_next.insert(0, {**self.item_view(self.locked_next, host), "locked": True})
        if viewer:
            up_next = [{**v, "my_vote": 1 if viewer in q.up else (-1 if viewer in q.down else 0),
                        "mine": q.guest_id == viewer} for q, v in zip(items, up_next, strict=True)]
        if self.locked_filler:  # the player already has it: it comes before whatever was added since
            t = self.locked_filler
            up_next.insert(0, {"id": "filler", "video_id": t.video_id, "title": t.title, "artist": t.artist,
                            "duration": t.duration, "thumbnail": t.thumbnail, "added_by": None,
                            "filler": True, "locked": True, "score": 0, "up": 0, "down": 0})
        now_view = None
        if np:
            now_view = {
                **np.track.to_dict(),
                "source": np.source,
                "added_by": self.guest_name(np.guest_id) if np.source == "guest" else None,
                "position": np.position,
                "position_at": np.position_at,
                "is_playing": np.is_playing,
                "skip_votes": len(self.skip_votes & active),
                "skip_needed": self.skip_needed(),
                "i_voted_skip": bool(viewer and viewer in self.skip_votes),
                "mine": bool(viewer and np.source == "guest" and np.guest_id == viewer),
            }
        recent = [{"video_id": h.track.video_id, "title": h.track.title, "artist": h.track.artist,
                   "thumbnail": h.track.thumbnail, "played_at": h.played_at,
                   "added_by": self.guest_name(h.guest_id) if h.source == "guest" else None,
                   "source": h.source}
                  for h in reversed(self.history[-RECENT_SHOWN:])]
        return {
            "version": self.version,
            "server_time": self.clock(),
            "now_playing": now_view,
            "queue": up_next,
            "rules": {
                "max_waiting_per_guest": self.rules.max_waiting_per_guest,
                "max_song_minutes": self.rules.max_song_seconds // 60,
                "theme": self.rules.theme,
                "allow_downvotes": self.rules.allow_downvotes,
                "adds_paused": self.rules.adds_paused,
                "show_join": self.rules.show_join,
                "tv_mode": self.rules.tv_mode,
                "lyrics_size": self.rules.lyrics_size,
                "lyrics_offset": self.rules.lyrics_offset,
                "video_offset": self.rules.video_offset,
                "speaker_delay": self.rules.speaker_delay,
            },
            "active_guests": len(active),
            "fallback": {"show": self.show_fallback, "url": self.fallback_url if self.show_fallback else ""},
            "announcement": self.announcement,
            "filler_name": self.filler.name,
            "recent": recent,
        }

    def next_hints(self, n: int = 12) -> list[Track]:
        """The next songs in order, guests' first and then the party playlist: enough for the agent to carry
        the party through a long internet outage."""
        out = [self.locked_next.track] if self.locked_next else []
        if self.locked_filler:
            out.append(self.locked_filler)
        out += [q.track for q in self.ordered_queue()[:n]]
        k = len(self.filler.tracks)
        out += [self.filler.tracks[(self.filler.index + i) % k] for i in range(min(k, n))]
        seen: set[str] = set()
        return [t for t in out if not (t.video_id in seen or seen.add(t.video_id))][:n]

    def played_elsewhere(self, video_ids: list[str]) -> None:
        """Songs the agent played on its own while we were unreachable: they've had their turn."""
        now = self.clock()

        def played(entry: HistoryEntry) -> None:
            if self.now_playing and self.now_playing.track.video_id != entry.track.video_id:
                self._archive(self.now_playing, now)  # it came before this one
            self.history.append(entry)

        for vid in video_ids:
            item = next((q for q in self._all_pending() if q.track.video_id == vid), None)
            if item:
                self.queue.pop(item.id, None)
                if self.locked_next is item:
                    self.locked_next = None
                played(HistoryEntry(item.track, item.guest_id, "guest", now, item.score))
            elif self.filler.peek() and self.filler.peek().video_id == vid:
                played(HistoryEntry(self.filler.next_track(), None, "filler", now))
        self._changed()

    def search_dupe_hint(self, video_id: str, title: str, artist: str) -> str | None:
        """Lightweight hint for search results: 'queued' / 'playing' / 'played'."""
        key = song_key(title, artist)
        for q in self._all_pending():
            if q.track.video_id == video_id or song_key(q.track.title, q.track.artist) == key:
                return "queued"
        np = self.now_playing
        if np and (np.track.video_id == video_id or song_key(np.track.title, np.track.artist) == key):
            return "playing"
        ids, keys = self._recently_played_keys()
        if video_id in ids or key in keys:
            return "played"
        return None

    # ------------------------------------------------------- snapshots
    def _changed(self, save_now: bool = True) -> None:
        self.version += 1
        if save_now:
            self.save_version = self.version

    def snapshot(self) -> dict[str, Any]:
        return {
            "schema": 1,
            "taken_at": self.clock(),
            "version": self.version,
            "rules": self.rules.to_dict(),
            "guests": [g.to_dict() for g in self.guests.values()],
            "queue": [q.to_dict() for q in self.queue.values()],
            "locked_next": self.locked_next.to_dict() if self.locked_next else None,
            "now_playing": self.now_playing.to_dict() if self.now_playing else None,
            "history": [h.to_dict() for h in self.history[-HISTORY_KEEP:]],
            "filler": self.filler.to_dict(),
            "fallback_url": self.fallback_url,
            "show_fallback": self.show_fallback,
            "announcement": self.announcement,
            "host_paused": self.host_paused,
        }

    def restore(self, snap: dict[str, Any]) -> None:
        if snap.get("schema") != 1:
            raise ValueError("unknown snapshot schema")
        self.rules = Rules.from_dict(snap.get("rules", {}))
        self.guests = {g["id"]: Guest.from_dict(g) for g in snap.get("guests", [])}
        self.queue = {q["id"]: QueueItem.from_dict(q) for q in snap.get("queue", [])}
        ln = snap.get("locked_next")
        # A locked song may or may not have reached the player; put it back in
        # the queue so it is never lost. Duplicate start is handled in track_started.
        if ln:
            item = QueueItem.from_dict(ln)
            item.next_at = self.clock()
            self.queue[item.id] = item
        self.locked_next = None
        self.locked_filler = None
        np = snap.get("now_playing")
        self.now_playing = NowPlaying.from_dict(np) if np else None
        self.history = [HistoryEntry.from_dict(h) for h in snap.get("history", [])]
        self.filler = Filler.from_dict(snap.get("filler", {}))
        if "christmas_only" in snap.get("rules", {}) and CHRISTMAS_HITS in self.filler.source_url:
            self.filler = Filler()  # nobody chose it, it was the default until Dec 26: today's default takes over
        self.fallback_url = snap.get("fallback_url", "")
        self.show_fallback = bool(snap.get("show_fallback", False))
        self.announcement = snap.get("announcement", "")
        # a pause belongs to its moment: one left over from last night must not silence tonight
        self.host_paused = bool(snap.get("host_paused")) and self.clock() - float(snap.get("taken_at", 0)) < 3600
        self._ordered, self._views = (-1, []), {}
        self.version = int(snap.get("version", 0)) + 1

    def recover(self, snap: dict[str, Any], same_party: bool = True) -> None:
        """Take over a backup after a restart, keeping what phones and the host already did since.
        ``same_party`` False: it's from another evening, so only what the host set up is wanted."""
        old = PartyEngine(clock=self.clock)
        old.restore(snap)  # on the side: a broken backup must not leave us half restored
        if not same_party:
            old.queue, old.now_playing, old.history = {}, None, []
            old.announcement, old.host_paused, old.show_fallback = "", False, False
            old.guests = {k: g for k, g in old.guests.items() if g.banned or g.muted}
        for g in self.guests.values():
            was = old.guests.get(g.id)
            if was:
                was.name, was.last_seen = g.name, max(was.last_seen, g.last_seen)
            else:
                old.guests[g.id] = g
        there = [q.track for q in old.queue.values()] + ([old.now_playing.track] if old.now_playing else [])
        for q in self._all_pending():
            if not any(_same_song(q.track, t) for t in there):
                old.queue[q.id] = q
        mine = self.host_set
        old.rules.update({k: v for k, v in self.rules.to_dict().items() if f"rule:{k}" in mine})
        if "announcement" in mine:
            old.announcement = self.announcement
        if "paused" in mine:
            old.host_paused = self.host_paused
        if "fallback" in mine:
            old.show_fallback = self.show_fallback
        if "fallback" in mine or not old.fallback_url:
            old.fallback_url = self.fallback_url
        if "filler" in mine or not old.filler.tracks:
            old.filler = self.filler
        for g in self.guests.values():
            if f"muted:{g.id}" in mine:
                old.guests[g.id].muted = g.muted
            if f"banned:{g.id}" in mine:
                old.set_banned(g.id, g.banned)  # takes their restored songs and votes out too
        old.version = old.save_version = max(old.version, self.version) + 1
        self.__dict__.update(old.__dict__)
