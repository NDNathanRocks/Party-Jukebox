"""Party Jukebox cloud server: guest/host/TV API, realtime hub and the home-agent link."""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import json
import logging
import time
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Header, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, Field

from .agent_link import AgentLink
from .catalog.resolver import LookupError_, Resolver
from .conductor import Conductor
from .config import Settings, settings as default_settings
from .engine import PartyEngine, RuleError
from .hub import Client, Hub
from .models import Track
from .ratelimit import LIMITS, RateLimiter

log = logging.getLogger("jukebox")
MAX_WS_MSG = 512 * 1024


# ----------------------------------------------------------------- request bodies
class JoinBody(BaseModel):
    name: str = Field(max_length=60)
    guest_id: str | None = Field(default=None, max_length=40)


class TextBody(BaseModel):
    text: str = Field(max_length=2000)


class RefBody(BaseModel):
    ref: str = Field(max_length=80)


class AddBody(BaseModel):
    ref: str = Field(max_length=80)
    video_hint: str | None = Field(default=None, max_length=20)


class AddManyBody(BaseModel):
    refs: list[str] = Field(max_length=20)


class VoteBody(BaseModel):
    item_id: str = Field(max_length=40)
    value: int = Field(ge=-1, le=1)


class ItemBody(BaseModel):
    item_id: str = Field(max_length=40)


class SkipBody(BaseModel):
    on: bool = True
    video_id: str | None = Field(default=None, max_length=64)  # the song the guest was looking at


REACTIONS = ("🔥", "❤️", "🎉", "😂", "👏", "🎄")


class ReactBody(BaseModel):
    emoji: str = Field(max_length=8)


class HostTvBody(BaseModel):
    action: str = Field(max_length=20)


TV_VIDEO_STATES = {"video", "starting", "no_video", "unsynced", "blocked", "gave_up", "off", "loading", "idle"}
TV_LYRIC_STATES = {"synced", "plain", "instrumental", "none", "loading", "off", "idle"}


def clean_tv_status(msg: dict[str, Any]) -> dict[str, Any]:
    """What a TV says it's showing, trimmed to known values (it comes from a browser)."""
    vid = msg.get("video_id")
    return {
        "video_id": vid[:64] if isinstance(vid, str) else None,
        "video": msg.get("video") if msg.get("video") in TV_VIDEO_STATES else "loading",
        "lyrics": msg.get("lyrics") if msg.get("lyrics") in TV_LYRIC_STATES else "loading",
        "at": time.time(),
    }


class PinBody(BaseModel):
    pin: str = Field(max_length=64)


class PlayerBody(BaseModel):
    action: str = Field(max_length=20)
    value: float | None = None


class RulesBody(BaseModel):
    patch: dict[str, Any]


class HostQueueBody(BaseModel):
    action: str = Field(max_length=20)
    item_id: str = Field(max_length=40)


class HostGuestBody(BaseModel):
    action: str = Field(max_length=20)
    guest_id: str = Field(max_length=40)


class UrlBody(BaseModel):
    url: str = Field(max_length=500)


class FallbackBody(BaseModel):
    url: str | None = Field(default=None, max_length=500)
    show: bool


class AnnounceBody(BaseModel):
    text: str = Field(max_length=140)


# ----------------------------------------------------------------- app factory
class Party:
    """Everything that makes up one running party. Created per app (tests make many)."""

    def __init__(self, cfg: Settings, catalog=None, spotify=None, lyrics=None, clock=time.time):
        self.cfg = cfg
        self.clock = clock
        self.engine = PartyEngine(clock=clock)
        self.engine.fallback_url = cfg.fallback_url
        self.limiter = RateLimiter()
        self.link = AgentLink()
        self.booted_at = time.time()
        if catalog is None or spotify is None:
            catalog, spotify = self._make_catalog(cfg)
        from .catalog.agent_catalog import AgentCatalog

        self.resolver = Resolver(
            catalog, spotify,
            local_catalog=(lambda: AgentCatalog(self.link, timeout=5.0)
                           if self.link.connected and self.link.agent_info.get("catalog") else None),
            fallback_catalog=lambda: AgentCatalog(self.link) if self.link.connected else None)
        if lyrics is None and cfg.lyrics == "lrclib":
            from .lyrics.lrclib import LyricsService

            lyrics = LyricsService(ytm=catalog if hasattr(catalog, "get_timed_lyrics") else None)
        self.hub = Hub(self.render)
        self.conductor = Conductor(self.engine, self.link, self.resolver, lyrics or None, self.hub.notify,
                                   emit=self.hub.send, preload_seconds=cfg.preload_seconds, clock=clock)
        self.host_tokens_issued = 0
        self.tasks: list[asyncio.Task] = []
        self.last_snapshot_version = -1
        self.last_filler_sig: tuple | None = None
        self.last_hint: str | None = None

    @staticmethod
    def _make_catalog(cfg: Settings):
        if cfg.catalog == "fake":
            from .catalog.fake import FakeCatalog, FakeSpotify

            return FakeCatalog(), FakeSpotify()
        from .catalog.spotify import SpotifyChain, SpotifyEmbed, SpotifyWebAPI
        from .catalog.ytmusic import YTMusicCatalog

        api = SpotifyWebAPI(cfg.spotify_client_id, cfg.spotify_client_secret) if cfg.spotify_client_id else None
        return YTMusicCatalog(), SpotifyChain(api, SpotifyEmbed())

    async def start(self) -> None:
        self.hub.start()
        self.tasks.append(asyncio.create_task(self.conductor.run()))
        self.tasks.append(asyncio.create_task(self._snapshot_loop()))
        self.tasks.append(asyncio.create_task(self._heartbeat_loop()))
        if self.cfg.default_filler_url and self.cfg.catalog != "fake":
            self.tasks.append(asyncio.create_task(self._load_default_filler()))

    async def stop(self) -> None:
        for t in self.tasks:
            t.cancel()

    async def _load_default_filler(self) -> None:
        await asyncio.sleep(1)
        if self.engine.filler.tracks:
            return
        for attempt in range(5):
            try:
                await self.conductor.set_filler(self.cfg.default_filler_url)
                return
            except Exception as e:  # noqa: BLE001
                log.warning("default filler load failed (%s): %r", attempt, e)
                await asyncio.sleep(10 * (attempt + 1))

    async def _snapshot_loop(self) -> None:
        """Back up the whole party to the home agent (Render free has no disk)."""
        while True:
            await asyncio.sleep(3)
            try:
                version = self.engine.version  # read before sending: a change made mid-send is still unsaved
                if self.link.connected and version != self.last_snapshot_version:
                    snap = self.engine.snapshot()
                    f = snap.get("filler") or {}
                    tracks = f.get("tracks") or []
                    sig = (f.get("source_url"), len(tracks), tracks[0]["video_id"] if tracks else None,
                           tracks[-1]["video_id"] if tracks else None)
                    if sig == self.last_filler_sig:
                        snap["filler"] = {"same": True, "index": f.get("index", 0)}  # ~140 KB saved per change
                    if await self.link.send({"type": "snapshot", "data": snap}):
                        self.last_snapshot_version = version
                        self.last_filler_sig = sig
                    hint = self.engine.next_hint()
                    key = hint.video_id if hint else None
                    if key != self.last_hint and await self.link.send(
                            {"type": "next_hint", "track": hint.to_dict() if hint else None}):
                        self.last_hint = key
            except Exception:  # noqa: BLE001
                log.exception("snapshot failed")

    async def _heartbeat_loop(self) -> None:
        while True:
            await asyncio.sleep(15)
            await self.link.send({"type": "ping", "t": time.time()})
            if self.link.connected and time.time() - self.link.last_seen > 45:
                log.warning("agent silent for 45s; dropping connection")
                ws = self.link.ws
                if ws:
                    self.link.detach(ws)
                    with contextlib.suppress(Exception):
                        await ws.close()
                self.hub.notify()
            # guests' "active" status and skip thresholds drift with time
            self.hub.notify()

    # ------------------------------------------------------------- views
    def public_url(self, request: Request | None = None) -> str:
        if self.cfg.public_url:
            return self.cfg.public_url
        if request is not None:
            proto = request.headers.get("x-forwarded-proto", request.url.scheme)
            host = request.headers.get("x-forwarded-host", request.headers.get("host", request.url.netloc))
            return f"{proto}://{host}"
        return ""

    def render(self, c: Client) -> dict[str, Any]:
        e = self.engine
        if c.role == "guest":
            st = e.public_state(viewer=c.guest_id)
            g = e.guests.get(c.guest_id or "")
            st["me"] = ({"name": g.name, "muted": g.muted, "banned": g.banned,
                         "waiting": len(e.waiting_for(g.id))} if g else None)
            st["player"] = {"online": self.conductor.ready}
            return st
        st = e.public_state(host=c.role == "host")
        st["player"] = self.conductor.status()
        st["media"] = self.conductor.current_media()
        if c.role == "host":
            st["rules_full"] = e.rules.to_dict()
            active = e.active_guest_ids()
            st["guests"] = sorted(
                ({"id": g.id, "name": g.name, "muted": g.muted, "banned": g.banned,
                  "active": g.id in active, "waiting": len(e.waiting_for(g.id))} for g in e.guests.values()),
                key=lambda g: (not g["active"], g["name"].lower()))
            st["filler"] = {"name": e.filler.name, "url": e.filler.source_url, "count": len(e.filler.tracks)}
            st["fallback_url"] = e.fallback_url
            st["clients"] = {"guest": self.hub.count("guest"), "tv": self.hub.count("tv")}
            st["tv_status"] = [c.status for c in self.hub.clients if c.role == "tv" and c.status]
        return st

    # ------------------------------------------------------------- host auth
    def make_host_token(self) -> str:
        exp = int(time.time()) + 3 * 24 * 3600
        msg = f"host.{exp}"
        sig = hmac.new(self.cfg.secret_key.encode(), msg.encode(), hashlib.sha256).hexdigest()
        return f"{msg}.{sig}"

    def check_host_token(self, token: str | None) -> bool:
        if not token:
            return False
        try:
            kind, exp, sig = token.split(".")
        except ValueError:
            return False
        msg = f"{kind}.{exp}"
        good = hmac.new(self.cfg.secret_key.encode(), msg.encode(), hashlib.sha256).hexdigest()
        return kind == "host" and hmac.compare_digest(good, sig) and int(exp) > time.time()


def client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for")
    if fwd:
        return fwd.split(",")[0].strip()
    return request.client.host if request.client else "?"


def create_app(cfg: Settings | None = None, catalog=None, spotify=None, lyrics=None, clock=time.time) -> FastAPI:
    cfg = cfg or default_settings
    party = Party(cfg, catalog=catalog, spotify=spotify, lyrics=lyrics, clock=clock)

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        await party.start()
        yield
        await party.stop()

    app = FastAPI(title="Party Jukebox", lifespan=lifespan, docs_url="/api/docs", redoc_url=None)
    app.state.party = party
    app.add_middleware(GZipMiddleware, minimum_size=800)
    E = party.engine

    def limit(kind: str, *keys: str) -> None:
        per_min, burst = LIMITS[kind]
        for k in keys:
            if k and not party.limiter.allow(kind, k, per_min, burst):
                raise HTTPException(429, {"code": "slow_down", "message": "Whoa, slow down a little! Try again in a moment."})

    def guest(request: Request, x_guest_id: str | None) -> str:
        if not x_guest_id or x_guest_id not in E.guests:
            raise HTTPException(401, {"code": "unknown_guest", "message": "Please pick your name again."})
        return x_guest_id

    def host(authorization: str | None) -> None:
        token = (authorization or "").removeprefix("Bearer ").strip()
        if not party.check_host_token(token):
            raise HTTPException(401, {"code": "host_auth", "message": "Host login needed."})

    @app.exception_handler(RuleError)
    async def rule_error(_: Request, e: RuleError):
        return JSONResponse({"ok": False, "code": e.code, "message": e.message, **e.extra}, status_code=409)

    @app.exception_handler(LookupError_)
    async def lookup_error(_: Request, e: LookupError_):
        return JSONResponse({"ok": False, "code": e.code, "message": e.message}, status_code=422)

    # --------------------------------------------------------------- misc
    @app.get("/healthz")
    async def healthz():
        return {"ok": True, "agent": party.link.connected, "player": party.conductor.ready,
                "uptime": round(time.time() - party.booted_at)}

    @app.get("/api/config")
    async def config(request: Request):
        return {"public_url": party.public_url(request), "dev": cfg.dev_mode}

    # -------------------------------------------------------------- guests
    @app.post("/api/join")
    async def join(body: JoinBody, request: Request):
        limit("join", client_ip(request))
        g = E.join(body.name, guest_id=body.guest_id if body.guest_id in E.guests else None)
        party.hub.notify()
        return {"guest_id": g.id, "name": g.name}

    @app.get("/api/state")
    async def state(request: Request, x_guest_id: str | None = Header(default=None)):
        c = Client(ws=None, role="guest", guest_id=x_guest_id if x_guest_id in E.guests else None)  # type: ignore[arg-type]
        if c.guest_id:
            with contextlib.suppress(RuleError):
                E.touch(c.guest_id)
        return party.render(c)

    @app.get("/api/search")
    async def search(request: Request, q: str = Query(max_length=100), x_guest_id: str | None = Header(default=None)):
        gid = guest(request, x_guest_id)
        limit("search", gid, client_ip(request))
        res = await party.resolver.search(q)
        return {"results": [{**t.to_dict(), "ref": f"yt:{t.video_id}",
                             "status": E.search_dupe_hint(t.video_id, t.title, t.artist),
                             "too_long": bool(t.duration and t.duration > E.rules.max_song_seconds)}
                            for t in res]}

    @app.post("/api/resolve")
    async def resolve(body: TextBody, request: Request, x_guest_id: str | None = Header(default=None)):
        gid = guest(request, x_guest_id)
        limit("resolve", gid, client_ip(request))
        res = await party.resolver.resolve_text(body.text)
        if res is None:
            return {"kind": "none"}
        return _annotate(res)

    def _annotate(res: dict[str, Any]) -> dict[str, Any]:
        def ann(d: dict[str, Any]) -> dict[str, Any]:
            if d.get("video_id"):
                d["status"] = E.search_dupe_hint(d["video_id"], d["title"], d["artist"])
            d["too_long"] = bool(d.get("duration") and d["duration"] > E.rules.max_song_seconds)
            return d

        if res.get("track"):
            ann(res["track"])
        for k in ("candidates", "items"):
            for d in res.get(k, []):
                ann(d)
        return res

    async def _add_ref(gid: str, ref: str, video_hint: str | None, as_host: bool = False) -> dict[str, Any]:
        res = await party.resolver.resolve_ref(ref)
        if res["kind"] != "track":
            return _annotate(res)  # "choose": guest must pick a candidate
        t = Track.from_dict(res["track"])
        hint = video_hint or res.get("video_hint")
        item = E.add(gid, t, as_host=as_host)
        if hint:
            party.conductor.video_hints[t.video_id] = hint
        party.hub.notify()
        name = E.guest_name(gid) or "The host"
        await party.hub.send({"type": "event", "kind": "added", "title": t.title, "artist": t.artist,
                              "by": name, "thumbnail": t.thumbnail}, ("tv", "host"))
        return {"kind": "added", "ok": True, "item_id": item.id, "title": t.title}

    @app.post("/api/add")
    async def add(body: AddBody, request: Request, x_guest_id: str | None = Header(default=None)):
        gid = guest(request, x_guest_id)
        limit("add", gid, client_ip(request))
        return await _add_ref(gid, body.ref, body.video_hint)

    @app.post("/api/add_many")
    async def add_many(body: AddManyBody, request: Request, x_guest_id: str | None = Header(default=None)):
        gid = guest(request, x_guest_id)
        limit("add", gid, client_ip(request))
        results = []
        for ref in body.refs[:20]:
            try:
                r = await _add_ref(gid, ref, None)
                results.append({"ref": ref, **r})
            except RuleError as e:
                results.append({"ref": ref, "ok": False, "code": e.code, "message": e.message})
                if e.code in ("limit", "muted", "adds_paused", "banned"):
                    break
            except LookupError_ as e:
                results.append({"ref": ref, "ok": False, "code": e.code, "message": e.message})
        return {"results": results}

    @app.post("/api/vote")
    async def vote(body: VoteBody, request: Request, x_guest_id: str | None = Header(default=None)):
        gid = guest(request, x_guest_id)
        limit("vote", gid)
        item = E.vote(gid, body.item_id, body.value)
        party.hub.notify()
        return {"ok": True, "score": item.score}

    @app.post("/api/remove")
    async def remove(body: ItemBody, request: Request, x_guest_id: str | None = Header(default=None)):
        gid = guest(request, x_guest_id)
        E.touch(gid)
        E.remove(body.item_id, guest_id=gid)
        party.hub.notify()
        return {"ok": True}

    @app.post("/api/skip")
    async def skip(body: SkipBody, request: Request, x_guest_id: str | None = Header(default=None)):
        gid = guest(request, x_guest_id)
        limit("skip", gid)
        np = E.now_playing
        if body.video_id and (not np or np.track.video_id != body.video_id):
            E.touch(gid)  # a late tap for a song that's already gone: never skip the next one by accident
            return {"ok": True, "skipped": False, "message": "That song already changed."}
        reached = E.vote_skip(gid, body.on)
        party.hub.notify()
        if reached and body.on and np:
            try:
                done = await party.conductor.skip("vote", video_id=np.track.video_id)
            except RuleError as e:
                # the conductor keeps retrying this skip on its own; nobody needs to tap again
                return {"ok": True, "skipped": False, "pending": True, "message": e.message}
            if done:
                await party.hub.send({"type": "event", "kind": "skipped", "title": np.track.title},
                                     ("tv", "host", "guest"))
            return {"ok": True, "skipped": True}
        return {"ok": True, "skipped": False}

    @app.post("/api/react")
    async def react(body: ReactBody, request: Request, x_guest_id: str | None = Header(default=None)):
        gid = guest(request, x_guest_id)
        if body.emoji not in REACTIONS:
            raise HTTPException(422, {"code": "bad_emoji", "message": "Pick one of the reactions."})
        g = E.guests[gid]
        if g.banned or g.muted:
            return {"ok": True}  # quietly dropped, like their adds
        limit("react", gid)
        await party.hub.send({"type": "reaction", "emoji": body.emoji, "by": g.name}, ("tv",))
        return {"ok": True}

    # ---------------------------------------------------------------- host
    @app.post("/api/host/tv")
    async def host_tv(body: HostTvBody, authorization: str | None = Header(default=None)):
        host(authorization)
        if body.action != "resync":
            raise HTTPException(400, {"code": "bad_action", "message": "Unknown action"})
        await party.hub.send({"type": "resync"}, ("tv",))
        return {"ok": True}

    @app.post("/api/host/login")
    async def host_login(body: PinBody, request: Request):
        limit("pin", client_ip(request))
        if not hmac.compare_digest(body.pin.strip().lower().encode(), cfg.host_pin.strip().lower().encode()):
            raise HTTPException(401, {"code": "bad_pin", "message": "That's not the PIN."})
        return {"token": party.make_host_token()}

    @app.post("/api/host/player")
    async def host_player(body: PlayerBody, authorization: str | None = Header(default=None)):
        host(authorization)
        a = body.action
        if a == "skip":
            party.conductor.resume_auto()
            await party.conductor.skip("host")
        elif a in ("play", "pause"):
            await party.conductor.player_cmd(a)
        elif a == "volume" and body.value is not None:
            await party.conductor.player_cmd("volume", volume=max(0, min(100, int(body.value))))
        elif a == "seek" and body.value is not None:
            await party.conductor.player_cmd("seek", seconds=max(0.0, float(body.value)))
        elif a == "auto":
            party.conductor.resume_auto()
        else:
            raise HTTPException(400, {"code": "bad_action", "message": "Unknown action"})
        party.hub.notify()
        return {"ok": True}

    @app.post("/api/host/rules")
    async def host_rules(body: RulesBody, authorization: str | None = Header(default=None)):
        host(authorization)
        E.update_rules(body.patch)
        party.hub.notify()
        return {"ok": True, "rules": E.rules.to_dict()}

    @app.post("/api/host/queue")
    async def host_queue(body: HostQueueBody, authorization: str | None = Header(default=None)):
        host(authorization)
        if body.action == "remove":
            E.remove(body.item_id, as_host=True)
        elif body.action == "top":
            E.move_to_top(body.item_id)
        else:
            raise HTTPException(400, {"code": "bad_action", "message": "Unknown action"})
        party.hub.notify()
        return {"ok": True}

    @app.post("/api/host/guest")
    async def host_guest(body: HostGuestBody, authorization: str | None = Header(default=None)):
        host(authorization)
        acts = {"mute": ("muted", True), "unmute": ("muted", False), "ban": ("banned", True), "unban": ("banned", False)}
        if body.action not in acts:
            raise HTTPException(400, {"code": "bad_action", "message": "Unknown action"})
        field_, val = acts[body.action]
        (E.set_muted if field_ == "muted" else E.set_banned)(body.guest_id, val)
        party.hub.notify()
        return {"ok": True}

    @app.post("/api/host/filler")
    async def host_filler(body: UrlBody, authorization: str | None = Header(default=None)):
        host(authorization)
        res = await party.conductor.set_filler(body.url)
        return {"ok": True, **res}

    @app.post("/api/host/fallback")
    async def host_fallback(body: FallbackBody, authorization: str | None = Header(default=None)):
        host(authorization)
        if body.url is not None:
            E.fallback_url = body.url.strip()
        if body.show and not E.fallback_url:
            raise HTTPException(400, {"code": "no_url", "message": "Paste your collaborative playlist link first."})
        E.show_fallback = body.show
        E._changed()
        party.hub.notify()
        return {"ok": True}

    @app.post("/api/host/announce")
    async def host_announce(body: AnnounceBody, authorization: str | None = Header(default=None)):
        host(authorization)
        E.announcement = body.text.strip()
        E._changed()
        party.hub.notify()
        return {"ok": True}

    @app.post("/api/host/add")
    async def host_add(body: AddBody, authorization: str | None = Header(default=None)):
        host(authorization)
        if "host" not in E.guests:
            g = E.join("Host", guest_id="host")
            g.last_seen = 0  # the host doesn't count as an active voter
        res = await _add_ref("host", body.ref, body.video_hint, as_host=True)
        if res.get("item_id"):
            E.move_to_top(res["item_id"])
            party.hub.notify()
        return res

    @app.get("/api/host/search")
    async def host_search(q: str = Query(max_length=200), authorization: str | None = Header(default=None)):
        host(authorization)
        link = await party.resolver.resolve_text(q)
        if link:
            return _annotate(link)
        res = await party.resolver.search(q)
        return {"kind": "results", "results": [{**t.to_dict(), "ref": f"yt:{t.video_id}"} for t in res]}

    # ---------------------------------------------------------- websockets
    @app.websocket("/ws")
    async def ws_clients(ws: WebSocket, role: str = "guest", guest_id: str | None = None, token: str | None = None):
        ip = ws.headers.get("x-forwarded-for", ws.client.host if ws.client else "?").split(",")[0].strip()
        if not party.limiter.allow("ws", ip, *LIMITS["ws"]):
            await ws.close(code=4429)
            return
        if role not in ("guest", "tv", "host"):
            await ws.close(code=4400)
            return
        if role == "host" and not party.check_host_token(token):
            await ws.close(code=4401)
            return
        await ws.accept()
        c = Client(ws=ws, role=role, guest_id=guest_id if guest_id in E.guests else None)
        party.hub.add(c)
        try:
            if c.guest_id:
                with contextlib.suppress(RuleError):
                    E.touch(c.guest_id)
            await party.hub.push_state([c])
            if role == "tv" and party.conductor.current_media():
                await party.hub.send_to(c, {"type": "media", "media": party.conductor.current_media()})
            while True:
                raw = await ws.receive_text()
                if len(raw) > 2000:
                    continue
                with contextlib.suppress(Exception):
                    msg = json.loads(raw)
                    if msg.get("type") == "tv_status" and role == "tv":
                        new = clean_tv_status(msg)
                        old = c.status or {}
                        c.status = new
                        if any(old.get(k) != new[k] for k in ("video_id", "video", "lyrics")):
                            party.hub.notify()  # the host page shows it
                    elif msg.get("type") == "ping":
                        if c.guest_id and c.guest_id in E.guests:
                            with contextlib.suppress(RuleError):
                                E.touch(c.guest_id)
                        await party.hub.send_to(c, {"type": "pong", "t": msg.get("t"), "server_time": time.time()})
        except WebSocketDisconnect:
            pass
        except Exception:  # noqa: BLE001
            log.debug("client ws error", exc_info=True)
        finally:
            party.hub.remove(c)
            if role == "tv":
                party.hub.notify()  # the host's TV list changes

    @app.websocket("/ws/agent")
    async def ws_agent(ws: WebSocket, token: str | None = None):
        auth = (ws.headers.get("authorization") or "").removeprefix("Bearer ").strip() or (token or "")
        if not hmac.compare_digest(auth.encode(), cfg.agent_token.encode()):
            await ws.close(code=4401)
            return
        await ws.accept()
        try:
            hello = await asyncio.wait_for(ws.receive_json(), timeout=10)
        except Exception:  # noqa: BLE001
            await ws.close(code=4400)
            return
        if hello.get("type") != "hello":
            await ws.close(code=4400)
            return
        await party.link.attach(ws, hello)
        party.last_hint = None  # resend the offline hint to the new connection
        party.last_filler_sig = None  # and the full filler with the next snapshot
        log.info("agent connected: %s", {k: hello.get(k) for k in ("agent_version", "player", "player_connected")})
        snap = hello.get("snapshot")
        if snap and not E.guests and not E.queue:
            try:
                E.restore(snap)
                log.info("restored party from agent snapshot (%d guests, %d queued)", len(E.guests), len(E.queue))
            except Exception:  # noqa: BLE001
                log.exception("snapshot restore failed")
        party.hub.notify()
        try:
            while True:
                raw = await ws.receive_text()
                if len(raw) > MAX_WS_MSG:
                    continue
                msg = json.loads(raw)
                party.link.last_seen = time.time()
                t = msg.get("type")
                if t in ("ack", "rpc_result", "pong_reply"):
                    party.link.resolve_reply(msg)
                elif t == "pong":
                    pass
                else:
                    await party.conductor.on_agent_message(msg)
        except WebSocketDisconnect:
            pass
        except Exception:  # noqa: BLE001
            log.exception("agent ws error")
        finally:
            party.link.detach(ws)
            party.engine.release_locked() if party.conductor.handed else None
            party.conductor.handed = None
            log.info("agent disconnected")
            party.hub.notify()

    # -------------------------------------------------------------- static
    static = Path(cfg.static_dir)

    @app.get("/{path:path}")
    async def spa(path: str):
        if path.startswith(("api/", "ws")):
            raise HTTPException(404)
        f = (static / path).resolve()
        if path and static.exists() and f.is_file() and static.resolve() in f.parents:
            headers = {"Cache-Control": "public, max-age=31536000, immutable"} if path.startswith("assets/") else {}
            return FileResponse(f, headers=headers)
        index = static / "index.html"
        if index.exists():
            return FileResponse(index, headers={"Cache-Control": "no-cache"})
        return Response("Frontend not built. Run: cd web && npm run build", media_type="text/plain")

    return app


logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
app = create_app()
