import ipaddress
import json
import socket
from types import SimpleNamespace

import pytest
from jukebox_desktop import net
from jukebox_desktop.net import Address, LocalOnly
from jukebox_desktop.store import PORT, Store

HOME = Address("Wi-Fi", "192.168.1.20", ipaddress.IPv4Network("192.168.1.0/24"))


async def ask(client, host="192.168.1.20:8420", origin=None, path="/", kind="http", here=HOME):
    """What the guard does with a request: ("in", None), or (status, headers)."""
    seen, sent = [], []

    async def inner(scope, receive, send):
        seen.append(scope["path"])

    async def receive():
        return {"type": f"{kind}.connect"}

    async def send(m):
        sent.append(m)

    headers = [(b"host", host.encode())] + ([(b"origin", origin.encode())] if origin else [])
    await LocalOnly(inner, 8420, lambda: here)(
        {"type": kind, "path": path, "headers": headers, "client": (client, 5000)}, receive, send)
    if seen:
        assert not sent
        return "in", None
    if kind == "websocket":
        return sent[0]["code"], None
    return sent[0]["status"], dict(sent[0]["headers"])


@pytest.mark.parametrize("kind,no", [("http", 403), ("websocket", 1008)])
async def test_only_the_party_network_gets_in(kind, no):
    assert (await ask("192.168.1.77", kind=kind))[0] == "in"
    assert (await ask("127.0.0.1", host="localhost:8420", kind=kind))[0] == "in"
    for outsider in ("203.0.113.9", "192.168.2.5", "10.0.0.4", "100.64.0.3", "2001:db8::5"):
        assert (await ask(outsider, kind=kind))[0] == no, outsider


@pytest.mark.parametrize("kind,no", [("http", 403), ("websocket", 1008)])
async def test_a_website_cannot_pose_as_us(kind, no):
    assert (await ask("192.168.1.77", host="evil.example", kind=kind))[0] == no  # DNS rebinding
    assert (await ask("192.168.1.77", origin="https://evil.example", kind=kind))[0] == no
    assert (await ask("192.168.1.77", origin="null", kind=kind))[0] == no
    assert (await ask("192.168.1.77", origin="http://192.168.1.20:8420", kind=kind))[0] == "in"
    assert (await ask("192.168.1.77", host="", kind=kind))[0] == no
    assert (await ask("192.168.1.77", host="[bad", kind=kind))[0] == no


async def test_without_a_network_only_this_pc_gets_in():
    assert (await ask("127.0.0.1", host="localhost:8420", here=None))[0] == "in"
    assert (await ask("192.168.1.77", here=None))[0] == 403


async def test_the_tv_always_gets_a_name_youtube_accepts():
    status, headers = await ask("127.0.0.1", host="127.0.0.1:8420", path="/tv")
    assert (status, headers[b"location"]) == (307, b"http://localhost:8420/tv")
    assert (await ask("127.0.0.1", host="localhost:8420", path="/tv"))[0] == "in"
    assert (await ask("192.168.1.30", path="/tv"))[0] == "in"  # a TV with its own browser


def test_adapters_guests_cannot_be_on_are_skipped(monkeypatch):
    def a(ip, mask="255.255.255.0"):
        return [SimpleNamespace(family=socket.AF_INET, address=ip, netmask=mask)]

    found = {"Wi-Fi": a("192.168.1.20"), "PrivadoVPN (OpenVPN)": a("10.8.0.2"), "vEthernet (WSL)": a("172.20.0.1"),
             "Ethernet": a("192.168.9.9"), "Loopback Pseudo-Interface 1": a("127.0.0.1"), "Ethernet 2": a("169.254.1.1"),
             "Ethernet 3": a("8.9.10.11"), "Local Area Connection* 2": a("192.168.137.1")}
    monkeypatch.setattr(net.psutil, "net_if_addrs", lambda: found)
    monkeypatch.setattr(net.psutil, "net_if_stats", lambda: {n: SimpleNamespace(isup=n != "Ethernet") for n in found})
    assert [x.name for x in net.addresses()] == ["Wi-Fi", "Local Area Connection* 2"]


def test_the_hosts_choice_comes_first_then_the_way_to_the_internet():
    lan = Address("Ethernet", "10.0.0.5", ipaddress.IPv4Network("10.0.0.0/24"))
    assert net.pick([HOME, lan], route="10.0.0.5") == lan
    assert net.pick([lan, HOME], chosen="Wi-Fi", route="10.0.0.5") == HOME
    assert net.pick([lan, HOME], chosen="gone") == HOME
    assert net.pick([]) is None


def test_a_taken_port_moves_on_to_the_next():
    with net.bind(18420) as a, net.bind(18420) as b:
        assert b.getsockname()[1] != a.getsockname()[1] >= 18420


def test_settings_are_made_once_and_kept(tmp_path):
    s = Store(tmp_path / "x" / "settings.json")
    s.set(port=9000)
    again = Store(s.path)
    assert again.data == s.data and again["port"] == 9000
    other = Store(tmp_path / "other.json")
    assert other["agent_token"] != s["agent_token"] and len(s["pin"]) == 6 and s["pin"].isdigit()


@pytest.mark.parametrize("damage", ['{"pin": "12', "", "[]", "null", '{"port": "8420", "pin": "", "agent_token": 5}', '{"port": 80}'])
def test_damaged_settings_never_stop_the_party(tmp_path, damage):
    f = tmp_path / "settings.json"
    f.write_text(damage)
    s = Store(f)
    assert s["port"] == PORT and s["pin"] and len(s["agent_token"]) > 30
    assert json.loads(f.read_text()) == s.data
