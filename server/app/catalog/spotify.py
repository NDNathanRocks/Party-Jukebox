"""Read Spotify track / playlist / album metadata.

Two interchangeable strategies:

* ``SpotifyWebAPI`` - official Web API with client-credentials (needs
  SPOTIFY_CLIENT_ID / SPOTIFY_CLIENT_SECRET). Gives ISRC codes. Since late 2024
  new apps can't read Spotify-owned editorial playlists, so it falls back.
* ``SpotifyEmbed`` - the public embed page (no key). Title, artists, duration.

``SpotifyChain`` tries them in order.
"""
from __future__ import annotations

import base64
import json
import logging
import re
import time

import httpx

from .base import SourcePlaylist
from .matcher import SourceTrack

log = logging.getLogger(__name__)
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
_NEXT = re.compile(r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>', re.S)


def _found(r: httpx.Response) -> bool:
    """False: there's no such thing. Spotify being down or too busy isn't that, and raises."""
    if r.status_code == 429 or r.status_code >= 500:
        r.raise_for_status()
    return r.status_code == 200


def _split_subtitle(sub: str) -> list[str]:
    return [a.strip() for a in re.split(r",\s*", sub or "") if a.strip()]


class SpotifyEmbed:
    def __init__(self, client: httpx.Client | None = None):
        self.http = client or httpx.Client(timeout=8.0, headers={"User-Agent": UA}, follow_redirects=True)

    def _entity(self, kind: str, sid: str) -> dict | None:
        r = self.http.get(f"https://open.spotify.com/embed/{kind}/{sid}")
        if not _found(r):
            return None
        m = _NEXT.search(r.text)
        if not m:
            return None
        data = json.loads(m.group(1))
        return data.get("props", {}).get("pageProps", {}).get("state", {}).get("data", {}).get("entity")

    def get_track(self, track_id: str) -> SourceTrack | None:
        e = self._entity("track", track_id)
        if not e:
            return None
        return SourceTrack(
            title=e.get("title") or e.get("name") or "",
            artists=[a["name"] for a in e.get("artists") or [] if a.get("name")],
            duration=round((e.get("duration") or 0) / 1000),
            source_id=track_id,
        )

    def get_collection(self, kind: str, collection_id: str) -> SourcePlaylist | None:
        e = self._entity(kind, collection_id)
        if not e:
            return None
        tracks = []
        for t in e.get("trackList") or []:
            if t.get("entityType", "track") != "track" or t.get("isPlayable") is False:
                continue
            uri = t.get("uri", "")
            tracks.append(SourceTrack(
                title=t.get("title") or "",
                artists=_split_subtitle(t.get("subtitle") or ""),
                duration=round((t.get("duration") or 0) / 1000),
                source_id=uri.rsplit(":", 1)[-1] if uri else None,
            ))
        return SourcePlaylist(e.get("name") or e.get("title") or "Spotify playlist", tracks)

    def expand_short_link(self, url: str) -> str | None:
        r = self.http.get(url)
        final = str(r.url)
        if "open.spotify.com" in final:
            return final
        m = re.search(r"https://open\.spotify\.com/[^\"'\s<>]+", r.text)
        return m.group(0) if m else None


class SpotifyWebAPI:
    def __init__(self, client_id: str, client_secret: str, client: httpx.Client | None = None):
        self.cid, self.secret = client_id, client_secret
        self.http = client or httpx.Client(timeout=8.0)
        self._token: str | None = None
        self._exp = 0.0

    def _auth(self) -> dict[str, str]:
        if not self._token or time.time() > self._exp - 60:
            basic = base64.b64encode(f"{self.cid}:{self.secret}".encode()).decode()
            r = self.http.post("https://accounts.spotify.com/api/token",
                               data={"grant_type": "client_credentials"},
                               headers={"Authorization": f"Basic {basic}"})
            r.raise_for_status()
            d = r.json()
            self._token, self._exp = d["access_token"], time.time() + d.get("expires_in", 3600)
        return {"Authorization": f"Bearer {self._token}"}

    @staticmethod
    def _src(t: dict) -> SourceTrack:
        return SourceTrack(
            title=t.get("name", ""),
            artists=[a["name"] for a in t.get("artists") or []],
            duration=round((t.get("duration_ms") or 0) / 1000),
            album=(t.get("album") or {}).get("name"),
            isrc=(t.get("external_ids") or {}).get("isrc"),
            source_id=t.get("id"),
        )

    def get_track(self, track_id: str) -> SourceTrack | None:
        r = self.http.get(f"https://api.spotify.com/v1/tracks/{track_id}", headers=self._auth())
        if not _found(r):
            return None
        return self._src(r.json())

    def get_collection(self, kind: str, collection_id: str) -> SourcePlaylist | None:
        if kind == "album":
            r = self.http.get(f"https://api.spotify.com/v1/albums/{collection_id}", headers=self._auth())
            if not _found(r):
                return None
            d = r.json()
            tracks = [self._src({**t, "album": {"name": d.get("name")}}) for t in d["tracks"]["items"]]
            return SourcePlaylist(d.get("name", "Album"), tracks)
        r = self.http.get(f"https://api.spotify.com/v1/playlists/{collection_id}",
                          params={"fields": "name,tracks.items(track(id,name,duration_ms,external_ids,artists(name),album(name)))"},
                          headers=self._auth())
        if not _found(r):
            return None
        d = r.json()
        tracks = [self._src(i["track"]) for i in d["tracks"]["items"] if i.get("track") and i["track"].get("id")]
        return SourcePlaylist(d.get("name", "Playlist"), tracks)

    def expand_short_link(self, url: str) -> str | None:
        return None


class SpotifyChain:
    def __init__(self, *sources):
        self.sources = [s for s in sources if s]

    def _try(self, fn: str, *args):
        """None: none of them has it. Raises if there's no telling, because the last one failed."""
        failed = None
        for s in self.sources:
            failed = None
            try:
                r = getattr(s, fn)(*args)
                if r:
                    return r
            except Exception as e:  # noqa: BLE001 - any failure falls through to the next source
                log.warning("spotify %s via %s failed: %s", fn, type(s).__name__, e)
                failed = e
        if failed:
            raise failed
        return None

    def get_track(self, track_id: str) -> SourceTrack | None:
        return self._try("get_track", track_id)

    def get_collection(self, kind: str, collection_id: str) -> SourcePlaylist | None:
        return self._try("get_collection", kind, collection_id)

    def expand_short_link(self, url: str) -> str | None:
        return self._try("expand_short_link", url)
