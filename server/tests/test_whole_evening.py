"""Things that only go wrong as the evening goes on: turns as songs play, pauses, restarts of Pear, a full house."""
from __future__ import annotations

import asyncio
import json
import time
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
import websockets
from rig import TOKEN, Agent, MockPlayer, host_headers, join, search_ref, wait_for
from test_engine import Clock, T
from test_pear_load import FakePear
from test_pear_load import player as pear

from app.catalog.fake import FakeCatalog, FakeSpotify
from app.catalog.resolver import Resolver
from app.config import Settings
from app.engine import PartyEngine, RuleError
from app.main import create_app
from app.textnorm import song_key


# ---------------------------------------------------------------- turns
def party(**songs: int) -> PartyEngine:
    clock = Clock()
    e = PartyEngine(clock=clock)
    n = 0
    for name, count in songs.items():
        g = e.join(name).id
        for _ in range(count):
            e.add(g, T(n))
            n += 1
            clock.tick()
    return e


def play_through(e: PartyEngine) -> list[str]:
    who = []
    while got := e.take_next():
        e.track_started(got[0])
        who.append(e.guest_name(got[2].guest_id))
    return who


def test_whoever_waits_gets_their_turn_as_the_songs_play():
    assert play_through(party(Ana=5, Ben=1)) == ["Ana", "Ben", "Ana", "Ana", "Ana", "Ana"]
    assert play_through(party(Ana=3, Ben=3)) == ["Ana", "Ben"] * 3


def test_the_queue_on_the_phones_is_the_order_that_plays():
    e = party(Ana=5, Ben=2, Cleo=1)
    shown = [e.guest_name(q.guest_id) for q in e.ordered_queue()]
    assert play_through(e) == shown


def test_votes_cant_shut_anyone_out():
    e = party(Ana=5, Ben=1)
    fan = e.join("Fan").id
    for q in e.ordered_queue():
        if e.guest_name(q.guest_id) == "Ana":
            e.vote(fan, q.id, 1)
    assert "Ben" in play_through(e)[:3]


# ---------------------------------------------------------------- songs
def test_titles_in_other_alphabets_are_told_apart():
    assert song_key("Группа крови", "Кино") != song_key("夜に駆ける", "YOASOBI")
    assert song_key("봄날", "방탄소년단") != song_key("Лебединое озеро", "Чайковский")
    assert song_key("!!!", "X") != song_key("???", "X")
    assert song_key("Halo (Live)", "Beyoncé") == song_key("halo", "Beyonce")
    e = PartyEngine()
    g = e.join("Ana").id
    e.add(g, T(1, title="Группа крови", artist="Кино"))
    e.add(g, T(2, title="夜に駆ける", artist="YOASOBI"))


def test_a_live_stream_is_refused():
    e = PartyEngine()
    with pytest.raises(RuleError) as no:
        e.add(e.join("Ana").id, T(1, duration=0))
    assert no.value.code == "live"


def test_everyone_together_can_always_skip():
    e = party(Ana=1, Ben=1, Cleo=1)
    e.update_rules({"skip_threshold": 1.0})
    e.track_started(e.take_next()[0])
    assert [e.vote_skip(g) for g in list(e.guests)] == [False, False, True]


async def test_the_host_can_move_up_a_song_a_guest_already_added(rig):
    async with httpx.AsyncClient(base_url=rig.url) as c:
        a, H = await join(c, "Ana"), await host_headers(c)
        for q in ("wannabe", "toxic", "africa"):
            await c.post("/api/add", json={"ref": await search_ref(c, a, q)}, headers=a)
            await wait_for(lambda: rig.party.engine.now_playing, msg="playing")
        r = await c.post("/api/host/add", json={"ref": await search_ref(c, a, "africa")}, headers=H)
        assert r.status_code == 200
        assert [q.track.title for q in rig.party.engine.ordered_queue()] == ["Africa", "Toxic"]


# ---------------------------------------------------------------- pausing
async def one_song_playing(rig, c):
    a = await join(c, "Ana")
    await c.post("/api/add", json={"ref": await search_ref(c, a, "toxic")}, headers=a)
    await wait_for(lambda: rig.party.engine.now_playing and rig.party.engine.now_playing.is_playing, msg="playing")
    return a


async def test_guests_cant_skip_out_of_the_hosts_pause(rig):
    async with httpx.AsyncClient(base_url=rig.url) as c:
        a, H = await one_song_playing(rig, c), await host_headers(c)
        await c.post("/api/add", json={"ref": await search_ref(c, a, "africa")}, headers=a)
        await c.post("/api/host/player", json={"action": "pause"}, headers=H)
        r = await c.post("/api/skip", json={"on": True}, headers=a)
        assert r.status_code == 409 and r.json()["code"] == "paused"
        assert not rig.player.playing and rig.player.cur["title"] == "Toxic"


async def test_play_pressed_on_the_party_pc_ends_the_hosts_pause(rig):
    async with httpx.AsyncClient(base_url=rig.url) as c:
        await one_song_playing(rig, c)
        await c.post("/api/host/player", json={"action": "pause"}, headers=await host_headers(c))
        await wait_for(lambda: not rig.party.engine.now_playing.is_playing, msg="paused")
        assert rig.party.conductor.host_paused
        await rig.player.play()
        await wait_for(lambda: not rig.party.conductor.host_paused, msg="the pause to be over")


async def test_after_a_restart_while_paused_play_brings_the_song_back(rig):
    async with httpx.AsyncClient(base_url=rig.url) as c:
        await one_song_playing(rig, c)
        await c.post("/api/host/player", json={"action": "pause"}, headers=await host_headers(c))
        await wait_for(lambda: rig.party.last_snapshot_version == rig.party.engine.version, msg="backed up")
    await rig.stop_agent()
    await wait_for(lambda: not rig.party.link.connected, msg="agent gone")
    await rig.stop_server()
    rig.player = MockPlayer(seed=1)  # the PC was restarted too: nothing is loaded
    await rig.start_server()
    await rig.start_agent()
    await wait_for(lambda: rig.party.conductor.ready and rig.party.engine.now_playing, msg="restored")
    await asyncio.sleep(4)
    assert rig.player.cur is None  # still the host's pause
    async with httpx.AsyncClient(base_url=rig.url) as c:
        await c.post("/api/host/player", json={"action": "play"}, headers=await host_headers(c))
    await wait_for(lambda: rig.player.cur and rig.player.cur["title"] == "Toxic" and rig.player.playing, msg="Toxic")
    assert rig.party.engine.now_playing.guest_id


def test_last_nights_pause_doesnt_silence_tonight():
    clock = Clock()
    e = PartyEngine(clock=clock)
    e.set_paused(True)
    snap = json.loads(json.dumps(e.snapshot()))
    new = PartyEngine(clock=clock)
    new.recover(snap)
    assert new.host_paused
    clock.tick(5 * 3600)
    new = PartyEngine(clock=clock)
    new.recover(snap)
    assert not new.host_paused


# ---------------------------------------------------------------- Pear restarts
async def test_a_player_that_lost_its_song_gets_it_again(rig):
    async with httpx.AsyncClient(base_url=rig.url) as c:
        await one_song_playing(rig, c)
        await rig.agent.emit({"type": "player_status", "connected": False})
        rig.player.cur, rig.player.playing = None, False
        await rig.agent.emit({"type": "player_status", "connected": True})
        await rig.agent.emit({"type": "empty"})
        await wait_for(lambda: rig.player.cur and rig.player.cur["title"] == "Toxic", timeout=12, msg="Toxic again")


async def test_a_player_that_comes_back_paused_is_started(rig):
    async with httpx.AsyncClient(base_url=rig.url) as c:
        await one_song_playing(rig, c)
        await rig.agent.emit({"type": "player_status", "connected": False})
        rig.player.playing = False
        await rig.agent.emit({"type": "player_status", "connected": True})
        await rig.agent.emit(rig.player.current())
        await wait_for(lambda: rig.player.playing, msg="playing again")


async def test_pear_says_when_it_is_paused_or_empty_after_a_restart():
    p, out = pear(FakePear(["a"], sel=0)), []

    async def emit(m):
        out.append(m)

    p._send_pairs_soon = lambda *_: None
    song = {"videoId": "a", "title": "A", "songDuration": 200, "elapsedSeconds": 0}
    await p._on_message({"type": "VIDEO_CHANGED", "song": song}, emit)
    p._pos_at -= 40
    await p._on_message({"type": "PLAYER_INFO", "song": {**song, "isPaused": True}}, emit)
    assert out[-1]["is_playing"] is False and abs(out[-1]["position"] - 40) < 0.5
    await p._on_message({"type": "PLAYER_INFO"}, emit)
    assert out[-1] == {"type": "empty"} and p.current() is None


class BusyPear(FakePear):
    """Also plays what's selected, and takes its time over every change."""

    async def handler(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.startswith("/api/v1/queue"):
            if request.method == "DELETE":
                await asyncio.sleep(0.02)
                i = int(request.url.path.rsplit("/", 1)[1])
                del self.ids[i]
                self.sel -= i < self.sel
                return httpx.Response(204)
            if request.method == "PATCH":
                await asyncio.sleep(0.02)
                self.sel = json.loads(request.content)["index"]
                self.started.append(self.ids[self.sel])
                self.p._last_video = self.ids[self.sel]
                self.p._changed.set()
                return httpx.Response(204)
        return await super().handler(request)


async def test_tidying_the_queue_never_makes_a_skip_start_the_wrong_song():
    for wait in range(12):
        fake = BusyPear([f"s{i}" for i in range(70)], sel=60, delay=0.02)
        fake.p, fake.started = pear(fake), []
        fake.p._last_video = "s60"
        tidy = asyncio.create_task(fake.p._trim_played(fake.queue()))
        await asyncio.sleep(wait * 0.012)
        await fake.p.play_now("wanted")
        await tidy
        fake.p._cleanup_task.cancel()
        assert fake.started == ["wanted"]


# ---------------------------------------------------------------- the line to the server
async def test_a_dying_connection_never_holds_up_the_player(tmp_path):
    class Stuck:
        async def send(self, _):
            await asyncio.sleep(60)

    a = Agent("http://127.0.0.1:9", "t", MockPlayer(), tmp_path)
    a.ws = Stuck()
    await asyncio.wait_for(a.emit({"type": "position", "position": 1.0, "is_playing": True}), 1)


async def test_a_second_agent_takes_over_and_the_first_waits_until_its_needed(rig, tmp_path):
    first = rig.agent
    first.standby_check = 0.2
    second = Agent(rig.url, TOKEN, MockPlayer(seed=2), tmp_path / "second", keepalive_seconds=999)
    task = asyncio.create_task(second.run())
    await wait_for(lambda: first.replaced and second.server_connected, msg="the second to take over")
    at = rig.party.link.connected_at
    await asyncio.sleep(3)
    assert rig.party.link.connected_at == at  # no tug of war
    second.stop()
    await task
    await wait_for(lambda: first.server_connected and rig.party.link.connected, msg="the first to step in")


# ---------------------------------------------------------------- signing in
def settings(**kw) -> Settings:
    return Settings(**{"agent_token": TOKEN, "host_pin": "one", "catalog": "fake", "lyrics": "off",
                       "default_filler_url": "", "secret_key": "k" * 32, **kw})


def test_a_new_pin_signs_everyone_out():
    def server(pin):
        return create_app(settings(host_pin=pin), catalog=FakeCatalog(), spotify=FakeSpotify()).state.party

    token = server("one").make_host_token()
    assert server("one").check_host_token(token)
    assert not server("two").check_host_token(token)


async def test_a_slow_phone_isnt_told_its_login_is_bad(rig):
    async with websockets.connect(rig.url.replace("http", "ws") + "/ws?role=host") as ws:
        with pytest.raises(websockets.ConnectionClosed):
            await asyncio.wait_for(ws.recv(), 8)
        assert ws.close_code == 4408  # 4401 makes the page forget the login


async def test_a_missing_script_isnt_answered_with_the_page(tmp_path):
    (tmp_path / "index.html").write_text("<p>hi</p>")
    app = create_app(settings(static_dir=str(tmp_path)), catalog=FakeCatalog(), spotify=FakeSpotify())
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://t") as c:
        assert (await c.get("/assets/gone.js")).status_code == 404
        assert (await c.get("/tv")).status_code == 200


# ---------------------------------------------------------------- a full house
async def test_searches_dont_queue_behind_each_other():
    calls = []

    class Slow(FakeCatalog):
        def search_songs(self, query, limit=10):
            calls.append(query)
            time.sleep(0.3)
            return super().search_songs(query, limit)

    asyncio.get_running_loop().set_default_executor(ThreadPoolExecutor(2))  # what a small server has
    r = Resolver(Slow(), FakeSpotify())
    t0 = time.monotonic()
    await asyncio.gather(*(r.search(f"queen {i}") for i in range(10)))
    assert time.monotonic() - t0 < 1.2
    calls.clear()
    await asyncio.gather(*(r.search("toxic") for _ in range(5)))
    assert calls == ["toxic"]


def test_a_push_to_every_phone_works_the_queue_out_once(monkeypatch):
    e = party(**{f"G{i}": 5 for i in range(20)})
    built = []
    real = PartyEngine.item_view
    monkeypatch.setattr(PartyEngine, "item_view", lambda self, *a, **k: built.append(1) or real(self, *a, **k))
    states = [e.public_state(viewer=g) for g in e.guests]
    assert len(built) == 100
    assert [sum(q["mine"] for q in st["queue"]) for st in states] == [5] * 20
    q = e.ordered_queue()[0]
    e.vote(next(iter(e.guests)), q.id, 1)
    assert e.public_state(viewer=next(iter(e.guests)))["queue"][0]["my_vote"] == 1
