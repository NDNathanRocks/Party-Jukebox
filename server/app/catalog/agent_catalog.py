"""Catalogue fallback that runs lookups on the home agent (a residential IP).

If YouTube ever throttles the cloud server's datacenter IP, search keeps
working by asking the party PC to do it. Same ``MusicCatalog`` interface.
"""
from __future__ import annotations

import asyncio
from typing import Any

from ..models import Track
from .base import Playlist, VideoInfo
from .matcher import Candidate


def cand_from(d: dict[str, Any]) -> Candidate:
    return Candidate(Track.from_dict(d["track"]), d.get("result_type", "song"), d.get("video_type"))


class AgentCatalog:
    def __init__(self, link, timeout: float = 10.0):
        self.link = link
        self.timeout = timeout
        self.loop = asyncio.get_running_loop()

    def _call(self, method: str, *args: Any) -> Any:
        fut = asyncio.run_coroutine_threadsafe(
            self.link.request({"type": "rpc", "method": method, "args": list(args)}, timeout=self.timeout), self.loop)
        rep = fut.result(self.timeout + 1)
        if rep.get("error"):
            raise RuntimeError(rep["error"])
        return rep.get("result")

    def search_songs(self, query: str, limit: int = 10) -> list[Candidate]:
        return [cand_from(d) for d in self._call("search_songs", query, limit) or []]

    def search_videos(self, query: str, limit: int = 10) -> list[Candidate]:
        return [cand_from(d) for d in self._call("search_videos", query, limit) or []]

    def get_video(self, video_id: str) -> VideoInfo | None:
        d = self._call("get_video", video_id)
        return VideoInfo(**d) if d else None

    def get_playlist(self, playlist_id: str, limit: int = 200) -> Playlist | None:
        d = self._call("get_playlist", playlist_id, limit)
        return Playlist(d["name"], [Track.from_dict(t) for t in d["tracks"]]) if d else None
