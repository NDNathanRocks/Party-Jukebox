"""The host page's own controls: moving within a song, the volume, suggestions, and the TV's join code."""
from __future__ import annotations

import httpx
import pytest
import pytest_asyncio
from jukebox_agent.players.pear import PearPlayer
from rig import Rig, join, search_ref, wait_for

from app.engine import PartyEngine

SONG = {"videoId": "abc", "title": "Raindance", "artist": "Dave", "songDuration": 220}


@pytest_asyncio.fixture
async def rig(tmp_path):
    r = Rig(tmp_path)
    await r.start_server()
    await r.start_agent()
    await wait_for(lambda: r.party.conductor.ready, msg="agent")
    yield r
    await r.stop_agent()
    await r.stop_server()


async def host(c: httpx.AsyncClient) -> dict:
    return {"Authorization": "Bearer " + (await c.post("/api/host/login", json={"pin": "mistletoe"})).json()["token"]}


async def test_the_host_moves_within_the_song(rig):
    async with httpx.AsyncClient(base_url=rig.url) as c:
        h, a = await host(c), await join(c, "Ana")
        for q in ("wannabe", "toxic"):
            await c.post("/api/add", json={"ref": await search_ref(c, a, q)}, headers=a)
        await wait_for(lambda: rig.party.engine.now_playing, msg="playing")
        np = rig.party.engine.now_playing
        vid, n = np.track.video_id, np.track.duration

        async def seek(value, video_id=vid, headers=h):
            return await c.post("/api/host/player", json={"action": "seek", "value": value, "video_id": video_id}, headers=headers)

        assert (await seek(90, headers={})).status_code == 401
        assert (await seek(90, headers=a)).status_code == 401
        assert (await seek(90)).status_code == 200
        assert 90 <= rig.player.pos < 93 and 90 <= rig.party.conductor.estimated_position(np) < 93
        assert (await seek(20)).status_code == 200  # and back
        assert 20 <= rig.player.pos < 23 and rig.party.engine.now_playing is np
        assert (await seek(90, "someothersg")).json()["code"] == "song_changed"  # never another song by accident
        assert rig.player.pos < 23
        # Right to the end: enough is left for the next request to be lined up, so no autoplay gets in between.
        assert (await seek(n + 50)).status_code == 200
        assert n - 10.5 <= rig.player.pos <= n - 9
        await wait_for(lambda: rig.party.engine.now_playing.track.title == "Toxic", timeout=14, msg="the next request")


async def test_a_seek_that_fails_leaves_the_clock_alone(rig, monkeypatch):
    from jukebox_agent.players.base import PlayerError

    async def no(_):
        raise PlayerError("no")

    async with httpx.AsyncClient(base_url=rig.url) as c:
        h, a = await host(c), await join(c, "Ana")
        await c.post("/api/add", json={"ref": await search_ref(c, a, "wannabe")}, headers=a)
        await wait_for(lambda: rig.party.engine.now_playing, msg="playing")
        monkeypatch.setattr(rig.player, "seek", no)
        r = await c.post("/api/host/player", json={"action": "seek", "value": 100}, headers=h)
        assert r.status_code == 409
        assert rig.party.conductor.estimated_position(rig.party.engine.now_playing) < 10


async def test_suggestions_are_for_the_host_too(rig):
    async with httpx.AsyncClient(base_url=rig.url) as c:
        h = await host(c)
        assert (await c.get("/api/host/ideas")).status_code == 401
        assert (await c.get("/api/host/ideas", headers=h)).json() == {"results": []}  # no party playlist yet
        await c.post("/api/host/filler", json={"url": "https://open.spotify.com/playlist/37i9dQZF1DX0Yxoavh5qJV"}, headers=h)
        await wait_for(lambda: len(rig.party.engine.filler.tracks) > 3, msg="the party playlist")  # one of them starts playing
        ideas = (await c.get("/api/host/ideas", headers=h)).json()["results"]
        assert ideas and (await c.post("/api/host/add", json={"ref": ideas[0]["ref"]}, headers=h)).json()["ok"]


def test_the_join_code_stays_put_away_through_a_restart():
    e = PartyEngine()
    assert e.public_state(None)["rules"]["show_join"] is True
    e.rules.update({"show_join": False})
    assert e.public_state(None)["rules"]["show_join"] is False
    assert type(e.rules).from_dict(e.rules.to_dict()).show_join is False
    with pytest.raises(ValueError):
        e.rules.update({"show_join": "no"})


class Mixer:
    def __init__(self, level):
        self.level = level

    def get(self):
        return self.level

    def set(self, v):
        if self.level is None:
            return False
        self.level = v
        return True


def pear(tmp_path, mixer=None):
    p, asked, told = PearPlayer(state_dir=tmp_path, mixer=mixer), [], []
    p.token = "t"
    p._send_pairs_soon = lambda emit, delay=1.5: None

    def answer(r: httpx.Request) -> httpx.Response:
        asked.append((r.url.path, r.content))
        return httpx.Response(204)

    async def emit(m):
        told.append(m)

    p.http = httpx.AsyncClient(base_url="http://pear", transport=httpx.MockTransport(answer))
    p._emit = emit
    return p, asked, told, emit


async def test_the_volume_is_the_one_in_windows(tmp_path):
    p, asked, told, emit = pear(tmp_path, Mixer(80))
    await p._on_message({"type": "PLAYER_INFO", "song": SONG, "volume": 100, "isPlaying": True, "position": 0}, emit)
    assert [m["volume"] for m in told if m["type"] == "volume"] == [80]  # not the 100 Pear always says
    await p.volume(35)
    assert p.mixer.level == 35 and p.vol == 35 and not asked


async def test_a_volume_set_before_the_first_sound_is_kept_for_it(tmp_path):
    p, _, told, emit = pear(tmp_path, Mixer(None))
    await p.volume(35)
    await p._on_message({"type": "VIDEO_CHANGED", "song": SONG, "position": 0}, emit)
    assert p.vol == 35
    p.mixer.level = 100  # it makes a sound: now Windows has a slider for it
    await p._on_message({"type": "PLAYER_STATE_CHANGED", "isPlaying": True, "position": 1}, emit)
    assert p.mixer.level == 35
    p.mixer.level = 60  # someone turns it up at the PC: that holds
    await p._on_message({"type": "PLAYER_STATE_CHANGED", "isPlaying": True, "position": 1}, emit)
    assert p.mixer.level == 60 and told[-2] == {"type": "volume", "volume": 60}


async def test_a_seek_is_right_even_when_pears_clock_is_not(tmp_path):
    p, asked, told, emit = pear(tmp_path)
    await p._on_message({"type": "VIDEO_CHANGED", "song": SONG, "position": 0}, emit)
    await p.seek(60)
    assert asked[-1][0].endswith("/seek-to") and abs(p.current()["position"] - 60) < 0.2
    assert told[-1]["seeked"] and told[-1]["position"] == 60
    # still on its way: the old place, then landed, with the last song's 216 s on top
    await p._on_message({"type": "PLAYER_STATE_CHANGED", "isPlaying": True, "position": 3}, emit)
    assert abs(p.current()["position"] - 60) < 0.2
    await p._on_message({"type": "POSITION_CHANGED", "position": 276.1}, emit)
    assert abs(p.current()["position"] - 60) < 0.2 and told[-1]["is_playing"]
