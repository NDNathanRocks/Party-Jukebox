"""Regression tests for what goes wrong on a real party night: everyone behind one IP address, restarts with
phones already connected, stalled phones, and people poking at the API."""
from __future__ import annotations

import asyncio
import json
import time

import httpx
import pytest
import websockets
from rig import host_headers, join, search_ref, wait_for


def ws_url(rig, **q):
    return str(httpx.URL(rig.url.replace("http", "ws") + "/ws", params=q))


async def next_state(ws, pred, timeout=5):
    async with asyncio.timeout(timeout):
        while True:
            m = json.loads(await ws.recv())
            if m["type"] == "state" and pred(m["state"]):
                return m["state"]


async def test_a_full_house_on_one_wifi_can_join_connect_and_add(rig):
    """25 guests share the home's one public address. None of them may be told to slow down."""
    async with httpx.AsyncClient(base_url=rig.url, timeout=20) as c:
        guests = [await join(c, f"Guest {i}") for i in range(25)]
        socks = await asyncio.gather(*(websockets.connect(ws_url(rig, role="guest")) for _ in guests),
                                     websockets.connect(ws_url(rig, role="tv")))
        assert len(socks) == 26
        codes = [(await c.post("/api/add", json={"ref": "yt:nosuchvideo"}, headers=g)).status_code for g in guests]
        assert 429 not in codes
        codes = [(await c.get("/api/search", params={"q": "queen"}, headers=g)).status_code for g in guests]
        assert set(codes) == {200}
        await asyncio.gather(*(s.close() for s in socks))


async def test_restart_with_phones_back_before_the_agent_keeps_the_queue(rig):
    async with httpx.AsyncClient(base_url=rig.url) as c:
        a, b = await join(c, "Ana"), await join(c, "Ben")
        for g, q in ((a, "dancing queen"), (a, "september"), (b, "toxic")):
            assert (await c.post("/api/add", json={"ref": await search_ref(c, g, q)}, headers=g)).json()["ok"]
        # in the agent's file, not just on its way there: the agent is stopped next
        await wait_for(lambda: all(t in json.dumps(rig.agent.load_snapshot() or {})
                                   for t in ("Dancing Queen", "September", "Toxic")), msg="backed up")
    await rig.stop_agent()
    await wait_for(lambda: not rig.party.link.connected, msg="agent gone")
    await rig.stop_server()
    await rig.start_server()
    async with httpx.AsyncClient(base_url=rig.url) as c:
        # Ana's phone is quicker than the agent: it asks for its old identity back, and adds a song
        r = await c.post("/api/join", json={"name": "Ana", "guest_id": a["X-Guest-Id"]})
        assert r.json()["guest_id"] == a["X-Guest-Id"]
        assert (await c.post("/api/add", json={"ref": await search_ref(c, a, "africa")}, headers=a)).json()["ok"]
        await rig.start_agent()
        await wait_for(lambda: rig.party.conductor.ready, msg="agent back")
        st = (await c.get("/api/state", headers=a)).json()
        titles = {q["title"] for q in st["queue"]} | {(st["now_playing"] or {}).get("title")}
        assert {"Dancing Queen", "September", "Toxic", "Africa"} <= titles
        mine = {q["title"] for q in st["queue"] if q["mine"]}
        assert "September" in mine and "Toxic" not in mine
        assert (await c.get("/api/state", headers=b)).json()["me"]["name"] == "Ben"


async def test_a_song_added_just_before_a_restart_is_kept(rig):
    """The guest was told "Added". Backups used to run every 3 seconds, so a restart could still forget the song."""
    async with httpx.AsyncClient(base_url=rig.url) as c:
        a = await join(c, "Ana")
        await c.post("/api/add", json={"ref": await search_ref(c, a, "dancing queen")}, headers=a)
        await wait_for(lambda: rig.player.cur is not None, msg="playing")
        await wait_for(lambda: rig.party.last_snapshot_version == rig.party.engine.version, msg="backed up")
        assert (await c.post("/api/add", json={"ref": await search_ref(c, a, "toxic")}, headers=a)).json()["ok"]
        await asyncio.sleep(0.6)
    await rig.stop_server()
    await rig.start_server()
    await wait_for(lambda: rig.party.conductor.ready, timeout=20, msg="agent back")
    assert "Toxic" in {q.track.title for q in rig.party.engine._all_pending()}


async def test_an_old_partys_backup_does_not_leak_into_a_running_one(rig):
    snap = rig.party.engine.snapshot()
    async with httpx.AsyncClient(base_url=rig.url) as c:
        a = await join(c, "Ana")
        await c.post("/api/add", json={"ref": await search_ref(c, a, "toxic")}, headers=a)
        snap = rig.party.engine.snapshot()
        await rig.stop_agent()
        await wait_for(lambda: not rig.party.link.connected, msg="agent gone")
        await rig.stop_server()
        await rig.start_server()
        snap["taken_at"] = time.time() - 3 * 24 * 3600
        snap["queue"] = [{"id": "old", "guest_id": "x", "added_at": 1.0,
                          "track": {"video_id": "oldsong0001", "title": "Last Week", "artist": "Z", "duration": 200}}]
        (rig.tmp / "agent-state" / "snapshot.json").write_text(json.dumps(snap), encoding="utf-8")
        await join(c, "New guest")
        await rig.start_agent()
        await wait_for(lambda: rig.party.conductor.ready, msg="agent back")
        await asyncio.sleep(0.3)
        st = (await c.get("/api/state")).json()
        assert "Last Week" not in {q["title"] for q in st["queue"]} | {(st["now_playing"] or {}).get("title")}


async def test_stalled_phone_does_not_hold_up_everyone_else():
    from app.hub import Client, Hub

    class Sock:
        def __init__(self, stuck=False):
            self.stuck, self.got = stuck, []

        async def send_text(self, t):
            if self.stuck:
                await asyncio.sleep(60)
            self.got.append(json.loads(t))

        async def close(self, code=1000):
            pass

    n = {"v": 0}
    hub = Hub(lambda c: {"v": n["v"]})
    hub.start()
    dead, ok = Client(Sock(stuck=True), "guest"), Client(Sock(), "tv")
    hub.add(dead)
    hub.add(ok)
    t0 = time.monotonic()
    for i in range(1, 4):
        n["v"] = i
        hub.notify()
        await hub.send({"type": "event", "n": i})
        await asyncio.sleep(0.2)
    assert time.monotonic() - t0 < 1.5
    assert [m["state"]["v"] for m in ok.ws.got if m["type"] == "state"][-1] == 3
    assert [m["n"] for m in ok.ws.got if m["type"] == "event"] == [1, 2, 3]


async def test_twice_missed_song_does_not_block_the_agents_socket(rig):
    """Finding another upload asks the agent, whose answers arrive on the socket that reported the miss."""
    from app.catalog.fake import BY_ID, FakeCatalog, vid_for

    rig.agent.catalog = FakeCatalog()
    vid = vid_for("Toxic", "Britney Spears")
    con = rig.party.conductor
    async with httpx.AsyncClient(base_url=rig.url) as c:
        a = await join(c, "Ana")
        await c.post("/api/add", json={"ref": await search_ref(c, a, "wannabe")}, headers=a)
        await wait_for(lambda: rig.party.engine.now_playing, msg="playing")
        await c.post("/api/add", json={"ref": f"yt:{vid}"}, headers=a)
    con.misses[vid] = 1
    rig.party.engine.take_next()
    con.handed, con.handed_track = vid, BY_ID[vid]
    await rig.agent.emit({"type": "track", "video_id": "somethingel", "title": "Other", "artist": "X", "duration": 200})
    await wait_for(lambda: con.handed is None, msg="miss noticed")
    t0 = time.monotonic()
    assert (await rig.party.link.command("volume", volume=50))["ok"]
    assert time.monotonic() - t0 < 1, "the receive loop must stay free to read the agent's replies"


async def test_a_song_that_plays_is_forgiven_earlier_misses(rig):
    from app.catalog.fake import vid_for

    vid = vid_for("Toxic", "Britney Spears")
    rig.party.conductor.misses[vid] = 1
    async with httpx.AsyncClient(base_url=rig.url) as c:
        a = await join(c, "Ana")
        await c.post("/api/add", json={"ref": f"yt:{vid}"}, headers=a)
        await wait_for(lambda: (rig.player.cur or {}).get("video_id") == vid, msg="plays")
        await wait_for(lambda: vid not in rig.party.conductor.misses, msg="forgiven")


async def test_guests_cannot_choose_what_video_the_tv_plays(rig):
    async with httpx.AsyncClient(base_url=rig.url) as c:
        a = await join(c, "Prankster")
        ref = await search_ref(c, a, "toxic")
        await c.post("/api/add", json={"ref": ref, "video_hint": "dQw4w9WgXcQ"}, headers=a)
        await wait_for(lambda: rig.party.engine.now_playing, msg="playing")
        assert rig.party.resolver.video_hints.get(ref[3:]) is None
        assert "dQw4w9WgXcQ" not in json.dumps(rig.party.conductor.media_cache)


async def test_nobody_can_act_as_the_host_guest(rig):
    async with httpx.AsyncClient(base_url=rig.url) as c:
        H = await host_headers(c)
        a = await join(c, "Ana")
        ref = await search_ref(c, a, "toxic")
        assert (await c.post("/api/host/add", json={"ref": ref}, headers=H)).json()["ok"]
        assert (await c.post("/api/add", json={"ref": "yt:nosuchvideo"}, headers={"X-Guest-Id": "host"})).status_code == 401
        r = await c.post("/api/join", json={"name": "Evil", "guest_id": "host"})
        assert r.json()["guest_id"] != "host"
        assert rig.party.engine.guests["host"].name == "Host"


async def test_host_socket_logs_in_by_message_and_a_bad_login_is_refused(rig):
    async with httpx.AsyncClient(base_url=rig.url) as c:
        tok = (await host_headers(c))["Authorization"].split()[1]
    async with websockets.connect(ws_url(rig, role="host")) as ws:
        await ws.send(json.dumps({"type": "auth", "token": tok}))
        st = await next_state(ws, lambda s: True)
        assert "rules_full" in st
    async with websockets.connect(ws_url(rig, role="host")) as ws:
        await ws.send(json.dumps({"type": "auth", "token": "host.99999999999.bad"}))
        with pytest.raises(websockets.ConnectionClosed) as e:
            await asyncio.wait_for(ws.recv(), 3)
        assert e.value.rcvd.code == 4401


async def test_guest_socket_logs_in_by_message(rig):
    async with httpx.AsyncClient(base_url=rig.url) as c:
        a = await join(c, "Ana")
    async with websockets.connect(ws_url(rig, role="guest")) as ws:
        await ws.send(json.dumps({"type": "auth", "guest_id": a["X-Guest-Id"]}))
        st = await next_state(ws, lambda s: s.get("me"))
        assert st["me"]["name"] == "Ana"


async def test_wrong_pins_are_capped_even_from_changing_addresses(rig):
    async with httpx.AsyncClient(base_url=rig.url) as c:
        codes = []
        for i in range(60):
            r = await c.post("/api/host/login", json={"pin": f"{i:04d}"},
                             headers={"X-Forwarded-For": f"9.9.9.{i}", "CF-Connecting-IP": f"8.8.8.{i}"})
            codes.append(r.status_code)
        assert codes.count(429) >= 20


async def test_security_headers_and_body_limit(rig):
    async with httpx.AsyncClient(base_url=rig.url) as c:
        r = await c.get("/api/state")
        assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
        assert r.headers["x-content-type-options"] == "nosniff"
        assert r.headers["referrer-policy"] == "strict-origin-when-cross-origin"  # YouTube embeds need the origin
        r = await c.post("/api/join", content=b'{"name":"' + b"x" * 200_000 + b'"}', headers={"Content-Type": "application/json"})
        assert r.status_code == 413


async def test_bad_rule_values_get_a_message_not_a_crash(rig):
    async with httpx.AsyncClient(base_url=rig.url) as c:
        H = await host_headers(c)
        for v in ("abc", None, [1]):
            r = await c.post("/api/host/rules", json={"patch": {"max_waiting_per_guest": v}}, headers=H)
            assert r.status_code == 422, v
        assert rig.party.engine.rules.max_waiting_per_guest == 5


async def test_playlist_picks_are_matched_together(rig):
    """Five picks at a second each must not take five seconds: phones give up waiting."""
    real = rig.party.resolver.resolve_ref

    async def slow(ref):
        await asyncio.sleep(1)
        return await real(ref)

    rig.party.resolver.resolve_ref = slow
    from app.catalog.fake import TRACKS

    async with httpx.AsyncClient(base_url=rig.url, timeout=20) as c:
        a = await join(c, "Ana")
        refs = [f"yt:{t.video_id}" for t in TRACKS[:5]]
        t0 = time.monotonic()
        r = await c.post("/api/add_many", json={"refs": refs}, headers=a)
        assert time.monotonic() - t0 < 3
        assert [x["ref"] for x in r.json()["results"]] == refs and all(x["ok"] for x in r.json()["results"])


async def test_filler_matching_stops_when_another_playlist_takes_over(rig):
    from app.engine import Filler
    from app.models import Track

    con = rig.party.conductor
    await con.set_filler("https://open.spotify.com/playlist/37i9dQZF1DX0Yxoavh5qJV")
    rig.party.engine.filler = Filler(name="Host's own", source_url="x", tracks=[Track("mine0000001", "Mine", "Me", 200)])
    await asyncio.sleep(1.2)
    assert [t.title for t in rig.party.engine.filler.tracks] == ["Mine"]


async def test_replaced_agent_socket_does_not_clear_the_new_hand_off(rig):
    from rig import TOKEN

    def agent():
        return websockets.connect(rig.url.replace("http", "ws") + "/ws/agent",
                                  additional_headers={"Authorization": f"Bearer {TOKEN}"})

    async with agent() as old, agent() as new:
        await old.send(json.dumps({"type": "hello", "player": "mock", "player_connected": False}))
        await wait_for(lambda: rig.party.link.agent_info.get("agent_version") is None, msg="old agent attached")
        # another agent replaces it (the rig's own stands by)
        await new.send(json.dumps({"type": "hello", "agent_version": "new", "player": "mock", "player_connected": False}))
        await wait_for(lambda: rig.party.link.agent_info.get("agent_version"), timeout=10, msg="replaced")
        rig.party.conductor.handed = "abc"
        await old.wait_closed()
        await asyncio.sleep(0.3)
        assert rig.party.conductor.handed == "abc"
        rig.party.conductor.handed = None


async def test_long_outage_plays_the_queue_in_order_and_nothing_twice(rig):
    async with httpx.AsyncClient(base_url=rig.url) as c:
        a, b = await join(c, "Ana"), await join(c, "Ben")
        for g, q in ((a, "wannabe"), (b, "toxic"), (a, "africa"), (b, "valerie")):
            await c.post("/api/add", json={"ref": await search_ref(c, g, q)}, headers=g)
        await wait_for(lambda: (rig.player.cur or {}).get("title") == "Wannabe", msg="first plays")
        await wait_for(lambda: [h["title"] for h in rig.agent.hints] == ["Toxic", "Africa", "Valerie"], msg="hints")
    await rig.stop_server()
    await wait_for(lambda: not rig.agent.server_connected, msg="agent notices")
    for title in ("Toxic", "Africa"):
        await rig.player.seek(rig.player.cur["duration"] - 3)
        await wait_for(lambda t=title: rig.player.cur["title"] == t, msg=f"{title} plays on its own")
    await rig.start_server()
    await wait_for(lambda: rig.party.conductor.ready and rig.party.engine.now_playing, timeout=20, msg="back")
    async with httpx.AsyncClient(base_url=rig.url) as c:
        await wait_for(lambda: rig.party.engine.now_playing.track.title == "Africa", msg="caught up")
        st = (await c.get("/api/state", headers=a)).json()
        assert st["now_playing"]["added_by"] == "Ana"
        assert [q["title"] for q in st["queue"]] == ["Valerie"]
    assert not any(e[2].startswith("auto") for e in rig.player.log)


def test_agent_never_sends_its_token_unencrypted_to_another_machine():
    from jukebox_agent.__main__ import safe_to_send_token as ok

    assert ok("https://party.example.com") and ok("http://127.0.0.1:8000") and ok("http://localhost:8000")
    assert not ok("http://party.example.com") and not ok("http://192.168.1.5:8000") and not ok("party.example.com")


def test_missing_secrets_never_fall_back_to_known_values(monkeypatch):
    from app.config import Settings

    monkeypatch.delenv("HOST_PIN", raising=False)
    monkeypatch.delenv("AGENT_TOKEN", raising=False)
    a, b = Settings(), Settings()
    assert len(a.host_pin) > 20 and a.host_pin != b.host_pin
    assert len(a.agent_token) > 20 and a.agent_token != b.agent_token


def test_caller_address_cannot_be_faked():
    from starlette.requests import HTTPConnection

    from app.web import client_ip

    c = HTTPConnection({"type": "http", "client": ("10.0.0.1", 1), "headers": [
        (b"x-forwarded-for", b"6.6.6.6, 1.2.3.4"), (b"cf-connecting-ip", b"1.2.3.4")]})
    assert client_ip(c, on_render=True) == "1.2.3.4"
    assert client_ip(c, on_render=False) == "10.0.0.1"


def test_one_home_counts_as_one_address():
    from app.web import _network

    assert _network("2001:db8:1:2:aaaa::1") == _network("2001:db8:1:2:bbbb::9") != _network("2001:db8:1:3::1")
    assert _network("::ffff:1.2.3.4") == "1.2.3.4" != _network("::ffff:1.2.3.5")
