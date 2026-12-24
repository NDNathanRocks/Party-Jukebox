"""Time-synced lyrics from LRCLIB (https://lrclib.net, free, no key).

Never show the wrong song's lyrics: a result is accepted only if title, artist
and duration all line up.
"""
from __future__ import annotations

import asyncio
import logging
import re
from typing import Any

import httpx

from ..catalog.resolver import TTLCache
from ..models import Track
from ..textnorm import core_title, fold, primary_artist, similarity

log = logging.getLogger(__name__)

_LINE = re.compile(r"^((?:\[\d{1,3}:\d{1,2}(?:[.:]\d{1,3})?\])+)(.*)$")
_STAMP = re.compile(r"\[(\d{1,3}):(\d{1,2})(?:[.:](\d{1,3}))?\]")
_WORD = re.compile(r"<(\d{1,3}):(\d{1,2})(?:[.:](\d{1,3}))?>")


def _t(m: tuple[str, str, str | None]) -> float:
    mm, ss, frac = m
    f = float(f"0.{frac}") if frac else 0.0
    return int(mm) * 60 + int(ss) + f


def parse_lrc(lrc: str) -> list[dict[str, Any]]:
    """Parse (enhanced) LRC into [{t, text, words?:[{t, w}]}], sorted by time."""
    lines: list[dict[str, Any]] = []
    for raw in (lrc or "").splitlines():
        m = _LINE.match(raw.strip())
        if not m:
            continue
        stamps = [_t(s) for s in _STAMP.findall(m.group(1))]
        body = m.group(2).strip()
        words = None
        if _WORD.search(body):
            words = []
            parts = _WORD.split(body)
            # parts: [pre, mm, ss, frac, text, mm, ss, frac, text, ...]
            pre = parts[0].strip()
            if pre:
                words.append({"t": stamps[0], "w": pre})
            for i in range(1, len(parts) - 3, 4):
                w = parts[i + 3]
                if w.strip():
                    words.append({"t": _t((parts[i], parts[i + 1], parts[i + 2])), "w": w.strip()})
            body = " ".join(x["w"] for x in words)
        for s in stamps:
            entry: dict[str, Any] = {"t": round(s, 2), "text": body}
            if words:
                entry["words"] = words
            lines.append(entry)
    lines.sort(key=lambda x: x["t"])
    return lines


def acceptable(track: Track, rec: dict[str, Any]) -> bool:
    dur = rec.get("duration") or 0
    if track.duration and dur and abs(track.duration - dur) > 3:
        return False
    ts = similarity(core_title(track.title), core_title(rec.get("trackName") or ""))
    a_rec = fold(rec.get("artistName") or "")
    a_want = primary_artist(track.artist)
    as_ = max(similarity(a_want, primary_artist(rec.get("artistName") or "")), 0.95 if a_want and a_want in a_rec else 0)
    return ts >= 0.85 and as_ >= 0.75


class LyricsService:
    """Timed lyrics. YouTube Music's own (timed to the exact recording Pear plays) first, LRCLIB second."""

    def __init__(self, client: httpx.AsyncClient | None = None, ytm: Any = None):
        self.ytm = ytm  # anything with get_timed_lyrics(video_id) (sync); optional
        self.http = client or httpx.AsyncClient(
            base_url="https://lrclib.net",
            timeout=8.0,
            headers={"User-Agent": "party-jukebox/1.0 (https://github.com/)"},
        )
        self.cache = TTLCache(maxsize=1000, ttl=12 * 3600)

    async def get(self, track: Track) -> dict[str, Any]:
        hit = self.cache.get(track.video_id)
        if hit is not None:
            return hit
        result = {"video_id": track.video_id, "synced": None, "plain": None, "instrumental": False, "source": None}
        if self.ytm is not None and hasattr(self.ytm, "get_timed_lyrics"):
            try:
                lines = await asyncio.wait_for(asyncio.to_thread(self.ytm.get_timed_lyrics, track.video_id), 10)
            except Exception as e:  # noqa: BLE001 - fall through to LRCLIB
                log.info("YTM lyrics unavailable for %s: %r", track.title, e)
                lines, result["failed"] = None, True
            if lines:
                result["synced"] = lines
                result["plain"] = "\n".join(x["text"] for x in lines)
                result["source"] = "ytmusic"
                self.cache.set(track.video_id, result)
                return result
        try:
            rec = await self._lookup(track)
        except Exception as e:  # noqa: BLE001 - lyrics are optional, never fail the party
            log.warning("lyrics lookup failed for %s: %r", track.title, e)
            return {**result, "failed": True}  # not an answer: the caller may ask again
        if rec:
            result["instrumental"] = bool(rec.get("instrumental"))
            if rec.get("syncedLyrics"):
                result["synced"] = parse_lrc(rec["syncedLyrics"])
            if rec.get("plainLyrics"):
                result["plain"] = rec["plainLyrics"]
            result["source"] = "lrclib"
            result.pop("failed", None)
        if not result.get("failed"):
            self.cache.set(track.video_id, result)
        return result

    async def _lookup(self, track: Track) -> dict[str, Any] | None:
        title = core_title(track.title) or track.title
        artist = primary_artist(track.artist) or track.artist
        params = {"track_name": track.title, "artist_name": track.artist.split(",")[0]}
        if track.duration:
            params["duration"] = str(track.duration)
        if track.album:
            params["album_name"] = track.album
        r = await self.http.get("/api/get", params=params)
        if r.status_code == 200:
            rec = r.json()
            if acceptable(track, rec):
                return rec
        r = await self.http.get("/api/search", params={"track_name": title, "artist_name": artist})
        if r.status_code != 200:
            return None
        recs = [x for x in r.json() if acceptable(track, x)]
        recs.sort(key=lambda x: (not x.get("syncedLyrics"), abs((x.get("duration") or 0) - track.duration)))
        return recs[0] if recs else None
