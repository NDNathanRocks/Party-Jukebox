import asyncio
import json
import re
from pathlib import Path

import httpx
import pytest
from jukebox_desktop import VERSION, net, pear
from jukebox_desktop import app as desktop_app
from jukebox_desktop.app import Desktop
from jukebox_desktop.store import Store
from rig import wait_for

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
async def desk(tmp_path):
    store = Store(tmp_path / "settings.json")
    store.set(port=18500)
    opened = []
    d = Desktop(store, tmp_path / "nostatic", player="mock", catalog="fake", open_url=opened.append)
    d.opened = opened
    running = asyncio.create_task(d.run())
    await wait_for(d.started.is_set, msg="started")
    await wait_for(lambda: d.api.state.party.conductor.ready, msg="agent and player ready")
    yield d
    d.stop()
    await asyncio.wait_for(running, 15)


def client(d, **headers):
    return httpx.AsyncClient(base_url=d.local_url, headers=headers, timeout=10)


async def test_a_guest_joins_adds_a_song_and_it_plays(desk):
    async with client(desk) as c:
        assert (await c.get("/healthz")).json()["player"] is True
        me = (await c.post("/api/join", json={"name": "Ana"})).json()
        h = {"X-Guest-Id": me["guest_id"]}
        song = (await c.get("/api/search", params={"q": "september"}, headers=h)).json()["results"][0]
        assert (await c.post("/api/add", json={"ref": song["ref"]}, headers=h)).json()["ok"]
    await wait_for(lambda: desk.state()["playing"], msg="playing")
    assert desk.state()["guests"] == 1
    # ...and the party is on disk, for the next start
    snap = desk.store.path.parent / "agent" / "snapshot.json"
    await wait_for(lambda: snap.exists() and "Ana" in snap.read_text(encoding="utf-8"), msg="backup")


async def test_the_window_api_is_for_the_window_only(desk):
    async with client(desk) as c:
        assert (await c.get("/api/desktop/state")).status_code == 404
        assert (await c.get("/api/desktop/state", headers={"X-Desktop-Key": "é".encode()})).status_code == 404
        r = await c.get("/api/desktop/state", headers={"X-Desktop-Key": desk.key})
        assert r.json()["pin"] == desk.store["pin"]
        for path in ("/api/config", "/api/state", "/healthz"):
            assert desk.store["pin"] not in (await c.get(path)).text


async def test_a_new_pin_signs_hosts_out(desk):
    async with client(desk, **{"X-Desktop-Key": desk.key}) as c:
        token = (await c.post("/api/host/login", json={"pin": desk.store["pin"]})).json()["token"]
        assert desk.api.state.party.check_host_token(token)
        assert (await c.post("/api/desktop/do", json={"action": "pin", "value": "12"})).json()["problem"]
        assert (await c.post("/api/desktop/do", json={"action": "pin", "value": "disco"})).json()["pin"] == "disco"
        assert not desk.api.state.party.check_host_token(token)
        assert (await c.post("/api/host/login", json={"pin": "disco"})).status_code == 200
        assert (await c.post("/api/desktop/do", json={"action": "nonsense"})).status_code == 400
        await c.post("/api/desktop/do", json={"action": "tv"})
    assert desk.opened == ["http://localhost:18500/tv"]  # a name, not a number: YouTube won't play many videos otherwise


async def test_the_agent_comes_back(desk):
    first = desk.agent
    first.stop()
    await wait_for(lambda: desk.agent is not first and desk.api.state.party.conductor.ready, msg="a new agent")


async def test_another_wifi_reaches_the_tv(desk, monkeypatch):
    import ipaddress

    party = desk.api.state.party
    there = net.Address("Wi-Fi", "10.9.8.7", ipaddress.IPv4Network("10.9.8.0/24"))
    monkeypatch.setattr(desktop_app.net, "addresses", lambda: [there])
    await desk._look_at_network()
    tv = desktop_app_client("tv")
    assert party.render(tv)["join_url"] == "http://10.9.8.7:18500" == desk.state()["join_url"]
    monkeypatch.setattr(desktop_app.net, "addresses", list)
    await desk._look_at_network()
    assert desk.state()["join_url"] is None


async def test_an_internet_outage_does_not_move_the_party(desk, monkeypatch):
    import ipaddress

    wifi = net.Address("Wi-Fi", "10.0.1.2", ipaddress.IPv4Network("10.0.1.0/24"))
    cable = net.Address("Ethernet", "10.0.2.2", ipaddress.IPv4Network("10.0.2.0/24"))
    monkeypatch.setattr(desktop_app.net, "addresses", lambda: [wifi, cable])
    for route in ("10.0.2.2", None, "10.99.0.1"):  # normal, no internet, a VPN
        monkeypatch.setattr(desktop_app.net, "route_ip", lambda r=route: r)
        await desk._look_at_network()
        assert desk.here == cable


async def test_the_hosts_own_music_is_left_alone_until_they_connect(tmp_path, monkeypatch):
    step, made = ["connect"], []
    monkeypatch.setattr(pear, "launch", lambda e: None)
    monkeypatch.setattr(pear, "other_agent", lambda: False)
    monkeypatch.setattr(Desktop, "_pear_step", lambda self: step[0])
    monkeypatch.setattr(desktop_app, "LOOK_EVERY", 0.2)
    store = Store(tmp_path / "s.json")
    store.set(port=18700)
    d = Desktop(store, tmp_path, catalog="fake")

    def player():
        from jukebox_agent.players.mock import MockPlayer

        made.append(1)
        return MockPlayer(speed=1.0, seed=1)

    monkeypatch.setattr(d, "_new_player", player)
    running = asyncio.create_task(d.run())
    await d.started.wait()
    await asyncio.sleep(1)
    assert not made
    step[0] = "allow"
    await wait_for(lambda: made, msg="the agent starts")
    d.stop()
    await asyncio.wait_for(running, 15)
    assert len(made) == 1


def desktop_app_client(role):
    from app.hub import Client

    return Client(ws=None, role=role)


async def test_connecting_pear_step_by_step(tmp_path, monkeypatch):
    """Everything but Pear itself: closed before its settings are touched, and opened again whatever happens."""
    did = []
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({"plugins": {}}))
    exe = tmp_path / "YouTube Music.exe"
    procs = ["pear"]
    monkeypatch.setattr(pear, "config_path", lambda: cfg)
    monkeypatch.setattr(pear, "find", lambda saved="": exe)
    monkeypatch.setattr(pear, "running", lambda: procs)
    monkeypatch.setattr(pear, "close", lambda p: did.append(("close", pear.read_api(cfg).ready)))
    monkeypatch.setattr(pear, "launch", lambda e: did.append(("open", pear.read_api(cfg).ready)))
    d = Desktop(Store(tmp_path / "s.json"), tmp_path)
    assert d._pear_step() == "connect"
    await d._connect_pear()
    assert did == [("close", False), ("open", True)] and d._pear_step() == "allow"
    procs.clear()
    assert d._pear_step() == "closed"

    cfg.write_text("{")  # settings we can't read: Pear isn't closed for nothing
    did.clear()
    with pytest.raises(pear.PearError):
        await d._connect_pear()
    assert did == [] and d._pear_step() == "by_hand"


def test_one_version_everywhere():
    web = json.loads((ROOT / "web" / "package.json").read_text())["version"]
    agent = re.search(r'^VERSION = "(.+)"', (ROOT / "agent/jukebox_agent/agent.py").read_text(encoding="utf-8"), re.M)[1]
    assert web == agent == VERSION
