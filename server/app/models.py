"""Plain data models shared by the engine, API and snapshots.

Everything here is JSON-serialisable via ``to_dict`` / ``from_dict`` so the
whole party state can be snapshotted to the home agent and restored after a
server restart (Render free tier has no persistent disk).
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class Track:
    """A playable YouTube Music track."""

    video_id: str
    title: str
    artist: str
    duration: int  # seconds
    album: str | None = None
    thumbnail: str | None = None
    explicit: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Track:
        return cls(
            video_id=d["video_id"],
            title=d["title"],
            artist=d["artist"],
            duration=int(d.get("duration") or 0),
            album=d.get("album"),
            thumbnail=d.get("thumbnail"),
            explicit=bool(d.get("explicit", False)),
        )


@dataclass
class QueueItem:
    id: str
    track: Track
    guest_id: str
    added_at: float
    up: set[str] = field(default_factory=set)
    down: set[str] = field(default_factory=set)
    pinned_at: float | None = None  # host "move to top"
    next_at: float | None = None  # it had been given to the player and came back: it is still next

    @property
    def score(self) -> int:
        return len(self.up) - len(self.down)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "track": self.track.to_dict(),
            "guest_id": self.guest_id,
            "added_at": self.added_at,
            "up": sorted(self.up),
            "down": sorted(self.down),
            "pinned_at": self.pinned_at,
            "next_at": self.next_at,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> QueueItem:
        return cls(
            id=d["id"],
            track=Track.from_dict(d["track"]),
            guest_id=d["guest_id"],
            added_at=float(d["added_at"]),
            up=set(d.get("up", [])),
            down=set(d.get("down", [])),
            pinned_at=d.get("pinned_at"),
            next_at=d.get("next_at"),
        )


@dataclass
class Guest:
    id: str
    name: str
    joined_at: float
    last_seen: float
    muted: bool = False
    banned: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Guest:
        return cls(**{k: d[k] for k in ("id", "name", "joined_at", "last_seen")},
                   muted=d.get("muted", False), banned=d.get("banned", False))


CHRISTMAS_HITS = "37i9dQZF1DX0Yxoavh5qJV"  # the party playlist until Dec 26, 2026, chosen by nobody: the default
TV_MODES = ("video_lyrics", "lyrics", "video", "info")


@dataclass
class Rules:
    max_waiting_per_guest: int = 5
    max_song_seconds: int = 8 * 60
    skip_threshold: float = 0.5  # skip when votes > threshold * active guests
    active_window_seconds: int = 10 * 60
    recent_played_block_minutes: int = 90
    fairness_window: int = 5  # top N positions where a single guest is capped
    fairness_max_in_window: int = 2
    theme: str = ""  # shown to everyone ("80s and 90s"); it never blocks a song
    allow_downvotes: bool = True
    adds_paused: bool = False
    show_join: bool = True  # the TV's QR code for joining
    tv_mode: str = "video_lyrics"
    lyrics_size: str = "m"  # s | m | l | xl
    # Fine-tuning by eye for delays software can't see (e.g. a Bluetooth speaker or soundbar).
    # Positive = show later. Seconds, quarter-second steps.
    lyrics_offset: float = 0.0
    video_offset: float = 0.0
    # How late the speakers play (Bluetooth, soundbar): shifts lyrics and video together. 0-3 s.
    speaker_delay: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Rules:
        """From a backup: keep whatever is valid."""
        r = cls()
        for k, v in d.items():
            try:
                r.update({k: v})
            except ValueError:
                pass
        return r

    def update(self, d: dict[str, Any]) -> None:
        """Apply a partial update, clamping each field. Raises ValueError (changing nothing) on a bad value."""
        ints = {
            "max_waiting_per_guest": (1, 50),
            "max_song_seconds": (60, 60 * 60),
            "active_window_seconds": (60, 6 * 3600),
            "recent_played_block_minutes": (0, 24 * 60),
            "fairness_window": (1, 20),
            "fairness_max_in_window": (1, 20),
        }

        def num(k: str, v: Any, lo: float, hi: float) -> float:
            if isinstance(v, bool) or not isinstance(v, (int, float, str)):
                raise ValueError(f"{k} must be a number")
            try:
                f = float(v)
            except ValueError:
                raise ValueError(f"{k} must be a number") from None
            if not math.isfinite(f):
                raise ValueError(f"{k} must be a number")
            return max(lo, min(hi, f))

        out: dict[str, Any] = {}
        for k, v in d.items():
            if k in ints:
                out[k] = int(num(k, v, *ints[k]))
            elif k == "skip_threshold":
                out[k] = num(k, v, 0.05, 1.0)
            elif k in ("allow_downvotes", "adds_paused", "show_join"):
                if not isinstance(v, bool):
                    raise ValueError(f"{k} must be on or off")
                out[k] = v
            elif k == "tv_mode" and v in TV_MODES or k == "lyrics_size" and v in ("s", "m", "l", "xl"):
                out[k] = v
            elif k == "theme":
                if not isinstance(v, str):
                    raise ValueError(f"{k} must be words")
                out[k] = " ".join("".join(c if c.isprintable() else " " for c in v).split())[:40].strip()
            elif k == "speaker_delay":
                out[k] = round(num(k, v, 0.0, 3.0) * 4) / 4
            elif k in ("lyrics_offset", "video_offset"):
                out[k] = round(num(k, v, -5.0, 5.0) * 4) / 4
        for k, v in out.items():
            setattr(self, k, v)
