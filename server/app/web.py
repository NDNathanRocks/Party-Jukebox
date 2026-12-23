"""HTTP hardening: response headers, a request size cap, the caller's address and log redaction."""
from __future__ import annotations

import ipaddress
import logging
import re

from starlette.requests import HTTPConnection

MAX_BODY = 64 * 1024

# The TV embeds YouTube's player; album art comes from Google's image hosts. Everything else is ours.
CSP = "; ".join([
    "default-src 'self'",
    "script-src 'self' https://www.youtube.com https://s.ytimg.com",
    "frame-src https://www.youtube.com https://www.youtube-nocookie.com",
    "img-src 'self' data: https://*.googleusercontent.com https://*.ggpht.com https://*.ytimg.com",
    "style-src 'self' 'unsafe-inline'",
    "font-src 'self'",
    "connect-src 'self' ws: wss:",
    "object-src 'none'",
    "base-uri 'none'",
    "form-action 'self'",
    "frame-ancestors 'none'",
])
HEADERS = [(k.encode(), v.encode()) for k, v in {
    "content-security-policy": CSP,
    "x-content-type-options": "nosniff",
    "x-frame-options": "DENY",
    # not stricter: YouTube refuses to play embeds that don't say which site they're on (error 153)
    "referrer-policy": "strict-origin-when-cross-origin",
    "permissions-policy": "camera=(), microphone=(), geolocation=(), payment=()",
    "cross-origin-opener-policy": "same-origin",
}.items()]
HSTS = (b"strict-transport-security", b"max-age=31536000")


class _TooBig(Exception):
    pass


class Hardening:
    """Pure ASGI, so it costs next to nothing and leaves WebSockets alone."""

    def __init__(self, app, https: bool = False):
        self.app = app
        self.headers = HEADERS + ([HSTS] if https else [])

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        started = False
        got = 0

        async def capped():
            nonlocal got
            m = await receive()
            got += len(m.get("body", b""))
            if got > MAX_BODY:
                raise _TooBig
            return m

        async def with_headers(m):
            nonlocal started
            if m["type"] == "http.response.start":
                started = True
                m = {**m, "headers": [*m.get("headers", []), *self.headers]}
            await send(m)

        length = dict(scope["headers"]).get(b"content-length", b"0")
        try:
            if not length.isdigit() or int(length) > MAX_BODY:
                raise _TooBig
            await self.app(scope, capped, with_headers)
        except _TooBig:
            if not started:
                body = b'{"code":"too_big","message":"That\'s too much at once."}'
                await with_headers({"type": "http.response.start", "status": 413,
                                    "headers": [(b"content-type", b"application/json"), (b"connection", b"close")]})
                await send({"type": "http.response.body", "body": body})


def client_ip(conn: HTTPConnection, on_render: bool) -> str:
    """The caller's address, for rate limits. X-Forwarded-For is whatever the caller says it is; on Render,
    Cloudflare overwrites CF-Connecting-IP with the real one."""
    if on_render:
        real = conn.headers.get("cf-connecting-ip") or conn.headers.get("x-forwarded-for", "").split(",")[-1]
        if real.strip():
            return _network(real.strip())
    return _network(conn.client.host) if conn.client else "?"


def _network(ip: str) -> str:
    """One home is one IPv4 address, but a whole /64 of IPv6 ones: treat both as one place."""
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return ip
    a = getattr(a, "ipv4_mapped", None) or a
    return str(a) if a.version == 4 else str(ipaddress.ip_network((a, 64), strict=False))


class Redact(logging.Filter):
    """uvicorn logs full request paths: keep credentials out of them."""

    RX = re.compile(r"((?:token|guest_id)=)[^&\s\"]+")

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(self.RX.sub(r"\1…", a) if isinstance(a, str) else a for a in record.args)
        return True


def redact_logs() -> None:
    for name in ("uvicorn.access", "uvicorn.error"):
        lg = logging.getLogger(name)
        if not any(isinstance(f, Redact) for f in lg.filters):
            lg.addFilter(Redact())
