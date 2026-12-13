"""Interfaces for the (unofficial) music catalogue backends.

Everything that talks to YouTube Music or Spotify sits behind these small
interfaces, so a library can be swapped out if YouTube changes something.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from ..models import Track
from .matcher import Candidate, SourceTrack


@dataclass
class VideoInfo:
    video_id: str
    title: str
    artist: str
    duration: int
    video_type: str | None  # MUSIC_VIDEO_TYPE_ATV / OMV / UGC / None
    playable_in_embed: bool = True
    thumbnail: str | None = None
    album: str | None = None


@dataclass
class Playlist:
    name: str
    tracks: list[Track]


@dataclass
class SourcePlaylist:
    name: str
    tracks: list[SourceTrack]


class MusicCatalog(Protocol):
    """YouTube Music-like catalogue. Methods are blocking; callers run them in a thread."""

    def search_songs(self, query: str, limit: int = 10) -> list[Candidate]: ...

    def search_videos(self, query: str, limit: int = 10) -> list[Candidate]: ...

    def get_video(self, video_id: str) -> VideoInfo | None: ...

    def get_playlist(self, playlist_id: str, limit: int = 200) -> Playlist | None: ...


class SpotifySource(Protocol):
    def get_track(self, track_id: str) -> SourceTrack | None: ...

    def get_collection(self, kind: str, collection_id: str) -> SourcePlaylist | None: ...

    def expand_short_link(self, url: str) -> str | None: ...
