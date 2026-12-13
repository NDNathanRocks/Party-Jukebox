"""YouTube Music's own song <-> official video pairs (read from Pear's signed-in queue)."""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "agent"))

from jukebox_agent.players.pear import queue_counterparts  # noqa: E402

from app.agent_link import AgentLink  # noqa: E402
from app.catalog.fake import FakeCatalog, FakeSpotify  # noqa: E402
from app.catalog.resolver import Resolver  # noqa: E402
from app.conductor import Conductor  # noqa: E402
from app.engine import PartyEngine  # noqa: E402


def wrapper(vid: str, mv: str, length: str, segs: list[tuple[int, int, int]]) -> dict:
    return {"playlistPanelVideoWrapperRenderer": {
        "primaryRenderer": {"playlistPanelVideoRenderer": {"videoId": vid}},
        "counterpart": [{
            "counterpartRenderer": {"playlistPanelVideoRenderer": {"videoId": mv, "lengthText": {"runs": [{"text": length}]}}},
            "segmentMap": {"segment": [{"primaryVideoStartTimeMilliseconds": str(a),
                                        "counterpartVideoStartTimeMilliseconds": str(v),
                                        "durationMilliseconds": str(d)} for a, v, d in segs]},
        }],
    }}


def test_queue_counterparts_parses_pairs_and_skips_plain_items():
    q = {"items": [
        wrapper("audio1", "video1", "4:19", [(0, 13644, 244961)]),
        {"playlistPanelVideoRenderer": {"videoId": "plain"}},
        wrapper("audio2", "video2", "3:04", [(0, 2469, 87956), (101000, 93883, 89432)]),
    ]}
    pairs = queue_counterparts(q)
    assert [p["video_id"] for p in pairs] == ["audio1", "audio2"]
    assert pairs[0] == {"video_id": "audio1", "mv_id": "video1", "mv_duration": 259, "segments": [[0.0, 13.644, 244.961]]}
    assert pairs[1]["segments"][1] == [101.0, 93.883, 89.432]


def test_paired_video_overrides_search_and_upgrades_the_playing_song():
    async def run():
        engine = PartyEngine()
        emitted = []

        async def emit(msg, roles=None):
            emitted.append(msg)

        resolver = Resolver(FakeCatalog(), FakeSpotify())
        c = Conductor(engine, AgentLink(), resolver, None, lambda: None, emit)
        await c.on_track({"video_id": "aud1", "title": "Some Song", "artist": "Someone", "duration": 160})
        for _ in range(50):
            await asyncio.sleep(0.01)
            if c.media.get("ready"):
                break
        assert c.media.get("ready")
        # Pear's queue then tells us YTM's official video for it, 0.161 s in, with a longer ending.
        await c.on_video_pairs([{"video_id": "aud1", "mv_id": "mv1", "mv_duration": 165,
                                 "segments": [[0.0, 0.161, 159.0]]}])
        for _ in range(50):
            await asyncio.sleep(0.01)
            if (c.media.get("video") or {}).get("video_id") == "mv1":
                break
        v = c.media["video"]
        assert v["video_id"] == "mv1" and v["synced"] is True and v["offset"] == 0.161
        assert v["segments"] == [[0.0, 0.161, 159.0]]
        assert emitted and emitted[-1]["type"] == "media" and emitted[-1]["media"]["video"]["video_id"] == "mv1"

        # The next song's pair is already known when it starts: used straight away.
        await c.on_video_pairs([{"video_id": "aud2", "mv_id": "mv2", "mv_duration": 200, "segments": [[0.0, 3.4, 190.0]]}])
        await c.on_track({"video_id": "aud2", "title": "Other", "artist": "Band", "duration": 193})
        for _ in range(50):
            await asyncio.sleep(0.01)
            if c.media.get("video_id") == "aud2" and c.media.get("ready"):
                break
        assert c.media["video"]["video_id"] == "mv2"

    asyncio.run(run())
