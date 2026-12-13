"""YouTube Music catalogue via the unofficial ``ytmusicapi`` library (no account needed)."""
from __future__ import annotations

import logging
import re
import threading
from typing import Any

from ..models import Track
from .base import Playlist, VideoInfo
from .matcher import Candidate

log = logging.getLogger(__name__)


def big_thumb(thumbnails: list[dict[str, Any]] | None, video_id: str | None = None) -> str | None:
    if thumbnails:
        url = thumbnails[-1].get("url", "")
        # googleusercontent art can be requested at any size
        url = re.sub(r"=w\d+-h\d+", "=w544-h544", url)
        return url or None
    if video_id:
        return f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg"
    return None


def _artists(item: dict[str, Any]) -> str:
    names = [a.get("name", "") for a in item.get("artists") or [] if a.get("name")]
    # search results sometimes include "Song" or view counts as pseudo-artists
    names = [n for n in names if not re.match(r"^\d[\d.,]*[KMB]? (views|plays)$", n)]
    return ", ".join(names)


def _duration(item: dict[str, Any]) -> int:
    if item.get("duration_seconds"):
        return int(item["duration_seconds"])
    d = item.get("duration") or item.get("length") or ""
    parts = [int(p) for p in str(d).split(":") if p.isdigit()]
    secs = 0
    for p in parts:
        secs = secs * 60 + p
    return secs


def _candidate(item: dict[str, Any], result_type: str) -> Candidate | None:
    vid = item.get("videoId")
    if not vid or item.get("isAvailable") is False:
        return None
    album = (item.get("album") or {}).get("name") if isinstance(item.get("album"), dict) else None
    t = Track(
        video_id=vid,
        title=item.get("title") or "",
        artist=_artists(item),
        duration=_duration(item),
        album=album,
        thumbnail=big_thumb(item.get("thumbnails") or item.get("thumbnail"), vid),
        explicit=bool(item.get("isExplicit")),
    )
    return Candidate(track=t, result_type=result_type, video_type=item.get("videoType"))


class YTMusicCatalog:
    def __init__(self) -> None:
        self._local = threading.local()

    @property
    def yt(self):
        # YTMusic holds a requests.Session; keep one per worker thread.
        if not hasattr(self._local, "yt"):
            from ytmusicapi import YTMusic

            self._local.yt = YTMusic()
        return self._local.yt

    def search_songs(self, query: str, limit: int = 10) -> list[Candidate]:
        res = self.yt.search(query, filter="songs", limit=limit)
        return [c for c in (_candidate(r, "song") for r in res) if c][:limit]

    def search_videos(self, query: str, limit: int = 10) -> list[Candidate]:
        res = self.yt.search(query, filter="videos", limit=limit)
        return [c for c in (_candidate(r, "video") for r in res) if c][:limit]

    def get_timed_lyrics(self, video_id: str) -> list[dict[str, Any]] | None:
        """YouTube Music's own line-timed lyrics (from Musixmatch) for exactly this recording, if it has them."""
        wp = self.yt.get_watch_playlist(videoId=video_id, limit=1)
        browse = wp.get("lyrics")
        if not browse:
            return None
        res = self.yt.get_lyrics(browse, timestamps=True)
        if not res or not res.get("hasTimestamps"):
            return None
        lines = []
        for ln in res.get("lyrics") or []:
            text = (getattr(ln, "text", "") or "").strip()
            start = getattr(ln, "start_time", None)
            if start is None:
                continue
            lines.append({"t": round(start / 1000, 2), "text": "" if text in ("\u266a", "") else text})
        return lines if sum(1 for x in lines if x["text"]) >= 3 else None

    def get_video(self, video_id: str) -> VideoInfo | None:
        s = self.yt.get_song(video_id)
        vd = s.get("videoDetails") or {}
        if not vd.get("videoId"):
            return None
        ps = s.get("playabilityStatus") or {}
        mf = (s.get("microformat") or {}).get("microformatDataRenderer") or {}
        author = vd.get("author") or ""
        author = re.sub(r"\s*-\s*Topic$", "", author)
        thumbs = (vd.get("thumbnail") or {}).get("thumbnails")
        return VideoInfo(
            video_id=vd["videoId"],
            title=vd.get("title") or mf.get("title") or "",
            artist=author,
            duration=int(vd.get("lengthSeconds") or 0),
            video_type=vd.get("musicVideoType"),
            playable_in_embed=bool(ps.get("playableInEmbed", True)) and ps.get("status", "OK") == "OK",
            thumbnail=big_thumb(thumbs, vd["videoId"]),
        )

    def get_playlist(self, playlist_id: str, limit: int = 200) -> Playlist | None:
        if playlist_id.startswith("MPRE"):
            alb = self.yt.get_album(playlist_id)
            thumb = big_thumb(alb.get("thumbnails"))
            tracks = []
            for it in alb.get("tracks") or []:
                c = _candidate(it, "song")
                if c:
                    c.track.album = alb.get("title")
                    c.track.thumbnail = c.track.thumbnail if "googleusercontent" in (c.track.thumbnail or "") else thumb
                    if not c.track.artist:
                        c.track.artist = _artists(alb)
                    tracks.append(c.track)
            return Playlist(alb.get("title") or "Album", tracks[:limit])
        pid = playlist_id[2:] if playlist_id.startswith("VL") else playlist_id
        if pid.startswith("RD"):
            wp = self.yt.get_watch_playlist(playlistId=pid, limit=limit)
            tracks = []
            for it in wp.get("tracks") or []:
                c = _candidate({**it, "thumbnails": it.get("thumbnail")}, "song")
                if c:
                    tracks.append(c.track)
            return Playlist("Mix", tracks[:limit])
        pl = self.yt.get_playlist(pid, limit=limit)
        tracks = []
        for it in pl.get("tracks") or []:
            c = _candidate(it, "song")
            if c:
                tracks.append(c.track)
        return Playlist(pl.get("title") or "Playlist", tracks[:limit])
