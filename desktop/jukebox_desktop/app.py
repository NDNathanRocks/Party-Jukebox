"""The whole jukebox in one program: the server, the agent, and what the window shows and does."""
from __future__ import annotations

import asyncio
import contextlib
import hmac
import logging
import secrets
import sys
import webbrowser
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import uvicorn
from fastapi import FastAPI, Header, HTTPException, Request
from jukebox_agent.agent import Agent
from pydantic import BaseModel

from app.config import Settings
from app.main import create_app

from . import VERSION, net, pear, updates
from .store import Store

log = logging.getLogger("desktop")
LOOK_EVERY = 3.0  # seconds between looks at the network and at Pear


class DoBody(BaseModel):
    action: str
    value: str | bool | None = None


class Desktop:
    def __init__(self, store: Store, dist: Path, player: str = "pear", catalog: str = "ytmusic",
                 open_url: Callable[[str], Any] = webbrowser.open, choose_file: Callable[[], str | None] = lambda: None):
        self.store, self.dist = store, dist
        self.player_kind, self.catalog = player, catalog
        self.open_url, self.choose_file = open_url, choose_file
        self.key = secrets.token_urlsafe(24)  # the window's; new each time
        self.port = store["port"]
        self.networks: list[net.Address] = []
        self.here: net.Address | None = None
        self.pear: dict[str, Any] = {"step": "looking" if player == "pear" else "connected"}
        self.busy = ""  # what we're doing for the host right now
        self.problem = ""  # why the last thing they asked for didn't work
        self.other_agent = False
        self.update: str | None = None
        self.player: Any = None
        self.agent: Agent | None = None
        self.api: FastAPI | None = None
        self.started = asyncio.Event()
        self._stop = asyncio.Event()
        self._tasks: set[asyncio.Task] = set()

    @property
    def local_url(self) -> str:
        return f"http://localhost:{self.port}"

    @property
    def window_url(self) -> str:
        return f"{self.local_url}/setup#{self.key}"  # after the #, so it's never sent or logged

    # ------------------------------------------------------------- running
    async def run(self) -> None:
        sock = net.bind(self.store["port"])
        self.port = sock.getsockname()[1]
        self.store.set(port=self.port)
        cfg = Settings(agent_token=self.store["agent_token"], host_pin=self.store["pin"], secret_key=self.store["secret_key"],
                       public_url=self.local_url, static_dir=str(self.dist), catalog=self.catalog, on_render=False,
                       **({"lyrics": "off", "default_filler_url": ""} if self.catalog == "fake" else {}))
        self.api = create_app(cfg)
        self._routes(self.api)
        await self._look_at_network()
        server = uvicorn.Server(uvicorn.Config(
            net.LocalOnly(self.api, self.port, lambda: self.here), lifespan="on", log_config=None, access_log=False,
            proxy_headers=False, server_header=False, ws_max_size=4 * 1024 * 1024, ws_ping_interval=20, ws_ping_timeout=30,
            timeout_keep_alive=30, timeout_graceful_shutdown=3))
        server.install_signal_handlers = lambda: None  # type: ignore[attr-defined]
        serving = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            while not server.started:
                if serving.done():
                    raise RuntimeError("the server didn't start")
                await asyncio.sleep(0.02)
            self.started.set()
            log.info("Party Jukebox %s on port %d", VERSION, self.port)
            for job in (self._agent_loop(), self._network_loop(), self._pear_loop(), self._look_for_update()):
                self._spawn(job)
            stopped = asyncio.create_task(self._stop.wait())
            await asyncio.wait({serving, stopped}, return_when=asyncio.FIRST_COMPLETED)
            stopped.cancel()
        finally:
            if self.agent:
                self._stop.set()  # or the next agent would start
                self.agent.stop()
                await asyncio.sleep(0.2)  # it says goodbye before the server goes
            for t in list(self._tasks):
                t.cancel()
            server.should_exit = True
            await serving

    def stop(self) -> None:
        self._stop.set()

    def _spawn(self, job) -> None:
        t = asyncio.create_task(job)
        self._tasks.add(t)
        t.add_done_callback(self._tasks.discard)

    def _new_player(self) -> Any:
        state = self.store.path.parent / "agent"
        state.mkdir(parents=True, exist_ok=True)
        if self.player_kind == "mock":
            from jukebox_agent.players.mock import MockPlayer

            return MockPlayer(speed=1.0, autoplay=True, seed=1)
        from jukebox_agent.players.pear import PearPlayer
        from jukebox_agent.winclock import windows_clock
        from jukebox_agent.winvolume import windows_volume

        try:
            port = pear.read_api(pear.config_path()).port
        except pear.PearError:
            port = pear.PORT
        return PearPlayer(f"http://127.0.0.1:{port}", state_dir=state, mixer=windows_volume(), clock=windows_clock())

    async def _agent_loop(self) -> None:
        """What start-agent.cmd does for the source version: whatever happens to the agent, there is one."""
        while not self._stop.is_set():
            if self.pear["step"] in ("looking", "connect"):
                await asyncio.sleep(0.3)  # not our player until the host has connected it: it may be playing their music
                continue
            try:
                catalog = None
                if self.catalog != "fake":
                    from app.catalog.ytmusic import YTMusicCatalog

                    catalog = await asyncio.to_thread(YTMusicCatalog)
                self.player = self._new_player()
                self.agent = Agent(f"http://127.0.0.1:{self.port}", self.store["agent_token"], self.player,
                                   self.store.path.parent / "agent", catalog=catalog)
                await self.agent.run()
            except Exception:  # noqa: BLE001
                log.exception("the agent stopped; starting it again")
                await asyncio.sleep(3)

    # ------------------------------------------------------------- keeping an eye on things
    async def _look_at_network(self) -> None:
        def look():
            found = net.addresses()
            route = net.route_ip()
            if self.here and route not in {a.ip for a in found}:  # the internet is out, or behind a VPN:
                route = self.here.ip  # no reason to move everyone to another address
            return found, net.pick(found, self.store["network"], route)

        self.networks, here = await asyncio.to_thread(look)
        if here != self.here:
            self.here = here
            log.info("guests join on %s", "nothing: no network" if not here else here.name)
        party = self.api.state.party
        url = f"http://{here.ip}:{self.port}" if here else self.local_url
        if url != party.cfg.public_url:
            party.cfg.public_url = url
            party.hub.notify()  # the QR code on the TV

    async def _network_loop(self) -> None:
        while True:
            await asyncio.sleep(LOOK_EVERY)
            try:
                await self._look_at_network()
            except Exception:  # noqa: BLE001 - adapters come and go while we look
                log.exception("could not look at the network")

    def _pear_step(self) -> str:
        exe, up = pear.find(self.store["pear_exe"]), bool(pear.running())
        if not exe and not up:
            return "missing"
        cfg = pear.config_path()
        try:
            if not cfg.is_file() or not pear.read_api(cfg).ready:
                return "connect"
        except pear.PearError:  # not a layout we know: the host has to do it by hand, and it may well be done
            return "connected" if self.player and self.player.connected else "by_hand"
        if not up:
            return "closed"
        return "connected" if self.player and self.player.connected else "allow"

    async def _look_at_pear(self) -> None:
        self.pear = {"step": await asyncio.to_thread(self._pear_step)}

    async def _pear_loop(self) -> None:
        if self.player_kind != "pear":
            return
        n = 0
        while True:
            try:
                await self._look_at_pear()
                if n == 0 and self.pear["step"] == "closed" and self.store["open_pear"]:
                    await self._open_pear()
                if n % 10 == 0:
                    self.other_agent = await asyncio.to_thread(pear.other_agent)
            except Exception:  # noqa: BLE001
                log.exception("could not look at Pear")
            n += 1
            await asyncio.sleep(LOOK_EVERY)

    async def _look_for_update(self) -> None:
        if self.store["check_updates"] and self.catalog != "fake":
            async with httpx.AsyncClient(timeout=15) as http:
                self.update = await updates.newer(VERSION, http)

    # ------------------------------------------------------------- for the window
    def state(self) -> dict[str, Any]:
        party = self.api.state.party
        now = party.engine.now_playing
        return {
            "version": VERSION, "update": self.update, "busy": self.busy, "problem": self.problem,
            "join_url": f"http://{self.here.ip}:{self.port}" if self.here else None,
            "network": self.here.name if self.here else None, "networks": sorted({a.name for a in self.networks}),
            "pin": self.store["pin"], "pear": self.pear["step"], "other_agent": self.other_agent,
            "signed_in": self.store["signed_in"], "open_pear": self.store["open_pear"], "check_updates": self.store["check_updates"],
            "guests": len(party.engine.active_guest_ids()), "playing": bool(now),
        }

    def _routes(self, app: FastAPI) -> None:
        def window_only(request: Request, key: str | None) -> None:
            if not (request.client and request.client.host == "127.0.0.1" and key and hmac.compare_digest(key.encode(), self.key.encode())):
                raise HTTPException(404)

        async def state(request: Request, x_desktop_key: str | None = Header(default=None)):
            window_only(request, x_desktop_key)
            return self.state()

        async def do(body: DoBody, request: Request, x_desktop_key: str | None = Header(default=None)):
            window_only(request, x_desktop_key)
            await self.do(body.action, body.value)
            return self.state()

        app.add_api_route("/api/desktop/state", state, methods=["GET"])
        app.add_api_route("/api/desktop/do", do, methods=["POST"])
        for _ in range(2):  # ahead of the page route, which takes everything
            app.router.routes.insert(0, app.router.routes.pop())

    async def do(self, action: str, value: Any = None) -> None:
        self.problem = ""
        slow = {"install_pear": ("Downloading Pear Desktop", self._install_pear),
                "connect_pear": ("Connecting to YouTube Music", self._connect_pear)}
        if action in slow:
            if not self.busy:
                self.busy = slow[action][0]
                self._spawn(self._work(slow[action][1]))
        elif action == "open_pear":
            await self._open_pear()
        elif action == "find_pear":
            path = await asyncio.to_thread(self.choose_file)
            if path and pear.find(path) == Path(path):
                self.store.set(pear_exe=path)
                await self._look_at_pear()
            elif path:
                self.problem = "That isn't Pear Desktop. Look for a program called YouTube Music."
        elif action in ("tv", "host"):
            self.open_url(f"{self.local_url}/{action}")
        elif action == "pear_page":
            self.open_url(pear.DOWNLOADS)
        elif action == "update_page":
            self.open_url(updates.PAGE)
        elif action in ("signed_in", "open_pear_at_start", "check_updates") and isinstance(value, bool):
            self.store.set(**{"open_pear" if action == "open_pear_at_start" else action: value})
        elif action == "network" and isinstance(value, str) and value in {a.name for a in self.networks}:
            self.store.set(network=value)
            await self._look_at_network()
        elif action == "pin" and isinstance(value, str):
            pin = value.strip()
            if not 4 <= len(pin) <= 32:
                self.problem = "A PIN needs at least 4 letters or numbers."
                return
            self.store.set(pin=pin)
            self.api.state.party.cfg.host_pin = pin  # signs out every host page that used the old one
        else:
            raise HTTPException(400)

    async def _work(self, job) -> None:
        try:
            await job()
        except pear.PearError as e:
            self.problem = str(e)
        except Exception:  # noqa: BLE001
            log.exception("that didn't work")
            self.problem = "That didn't work. Try again."
        finally:
            self.busy = ""

    async def _open_pear(self) -> None:
        exe = pear.find(self.store["pear_exe"])
        if exe and not self.busy:
            await asyncio.to_thread(pear.launch, exe)

    async def _install_pear(self) -> None:
        async with httpx.AsyncClient(timeout=60) as http:
            setup = await pear.fetch_installer(self.store.path.parent / "downloads", http)
        await asyncio.to_thread(pear.launch, setup)

    async def _connect_pear(self) -> None:
        exe = pear.find(self.store["pear_exe"])
        if not exe:
            raise pear.PearError("Pear Desktop isn't installed yet.")

        def switch_on() -> None:
            if not pear.config_path().is_file():
                pear.launch(exe)
                cfg = pear.wait_for_config()
            else:
                cfg = pear.config_path()
            pear.read_api(cfg)  # don't close it for settings we can't change
            procs = pear.running()
            if procs:
                pear.close(procs)
            try:
                pear.configure(cfg)
            finally:
                pear.launch(exe)

        await asyncio.to_thread(switch_on)
        self.player = None  # whatever it was connected to is gone
        if self.agent:
            self.agent.stop()  # the next one finds Pear where it is now
        await self._look_at_pear()


@contextlib.contextmanager
def awake():
    """The PC doesn't go to sleep while the jukebox is on (the screen may: the TV page looks after that)."""
    if sys.platform != "win32":
        yield
        return
    import ctypes

    keep, system = 0x80000000, 0x00000001
    ctypes.windll.kernel32.SetThreadExecutionState(keep | system)
    try:
        yield
    finally:
        ctypes.windll.kernel32.SetThreadExecutionState(keep)
