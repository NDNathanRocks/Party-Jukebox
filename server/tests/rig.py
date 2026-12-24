"""A real server (uvicorn) + the real agent + a mock player in one event loop, for end-to-end tests."""
from __future__ import annotations

import asyncio
import socket
import sys
from pathlib import Path

import httpx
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
        # uvicorn trips over a socket that is just saying goodbye (the agent's, stopped a moment ago): let it finish
        def closing(c):
            return getattr(getattr(getattr(c, "conn", None), "state", None), "name", "") == "CLOSING"

        for _ in range(100):
            if not any(closing(c) for c in self.server.server_state.connections):
                break
            await asyncio.sleep(0.02)
        self.server.should_exit = True
        await self.server_task

    async def start_agent(self):
        self.agent = Agent(self.url, TOKEN, self.player, self.tmp / "agent-state", keepalive_seconds=999)
        self.agent_task = asyncio.create_task(self.agent.run())

    async def stop_agent(self):
        self.agent.stop()
        await self.agent_task

    async def agent_link_drops(self):
        """The connection dies on the server's side; the agent finds out and reconnects by itself."""
        await self.party.link.ws.close()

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


async def join(c: httpx.AsyncClient, name: str) -> dict[str, str]:
    r = await c.post("/api/join", json={"name": name})
    r.raise_for_status()
    return {"X-Guest-Id": r.json()["guest_id"]}


async def search_ref(c, h, q):
    r = await c.get("/api/search", params={"q": q}, headers=h)
    r.raise_for_status()
    return r.json()["results"][0]["ref"]


async def host_headers(c) -> dict[str, str]:
    r = await c.post("/api/host/login", json={"pin": "mistletoe"})
    r.raise_for_status()
    return {"Authorization": f"Bearer {r.json()['token']}"}
