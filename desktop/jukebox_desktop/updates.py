"""Is there a newer version? Only asks; the host decides."""
from __future__ import annotations

import logging
import re

import httpx

log = logging.getLogger("desktop.updates")
REPO = "NDNathanRocks/Party-Jukebox"
PAGE = "https://ndnathanrocks.github.io/Party-Jukebox/"


def parse(tag: str) -> tuple[int, ...] | None:
    m = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", tag.strip())
    return tuple(map(int, m.groups())) if m else None


async def newer(current: str, http: httpx.AsyncClient) -> str | None:
    """The newest version, if it's newer than this one."""
    try:
        r = await http.get(f"https://api.github.com/repos/{REPO}/releases/latest")
        r.raise_for_status()
        tag = str(r.json()["tag_name"])
    except (httpx.HTTPError, KeyError, TypeError, ValueError) as e:
        log.info("could not check for a new version: %r", e)
        return None
    latest, mine = parse(tag), parse(current)
    return tag.removeprefix("v") if latest and mine and latest > mine else None
