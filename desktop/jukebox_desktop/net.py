"""Which network the party is on, and keeping everyone who isn't on it out."""
from __future__ import annotations

import ipaddress
import re
import socket
import sys
from collections.abc import Callable
from typing import NamedTuple
from urllib.parse import urlsplit

import psutil

# Adapters guests can't be on. (Windows' own hotspot, "Local Area Connection* 2", is fine: guests can join that.)
VIRTUAL = re.compile(r"vpn|\btap\b|\btun\b|wireguard|nordlynx|vethernet|\bwsl\b|hyper-v|virtualbox|vmware|tailscale|"
                     r"zerotier|hamachi|docker|bluetooth|loopback", re.I)
LOOPBACK_NAMES = {"localhost", "127.0.0.1"}
AWAY = b"This jukebox only works on the host's Wi-Fi. Join it, then scan the code again."


class Address(NamedTuple):
    name: str  # of the adapter, as Windows shows it
    ip: str
    network: ipaddress.IPv4Network


def addresses() -> list[Address]:
    up = {name for name, s in psutil.net_if_stats().items() if s.isup}
    out = []
    for name, entries in psutil.net_if_addrs().items():
        if name not in up or VIRTUAL.search(name):
            continue
        for e in entries:
            if e.family != socket.AF_INET or not e.netmask:
                continue
            ip = ipaddress.IPv4Address(e.address)
            if ip.is_private and not ip.is_loopback and not ip.is_link_local:
                out.append(Address(name, e.address, ipaddress.IPv4Network(f"{e.address}/{e.netmask}", strict=False)))
    return out


def route_ip() -> str | None:
    """This PC's address on the way to the internet. Nothing is sent: UDP only looks up the route."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("8.8.8.8", 53))
            return s.getsockname()[0]
        except OSError:
            return None


def pick(found: list[Address], chosen: str = "", route: str | None = None) -> Address | None:
    """The host's choice, then the one that leads to the internet, then Wi-Fi, then anything."""
    return min(found, default=None, key=lambda a: (a.name != chosen, a.ip != route, "wi-fi" not in a.name.lower()))


def bind(port: int) -> socket.socket:
    """Take the port, or the next free one. IPv4 only: home routers don't hide IPv6 addresses from the internet."""
    for p in (*range(port, min(port + 20, 65536)), 0):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        if sys.platform == "win32":  # or another program could take the same port and answer for us
            s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            s.bind(("0.0.0.0", p))  # noqa: S104 - guests' phones have to get in; LocalOnly keeps everyone else out
            return s
        except OSError:
            s.close()
    raise OSError("no free port")


class LocalOnly:
    """Only this PC and the network the party is on get an answer: not the internet through a forwarded port, not
    another network this PC happens to be on, and not a website in a guest's browser posing as us."""

    def __init__(self, app, port: int, here: Callable[[], Address | None]):
        self.app, self.port, self.here = app, port, here

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        headers = dict(scope["headers"])
        host = _hostname("//" + headers.get(b"host", b"").decode("latin-1"))
        if not self._welcome(scope.get("client"), host, headers.get(b"origin")):
            return await self._refuse(scope, receive, send)
        if scope["type"] == "http" and scope["path"].rstrip("/") == "/tv" and host == "127.0.0.1":
            # YouTube won't play many official videos on a page whose address is a number
            return await _reply(send, 307, b"", [(b"location", f"http://localhost:{self.port}/tv".encode())])
        await self.app(scope, receive, send)

    def _welcome(self, client, host: str | None, origin: bytes | None) -> bool:
        here = self.here()
        try:
            ip = ipaddress.ip_address(client[0])
        except (TypeError, ValueError):
            return False
        if not (ip.is_loopback or (here and ip in here.network)):
            return False
        ours = LOOPBACK_NAMES | ({here.ip} if here else set())
        return host in ours and (origin is None or _hostname(origin.decode("latin-1")) in ours)

    async def _refuse(self, scope, receive, send):
        if scope["type"] == "websocket":
            await receive()
            return await send({"type": "websocket.close", "code": 1008})
        await _reply(send, 403, AWAY, [(b"content-type", b"text/plain; charset=utf-8")])


def _hostname(url: str) -> str | None:
    try:
        return urlsplit(url).hostname
    except ValueError:
        return None


async def _reply(send, status: int, body: bytes, headers: list[tuple[bytes, bytes]]) -> None:
    await send({"type": "http.response.start", "status": status,
                "headers": [*headers, (b"content-length", str(len(body)).encode()), (b"cache-control", b"no-store")]})
    await send({"type": "http.response.body", "body": body})
