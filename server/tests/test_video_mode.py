"""YouTube Music set to "Video": asked for a song, it plays the song's official video, which has another id.

This ended the party on Dec 25, 2026: the agent took the video for a different song, so the same song was started
over and over, and nothing behind it in the queue got its turn. The fake below copies what the real Pear showed then."""
from __future__ import annotations

import asyncio
import contextlib
import json

import httpx
import pytest
from jukebox_agent.agent import Agent
from jukebox_agent.players.base import PlayerError
from jukebox_agent.players.pear import PearPlayer, queue_counterparts
from rig import TOKEN, Rig, join, wait_for

from app.catalog import fake

OFFSET = 3.5  # the video starts this much earlier than the song in it


def mv(vid: str) -> str:
    return "MV" + vid[2:]


def panel(vid: str, kind: str, selected: bool, secs: int = 200) -> dict:
    return {"playlistPanelVideoRenderer": {
        "videoId": vid, "selected": selected, "title": {"runs": [{"text": vid}]},
        "lengthText": {"runs": [{"text": f"{secs // 60}:{secs % 60:02d}"}]},
        "navigationEndpoint": {"watchEndpoint": {"watchEndpointMusicSupportedConfigs": {
            "watchEndpointMusicConfig": {"musicVideoType": f"MUSIC_VIDEO_TYPE_{kind}"}}}}}}


class VideoPear:
    """Pear with the switch on Video. ``pairs``: whether its queue says which video goes with which song."""

    def __init__(self, songs: list[str] = (), pairs: bool = True, events_on_restart: bool = False):
        self.items = list(songs) or ["auto0000000"]
        self.sel, self.pairs, self.events_on_restart = 0, pairs, events_on_restart
        self.swapped: set[int] = set()  # once played, an entry lists the video first (seen in the real queue)
        self.played: list[str] = []
        self.on: str | None = None
        self.player: PearPlayer | None = None
        self.emit = None
        self.silent: set[str] = set()

    def entry(self, i: int) -> dict:
        v, sel = self.items[i], i == self.sel
        if v.startswith("auto") or not self.pairs:
            return panel(v, "ATV", sel)
        song, video = panel(v, "ATV", sel), panel(mv(v), "OMV", False, 203)
        first, second, a, b = (video, song, OFFSET, 0) if i in self.swapped else (song, video, 0, OFFSET)
        return {"playlistPanelVideoWrapperRenderer": {"primaryRenderer": first, "counterpart": [{
            "counterpartRenderer": second, "segmentMap": {"segment": [{
                "primaryVideoStartTimeMilliseconds": str(int(a * 1000)),
                "counterpartVideoStartTimeMilliseconds": str(int(b * 1000)), "durationMilliseconds": "199000"}]}}]}}

    async def go(self, i: int) -> None:
        while i < len(self.items) and self.items[i] in self.silent:
            i += 1
        while len(self.items) <= i:
            self.items.append(f"auto{len(self.items):07d}")
        self.sel = i
        v = self.items[i] if self.items[i].startswith("auto") else mv(self.items[i])
        self.played.append(v)
        self.swapped.add(i)
        if v != self.on or self.events_on_restart:
            self.on = v
            await self.player._on_message({"type": "VIDEO_CHANGED", "song": {
                "videoId": v, "title": f"{v} (Official Video)", "artist": "x", "songDuration": 203}}, self.emit)

    async def handler(self, r: httpx.Request) -> httpx.Response:
        path = r.url.path.removeprefix("/api/v1")
        body = json.loads(r.content) if r.content else {}
        if path == "/queue" and r.method == "GET":
            return httpx.Response(200, json={"items": [self.entry(i) for i in range(len(self.items))]})
        if path == "/queue" and r.method == "POST":
            self.items.insert(self.sel + 1, body["videoId"])
            self.swapped = {i + (i > self.sel) for i in self.swapped}
        elif path == "/queue" and r.method == "PATCH":
            asyncio.get_running_loop().create_task(self.go(body["index"]))
        elif r.method == "DELETE":
            i = int(path.rsplit("/", 1)[1])
            del self.items[i]
            self.swapped = {j - (j > i) for j in self.swapped if j != i}
            self.sel -= i < self.sel
        return httpx.Response(204)


def wire(pear: VideoPear, tmp_path, told: list | None = None) -> PearPlayer:
    p = PearPlayer(state_dir=tmp_path)
    p.token = "t"
    p.http = httpx.AsyncClient(base_url="http://pear", transport=httpx.MockTransport(pear.handler))
    pear.player = p

    async def emit(msg):
        if told is not None:
            told.append(msg)

    pear.emit = emit
    p._emit = emit
    return p


@pytest.mark.parametrize("pairs", [True, False])
@pytest.mark.parametrize("handed_first", [True, False])
async def test_the_video_of_a_song_counts_as_the_song(tmp_path, pairs, handed_first):
    told: list = []
    pear = VideoPear(pairs=pairs)
    p = wire(pear, tmp_path, told)
    await pear.go(0)
    if handed_first:
        await p.queue_next("SOaaaaaaaaa")
        await pear.go(1)
    else:
        await asyncio.wait_for(p.play_now("SOaaaaaaaaa"), 6)
    tracks = [m for m in told if m["type"] == "track"]
    assert tracks[-1]["video_id"] == "SOaaaaaaaaa" == p.current()["video_id"]
    assert pear.played.count("MVaaaaaaaaa") == 1  # started once, and left alone


async def test_the_clock_runs_in_the_songs_time(tmp_path):
    """The lyrics and the TV's video are timed to the song: 3.5 s into this video the song begins."""
    told: list = []
    pear = VideoPear()
    p = wire(pear, tmp_path, told)
    await pear.go(0)
    await p.play_now("SOaaaaaaaaa")
    cur = p.current()
    assert -OFFSET - 0.1 <= cur["position"] < 0
    assert abs((cur["duration"] - cur["position"]) - 203) < 1.6  # what's left is what's left of the video
    await p._on_message({"type": "PLAYER_STATE_CHANGED", "isPlaying": True, "position": 60}, pear.emit)
    assert abs(told[-1]["position"] - (60.5 - OFFSET)) < 0.1


@pytest.mark.parametrize("events", [True, False])
async def test_asking_for_a_song_whose_video_is_on_already(tmp_path, events):
    """What the party PC would find after the agent is restarted in the middle of it all."""
    told: list = []
    pear = VideoPear(["SOaaaaaaaaa"], events_on_restart=events)
    p = wire(pear, tmp_path, told)
    await pear.go(0)
    assert p.current()["video_id"] == "MVaaaaaaaaa"  # nobody asked for it: it is what it is
    await asyncio.wait_for(p.play_now("SOaaaaaaaaa"), 6)
    assert p.current()["video_id"] == "SOaaaaaaaaa"
    assert [m for m in told if m["type"] == "track"][-1]["video_id"] == "SOaaaaaaaaa"
    assert len(pear.played) == 2


async def test_a_song_that_really_is_skipped_is_still_noticed(tmp_path):
    pear = VideoPear(["SOaaaaaaaaa", "SObbbbbbbbb"])
    p = wire(pear, tmp_path)
    await pear.go(0)
    pear.silent.add("SOccccccccc")
    with pytest.raises(PlayerError, match="skipped the song"):
        await p.play_now("SOccccccccc")
    assert "SOccccccccc" not in pear.items


async def test_asked_for_again_but_something_else_starts(tmp_path):
    pear = VideoPear(["SOaaaaaaaaa", "SObbbbbbbbb"])
    p = wire(pear, tmp_path)
    await p.play_now("SOaaaaaaaaa")
    pear.silent.add("SOaaaaaaaaa")  # it won't play any more: Pear goes on to the next one
    with pytest.raises(PlayerError, match="skipped the song"):
        await p.play_now("SOaaaaaaaaa")
    assert p.current()["video_id"] == "MVbbbbbbbbb"


def test_a_played_entry_still_gives_the_tv_song_then_video():
    pear = VideoPear(["SOaaaaaaaaa"])
    pear.swapped.add(0)
    got = queue_counterparts({"items": [pear.entry(0)]})
    assert [(x["video_id"], x["mv_id"], x["segments"][0][:2]) for x in got] == [("SOaaaaaaaaa", "MVaaaaaaaaa", [0.0, OFFSET])]


# ------------------------------------------------- the whole party, as it was
class PearRig(Rig):
    """The real server, the real agent and the real PearPlayer; only Pear itself is pretend."""

    async def start_agent(self):
        self.pear = VideoPear()
        self.player = wire(self.pear, self.tmp)

        async def run(emit):
            self.pear.emit = self.player._emit = emit
            self.player.connected = True
            await emit({"type": "player_status", "connected": True})
            await asyncio.Event().wait()

        self.player.run = run
        self.agent = Agent(self.url, TOKEN, self.player, self.tmp / "agent-state", keepalive_seconds=999)
        self.agent_task = asyncio.create_task(self.agent.run())


@contextlib.asynccontextmanager
async def party(tmp_path):
    r = PearRig(tmp_path)
    await r.start_server()
    await r.start_agent()
    try:
        await wait_for(lambda: r.party.conductor.ready, msg="ready")
        yield r
    finally:
        await r.stop_agent()
        await asyncio.sleep(0.2)
        await r.stop_server()


async def test_dec_25_add_play_and_skip_with_pear_on_video(tmp_path):
    async with party(tmp_path) as r, httpx.AsyncClient(base_url=r.url) as c:
        E = r.party.engine
        a = await join(c, "Ana")
        songs = fake.TRACKS[:3]
        for t in songs:
            assert (await c.post("/api/add", json={"ref": f"yt:{t.video_id}"}, headers=a)).json()["ok"]
        await wait_for(lambda: E.now_playing and E.now_playing.source == "guest", 12, "the first song")
        assert E.now_playing.track.video_id == songs[0].video_id
        await asyncio.sleep(5)
        assert r.pear.played == [mv(songs[0].video_id)]  # it isn't started again
        for t in songs[1:]:
            res = (await c.post("/api/skip", json={"on": True}, headers=a, timeout=30)).json()
            assert res.get("skipped"), res
            await wait_for(lambda t=t: E.now_playing.track.video_id == t.video_id, 8, "the next song")
        assert r.pear.played == [mv(t.video_id) for t in songs]
        assert not E.queue


async def test_no_song_is_ever_started_over_and_over(tmp_path):
    """The safety net, whatever the reason: a song that never counts as started gets a few goes, then the next one."""
    async with party(tmp_path) as r, httpx.AsyncClient(base_url=r.url) as c:
        con, E = r.party.conductor, r.party.engine
        bad, good = fake.TRACKS[0], fake.TRACKS[1]
        real, tries = r.player.play_now, []

        async def play_now(video_id, **meta):
            if video_id == good.video_id:
                return await real(video_id, **meta)
            tries.append(video_id)
            raise PlayerError("player did not start the song (no response)")

        r.player.play_now = play_now
        con._retry_wait = lambda: 0.0
        a = await join(c, "Ana")
        for t in (bad, good):
            await c.post("/api/add", json={"ref": f"yt:{t.video_id}"}, headers=a)
        end = asyncio.get_running_loop().time() + 40
        while asyncio.get_running_loop().time() < end and not (E.now_playing and E.now_playing.track.video_id == good.video_id):
            con.last_cmd_at, con.fail_streak = 0.0, 0  # (skip the waits between goes)
            await asyncio.sleep(0.05)
        assert E.now_playing and E.now_playing.track.video_id == good.video_id
        assert tries.count(bad.video_id) <= 4
