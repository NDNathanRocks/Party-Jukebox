"""High-level, async music lookups used by the API: search, links, playlists, TV video.

Wraps the blocking catalogue backends with thread offloading, timeouts and a TTL cache.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from collections.abc import Callable

from ..models import Track
from ..textnorm import core_title, fold, primary_artist, similarity, song_key, split_artists
from .base import MusicCatalog, SpotifySource, VideoInfo
from .links import LinkRef, find_link, parse_url
from .matcher import Candidate, MatchResult, SourceTrack, choose

log = logging.getLogger(__name__)

NOT_A_REAL_VIDEO = re.compile(
    r"\blyric|\bletra|traduc|legenda|subtitul|\bsub espa|\bkaraoke|\bcover\b|\blive\b|\baudio\b|"
    r"visuali[sz]er|instrumental|\b8d\b|slowed|sped up|reaction|tutorial|\bfan ?made\b|\bremix\b"
)


# what a phone may send back to us as a song: these end up in outgoing URLs
YT_REF = re.compile(r"^yt:[A-Za-z0-9_-]{6,20}$")
SP_REF = re.compile(r"^sp:[A-Za-z0-9]{22}$")


class TTLCache:
    def __init__(self, maxsize: int = 2000, ttl: float = 3600):
        self.maxsize, self.ttl = maxsize, ttl
        self._d: OrderedDict[Any, tuple[float, Any]] = OrderedDict()

    def get(self, key: Any) -> Any:
        v = self._d.get(key)
        if not v:
            return None
        if v[0] < time.time():
            self._d.pop(key, None)
            return None
        self._d.move_to_end(key)
        return v[1]

    def set(self, key: Any, value: Any, ttl: float | None = None) -> None:
        if value == []:
            ttl = 20  # "nothing found" may only have been a hiccup: "Search again" should mean it
        self._d[key] = (time.time() + (ttl or self.ttl), value)
        self._d.move_to_end(key)
        while len(self._d) > self.maxsize:
            self._d.popitem(last=False)


# Lookups mostly wait on the network. Python's default pool can be as small as five threads on a small server,
# and then ten guests searching at once wait for each other.
POOL = ThreadPoolExecutor(max_workers=24, thread_name_prefix="lookup")


async def in_thread(fn: Callable, *args: Any) -> Any:
    return await asyncio.get_running_loop().run_in_executor(POOL, fn, *args)


class LookupError_(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


def track_view(t: Track, ref: str | None = None) -> dict[str, Any]:
    d = t.to_dict()
    d["ref"] = ref or f"yt:{t.video_id}"
    return d


def source_view(s: SourceTrack) -> dict[str, Any]:
    return {"ref": f"sp:{s.source_id}", "title": s.title, "artist": s.artist, "duration": s.duration,
            "video_id": None, "thumbnail": None}


def _as_long(a: Track, b: Track) -> bool:
    return not a.duration or not b.duration or abs(a.duration - b.duration) <= 6


class Resolver:
    def __init__(self, catalog: MusicCatalog, spotify: SpotifySource, timeout: float = 12.0,
                 fallback_catalog: Callable[[], MusicCatalog | None] | None = None,
                 local_catalog: Callable[[], MusicCatalog | None] | None = None):
        self.catalog = catalog
        # The party PC's own catalogue (via the agent), asked first when connected: what YouTube Music
        # lists, and what's blocked, depends on the country, and the player is there, not in the cloud.
        self.local_catalog = local_catalog
        self.local_timeout = 5.0
        self.spotify = spotify
        self.timeout = timeout
        self.fallback_catalog = fallback_catalog
        self.cache = TTLCache()
        self.tracks = TTLCache(maxsize=5000, ttl=6 * 3600)  # video_id -> Track seen in results
        self.video_hints = TTLCache(maxsize=2000, ttl=12 * 3600)  # song id -> the music video a guest linked to
        self.unplayable: set[str] = set()  # ids the player reported as blocked/unavailable where it is
        self._under_way: dict[Any, asyncio.Task] = {}  # the same search from several phones is made once

    async def _once(self, key: Any, work: Callable[[], Any]) -> Any:
        task = self._under_way.get(key)
        if task is None:
            task = self._under_way[key] = asyncio.create_task(work())

            def done(t: asyncio.Task) -> None:
                self._under_way.pop(key, None)
                if not t.cancelled():
                    t.exception()  # seen, even if everyone who asked has gone

            task.add_done_callback(done)
        return await asyncio.shield(task)

    async def _run(self, fn: Callable, *args, cache_key: Any = None, ttl: float | None = None) -> Any:
        if cache_key is not None:
            hit = self.cache.get(cache_key)
            if hit is not None:
                return hit
        try:
            res = await asyncio.wait_for(in_thread(fn, *args), self.timeout)
        except Exception as e:  # noqa: BLE001
            log.warning("lookup %s%s failed: %r", getattr(fn, "__name__", fn), args[:1], e)
            raise
        if cache_key is not None and res is not None:
            self.cache.set(cache_key, res, ttl)
        return res

    async def _spotify(self, method: str, *args, cache_key: Any) -> Any:
        try:
            return await self._run(getattr(self.spotify, method), *args, cache_key=cache_key)
        except LookupError_:
            raise
        except Exception:
            raise LookupError_("spotify_down", "Spotify isn't answering. Try again, or search by name.") from None

    async def _cat(self, method: str, *args, cache_key: Any = None) -> Any:
        if cache_key is None:
            return await self._ask(method, *args)
        return await self._once(cache_key, lambda: self._ask(method, *args, cache_key=cache_key))

    async def _ask(self, method: str, *args, cache_key: Any = None) -> Any:
        """Call the party PC's catalogue if it's connected, else (or if it fails) the server's own, then the
        fallback."""
        local = self.local_catalog() if self.local_catalog else None
        if local is not None:
            if cache_key is not None:
                hit = self.cache.get(cache_key)
                if hit is not None:
                    return hit
            try:
                res = await asyncio.wait_for(in_thread(getattr(local, method), *args), self.local_timeout)
                if cache_key is not None and res is not None:
                    self.cache.set(cache_key, res)
                return res
            except Exception as e:  # noqa: BLE001 - fall through to the server's own lookup
                log.info("party PC lookup %s failed (%r); using the server's", method, e)
        try:
            return await self._run(getattr(self.catalog, method), *args, cache_key=cache_key)
        except Exception:
            fb = self.fallback_catalog() if self.fallback_catalog else None
            if not fb:
                raise LookupError_("catalog_down", "Search is having a moment. Try again in a few seconds.") from None
            try:
                return await self._run(getattr(fb, method), *args, cache_key=cache_key)
            except Exception:
                raise LookupError_("catalog_down", "Search is having a moment. Try again in a few seconds.") from None

    def _remember(self, tracks: list[Track]) -> None:
        for t in tracks:
            self.tracks.set(t.video_id, t)

    # ----------------------------------------------------------------- search
    async def search(self, query: str, limit: int = 12) -> list[Track]:
        query = " ".join(query.split())[:100]
        if not query:
            return []
        local = self.local_catalog() if self.local_catalog else None
        out = await self._search_both(query, limit) if local is not None else []
        if not out:
            songs: list[Candidate] = await self._cat("search_songs", query, limit, cache_key=("s", fold(query), limit))
            out = [c.track for c in songs if c.track.video_id not in self.unplayable]
        if len(out) < 4:
            try:
                vids: list[Candidate] = await self._cat("search_videos", query, 6, cache_key=("v", fold(query)))
            except LookupError_:
                if not out:
                    raise
                vids = []  # the few songs we do have are worth showing
            out += [c.track for c in vids if c.track.video_id not in {t.video_id for t in out}
                    and c.track.video_id not in self.unplayable]
        self._remember(out)
        return out[:limit]

    @staticmethod
    def _version_key(t: Track) -> tuple[str, str]:
        """The whole title: in search a remix, a live cut and "(Taylor's Version)" are songs of their own."""
        return fold(t.title), primary_artist(t.artist)

    def _same_version(self, a: Track, b: Track) -> bool:
        return self._version_key(a) == self._version_key(b) and _as_long(a, b)

    async def _search_both(self, query: str, limit: int) -> list[Track]:
        """Rank by the cloud server's search (a better popularity signal than an anonymous search here) but
        hand out the party PC's copy of each song, which is what plays where the player is."""
        srv_t = asyncio.create_task(self._run(self.catalog.search_songs, query, limit, cache_key=("srv-s", fold(query), limit)))
        loc_t = asyncio.create_task(self._cat("search_songs", query, limit, cache_key=("s", fold(query), limit)))
        srv, loc = await asyncio.gather(srv_t, loc_t, return_exceptions=True)
        srv = [] if isinstance(srv, BaseException) else srv
        loc = [] if isinstance(loc, BaseException) else loc
        here = [c.track for c in loc if c.track.video_id not in self.unplayable]
        # the PC's own title for a song can differ a little: fine, unless that one is another of the results
        spare = [u for u in here if not any(self._same_version(u, c.track) for c in srv)]
        out: list[Track] = []
        unmatched: list[int] = []
        for c in srv:
            t = c.track
            if t.video_id in self.unplayable:
                continue
            mine = next((u for u in here if self._same_version(u, t)), None) or next(
                (u for u in spare if song_key(u.title, u.artist) == song_key(t.title, t.artist) and _as_long(u, t)), None)
            if mine is not None:
                out.append(mine)
            else:
                out.append(t)
                unmatched.append(len(out) - 1)

        async def localize(i: int) -> None:
            t = out[i]
            q = f"{fold(t.title)} {primary_artist(t.artist)}"
            try:
                cands = await self._cat("search_songs", q, 5, cache_key=("s", fold(q), 5))
            except LookupError_:
                return
            for c in cands:
                u = c.track
                if u.video_id not in self.unplayable and self._same_version(u, t):
                    out[i] = u
                    return

        await asyncio.gather(*(localize(i) for i in unmatched[:3]))
        uniq: list[Track] = []
        for t in out + here:  # two rows nobody could tell apart are one song
            if not any(t.video_id == u.video_id or self._same_version(t, u) for u in uniq):
                uniq.append(t)
        return uniq

    # ----------------------------------------------------------------- links
    async def resolve_text(self, text: str) -> dict[str, Any] | None:
        ref = find_link(text)
        if not ref:
            return None
        if ref.kind == "spotify_short":
            full = await self._spotify("expand_short_link", ref.id, cache_key=("short", ref.id))
            ref = parse_url(full) if full else None
            if not ref:
                raise LookupError_("bad_link", "Couldn't open that Spotify link. Try 'Copy link' again in Spotify.")
        return await self.resolve_ref_link(ref)

    async def resolve_ref_link(self, ref: LinkRef) -> dict[str, Any]:
        if ref.kind == "spotify_track":
            src = await self._spotify("get_track", ref.id, cache_key=("sp", ref.id))
            if not src:
                raise LookupError_("not_found", "Couldn't find that Spotify song. Is the link complete?")
            return await self._match_view(src)
        if ref.kind in ("spotify_playlist", "spotify_album"):
            kind = ref.kind.split("_")[1]
            pl = await self._spotify("get_collection", kind, ref.id, cache_key=("spc", kind, ref.id))
            if not pl or not pl.tracks:
                raise LookupError_("not_found", "Couldn't read that playlist. It may be private.")
            for s in pl.tracks:
                if s.source_id:
                    self.cache.set(("sp", s.source_id), s)
            return {"kind": "playlist", "name": pl.name, "items": [source_view(s) for s in pl.tracks[:200] if s.source_id]}
        if ref.kind == "yt_video":
            return {"kind": "track", "track": track_view(await self._from_video(ref.id))}
        if ref.kind in ("yt_playlist", "yt_album"):
            pl = await self._cat("get_playlist", ref.id, 200, cache_key=("pl", ref.id))
            if not pl or not pl.tracks:
                raise LookupError_("not_found", "Couldn't read that playlist. It may be private.")
            self._remember(pl.tracks)
            return {"kind": "playlist", "name": pl.name, "items": [track_view(t) for t in pl.tracks]}
        raise LookupError_("bad_link", "That link isn't a song or playlist we can play.")

    async def _match_view(self, src: SourceTrack) -> dict[str, Any]:
        m = await self.match_source(src)
        if m.best and m.confident:
            return {"kind": "track", "track": track_view(m.best.track),
                    "source": {"title": src.title, "artist": src.artist, "duration": src.duration}}
        if not m.candidates:
            raise LookupError_("no_match", f"Couldn't find \"{src.title}\" on YouTube Music. Try searching for it instead.")
        return {"kind": "choose", "source": {"title": src.title, "artist": src.artist, "duration": src.duration},
                "candidates": [track_view(c.track) for c in m.candidates]}

    async def match_source(self, src: SourceTrack) -> MatchResult:
        q = f"{core_title(src.title)} {primary_artist(src.artist)}"
        cands: list[Candidate] = list(await self._cat("search_songs", q, 10, cache_key=("s", fold(q), 10)))
        if src.isrc:
            try:
                cands += await self._cat("search_songs", src.isrc, 5, cache_key=("s", src.isrc))
            except LookupError_:
                pass
        cands = [c for c in cands if c.track.video_id not in self.unplayable]
        result = choose(src, cands)
        if not result.confident:
            # Some songs only exist as music videos, or the song search missed. Widen.
            q2 = f"{src.title} {src.artist}"
            try:
                cands += await self._cat("search_videos", q2, 8, cache_key=("v", fold(q2)))
                cands += await self._cat("search_songs", q2, 10, cache_key=("s", fold(q2), 10))
            except LookupError_:
                pass
            cands = [c for c in cands if c.track.video_id not in self.unplayable]
            result = choose(src, cands)
        self._remember([c.track for c in cands])
        return result

    async def playable_alternatives(self, track: Track, limit: int = 3) -> list[Track]:
        """Other uploads of the same recording, for when the player says this one can't be played here
        (YouTube Music often lists one song under several ids, some blocked in some countries)."""
        src = SourceTrack(title=track.title, artists=split_artists(track.artist) or [track.artist],
                          duration=track.duration, album=track.album)
        res = await self.match_source(src)
        out = []
        for c in res.candidates:
            t = c.track
            if t.video_id == track.video_id or t.video_id in self.unplayable:
                continue
            if c.reasons.get("title", 0) < 0.9 or c.reasons.get("artist", 0) < 0.7:
                continue
            if re.findall(r"\d+", core_title(t.title)) != re.findall(r"\d+", core_title(track.title)):
                continue  # "Pt. 2" is another song, however alike the titles look
            if track.duration and t.duration and abs(track.duration - t.duration) > 6:
                continue
            out.append(t)
        return out[:limit]

    async def _from_video(self, video_id: str) -> Track:
        """A YouTube video id -> the track to play (prefer official audio). The video is remembered for the TV."""
        info: VideoInfo | None = await self._cat("get_video", video_id, cache_key=("vi", video_id))
        if not info:
            raise LookupError_("not_found", "That video isn't available.")
        as_track = Track(info.video_id, info.title, info.artist, info.duration, thumbnail=info.thumbnail)
        if info.video_type == "MUSIC_VIDEO_TYPE_OMV":
            # Map the music video to its audio track so the TV can show the video while audio is clean.
            src = SourceTrack(title=info.title, artists=[info.artist], duration=info.duration)
            try:
                m = await self.match_source(src)
            except LookupError_:
                m = None
            if m and m.best and m.confident and m.best.video_type == "MUSIC_VIDEO_TYPE_ATV":
                self._remember([m.best.track])
                self.video_hints.set(m.best.track.video_id, info.video_id)
                return m.best.track
        self._remember([as_track])
        return as_track

    async def resolve_ref(self, ref: str) -> dict[str, Any]:
        """Turn a ref picked by a guest ("yt:<id>" or "sp:<id>") into a track or a choice."""
        if YT_REF.match(ref):
            vid = ref[3:]
            known = self.tracks.get(vid)
            return {"kind": "track", "track": track_view(known or await self._from_video(vid))}
        if SP_REF.match(ref):
            return await self.resolve_ref_link(LinkRef("spotify_track", ref[3:]))
        raise LookupError_("bad_ref", "Something went wrong picking that song.")

    def known_track(self, video_id: str) -> Track | None:
        return self.tracks.get(video_id)

    # -------------------------------------------------------- TV music video
    async def paired_video(self, pair: dict[str, Any]) -> dict[str, Any] | None:
        """A video YouTube Music itself pairs with the song, with its time map: synced by construction.

        Only embeddability is checked; if that lookup fails we still try it (the TV falls back to art
        on a player error).
        """
        mv = pair.get("mv_id")
        segs = [s for s in pair.get("segments") or [] if isinstance(s, (list, tuple)) and len(s) == 3]
        if not mv or not segs:
            return None
        duration = float(pair.get("mv_duration") or 0)
        try:
            vi = await self._cat("get_video", mv, cache_key=("vi", mv))
        except LookupError_:
            vi = None
        if vi is not None:
            if not vi.playable_in_embed:
                return None
            duration = vi.duration or duration
        a0, v0, _ = segs[0]
        return {"video_id": mv, "duration": duration, "synced": True, "offset": round(v0 - a0, 3),
                "segments": [[float(a), float(v), float(d)] for a, v, d in segs], "source": "ytm_pair"}

    async def find_music_video(self, track: Track, hint: str | None = None) -> dict[str, Any] | None:
        """Find an embeddable official video for the TV. ``synced`` says whether it lines up with the audio."""
        key = ("mv", track.video_id)
        cached = self.cache.get(key)
        if cached is not None:
            return cached or None
        best: dict[str, Any] | None = None
        failed: LookupError_ | None = None  # "couldn't look" isn't "there's none", and mustn't be remembered as that
        try:
            info = await self._cat("get_video", track.video_id, cache_key=("vi", track.video_id))
        except LookupError_ as e:
            info, failed = None, e
        if info and info.video_type in ("MUSIC_VIDEO_TYPE_OMV", "MUSIC_VIDEO_TYPE_UGC") and info.playable_in_embed:
            # The track itself is a video: perfectly synced by definition.
            best = {"video_id": info.video_id, "duration": info.duration, "synced": True, "offset": 0.0}
        else:
            ids: list[str] = [hint] if hint else []
            want_t, want_a = core_title(track.title), primary_artist(track.artist)

            def score(vids: list) -> list[tuple[int, float, str]]:
                scored = []
                for c in vids:
                    if c.video_type != "MUSIC_VIDEO_TYPE_OMV":
                        continue
                    ts = similarity(want_t, core_title(c.track.title))
                    as_ = similarity(want_a, primary_artist(c.track.artist)) if c.track.artist else 0
                    if ts >= 0.75 and as_ >= 0.7:
                        t = fold(c.track.title)
                        # Fan uploads get mislabelled as official videos: lyric videos, translations,
                        # covers, live cuts. Their burned-in text clashes with our lyrics.
                        penalty = 10 if NOT_A_REAL_VIDEO.search(t) else 0
                        penalty += 0 if as_ >= 0.9 else 2
                        penalty -= 1 if "official video" in t or "official music video" in t else 0
                        scored.append((penalty, abs(c.track.duration - track.duration), c.track.video_id))
                return scored

            scored: list[tuple[int, float, str]] = []
            # YouTube's video results vary from call to call, and live cuts, lyric videos and other songs by the
            # artist can crowd the official video out entirely: if the plain search has no usable one, ask by name.
            for q in (f"{track.artist} {track.title}", f"{track.artist} {track.title} official video"):
                try:
                    vids = await self._cat("search_videos", q, 10, cache_key=("v", fold(q)))
                except LookupError_ as e:
                    vids, failed = [], e
                scored += score(vids)
                if any(p < 10 for p, _, _ in scored):
                    break
            scored = sorted(set(scored))
            ids += [v for p, _, v in scored[:4] if p < 10]
            for vid in ids:
                try:
                    vi = await self._cat("get_video", vid, cache_key=("vi", vid))
                except LookupError_ as e:
                    failed = e
                    continue
                if not vi or not vi.playable_in_embed:
                    continue
                if vid != hint and NOT_A_REAL_VIDEO.search(fold(vi.title)):
                    continue
                channel = fold(vi.artist)
                if vid != hint and not (similarity(want_a, primary_artist(vi.artist)) >= 0.8 or "vevo" in channel
                                        or (want_a and want_a in channel)):
                    continue  # not uploaded by the artist (or their label's Vevo channel)
                diff = abs(vi.duration - track.duration) if track.duration else 99
                best = {"video_id": vi.video_id, "duration": vi.duration, "synced": diff <= 2, "offset": 0.0,
                        "duration_diff": diff}
                break
        if failed and not best:
            raise failed
        self.cache.set(key, best or {}, 6 * 3600)
        return best
