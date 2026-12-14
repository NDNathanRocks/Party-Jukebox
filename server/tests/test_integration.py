"""End-to-end: real server (uvicorn) + real agent code + mock player, all in one event loop."""
from __future__ import annotations

import asyncio
import socket
import sys
from pathlib import Path

import httpx
import pytest
import uvicorn

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "agent"))

from jukebox_agent.agent import Agent  # noqa: E402
from jukebox_agent.players.mock import MockPlayer  # noqa: E402

from app.catalog.fake import FakeCatalog, FakeSpotify  # noqa: E402
from app.config import Settings  # noqa: E402
from app.main import create_app  # noqa: E402

TOKEN = "test-agent-token"


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class Rig:
    def __init__(self, tmp: Path):
        self.tmp = tmp
        self.port = free_port()
        self.url = f"http://127.0.0.1:{self.port}"
        self.server = None
        self.server_task = None
        self.agent = None
        self.agent_task = None
        self.player = MockPlayer(speed=1.0, autoplay=True, seed=1)
        self.app = None

    async def start_server(self):
        cfg = Settings(agent_token=TOKEN, host_pin="mistletoe", catalog="fake", lyrics="off",
                       default_filler_url="", static_dir=str(self.tmp / "nostatic"), secret_key="k" * 32,
                       preload_seconds=12)
        self.app = create_app(cfg, catalog=FakeCatalog(), spotify=FakeSpotify(), lyrics=None)
        config = uvicorn.Config(self.app, host="127.0.0.1", port=self.port, log_level="warning", lifespan="on")
        self.server = uvicorn.Server(config)
        self.server_task = asyncio.create_task(self.server.serve())
        for _ in range(100):
            if self.server.started:
                return
            await asyncio.sleep(0.05)
        raise RuntimeError("server did not start")

    async def stop_server(self):
        self.server.should_exit = True
        await self.server_task

    async def start_agent(self):
        self.agent = Agent(self.url, TOKEN, self.player, self.tmp / "agent-state", keepalive_seconds=999)
        self.agent_task = asyncio.create_task(self.agent.run())

    async def stop_agent(self):
        self.agent.stop()
        await self.agent_task

    @property
    def party(self):
        return self.app.state.party


async def wait_for(pred, timeout=8.0, msg="condition"):
    end = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < end:
        if pred():
            return
        await asyncio.sleep(0.05)
    raise AssertionError(f"timed out waiting for {msg}")


@pytest.fixture
async def rig(tmp_path):
    r = Rig(tmp_path)
    await r.start_server()
    await r.start_agent()
    await wait_for(lambda: r.party.conductor.ready, msg="agent+player ready")
    yield r
    await r.stop_agent()
    await r.stop_server()


async def join(c: httpx.AsyncClient, name: str) -> dict[str, str]:
    r = await c.post("/api/join", json={"name": name})
    r.raise_for_status()
    return {"X-Guest-Id": r.json()["guest_id"]}


async def search_ref(c, h, q):
    r = await c.get("/api/search", params={"q": q}, headers=h)
    r.raise_for_status()
    return r.json()["results"][0]["ref"]


async def test_add_starts_playback_and_hands_off_next(rig):
    async with httpx.AsyncClient(base_url=rig.url) as c:
        a = await join(c, "Ana")
        b = await join(c, "Ben")
        r1 = await c.post("/api/add", json={"ref": await search_ref(c, a, "last christmas wham")}, headers=a)
        assert r1.json()["ok"]
        await wait_for(lambda: rig.player.cur and rig.player.cur["title"] == "Last Christmas", msg="first song plays")
        await c.post("/api/add", json={"ref": await search_ref(c, b, "feliz navidad")}, headers=b)
        r3 = await c.post("/api/add", json={"ref": await search_ref(c, a, "jingle bell rock")}, headers=a)
        # Ben upvotes Jingle Bell Rock so it overtakes Feliz Navidad
        await c.post("/api/vote", json={"item_id": r3.json()["item_id"], "value": 1}, headers=b)
        st = (await c.get("/api/state", headers=a)).json()
        assert [q["title"] for q in st["queue"]][:2] == ["Jingle Bell Rock", "Feliz Navidad"]
        # jump near the end: conductor must hand over exactly one song, then it plays (no autoplay)
        await rig.player.seek(rig.player.cur["duration"] - 6)
        await wait_for(lambda: rig.player.cur["title"] == "Jingle Bell Rock", timeout=12, msg="handed song plays")
        assert not any(e[2].startswith("auto") for e in rig.player.log)
        st = (await c.get("/api/state", headers=a)).json()
        assert st["now_playing"]["title"] == "Jingle Bell Rock"
        assert st["now_playing"]["added_by"] == "Ana"
        assert [q["title"] for q in st["queue"]] == ["Feliz Navidad"]


async def test_vote_skip(rig):
    async with httpx.AsyncClient(base_url=rig.url) as c:
        hs = [await join(c, n) for n in ("A", "B", "C")]
        await c.post("/api/add", json={"ref": await search_ref(c, hs[0], "sleigh ride")}, headers=hs[0])
        await c.post("/api/add", json={"ref": await search_ref(c, hs[1], "blue christmas")}, headers=hs[1])
        await wait_for(lambda: rig.player.cur and rig.player.cur["title"] == "Sleigh Ride", msg="first plays")
        await wait_for(lambda: rig.party.engine.now_playing is not None, msg="server sees track")
        r = await c.post("/api/skip", json={"on": True}, headers=hs[0])
        assert r.json()["skipped"] is False
        r = await c.post("/api/skip", json={"on": True}, headers=hs[1])
        assert r.json()["skipped"] is True
        await wait_for(lambda: rig.player.cur["title"] == "Blue Christmas", msg="skipped to next")


async def test_rules_block_with_friendly_messages(rig):
    async with httpx.AsyncClient(base_url=rig.url) as c:
        a = await join(c, "A")
        r = await c.post("/api/add", json={"ref": await search_ref(c, a, "super long jam")}, headers=a)
        assert r.status_code == 409 and r.json()["code"] == "too_long"
        assert "minutes" in r.json()["message"]
        r = await c.post("/api/add", json={"ref": "yt:doesnotexist"}, headers=a)
        assert r.status_code == 422
        r = await c.post("/api/add", json={"ref": "yt:x"}, headers={"X-Guest-Id": "nobody"})
        assert r.status_code == 401


async def test_host_auth_and_controls(rig):
    async with httpx.AsyncClient(base_url=rig.url) as c:
        assert (await c.post("/api/host/login", json={"pin": "nope"})).status_code == 401
        assert (await c.post("/api/host/rules", json={"patch": {}})).status_code == 401
        tok = (await c.post("/api/host/login", json={"pin": " Mistletoe "})).json()["token"]
        H = {"Authorization": f"Bearer {tok}"}
        r = await c.post("/api/host/rules", json={"patch": {"max_waiting_per_guest": 2, "tv_mode": "lyrics"}}, headers=H)
        assert r.json()["rules"]["max_waiting_per_guest"] == 2
        a = await join(c, "Spammer")
        await c.post("/api/add", json={"ref": await search_ref(c, a, "toxic")}, headers=a)
        await c.post("/api/add", json={"ref": await search_ref(c, a, "wannabe")}, headers=a)
        r = await c.post("/api/add", json={"ref": await search_ref(c, a, "africa")}, headers=a)
        assert r.json()["code"] == "limit"
        gid = a["X-Guest-Id"]
        await c.post("/api/host/guest", json={"action": "ban", "guest_id": gid}, headers=H)
        r = await c.post("/api/vote", json={"item_id": "x", "value": 1}, headers=a)
        assert r.json()["code"] == "banned"
        r = await c.post("/api/host/fallback", json={"url": "https://music.youtube.com/playlist?list=PLx", "show": True}, headers=H)
        assert r.json()["ok"]
        st = (await c.get("/api/state")).json()
        assert st["fallback"]["show"] and st["fallback"]["url"]
        await c.post("/api/host/player", json={"action": "pause"}, headers=H)
        await wait_for(lambda: rig.player.playing is False or rig.player.cur is None, msg="paused")


async def test_rate_limit_on_adds(rig):
    async with httpx.AsyncClient(base_url=rig.url) as c:
        a = await join(c, "Flood")
        codes = []
        for _ in range(12):
            r = await c.post("/api/add", json={"ref": "yt:nonexistent"}, headers=a)
            codes.append(r.status_code)
        assert 429 in codes


async def test_agent_drop_keeps_queue_and_recovers(rig):
    async with httpx.AsyncClient(base_url=rig.url) as c:
        a = await join(c, "A")
        await c.post("/api/add", json={"ref": await search_ref(c, a, "mistletoe bieber")}, headers=a)
        await wait_for(lambda: rig.player.cur is not None, msg="playing")
        await c.post("/api/add", json={"ref": await search_ref(c, a, "valerie")}, headers=a)
        await rig.stop_agent()
        await wait_for(lambda: not rig.party.link.connected, msg="server notices agent drop")
        st = (await c.get("/api/state", headers=a)).json()
        assert st["player"]["online"] is False
        assert [q["title"] for q in st["queue"]] == ["Valerie"]
        await rig.start_agent()
        await wait_for(lambda: rig.party.conductor.ready, timeout=10, msg="agent back")
        await rig.player.seek(rig.player.cur["duration"] - 5)
        await wait_for(lambda: rig.player.cur["title"] == "Valerie", timeout=12, msg="queue continues")


async def test_server_restart_restores_from_agent_snapshot(rig):
    async with httpx.AsyncClient(base_url=rig.url) as c:
        a = await join(c, "Persistent Pete")
        await c.post("/api/add", json={"ref": await search_ref(c, a, "dancing queen")}, headers=a)
        await c.post("/api/add", json={"ref": await search_ref(c, a, "september")}, headers=a)
        await asyncio.sleep(4)  # snapshot loop runs every 3s
    assert (rig.tmp / "agent-state" / "snapshot.json").exists()
    await rig.stop_server()
    await rig.start_server()  # fresh process state, same port
    await wait_for(lambda: rig.party.link.connected, timeout=20, msg="agent reconnects to new server")
    eng = rig.party.engine
    await wait_for(lambda: any(g.name == "Persistent Pete" for g in eng.guests.values()), msg="guests restored")
    titles = {q.track.title for q in eng.queue.values()}
    if eng.now_playing:
        titles.add(eng.now_playing.track.title)
    assert {"Dancing Queen", "September"} <= titles
    async with httpx.AsyncClient(base_url=rig.url) as c:
        # the guest's remembered id still works
        r = await c.get("/api/state", headers=a)
        assert r.json()["me"]["name"] == "Persistent Pete"


async def test_spotify_link_and_playlist_flow(rig):
    async with httpx.AsyncClient(base_url=rig.url) as c:
        a = await join(c, "A")
        r = await c.post("/api/resolve", json={"text": "omg https://open.spotify.com/playlist/37i9dQZF1DX0Yxoavh5qJV?si=x"}, headers=a)
        d = r.json()
        assert d["kind"] == "playlist" and len(d["items"]) > 5
        refs = [i["ref"] for i in d["items"][:7]]
        r = await c.post("/api/add_many", json={"refs": refs}, headers=a)
        res = r.json()["results"]
        added = [x for x in res if x.get("ok")]
        assert len(added) == 5  # per-guest limit respected
        assert res[-1]["code"] == "limit"


async def test_websocket_pushes_state(rig):
    import json

    import websockets

    async with httpx.AsyncClient(base_url=rig.url) as c:
        a = await join(c, "WS")
        ws_url = rig.url.replace("http", "ws") + f"/ws?role=guest&guest_id={a['X-Guest-Id']}"
        async with websockets.connect(ws_url) as ws:
            first = json.loads(await asyncio.wait_for(ws.recv(), 3))
            assert first["type"] == "state" and first["state"]["me"]["name"] == "WS"
            await c.post("/api/add", json={"ref": await search_ref(c, a, "take on me")}, headers=a)
            for _ in range(20):
                m = json.loads(await asyncio.wait_for(ws.recv(), 3))
                if m["type"] == "state" and (m["state"]["queue"] or m["state"]["now_playing"]):
                    break
            else:
                raise AssertionError("no state push after add")


async def test_agent_autopilot_when_cloud_unreachable(rig):
    """Internet drops at a song boundary: the agent queues the hinted next song itself."""
    async with httpx.AsyncClient(base_url=rig.url) as c:
        a = await join(c, "A")
        await c.post("/api/add", json={"ref": await search_ref(c, a, "wannabe")}, headers=a)
        await wait_for(lambda: rig.player.cur and rig.player.cur["title"] == "Wannabe", msg="first plays")
        await c.post("/api/add", json={"ref": await search_ref(c, a, "toxic")}, headers=a)
        await wait_for(lambda: (rig.agent.next_hint or {}).get("title") == "Toxic", timeout=8, msg="hint reaches agent")
    await rig.stop_server()
    await wait_for(lambda: not rig.agent.server_connected, msg="agent notices")
    await rig.player.seek(rig.player.cur["duration"] - 4)
    await wait_for(lambda: rig.player.cur["title"] == "Toxic", timeout=12, msg="agent played the hint itself")
    assert not any(e[2].startswith("auto") for e in rig.player.log)
    await rig.start_server()  # fixture teardown expects a running server


async def test_region_blocked_upload_is_swapped_not_skipped(rig):
    """YouTube Music lists some songs under several ids, some blocked where the player is. The guest's song
    must still play (another upload of it), and nothing else gets skipped or played in its place."""
    from app.catalog import fake

    dup = fake.track_for("Last Christmas (Remastered)", "Wham!", 262)
    fake.TRACKS.append(dup)
    fake.BY_ID[dup.video_id] = dup
    try:
        async with httpx.AsyncClient(base_url=rig.url) as c:
            a = await join(c, "Ana")
            ref = await search_ref(c, a, "last christmas wham")
            blocked = ref.split(":", 1)[1]
            assert blocked != dup.video_id
            rig.player.unplayable.add(blocked)
            r = await c.post("/api/add", json={"ref": ref}, headers=a)
            assert r.json()["ok"]
            await wait_for(lambda: rig.player.cur and rig.player.cur["video_id"] == dup.video_id, timeout=12,
                           msg="the other upload plays")
            st = (await c.get("/api/state", headers=a)).json()
            assert st["now_playing"]["added_by"] == "Ana" and st["queue"] == []
            # the blocked id no longer shows up in search
            res = (await c.get("/api/search", params={"q": "last christmas wham"}, headers=a)).json()["results"]
            assert blocked not in [x["ref"].split(":", 1)[1] for x in res]
    finally:
        fake.TRACKS.remove(dup)
        fake.BY_ID.pop(dup.video_id, None)


async def test_search_uses_the_party_pcs_catalogue_when_connected(rig):
    """What YouTube Music lists (and blocks) depends on the country: search where the player is."""
    from app.catalog.fake import FakeCatalog, track_for
    from app.catalog.matcher import Candidate

    local_only = track_for("Last Christmas (Local Region)", "Wham!", 262)

    class PartyPcCatalog(FakeCatalog):
        def search_songs(self, query, limit=10):
            return [Candidate(local_only, "song", "MUSIC_VIDEO_TYPE_ATV")]

    await rig.stop_agent()
    rig.agent = Agent(rig.url, TOKEN, rig.player, rig.tmp / "agent-state", keepalive_seconds=999,
                      catalog=PartyPcCatalog())
    rig.agent_task = asyncio.create_task(rig.agent.run())
    await wait_for(lambda: rig.party.conductor.ready, msg="agent back")
    async with httpx.AsyncClient(base_url=rig.url) as c:
        a = await join(c, "Ana")
        res = (await c.get("/api/search", params={"q": "last christmas"}, headers=a)).json()["results"]
        assert res[0]["title"] == "Last Christmas (Local Region)"
    # agent gone: the server's own catalogue answers
    await rig.stop_agent()
    async with httpx.AsyncClient(base_url=rig.url) as c:
        a = await join(c, "Ben")
        await wait_for(lambda: not rig.party.link.connected, msg="agent detached")
        res = (await c.get("/api/search", params={"q": "jingle bell rock"}, headers=a)).json()["results"]
        assert res[0]["title"] == "Jingle Bell Rock"
    await rig.start_agent()  # for the fixture's teardown


async def test_silently_skipped_handoff_does_not_strand_the_queue(rig):
    """Party night, Dec 13: a filler song was region-blocked in a way YouTube Music only shows when its turn
    comes. It skipped it, autoplay ran for 7 songs and the guests' songs never played, because the server
    kept waiting for the song it had handed over. A hand-off the player skips must not block anything."""
    from app.catalog import fake

    E = rig.party.engine
    dead = fake.track_for("My Only Wish (This Year)", "Britney Spears", 255)
    rig.player.silent_dead.add(dead.video_id)
    async with httpx.AsyncClient(base_url=rig.url) as c:
        a = await join(c, "Ana")
        await c.post("/api/add", json={"ref": await search_ref(c, a, "sleigh ride")}, headers=a)
        await wait_for(lambda: rig.player.cur and rig.player.cur["title"] == "Sleigh Ride", msg="first plays")
        await wait_for(lambda: E.now_playing is not None, msg="server sees track")
        E.filler.tracks = [dead, fake.track_for("White Christmas", "Bing Crosby", 177)]
        E.filler.index = 0
        await rig.player.seek(rig.player.cur["duration"] - 13)
        await wait_for(lambda: rig.party.conductor.handed == dead.video_id, timeout=6, msg="dead filler handed")
        # a guest adds a song while the dead one is the hand-off
        await c.post("/api/add", json={"ref": await search_ref(c, a, "blue christmas")}, headers=a)
        await rig.player.seek(rig.player.cur["duration"] - 1)
        await wait_for(lambda: rig.player.cur["title"] != "Sleigh Ride", timeout=5, msg="song ends")
        # the guest's song replaces autoplay within seconds, not after it (or 7 of them) finish
        await wait_for(lambda: rig.player.cur["title"] == "Blue Christmas", timeout=12, msg="guest song plays")
        assert rig.party.conductor.handed is None
        # the dead song is dropped from the party playlist
        assert all(t.video_id != dead.video_id for t in E.filler.tracks)


async def test_autoplay_after_our_song_is_replaced_by_the_party_playlist(rig):
    from app.catalog import fake

    E = rig.party.engine
    async with httpx.AsyncClient(base_url=rig.url) as c:
        a = await join(c, "Ana")
        await c.post("/api/add", json={"ref": await search_ref(c, a, "sleigh ride")}, headers=a)
        await wait_for(lambda: rig.player.cur and rig.player.cur["title"] == "Sleigh Ride", msg="first plays")
        await wait_for(lambda: E.now_playing is not None, msg="server sees track")
        rig.party.conductor.host_paused = True  # nobody hands anything: the player falls into autoplay
        await rig.player.seek(rig.player.cur["duration"] - 1)
        await wait_for(lambda: rig.player.cur["title"].startswith("Autoplay"), timeout=5, msg="autoplay")
        E.filler.tracks = [fake.track_for("White Christmas", "Bing Crosby", 177)]
        rig.party.conductor.host_paused = False
        await wait_for(lambda: rig.player.cur["title"] == "White Christmas", timeout=10, msg="filler replaces autoplay")


async def test_two_guests_crossing_the_skip_line_together_skip_once(rig):
    async with httpx.AsyncClient(base_url=rig.url) as c:
        hs = [await join(c, n) for n in ("A", "B", "C")]
        for h, q in zip(hs, ("sleigh ride", "blue christmas", "white christmas")):
            await c.post("/api/add", json={"ref": await search_ref(c, h, q)}, headers=h)
        await wait_for(lambda: rig.player.cur and rig.player.cur["title"] == "Sleigh Ride", msg="first plays")
        await wait_for(lambda: rig.party.engine.now_playing is not None, msg="server sees track")
        vid = rig.party.engine.now_playing.track.video_id
        await c.post("/api/skip", json={"on": True, "video_id": vid}, headers=hs[0])
        r1, r2 = await asyncio.gather(
            c.post("/api/skip", json={"on": True, "video_id": vid}, headers=hs[1]),
            c.post("/api/skip", json={"on": True, "video_id": vid}, headers=hs[2]),
        )
        assert r1.json()["skipped"] or r2.json()["skipped"]
        await asyncio.sleep(1.5)
        assert rig.player.cur["title"] in ("Blue Christmas", "White Christmas")
        starts = [e for e in rig.player.log if e[1] == "start"]
        assert len(starts) == 2, starts  # Sleigh Ride, then exactly one skip
        # a late vote for a song that's already gone doesn't skip the new one
        r = await c.post("/api/skip", json={"on": True, "video_id": vid}, headers=hs[0])
        assert r.json()["skipped"] is False
        assert len([e for e in rig.player.log if e[1] == "start"]) == 2


async def test_vote_skip_that_hits_a_player_hiccup_is_retried(rig):
    async with httpx.AsyncClient(base_url=rig.url) as c:
        hs = [await join(c, n) for n in ("A", "B")]
        await c.post("/api/add", json={"ref": await search_ref(c, hs[0], "sleigh ride")}, headers=hs[0])
        await c.post("/api/add", json={"ref": await search_ref(c, hs[1], "blue christmas")}, headers=hs[1])
        await wait_for(lambda: rig.player.cur and rig.player.cur["title"] == "Sleigh Ride", msg="first plays")
        await wait_for(lambda: rig.party.engine.now_playing is not None, msg="server sees track")
        rig.player.fail_next_commands = 1
        await c.post("/api/skip", json={"on": True}, headers=hs[0])
        await c.post("/api/skip", json={"on": True}, headers=hs[1])
        # nobody has to tap again: the server keeps at it
        await wait_for(lambda: rig.player.cur["title"] == "Blue Christmas", timeout=12, msg="skip retried")


async def test_guest_song_the_player_silently_skips_is_retried_then_taken_out(rig):
    from app.catalog import fake

    E = rig.party.engine
    dead = fake.track_for("Santa Baby", "Eartha Kitt", 206)
    rig.player.silent_dead.add(dead.video_id)
    async with httpx.AsyncClient(base_url=rig.url) as c:
        a, b = await join(c, "Ana"), await join(c, "Ben")
        await c.post("/api/add", json={"ref": await search_ref(c, a, "sleigh ride")}, headers=a)
        await wait_for(lambda: rig.player.cur and rig.player.cur["title"] == "Sleigh Ride", msg="first plays")
        await c.post("/api/add", json={"ref": "yt:" + dead.video_id}, headers=b)
        await c.post("/api/add", json={"ref": await search_ref(c, a, "blue christmas")}, headers=a)
        await wait_for(lambda: E.now_playing is not None, msg="server sees track")
        await rig.player.seek(rig.player.cur["duration"] - 13)
        await wait_for(lambda: rig.party.conductor.handed == dead.video_id, timeout=6, msg="dead song handed")
        await rig.player.seek(rig.player.cur["duration"] - 1)
        await wait_for(lambda: rig.player.cur["title"] == "Blue Christmas", timeout=15, msg="next guest song plays")
        st = (await c.get("/api/state", headers=a)).json()
        assert all(q["video_id"] != dead.video_id for q in st["queue"])
        assert rig.party.conductor.handed is None


async def test_guest_sees_own_song_and_just_played_list(rig):
    """Phones: 'mine' on the playing song (for the 'your song is on' alert) and a short 'just played' list."""
    async with httpx.AsyncClient(base_url=rig.url) as c:
        a = await join(c, "Ana")
        b = await join(c, "Ben")
        await c.post("/api/add", json={"ref": await search_ref(c, a, "last christmas wham")}, headers=a)
        await c.post("/api/add", json={"ref": await search_ref(c, b, "feliz navidad")}, headers=b)
        await wait_for(lambda: rig.party.engine.now_playing and rig.party.engine.now_playing.track.title == "Last Christmas",
                       msg="first song plays")
        sa = (await c.get("/api/state", headers=a)).json()
        sb = (await c.get("/api/state", headers=b)).json()
        assert sa["now_playing"]["mine"] is True and sb["now_playing"]["mine"] is False
        assert "guest_id" not in sa["now_playing"]  # guest ids are credentials: never shown to others
        await rig.player.seek(rig.player.cur["duration"] - 3)
        await wait_for(lambda: rig.party.engine.now_playing.track.title == "Feliz Navidad", timeout=12, msg="second plays")
        st = (await c.get("/api/state", headers=b)).json()
        assert st["recent"][0]["title"] == "Last Christmas" and st["recent"][0]["added_by"] == "Ana"
        assert all("guest_id" not in r for r in st["recent"])
        assert len(st["recent"]) <= 10


async def test_reactions_reach_the_tv_and_are_rate_limited(rig):
    import json as _json

    import websockets

    async with httpx.AsyncClient(base_url=rig.url) as c:
        a = await join(c, "Ana")
        tv_url = rig.url.replace("http", "ws") + "/ws?role=tv"
        async with websockets.connect(tv_url) as tv:
            r = await c.post("/api/react", json={"emoji": "🔥"}, headers=a)
            assert r.status_code == 200
            got = None
            for _ in range(20):
                m = _json.loads(await asyncio.wait_for(tv.recv(), 3))
                if m.get("type") == "reaction":
                    got = m
                    break
            assert got and got["emoji"] == "🔥" and got["by"] == "Ana"
        assert (await c.post("/api/react", json={"emoji": "<script>"}, headers=a)).status_code == 422
        codes = [(await c.post("/api/react", json={"emoji": "🎉"}, headers=a)).status_code for _ in range(40)]
        assert 429 in codes


async def test_tv_reports_status_to_host_and_host_can_resync(rig):
    import json as _json

    import websockets

    async with httpx.AsyncClient(base_url=rig.url) as c:
        tok = (await c.post("/api/host/login", json={"pin": "mistletoe"})).json()["token"]
        H = {"Authorization": f"Bearer {tok}"}
        tv_url = rig.url.replace("http", "ws") + "/ws?role=tv"
        async with websockets.connect(tv_url) as tv:
            await tv.send(_json.dumps({"type": "tv_status", "video_id": "abc", "video": "no_video", "lyrics": "synced"}))
            await wait_for(lambda: any(cl.status for cl in rig.party.hub.clients if cl.role == "tv"), msg="status stored")
            host_view = rig.party.render(next(cl for cl in rig.party.hub.clients if cl.role == "tv"))
            assert "tv_status" not in host_view  # host only
            from app.hub import Client
            hv = rig.party.render(Client(ws=None, role="host"))  # type: ignore[arg-type]
            assert hv["tv_status"][0]["video"] == "no_video" and hv["tv_status"][0]["video_id"] == "abc"
            r = await c.post("/api/host/tv", json={"action": "resync"}, headers=H)
            assert r.status_code == 200
            got = None
            for _ in range(20):
                m = _json.loads(await asyncio.wait_for(tv.recv(), 3))
                if m.get("type") == "resync":
                    got = m
                    break
            assert got
        assert (await c.post("/api/host/tv", json={"action": "resync"})).status_code == 401
