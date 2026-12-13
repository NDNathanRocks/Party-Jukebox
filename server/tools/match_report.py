"""Live matching accuracy report: real Spotify / YouTube links -> YouTube Music.

    python tools/match_report.py            # uses tests/data/match_cases.json
    python tools/match_report.py --refresh  # rebuild the case list from public Spotify playlists

Writes docs/MATCH_REPORT.md. Needs internet (uses the real catalogue).

Grading (automatic, conservative):
  correct   - auto-picked a track whose title, primary artist and duration (+-4 s)
              line up with the source, with no unwanted variant (live/remix/karaoke/...)
  asked     - not confident, so the guest is shown candidates; "asked_ok" if the right
              song is among them
  wrong     - auto-picked something that fails the checks (the bad outcome)
  missing   - nothing usable found
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.catalog.matcher import SourceTrack, _variants  # noqa: E402
from app.catalog.resolver import Resolver  # noqa: E402
from app.catalog.spotify import SpotifyChain, SpotifyEmbed  # noqa: E402
from app.catalog.ytmusic import YTMusicCatalog  # noqa: E402
from app.models import Track  # noqa: E402
from app.textnorm import core_title, fold, primary_artist, similarity  # noqa: E402

CASES = ROOT / "tests" / "data" / "match_cases.json"
REPORT = ROOT.parent / "docs" / "MATCH_REPORT.md"

PLAYLISTS = {
    "Christmas Hits": "37i9dQZF1DX0Yxoavh5qJV",
    "Today's Top Hits": "37i9dQZF1DXcBWIGoYBM5M",
    "All Out 2000s": "37i9dQZF1DX4o1oenSJRJd",
    "All Out 80s": "37i9dQZF1DX4UtSsGT1Sbe",
}
PER_PLAYLIST = 40

YOUTUBE_CASES = [
    # (url, expected title fragment, expected artist)
    ("https://www.youtube.com/watch?v=aAkMkVFwAoo", "All I Want for Christmas Is You", "Mariah Carey"),
    ("https://youtu.be/dQw4w9WgXcQ", "Never Gonna Give You Up", "Rick Astley"),
    ("https://music.youtube.com/watch?v=fRyhqobl0sk", "All I Want for Christmas Is You", "Mariah Carey"),
    ("https://www.youtube.com/watch?v=E8gmARGvPlI", "Last Christmas", "Wham!"),
    ("https://www.youtube.com/watch?v=kJQP7kiw5Fk", "Despacito", "Luis Fonsi"),
    ("https://www.youtube.com/watch?v=fJ9rUzIMcZQ", "Bohemian Rhapsody", "Queen"),
    ("https://www.youtube.com/watch?v=OPf0YbXqDm0", "Uptown Funk", "Mark Ronson"),
    ("https://www.youtube.com/watch?v=9bZkp7q19f0", "Gangnam Style", "PSY"),
]


def build_cases() -> list[dict]:
    emb = SpotifyEmbed()
    cases = []
    for name, pid in PLAYLISTS.items():
        pl = emb.get_collection("playlist", pid)
        if not pl:
            print("could not read", name)
            continue
        for s in pl.tracks[:PER_PLAYLIST]:
            cases.append({"url": f"https://open.spotify.com/track/{s.source_id}", "playlist": name,
                          "title": s.title, "artists": s.artists, "duration": s.duration})
    for url, title, artist in YOUTUBE_CASES:
        cases.append({"url": url, "playlist": "YouTube links", "title": title, "artists": [artist], "duration": 0})
    CASES.parent.mkdir(parents=True, exist_ok=True)
    CASES.write_text(json.dumps(cases, indent=1, ensure_ascii=False), encoding="utf-8")
    return cases


def ok_match(case: dict, t: dict) -> bool:
    src_title = case["title"]
    ts = similarity(core_title(src_title), core_title(t["title"]))
    if case["playlist"] == "YouTube links":
        # expected fragment only
        return fold(src_title) in fold(t["title"]) and fold(case["artists"][0]).split()[0] in fold(t["artist"])
    want_a = fold(case["artists"][0])
    a_ok = want_a in fold(t["artist"]) or similarity(primary_artist(case["artists"][0]), primary_artist(t["artist"])) >= 0.8
    d_ok = not case["duration"] or not t.get("duration") or abs(case["duration"] - t["duration"]) <= 4
    extra = _variants(t["title"]) - _variants(src_title) - {"lyrics_vid"}
    return ts >= 0.85 and a_ok and d_ok and not extra


async def run(cases: list[dict]) -> dict:
    resolver = Resolver(YTMusicCatalog(), SpotifyChain(SpotifyEmbed()), timeout=25)
    rows = []
    sem = asyncio.Semaphore(4)

    async def one(case):
        async with sem:
            t0 = time.time()
            try:
                res = await resolver.resolve_text(case["url"])
            except Exception as e:  # noqa: BLE001
                return {**case, "outcome": "missing", "error": str(e), "secs": time.time() - t0}
            out = {**case, "secs": round(time.time() - t0, 2)}
            if res and res["kind"] == "track":
                good = ok_match(case, res["track"])
                out.update(outcome="correct" if good else "wrong", got=f'{res["track"]["title"]} / {res["track"]["artist"]} ({res["track"]["duration"]}s)')
            elif res and res["kind"] == "choose":
                hit = any(ok_match(case, c) for c in res["candidates"])
                out.update(outcome="asked_ok" if hit else "asked_miss",
                           got=" | ".join(f'{c["title"]} / {c["artist"]} ({c["duration"]}s)' for c in res["candidates"][:3]))
            else:
                out.update(outcome="missing")
            return out

    rows = await asyncio.gather(*(one(c) for c in cases))
    return {"rows": rows}


def write_report(rows: list[dict]) -> str:
    from collections import Counter

    total = len(rows)
    c = Counter(r["outcome"] for r in rows)
    auto = c["correct"] + c["wrong"]
    lines = [
        "# Link matching report",
        "",
        f"Generated {time.strftime('%Y-%m-%d %H:%M')} against the live YouTube Music catalogue.",
        f"Cases: **{total}** ({total - len(YOUTUBE_CASES)} Spotify tracks from {len(PLAYLISTS)} public playlists, "
        f"{len(YOUTUBE_CASES)} YouTube links).",
        "",
        "| Outcome | Count | Share |",
        "|---|---:|---:|",
    ]
    for k, label in [("correct", "Auto-matched correctly"), ("asked_ok", "Asked guest, right song offered"),
                     ("asked_miss", "Asked guest, right song not offered"), ("wrong", "Auto-matched WRONG"),
                     ("missing", "Nothing found / error")]:
        lines.append(f"| {label} | {c[k]} | {c[k] / total:.1%} |")
    usable = c["correct"] + c["asked_ok"]
    lines += [
        "",
        f"**Match rate (guest ends up with the right song): {usable / total:.1%}**  ",
        f"Auto-match precision (when we don't ask): {c['correct'] / auto:.1%}" if auto else "",
        f"Median lookup time: {sorted(r.get('secs', 0) for r in rows)[total // 2]:.1f}s",
        "",
        "Grading is automatic: title (ignoring '- Remastered', '(feat. ...)'), primary artist and "
        "duration (+-4 s) must line up, with no live/remix/karaoke/cover variant the source didn't have.",
        "",
        "## Misses and questions",
        "",
        "| Playlist | Source | Outcome | Got |",
        "|---|---|---|---|",
    ]
    for r in rows:
        if r["outcome"] != "correct":
            lines.append(f"| {r['playlist']} | {r['title']} / {', '.join(r['artists'])} ({r['duration']}s) | "
                         f"{r['outcome']} | {str(r.get('got') or r.get('error', ''))[:160].replace('|', '/')} |")
    md = "\n".join(lines) + "\n"
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(md, encoding="utf-8")
    return md


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--refresh", action="store_true")
    args = ap.parse_args()
    cases = build_cases() if args.refresh or not CASES.exists() else json.loads(CASES.read_text(encoding="utf-8"))
    res = asyncio.run(run(cases))
    md = write_report(res["rows"])
    print(md[:1500])


if __name__ == "__main__":
    main()
