"""Recognise music links pasted or shared by guests.

Handles messy share text like ``"Check this out! https://open.spotify.com/track/..?si=.."``,
Spotify URIs, youtu.be short links, music.youtube.com, shorts and playlists.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import parse_qs, urlparse

MAX_TEXT = 2000


@dataclass(frozen=True)
class LinkRef:
    kind: str  # spotify_track | spotify_playlist | spotify_album | yt_video | yt_playlist | spotify_short
    id: str
    url: str = ""


_URL = re.compile(r"https?://[^\s<>\"']+", re.I)
_SPOTIFY_URI = re.compile(r"spotify:(track|playlist|album):([A-Za-z0-9]{22})")
_YT_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
_SP_ID = re.compile(r"^[A-Za-z0-9]{22}$")
_YT_LIST = re.compile(r"^[A-Za-z0-9_-]{10,64}$")


def find_link(text: str) -> LinkRef | None:
    text = (text or "")[:MAX_TEXT]
    m = _SPOTIFY_URI.search(text)
    if m:
        return LinkRef(f"spotify_{m.group(1)}", m.group(2), m.group(0))
    for raw in _URL.findall(text):
        ref = parse_url(raw.rstrip(".,!?)"))
        if ref:
            return ref
    return None


def parse_url(url: str) -> LinkRef | None:
    try:
        u = urlparse(url)
    except ValueError:
        return None
    host = (u.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    path = [p for p in u.path.split("/") if p]
    q = parse_qs(u.query)

    if host in ("open.spotify.com", "play.spotify.com"):
        # /intl-de/track/<id>, /embed/track/<id>, /track/<id>
        path = [p for p in path if not p.startswith("intl-") and p != "embed"]
        if len(path) >= 2 and path[0] in ("track", "playlist", "album") and _SP_ID.match(path[1]):
            return LinkRef(f"spotify_{path[0]}", path[1], url)
        return None
    if host in ("spotify.link", "spotify.app.link"):
        return LinkRef("spotify_short", url, url)

    if host in ("youtu.be",):
        if path and _YT_ID.match(path[0]):
            return LinkRef("yt_video", path[0], url)
        return None
    if host in ("youtube.com", "m.youtube.com", "music.youtube.com"):
        v = q.get("v", [None])[0]
        lst = q.get("list", [None])[0]
        if path[:1] == ["watch"] and v and _YT_ID.match(v):
            return LinkRef("yt_video", v, url)
        if path[:1] in (["shorts"], ["live"], ["embed"]) and len(path) > 1 and _YT_ID.match(path[1]):
            return LinkRef("yt_video", path[1], url)
        if path[:1] == ["playlist"] and lst and _YT_LIST.match(lst):
            return LinkRef("yt_playlist", lst, url)
        if path[:1] == ["browse"] and len(path) > 1 and path[1].startswith("MPRE"):
            return LinkRef("yt_album", path[1], url)
        return None
    return None
