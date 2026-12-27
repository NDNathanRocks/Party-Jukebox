"""Song clock on the agent (Pear sends no running position), timing nudges, lyric source order."""
from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "agent"))

from jukebox_agent.players.pear import PearPlayer  # noqa: E402

from app.lyrics.lrclib import LyricsService  # noqa: E402
from app.models import Rules, Track  # noqa: E402

SONG = {"videoId": "abc", "title": "Raindance", "artist": "Dave", "songDuration": 220, "elapsedSeconds": 0}


def run_player(steps):
    async def go():
        p = PearPlayer(state_dir=ROOT / "sim" / ".state-test")
        out = []

        async def emit(m):
            out.append(m)

        p._send_pairs_soon = lambda emit, delay=1.5: None
        for msg, wait in steps:
            if wait:
                p._pos_at -= wait  # pretend `wait` seconds passed
            await p._on_message(msg, emit)
        return p, out

    return asyncio.run(go())


def test_clock_starts_at_song_change_and_ignores_stale_resend():
    p, out = run_player([
        ({"type": "VIDEO_CHANGED", "song": SONG, "position": 0}, 0),
        # 40 s later Pear re-sends PLAYER_INFO (e.g. a reconnect) with a stale 0: must not rewind
        ({"type": "PLAYER_INFO", "song": SONG, "position": 0, "isPlaying": True}, 40),
    ])
    assert len(out) == 1  # the re-send was swallowed
    assert abs(p.current()["position"] - 40) < 0.2


def test_whole_second_rounding_does_not_move_the_clock_but_a_seek_does():
    p, out = run_player([
        ({"type": "VIDEO_CHANGED", "song": SONG, "position": 0}, 0),
        ({"type": "PLAYER_STATE_CHANGED", "isPlaying": False, "position": 30}, 30.7),  # floor(30.7)
    ])
    assert out[-1]["seeked"] is False and abs(out[-1]["position"] - 30.7) < 0.2
    p2, out2 = run_player([
        ({"type": "VIDEO_CHANGED", "song": SONG, "position": 0}, 0),
        ({"type": "POSITION_CHANGED", "position": 90}, 10),  # someone dragged the seek bar
    ])
    assert out2[-1]["seeked"] is True and abs(out2[-1]["position"] - 90.5) < 0.01


def test_a_pause_never_moves_the_song_forward():
    # As Pear 3.12.1 sent it: "September" ran out at 216 s, the next song followed by itself, and at 7 s in,
    # pause and play both came with the old song's clock still running on.
    p, out = run_player([
        ({"type": "VIDEO_CHANGED", "song": SONG, "position": 0}, 0),
        ({"type": "PLAYER_STATE_CHANGED", "isPlaying": False, "position": 223}, 6.7),
        ({"type": "PLAYER_STATE_CHANGED", "isPlaying": True, "position": 223}, 0),
    ])
    assert [m["is_playing"] for m in out[1:]] == [False, True]
    assert all(m["seeked"] is False and abs(m["position"] - 6.7) < 0.2 for m in out[1:])
    # After a stall the song is behind our clock: that is still believed.
    _, out = run_player([
        ({"type": "VIDEO_CHANGED", "song": SONG, "position": 0}, 0),
        ({"type": "PLAYER_STATE_CHANGED", "isPlaying": True, "position": 12}, 20),
    ])
    assert out[-1]["seeked"] is True and abs(out[-1]["position"] - 12.5) < 0.01


def test_offsets_clamped_to_quarter_seconds():
    r = Rules()
    r.update({"lyrics_offset": 0.6, "video_offset": -9})
    assert r.lyrics_offset == 0.5 and r.video_offset == -5.0


class FakeYTM:
    def __init__(self, lines):
        self.lines = lines

    def get_timed_lyrics(self, video_id):
        return self.lines


def test_youtube_music_lyrics_preferred_then_lrclib():
    t = Track(video_id="v1", title="Raindance", artist="Dave", duration=220)
    lines = [{"t": 18.32, "text": "Let's get the party started"}, {"t": 19.89, "text": "a"}, {"t": 21.0, "text": "b"}]
    svc = LyricsService(ytm=FakeYTM(lines))
    res = asyncio.run(svc.get(t))
    assert res["source"] == "ytmusic" and res["synced"][0]["t"] == 18.32

    class NoLRC(LyricsService):
        async def _lookup(self, track):
            return {"syncedLyrics": "[00:17.81]Let's get the party started", "plainLyrics": "x"}

    res2 = asyncio.run(NoLRC(ytm=FakeYTM(None)).get(t))
    assert res2["source"] == "lrclib" and res2["synced"][0]["t"] == 17.81


def test_offsets_reach_the_tv_state():
    from app.engine import PartyEngine

    e = PartyEngine()
    e.rules.update({"lyrics_offset": 0.25, "video_offset": -0.5, "speaker_delay": 0.4})
    rules = e.public_state(None)["rules"]
    assert rules["lyrics_offset"] == 0.25 and rules["video_offset"] == -0.5
    assert rules["speaker_delay"] == 0.5  # quarter-second steps
    e.rules.update({"speaker_delay": -1})
    assert e.rules.speaker_delay == 0.0  # speakers can only be late
    e.rules.update({"speaker_delay": 9})
    assert e.rules.speaker_delay == 3.0


def test_agent_keeps_the_filler_when_the_server_sends_it_unchanged(tmp_path):
    from jukebox_agent.agent import Agent
    from jukebox_agent.players.mock import MockPlayer

    a = Agent("http://127.0.0.1:1", "t", MockPlayer(), tmp_path)
    full = {"schema": 1, "version": 1, "filler": {"name": "Xmas", "source_url": "u", "index": 3,
                                                   "tracks": [{"video_id": "a"}, {"video_id": "b"}]}}
    a.save_snapshot(full)
    a.save_snapshot({"schema": 1, "version": 2, "filler": {"same": True, "index": 7}})
    saved = a.load_snapshot()
    assert saved["version"] == 2 and saved["filler"]["tracks"] == [{"video_id": "a"}, {"video_id": "b"}]
    assert saved["filler"]["index"] == 7
    # a fresh agent (after a restart) reads the filler back from disk
    b = Agent("http://127.0.0.1:1", "t", MockPlayer(), tmp_path)
    b.save_snapshot({"schema": 1, "version": 3, "filler": {"same": True, "index": 9}})
    assert b.load_snapshot()["filler"]["tracks"][1] == {"video_id": "b"} and b.load_snapshot()["filler"]["index"] == 9


def test_search_ranks_like_the_server_but_hands_out_the_local_copy():
    from app.catalog.matcher import Candidate
    from app.catalog.resolver import Resolver
    from app.catalog.fake import FakeSpotify

    def cand(vid, title, artist, dur=228):
        return Candidate(Track(vid, title, artist, dur), "song", "MUSIC_VIDEO_TYPE_ATV")

    class Server:
        def search_songs(self, q, limit=10):
            return [cand("US_ID", "Firework", "Katy Perry"), cand("cover1", "Firework", "Starlite Singers")]

    class PartyPc:
        def search_songs(self, q, limit=10):
            if "katy" in q.lower():
                return [cand("HERE_ID", "Firework", "Katy Perry")]
            return [cand("cover1", "Firework", "Starlite Singers"), cand("other", "Fireworks", "Someone")]

    r = Resolver(Server(), FakeSpotify(), local_catalog=lambda: PartyPc())
    out = asyncio.run(r.search("firework", 8))
    assert [t.video_id for t in out] == ["HERE_ID", "cover1", "other"]


def test_play_now_gives_up_at_once_when_youtube_music_plays_something_else():
    """It used to wait 6 s (then 6 more) before trying another way; that was most of a 15 s switch."""
    async def go():
        p = PearPlayer(state_dir=ROOT / "sim" / ".state-test")
        p._send_pairs_soon = lambda emit, delay=1.5: None

        async def emit(m):
            pass

        await p._on_message({"type": "VIDEO_CHANGED", "song": SONG, "position": 0}, emit)
        other = {**SONG, "videoId": "autoplay1", "title": "Something Else"}

        async def player_skips_ours():
            await asyncio.sleep(0.2)
            await p._on_message({"type": "VIDEO_CHANGED", "song": other, "position": 0}, emit)

        t0 = time.time()
        task = asyncio.create_task(player_skips_ours())
        ok = await p._wait_for_video("wanted", 6, give_up_on_other=True)
        await task
        return ok, time.time() - t0

    ok, took = asyncio.run(go())
    assert ok is False and took < 1.0


def test_pears_queue_is_trimmed_from_the_played_end_only():
    def item(v, sel=False):
        return {"playlistPanelVideoRenderer": {"videoId": v, "selected": sel, "title": {"runs": [{"text": v}]}}}

    async def go(sel_id_matches=True):
        p = PearPlayer(state_dir=ROOT / "sim" / ".state-test")
        q = {"items": [item(f"v{i}", sel=(i == 40)) for i in range(50)]}
        p._last_video = "v40" if sel_id_matches else "v12"
        calls = []

        async def req(method, path, **kw):
            calls.append((method, path))
            q["items"].pop(int(path.rsplit("/", 1)[1]))

        p._req = req
        await p._trim_played(q)
        return calls, [list(i.values())[0]["videoId"] for i in q["items"]]

    calls, left = asyncio.run(go())
    assert calls == [("DELETE", "/queue/0")] * 8  # a few per song change, oldest first
    assert left[0] == "v8" and "v40" in left and left[-1] == "v49"
    calls, _ = asyncio.run(go(sel_id_matches=False))
    assert calls == []  # "selected" disagrees with what's playing: leave it alone


class Windows:
    """Windows' record of what's playing."""

    def __init__(self, position, length, playing=True):
        from jukebox_agent.winclock import Reading

        self.now = Reading(position, length, playing)

    def read(self):
        return self.now


def test_the_clock_starts_where_the_song_really_is():
    """CHANEL, Dec 27: it had been playing for 1.3 s when Pear, done fetching the cover, said it began."""
    async def go(win):
        out = []

        async def emit(m):
            out.append(m)

        p = PearPlayer(state_dir=ROOT / "sim" / ".state-test", clock=win)
        p._send_pairs_soon = lambda emit, delay=1.5: None
        p.connected = True
        await p._on_message({"type": "VIDEO_CHANGED", "song": SONG, "position": 0}, emit)
        first = p.current()["position"]
        return p, out, emit, first

    async def checks():
        win = Windows(1.3, 220.4)
        p, out, emit, first = await go(win)
        assert abs(first - 1.3) < 0.1
        win.now = win.now._replace(position=1.45)
        await p._check_clock(emit)
        assert len(out) == 1  # close enough: nothing to say
        p._pos_at -= 10  # it stalled for two seconds
        win.now = win.now._replace(position=9.3)
        await p._check_clock(emit)
        assert abs(p.current()["position"] - 9.3) < 0.1 and out[-1]["seeked"]
        win.now = win.now._replace(position=150)  # Windows is still on about something else
        await p._check_clock(emit)
        assert abs(p.current()["position"] - 9.3) < 0.1
        # Dragged in Pear, which counts on from the last song: where Windows says it went
        await p._on_message({"type": "POSITION_CHANGED", "position": 366}, emit)
        await p._check_clock(emit)
        assert abs(p.current()["position"] - 150) < 0.1 and out[-1]["seeked"]
        # A seek of our own isn't undone by what Windows said before it
        p._sought = (30, time.time())
        p._track["position"], p._pos_at = 30, time.time()
        await p._check_clock(emit)
        assert abs(p.current()["position"] - 30) < 0.1
        for other in (Windows(3, 290), Windows(3, 220, playing=False)):  # the song before, or not in step yet
            assert (await go(other))[3] < 0.1

    asyncio.run(checks())
