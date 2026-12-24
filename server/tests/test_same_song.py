"""One song in two places at once (on now, lined up, in the queue), versions of a song in search, and what a
reconnect must not lose."""
from __future__ import annotations

import asyncio
import json

import httpx
from rig import MockPlayer, Rig, host_headers, join, wait_for
from test_engine import Clock, T

from app.catalog.fake import TRACKS, FakeCatalog, FakeSpotify
from app.catalog.matcher import Candidate
from app.catalog.resolver import Resolver
from app.engine import PartyEngine
from app.models import Track
from app.textnorm import song_key


def with_playlist(*songs: Track) -> PartyEngine:
    e = PartyEngine(clock=Clock())
    e.filler.tracks = list(songs)
    e._changed()
    return e


async def to_the_end(rig: Rig, left: float) -> None:
    await rig.player.seek(rig.player.cur["duration"] - left)


def on_phones(e: PartyEngine) -> list[str]:
    return [q["title"] for q in e.public_state()["queue"]]


# ------------------------------------------------- the playlist's song and a guest's wish
def test_asking_for_the_playlist_song_that_is_lined_up_makes_it_yours():
    e = with_playlist(T(1), T(2))
    ana, ben = e.join("Ana").id, e.join("Ben").id
    e.take_next()
    item = e.add(ana, T(1))
    e.add(ben, T(3))
    assert e.locked_next is item and not e.locked_filler
    assert e.track_started(T(1)).guest_id == ana
    assert e.take_next()[0].video_id == T(3).video_id


def test_a_queued_copy_of_the_song_that_is_on_is_never_next():
    e = with_playlist()
    ana = e.join("Ana").id
    e.add(ana, T(1))
    e.add(ana, T(2))
    e.track_started(T(9))
    e.now_playing.track = T(1)
    assert e.take_next()[0].video_id == T(2).video_id
    assert not e.queue


def test_the_lined_up_playlist_song_is_shown_first():
    e = with_playlist(T(1), T(2))
    e.take_next()
    e.add(e.join("Ana").id, T(3))
    assert on_phones(e) == [T(1).title, T(3).title]
    viewer = e.join("Ben").id
    assert [q.get("filler", False) for q in e.public_state(viewer)["queue"]] == [True, False]


def test_a_backup_does_not_queue_the_song_that_is_on():
    before = with_playlist()
    ana = before.join("Ana").id
    before.add(ana, T(1))
    before.take_next()
    before.track_started(T(1))
    after = PartyEngine(clock=before.clock)
    after.add(after.join("Ben").id, T(1))
    after.recover(before.snapshot())
    assert not after.queue


async def test_the_evening_goes_on_when_a_guest_adds_the_lined_up_song(tmp_path):
    rig = Rig(tmp_path)
    await rig.start_server()
    try:
        E = rig.party.engine
        E.filler.tracks = list(TRACKS[:6])
        E._changed()
        await rig.start_agent()
        async with httpx.AsyncClient(base_url=rig.url) as c:
            ana, ben = await join(c, "Ana"), await join(c, "Ben")
            await wait_for(lambda: E.now_playing, msg="the first song")
            await to_the_end(rig, 10)
            await wait_for(lambda: E.locked_filler, msg="a playlist song lined up")
            x = E.locked_filler
            r = await c.post("/api/add", json={"ref": f"yt:{x.video_id}"}, headers=ana)
            assert r.json()["ok"]
            await c.post("/api/add", json={"ref": f"yt:{TRACKS[30].video_id}"}, headers=ben)
            await to_the_end(rig, 1)
            await wait_for(lambda: E.now_playing.track.video_id == x.video_id, msg="the lined-up song")
            assert E.guest_name(E.now_playing.guest_id) == "Ana"
            await to_the_end(rig, 6)
            await wait_for(lambda: E.now_playing.track.video_id == TRACKS[30].video_id, 15, "Ben's song")
    finally:
        if rig.agent:
            await rig.stop_agent()
        await rig.stop_server()


async def test_a_playlist_of_one_song_lets_guests_in(tmp_path):
    rig = Rig(tmp_path)
    await rig.start_server()
    try:
        E = rig.party.engine
        E.filler.tracks = [TRACKS[0]]
        E._changed()
        await rig.start_agent()
        async with httpx.AsyncClient(base_url=rig.url) as c:
            ana = await join(c, "Ana")
            await wait_for(lambda: E.now_playing, msg="the one song")
            await to_the_end(rig, 6)
            await wait_for(lambda: E.locked_filler, msg="it's next as well")
            await c.post("/api/add", json={"ref": f"yt:{TRACKS[30].video_id}"}, headers=ana)
            await wait_for(lambda: not E.locked_filler, 12, "its second turn")
            await to_the_end(rig, 6)
            await wait_for(lambda: E.now_playing.track.video_id == TRACKS[30].video_id, 15, "the guest's song")
    finally:
        if rig.agent:
            await rig.stop_agent()
        await rig.stop_server()


# ------------------------------------------------- versions in search
class Shelf(FakeCatalog):
    def __init__(self, *songs: tuple[str, str, int], prefix: str = "s"):
        self.songs = [Candidate(Track(f"{prefix}{i:010d}", title, artist, secs), "song", None)
                      for i, (title, artist, secs) in enumerate(songs)]

    def search_songs(self, query, limit=10):
        return self.songs[:limit]


SONGS = [("Stay", "Rihanna", 240), ("Stay with Me", "Rihanna", 200), ("Love Story", "Taylor Swift", 235),
         ("Love Story (Taylor's Version)", "Taylor Swift", 236), ("Love Story (Remix)", "Taylor Swift", 190),
         ("Love Story - Live", "Taylor Swift", 250)]


async def test_search_shows_every_version_and_the_party_pcs_copy_of_each():
    r = Resolver(Shelf(*SONGS), FakeSpotify())
    away = [t.title for t in await r.search("love story")]
    home = Shelf(*SONGS, prefix="h")
    r = Resolver(Shelf(*SONGS), FakeSpotify(), local_catalog=lambda: home)
    got = await r.search("love story")
    assert [t.title for t in got] == away == [s[0] for s in SONGS]
    assert all(t.video_id.startswith("h") for t in got)


async def test_two_rows_that_look_the_same_are_shown_once():
    r = Resolver(Shelf(*SONGS[:2]), FakeSpotify(), local_catalog=lambda: Shelf(*SONGS[:2], *SONGS[:1], prefix="h"))
    assert [t.title for t in await r.search("stay")] == ["Stay", "Stay with Me"]


def test_with_belongs_to_the_title_unless_it_is_a_credit():
    assert song_key("Stay with Me", "X") != song_key("Stay", "X")
    assert song_key("Stay (with Mikky Ekko)", "X") == song_key("Stay - with Mikky Ekko", "X") == song_key("Stay", "X")


async def test_nothing_found_is_asked_again_soon():
    r = Resolver(FakeCatalog(), FakeSpotify())
    r.cache.set("a", [])
    r.cache.set("b", ["x"])
    left = {k: v[0] for k, v in r.cache._d.items()}
    assert left["b"] - left["a"] > 3000


# ------------------------------------------------- host, pauses, reconnects
class SlowStart(MockPlayer):
    """Like Pear: a song takes a moment to start, and starting it ends with pressing play."""

    async def play_now(self, video_id, **meta):
        await super().play_now(video_id, **meta)
        await asyncio.sleep(1)
        await self.play()


async def test_a_pause_during_a_skip_holds_and_the_host_hears_what_plays_next(tmp_path):
    rig = Rig(tmp_path)
    rig.player = SlowStart(speed=1.0, seed=1)
    await rig.start_server()
    await rig.start_agent()
    try:
        E = rig.party.engine
        async with httpx.AsyncClient(base_url=rig.url) as c:
            ana, h = await join(c, "Ana"), await host_headers(c)
            for t in TRACKS[3:6]:
                await c.post("/api/add", json={"ref": f"yt:{t.video_id}"}, headers=ana)
            await wait_for(lambda: E.now_playing and not rig.party.conductor._busy.locked(), msg="the first song")

            last = E.ordered_queue()[-1].track
            r = await c.post("/api/host/add", json={"ref": f"yt:{last.video_id}"}, headers=h)
            assert r.json()["title"] == last.title  # a guest's already: it moves up, and says what

            first = E.now_playing.track.video_id
            skip = asyncio.create_task(c.post("/api/host/player", json={"action": "skip"}, headers=h, timeout=20))
            await wait_for(lambda: E.now_playing.track.video_id != first, msg="the skip")
            assert (await c.post("/api/host/player", json={"action": "pause"}, headers=h)).status_code == 200
            await skip
            await asyncio.sleep(1.5)
            assert rig.party.conductor.host_paused and not rig.player.playing
            st = (await c.get("/api/state", headers=ana)).json()
            assert st["player"]["host_paused"] is True  # phones and the TV say so
    finally:
        await rig.stop_agent()
        await rig.stop_server()


async def test_a_restarted_agent_knows_at_once_what_comes_next(tmp_path):
    rig = Rig(tmp_path)
    await rig.start_server()
    await rig.start_agent()
    try:
        async with httpx.AsyncClient(base_url=rig.url) as c:
            ana = await join(c, "Ana")
            for t in TRACKS[3:6]:
                await c.post("/api/add", json={"ref": f"yt:{t.video_id}"}, headers=ana)
            await wait_for(lambda: len(rig.agent.hints) == 2, msg="hints")
            await rig.stop_agent()
            await wait_for(lambda: not rig.party.link.connected, msg="agent gone")
            await rig.start_agent()
            await wait_for(lambda: len(rig.agent.hints) == 2, 4, "hints for the new agent")
            await wait_for(lambda: rig.party.conductor.volume == 70, msg="the player's volume")
    finally:
        await rig.stop_agent()
        await rig.stop_server()


async def test_a_song_that_starts_during_the_hello_is_not_lost(tmp_path, monkeypatch):
    rig = Rig(tmp_path)
    await rig.start_server()
    changed = []

    async def change_song():
        rig.player.queue.insert(0, rig.player._meta(TRACKS[8].video_id, {"title": "New one"}))
        await rig.player._advance()
        changed.append(1)


    try:
        await rig.start_agent()
        await wait_for(lambda: rig.party.conductor.ready, msg="agent")
        await rig.player.play_now(TRACKS[7].video_id, title="Old one")
        await wait_for(lambda: rig.party.engine.now_playing, msg="old song")

        import websockets

        send = websockets.ClientConnection.send

        async def slow_hello(self, text, *a, **k):
            if '"hello"' in str(text)[:20] and not changed:
                await change_song()
            return await send(self, text, *a, **k)

        monkeypatch.setattr(websockets.ClientConnection, "send", slow_hello)
        await rig.agent_link_drops()
        await wait_for(lambda: changed, 12, "a reconnect")
        # (for an instant, while the backup is taken over, nothing is on)
        await wait_for(lambda: rig.party.conductor.ready and (np := rig.party.engine.now_playing)
                       and np.track.video_id == TRACKS[8].video_id, msg="the new song")
        await asyncio.sleep(0.5)
        assert rig.party.engine.now_playing.track.video_id == TRACKS[8].video_id
    finally:
        await rig.stop_agent()
        await rig.stop_server()


async def test_a_spotify_playlist_keeps_filling_after_a_restart(tmp_path):
    rig = Rig(tmp_path)
    await rig.start_server()
    try:
        async with httpx.AsyncClient(base_url=rig.url) as c:
            h = await host_headers(c)
            url = "https://open.spotify.com/playlist/37i9dQZF1DX0Yxoavh5qJV"
            n = (await c.post("/api/host/filler", json={"url": url}, headers=h)).json()["count"]
            f = rig.party.engine.filler
            await wait_for(lambda: len(f.tracks) >= 2, msg="the first songs")
            snap = json.loads(json.dumps(rig.party.engine.snapshot()))
            assert 0 < len(snap["filler"]["pending"]) < n
        await rig.stop_server()
        await rig.start_server()
        rig.party.engine.recover(snap)
        rig.party.conductor.match_filler()
        have = len(snap["filler"]["tracks"])
        await wait_for(lambda: len(rig.party.engine.filler.tracks) > have + 1, msg="more songs after the restart")
    finally:
        await rig.stop_server()
