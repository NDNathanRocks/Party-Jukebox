"""Score YouTube Music candidates against a source track (e.g. from Spotify).

Pure functions, no network: unit-tested and used by the match-rate report.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from ..models import Track
from ..textnorm import core_title, fold, similarity, split_artists

VARIANT_WORDS = {
    "live": re.compile(r"\blive\b|\bconcert\b|\btour\b|\bunplugged\b"),
    "cover": re.compile(r"\bcover\b|\btribute\b|\bin the style of\b|\bmade famous\b|\boriginally performed\b"),
    "karaoke": re.compile(r"\bkaraoke\b|\binstrumental\b|\bbacking track\b|\bminus one\b"),
    "remix": re.compile(r"\bremix\b|\bmix\b(?! ?tape)|\bedit\b(?!ion)|\bbootleg\b|\bmashup\b"),
    "acoustic": re.compile(r"\bacoustic\b|\bpiano version\b|\bstripped\b"),
    "speed": re.compile(r"\bsped up\b|\bslowed\b|\breverb\b|\bnightcore\b|\b8d\b|\bspeed up\b"),
    "lyrics_vid": re.compile(r"\blyrics?\b|\blyric video\b"),
}


@dataclass
class SourceTrack:
    title: str
    artists: list[str]
    duration: int  # seconds; 0 when unknown
    album: str | None = None
    isrc: str | None = None
    source_id: str | None = None

    @property
    def artist(self) -> str:
        return ", ".join(self.artists)


@dataclass
class Candidate:
    track: Track
    result_type: str = "song"  # song | video
    video_type: str | None = None  # MUSIC_VIDEO_TYPE_ATV / OMV / UGC ...
    score: float = 0.0
    reasons: dict[str, float] = field(default_factory=dict)


def _variants(text: str) -> set[str]:
    t = fold(text)
    return {k for k, rx in VARIANT_WORDS.items() if rx.search(t)}


def artist_score(src_artists: list[str], cand_artist: str) -> float:
    cand = split_artists(cand_artist)
    src = [fold(a) for a in src_artists if fold(a)]
    if not src or not cand:
        return 0.0
    best_primary = max(similarity(src[0], c) for c in cand)
    # substring containment handles "The Pogues" vs "The Pogues & Kirsty MacColl"
    joined = fold(cand_artist)
    if src[0] and src[0] in joined:
        best_primary = max(best_primary, 0.95)
    return best_primary


def duration_score(src: int, cand: int) -> float:
    if not src or not cand:
        return 0.5  # unknown: neutral
    d = abs(src - cand)
    if d <= 2:
        return 1.0
    if d >= 20:
        return 0.0
    return max(0.0, 1.0 - (d - 2) / 18)


def score(src: SourceTrack, cand: Candidate) -> Candidate:
    t = cand.track
    title_sim = similarity(core_title(src.title), core_title(t.title))
    # "Santa Claus Is Comin' to Town - Live at ..." should match a live candidate, so
    # compare variant words on the full titles.
    src_var = _variants(src.title + " " + (src.album or ""))
    cand_var = _variants(t.title + (" " + t.album if t.album else ""))
    extra = cand_var - src_var - {"lyrics_vid"}
    penalty = 0.35 * len(extra)
    if "lyrics_vid" in cand_var and cand.result_type == "video":
        penalty += 0.05
    a = artist_score(src.artists, t.artist)
    d = duration_score(src.duration, t.duration)
    type_bonus = {"MUSIC_VIDEO_TYPE_ATV": 0.06, "MUSIC_VIDEO_TYPE_OMV": 0.0}.get(cand.video_type or "", -0.12)
    if cand.result_type == "song" and not cand.video_type:
        type_bonus = 0.06
    total = 0.42 * title_sim + 0.30 * a + 0.28 * d + type_bonus - penalty
    cand.score = round(total, 4)
    cand.reasons = {"title": round(title_sim, 3), "artist": round(a, 3), "duration": round(d, 3),
                    "type": type_bonus, "penalty": round(penalty, 3)}
    return cand


@dataclass
class MatchResult:
    best: Candidate | None
    confident: bool
    candidates: list[Candidate]


AUTO_THRESHOLD = 0.86
MIN_SHOW = 0.35


def choose(src: SourceTrack, cands: list[Candidate]) -> MatchResult:
    scored = sorted((score(src, c) for c in cands), key=lambda c: -c.score)
    # de-dup by video id
    seen: set[str] = set()
    uniq = []
    for c in scored:
        if c.track.video_id in seen:
            continue
        seen.add(c.track.video_id)
        uniq.append(c)
    if not uniq:
        return MatchResult(None, False, [])
    best = uniq[0]
    confident = (
        best.score >= AUTO_THRESHOLD
        and best.reasons["title"] >= 0.8
        and best.reasons["artist"] >= 0.7
        and (not src.duration or not best.track.duration or abs(src.duration - best.track.duration) <= 5)
    )
    if confident and len(uniq) > 1:
        runner = uniq[1]
        # A near-tie with a *different* song (not the same recording on another upload) is ambiguous.
        same_song = core_title(runner.track.title) == core_title(best.track.title) and \
            abs((runner.track.duration or 0) - (best.track.duration or 0)) <= 3
        if not same_song and best.score - runner.score < 0.04:
            confident = False
    shown = [c for c in uniq if c.score >= MIN_SHOW][:4]
    return MatchResult(best, confident, shown or uniq[:3])
