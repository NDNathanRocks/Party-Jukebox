"""Text normalisation helpers used for de-duplication and catalogue matching."""
from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher

_BRACKETS = re.compile(r"[\(\[\{][^\)\]\}]*[\)\]\}]")
_FEAT = re.compile(r"\s+(feat\.?|ft\.?|featuring|with)\s+.*$", re.I)
_DASH_SUFFIX = re.compile(
    r"\s+-\s+(.*?(remaster|version|edit|mix|mono|stereo|single|live|from|acoustic|radio|bonus|deluxe|anniversary).*)$",
    re.I,
)
_NON_ALNUM = re.compile(r"[^a-z0-9 ]+")
_WS = re.compile(r"\s+")


def fold(s: str) -> str:
    """Lowercase, strip accents and punctuation, collapse whitespace."""
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = s.lower().replace("&", " and ").replace("’", "'").replace("'", "")
    s = _NON_ALNUM.sub(" ", s)
    return _WS.sub(" ", s).strip()


def core_title(title: str) -> str:
    """Title without bracketed suffixes, 'feat.' credits and '- Remastered' tails."""
    t = title or ""
    t = _DASH_SUFFIX.sub("", t)
    t = _BRACKETS.sub(" ", t)
    t = _FEAT.sub("", t)
    return fold(t)


def split_artists(artist: str) -> list[str]:
    parts = re.split(r",|&| and | x | feat\.? | ft\.? | featuring | with |;|/", artist or "", flags=re.I)
    return [fold(p) for p in parts if fold(p)]


def primary_artist(artist: str) -> str:
    a = split_artists(artist)
    return a[0] if a else ""


def similarity(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    return SequenceMatcher(None, a, b).ratio()


def song_key(title: str, artist: str) -> str:
    """Key that identifies 'the same song' across different video ids."""
    return f"{core_title(title)}|{primary_artist(artist)}"


CHRISTMAS_WORDS = re.compile(
    r"christmas|xmas|santa|sleigh|snow|jingle|mistletoe|reindeer|rudolph|noel|navidad|"
    r"holiday|winter wonderland|silent night|feliz|frosty|let it snow|carol|december|"
    r"deck the halls|chestnuts|white christmas|elf|nutcracker|yule|bells|hallelujah",
    re.I,
)


def looks_christmassy(title: str, album: str | None = None) -> bool:
    return bool(CHRISTMAS_WORDS.search(title or "") or CHRISTMAS_WORDS.search(album or ""))
