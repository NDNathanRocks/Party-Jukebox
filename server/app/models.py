"""Plain data models shared by the engine, API and snapshots.

Everything here is JSON-serialisable via ``to_dict`` / ``from_dict`` so the
whole party state can be snapshotted to the home agent and restored after a
server restart (Render free tier has no persistent disk).
"""
from __future__ import annotations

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
    def from_dict(cls, d: dict[str, Any]) -> "Track":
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
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "QueueItem":
        return cls(
            id=d["id"],
            track=Track.from_dict(d["track"]),
            guest_id=d["guest_id"],
            added_at=float(d["added_at"]),
            up=set(d.get("up", [])),
            down=set(d.get("down", [])),
            pinned_at=d.get("pinned_at"),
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
    def from_dict(cls, d: dict[str, Any]) -> "Guest":
        return cls(**{k: d[k] for k in ("id", "name", "joined_at", "last_seen")},
                   muted=d.get("muted", False), banned=d.get("banned", False))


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
    christmas_only: bool = False
    allow_downvotes: bool = True
    adds_paused: bool = False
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
    def from_dict(cls, d: dict[str, Any]) -> "Rules":
        r = cls()
        r.update(d)
        return r

    def update(self, d: dict[str, Any]) -> None:
        """Apply a partial update, validating/clamping each field."""
        ints = {
            "max_waiting_per_guest": (1, 50),
            "max_song_seconds": (60, 60 * 60),
            "active_window_seconds": (60, 6 * 3600),
            "recent_played_block_minutes": (0, 24 * 60),
            "fairness_window": (1, 20),
            "fairness_max_in_window": (1, 20),
        }
        for k, v in d.items():
            if k in ints:
                lo, hi = ints[k]
                setattr(self, k, max(lo, min(hi, int(v))))
            elif k == "skip_threshold":
                self.skip_threshold = max(0.05, min(1.0, float(v)))
            elif k in ("christmas_only", "allow_downvotes", "adds_paused"):
                setattr(self, k, bool(v))
            elif k == "tv_mode" and v in TV_MODES:
                self.tv_mode = v
            elif k == "lyrics_size" and v in ("s", "m", "l", "xl"):
                self.lyrics_size = v
            elif k == "speaker_delay":
                self.speaker_delay = round(max(0.0, min(3.0, float(v))) * 4) / 4
            elif k in ("lyrics_offset", "video_offset"):
                setattr(self, k, round(max(-5.0, min(5.0, float(v))) * 4) / 4)
