"""What the party PC and the server do for each other when one of them goes away mid-party."""
from __future__ import annotations

import asyncio
import contextlib
import json

import httpx
from rig import Agent, MockPlayer, host_headers, join, search_ref, wait_for

from app.engine import PartyEngine
from app.models import Track
from app.ratelimit import LIMITS


def hint(vid: str) -> dict:
    return {"video_id": vid, "title": vid, "artist": "X", "duration": 200, "thumbnail": None}


@contextlib.asynccontextmanager
async def cut_off(tmp_path, hints):
    """An agent that can't reach any server, with a song playing."""
    player = MockPlayer(seed=1)
    a = Agent("http://127.0.0.1:9", "t", player, tmp_path)
    a.hints = [hint(v) for v in hints]
    tasks = [asyncio.create_task(player.run(a.emit)), asyncio.create_task(a._autopilot_loop())]
    await wait_for(lambda: player.connected, msg="player up")
    await player.play_now("first", title="First", duration=200)
    try:
        yield a, player
    finally:
        for t in tasks:
            t.cancel()


async def end_of_song(player):
    was = player.cur["video_id"]
    await player.seek(player.cur["duration"] - 3)
    await wait_for(lambda: player.cur["video_id"] != was, msg=f"{was} to end")
    return player.cur["video_id"]


async def test_alone_a_song_that_cant_play_doesnt_stop_the_rest(tmp_path):
    async with cut_off(tmp_path, ["blocked", "good", "better"]) as (_, player):
        player.unplayable.add("blocked")
        assert await end_of_song(player) == "good"
        assert await end_of_song(player) == "better"


async def test_alone_a_song_the_player_skips_silently_doesnt_stop_the_rest(tmp_path):
    async with cut_off(tmp_path, ["dead", "good"]) as (_, player):
        player.silent_dead.add("dead")
        assert (await end_of_song(player)).startswith("auto")  # nobody can see this one coming
        assert await end_of_song(player) == "good"


async def test_a_line_that_died_unnoticed_doesnt_let_autoplay_in(tmp_path):
    """It takes up to 50 s to notice a dead connection. A song that ends in that time still gets ours next."""
    async with cut_off(tmp_path, ["good"]) as (a, player):
        a.server_connected = True
        a.heard_from_server()
        await player.seek(player.cur["duration"] - 8)
        await wait_for(lambda: player.cur["video_id"] != "first", timeout=12, msg="first to end")
        assert player.cur["video_id"] == "good"


async def test_what_the_server_handed_over_is_left_alone(tmp_path):
    async with cut_off(tmp_path, ["hinted"]) as (a, player):
        a.server_connected = True
        await a._command({"id": 1, "action": "queue_next", "args": {"video_id": "picked", "duration": 200}})
        a.heard_from_server()
        assert await end_of_song(player) == "picked"
        assert player.queue == []


class Void:
    """A socket whose other end is gone, though nobody has noticed yet: sending works, nothing arrives."""

    async def send(self, _):
        pass


async def test_songs_started_after_the_server_was_last_heard_are_reported_until_it_answers(tmp_path):
    a = Agent("http://127.0.0.1:9", "t", MockPlayer(), tmp_path)
    now = 1000.0
    a.clock = lambda: now
    a.ws = Void()
    await a.emit({"type": "track", **hint("old")})
    now += 100
    a.heard_from_server()
    now += 20
    await a.emit({"type": "track", **hint("lost")})  # into the void
    a.ws = None
    now += 200
    await a.emit({"type": "track", **hint("alone")})
    await a.emit({"type": "track", **hint("alone")})  # announced again: still one start
    now += 200
    await a.emit({"type": "track", **hint("current")})
    assert a.played_unreported("current") == ["lost", "alone"]
    assert a.played_unreported("current") == ["lost", "alone"]  # that hello never arrived: say it again
    now += 60
    a.heard_from_server()
    assert a.played_unreported("current") == []


async def test_a_song_that_played_while_cut_off_isnt_played_again(rig):
    async with httpx.AsyncClient(base_url=rig.url) as c:
        a = await join(c, "Ana")
        for q in ("wannabe", "toxic", "africa"):
            await c.post("/api/add", json={"ref": await search_ref(c, a, q)}, headers=a)
            await wait_for(lambda: rig.player.cur is not None, msg="playing")
        await wait_for(lambda: [h["title"] for h in rig.agent.hints[:2]] == ["Toxic", "Africa"], msg="hints arrive")
        await rig.player.seek(rig.player.cur["duration"] - 9)
        await wait_for(lambda: rig.party.conductor.handed, msg="Toxic is handed over")
        rig.agent.ws = Void()  # the line is dead, but the agent doesn't know
        await wait_for(lambda: rig.player.cur["title"] == "Toxic", timeout=14, msg="Toxic plays")
        await end_of_song(rig.player)
        assert rig.player.cur["title"] == "Africa"  # not Toxic again, and no autoplay
        await rig.agent_link_drops()
        await wait_for(lambda: rig.party.conductor.ready, timeout=20, msg="agent back")
        await wait_for(lambda: rig.party.engine.now_playing.track.title == "Africa", msg="the server knows")
        assert rig.party.engine._all_pending() == []


def track(vid):
    return Track(video_id=vid, title=vid, artist="X", duration=200)


def test_what_the_host_did_after_a_restart_survives_the_backup():
    old = PartyEngine()
    ana, ben = old.join("Ana"), old.join("Ben")
    old.add(ana.id, track("a"))
    old.add(ben.id, track("b"))
    old.update_rules({"max_waiting_per_guest": 3, "lyrics_size": "xl"})
    old.announcement, old.fallback_url = "Dinner at 7", "https://example.com/old"
    old.filler.name, old.filler.tracks = "Old list", [track("f")]
    snap = json.loads(json.dumps(old.snapshot()))

    new = PartyEngine()  # restarted; the host is quicker than the party PC
    new.join("Ben", guest_id=ben.id)
    new.update_rules({"adds_paused": True, "max_waiting_per_guest": 5})
    new.set_fallback(True, "https://example.com/new")
    new.set_banned(ben.id, True)
    new.recover(snap)
    assert new.rules.adds_paused and new.rules.max_waiting_per_guest == 5  # touched, even if back to the default
    assert new.rules.lyrics_size == "xl"  # not touched: from the backup
    assert new.show_fallback and new.fallback_url == "https://example.com/new"
    assert new.announcement == "Dinner at 7" and new.filler.name == "Old list"
    assert new.guests[ben.id].banned and [q.track.video_id for q in new.queue.values()] == ["a"]

    new = PartyEngine()
    new.announce("")  # taken down on purpose
    new.filler.name, new.filler.tracks = "New list", [track("n")]
    new.host_set.add("filler")
    new.recover(snap)
    assert new.announcement == "" and new.filler.name == "New list"


async def test_a_play_that_times_out_doesnt_leave_the_party_paused(rig):
    """Pear may well have started playing; if we thought it was paused, nothing would ever follow the song."""
    async with httpx.AsyncClient(base_url=rig.url) as c:
        a, H = await join(c, "Ana"), await host_headers(c)
        await c.post("/api/add", json={"ref": await search_ref(c, a, "toxic")}, headers=a)
        await wait_for(lambda: rig.player.cur is not None, msg="playing")
        assert (await c.post("/api/host/player", json={"action": "pause"}, headers=H)).status_code == 200
        real = rig.player.play

        async def slow():
            await real()
            raise RuntimeError("timed out")

        rig.player.play = slow
        assert (await c.post("/api/host/player", json={"action": "play"}, headers=H)).status_code != 200
        assert rig.party.conductor.host_paused is False


async def test_strangers_guessing_pins_cant_lock_the_host_out(rig):
    async with httpx.AsyncClient(base_url=rig.url) as c:
        while rig.party.limiter.allow("pin_wrong", "all", *LIMITS["pin_wrong"]):
            pass  # guesses from all over have used up the shared allowance
        await wait_for(lambda: rig.party.home, msg="the party PC's address")
        assert (await c.post("/api/host/login", json={"pin": "mistletoe"})).status_code == 200  # same house as the party PC
        rig.party.home.clear()
        assert (await c.post("/api/host/login", json={"pin": "mistletoe"})).status_code == 429  # from elsewhere
