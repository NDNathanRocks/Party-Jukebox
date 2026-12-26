"""A pretend party on this PC: the real server and the real agent, a pretend player and a made-up song catalogue.
Nothing leaves the machine. For trying the pages out, and for the browser tests in web/e2e.

    cd web && npm run build && cd ..
    .venv/Scripts/python server/tools/demo_party.py            # then open http://127.0.0.1:8100 (host PIN: demo)

Type a command and press Enter:
    skip-to 5       jump to 5 seconds before the end of the song
    pause, play     as if someone at the PC pressed it there
    agent off|on    unplug the party PC, or plug it back in
    restart         restart the server (the party comes back from the agent's backup)
    quit
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import logging
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "server"), str(ROOT / "agent")]

import httpx
import uvicorn
from fastapi.responses import Response
from jukebox_agent.agent import Agent
from jukebox_agent.players.mock import MockPlayer

from app.catalog import fake
from app.config import Settings
from app.main import create_app

INKS = [("#7a1f2b", "#e8b04a"), ("#0f3d5c", "#f2e3c6"), ("#d9532c", "#1b1a2e"), ("#25543b", "#f5d7a1"),
        ("#5b2a6e", "#f3a6b8"), ("#c9a227", "#2b1d0e"), ("#2e6f73", "#f7efe0"), ("#b8324f", "#ffe0c2")]
SONGS = [("Ana", "Shut Up and Dance"), ("Ben", "Mr. Brightside"), ("Chidi", "September"), ("Dora", "Dancing Queen"),
         ("Eli", "Dancing On My Own"), ("Ana", "Levitating"), ("Ben", "Sweet Caroline"), ("Chidi", "Take On Me")]
VOTES = [("Ana", "September"), ("Ben", "September"), ("Dora", "September"), ("Eli", "Mr. Brightside"),
         ("Ana", "Mr. Brightside"), ("Chidi", "Dancing Queen"), ("Ben", "Take On Me")]
WORDS = ["The lights are low on the street tonight", "Every window has a candle light", "And we sing it loud",
         "Hold my hand and we'll go round again", "Round and round the kitchen floor", "Till the neighbours knock upon the door",
         "Oh, sing it loud", "These are stand-in words for the demo"]


def cover(video_id: str) -> str:
    """A made-up record sleeve."""
    h = int(hashlib.sha256(video_id.encode()).hexdigest(), 16)
    back, ink = INKS[h % len(INKS)]
    shape = [
        f'<circle cx="270" cy="250" r="170" fill="{ink}"/><circle cx="270" cy="250" r="80" fill="{back}"/>',
        "".join(f'<rect x="{i * 68}" y="{60 + ((h >> i) % 5) * 50}" width="44" height="544" fill="{ink}"/>' for i in range(8)),
        f'<path d="M0 544 L272 90 L544 544Z" fill="{ink}"/><circle cx="410" cy="130" r="56" fill="{ink}"/>',
        "".join(f'<circle cx="272" cy="544" r="{r}" fill="none" stroke="{ink}" stroke-width="26"/>' for r in range(80, 560, 80)),
    ][(h >> 8) % 4]
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 544 544"><rect width="544" height="544" fill="{back}"/>{shape}</svg>'


class DemoLyrics:
    async def get(self, t):
        out = {"video_id": t.video_id, "synced": None, "plain": None, "instrumental": False}
        if t.title == "September":
            out["plain"] = "\n".join(WORDS * 5)
        elif t.title != "Toxic":
            out["synced"] = [{"t": 3 + i * 4.0, "text": WORDS[i % len(WORDS)]} for i in range(max(4, t.duration // 4 - 2))]
        return out


class Demo:
    def __init__(self, port: int, dist: str, pin: str):
        self.port, self.dist, self.pin = port, dist, pin
        self.url = f"http://127.0.0.1:{port}"
        self.player = MockPlayer(speed=1.0, autoplay=True, seed=1)
        self.state = tempfile.TemporaryDirectory(prefix="jukebox-demo-")
        self.agent: Agent | None = None

    async def start_server(self) -> None:
        cfg = Settings(agent_token="demo-token", host_pin=self.pin, secret_key="d" * 32, catalog="fake", lyrics="off",
                       default_filler_url="", static_dir=self.dist, public_url="",
                       fallback_url="https://music.youtube.com/playlist?list=PLdemo")
        app = create_app(cfg, catalog=fake.FakeCatalog(), spotify=fake.FakeSpotify(), lyrics=DemoLyrics())

        async def art(video_id: str):
            return Response(cover(video_id), media_type="image/svg+xml", headers={"Cache-Control": "max-age=9999"})

        app.add_api_route("/_art/{video_id}.svg", art)
        app.router.routes.insert(0, app.router.routes.pop())  # ahead of the page route, which takes everything
        self.server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=self.port, log_level="warning",
                                                    timeout_graceful_shutdown=2))
        self.serving = asyncio.create_task(self.server.serve())
        while not self.server.started:
            if self.serving.done():
                raise SystemExit(f"Port {self.port} is taken. Try --port.")
            await asyncio.sleep(0.05)

    async def stop_server(self) -> None:
        self.server.should_exit = True
        await self.serving

    async def agent_on(self) -> None:
        if not self.agent:
            self.agent = Agent(self.url, "demo-token", self.player, Path(self.state.name), keepalive_seconds=999)
            self.running = asyncio.create_task(self.agent.run())

    async def agent_off(self) -> None:
        if self.agent:
            self.agent.stop()
            await self.running
            self.agent = None

    async def fill(self) -> None:
        async with httpx.AsyncClient(base_url=self.url, timeout=20) as c:
            async def post(path, body, **headers):
                r = await c.post(path, json=body, headers=headers)
                r.raise_for_status()
                return r.json()

            guests = {n: {"X-Guest-Id": (await post("/api/join", {"name": n}))["guest_id"]} for n in dict(SONGS)}
            await asyncio.sleep(1)  # the agent is connecting
            ids = {}
            for who, title in SONGS:
                ref = next(f"yt:{t.video_id}" for t in fake.TRACKS if t.title == title)
                ids[title] = (await post("/api/add", {"ref": ref}, **guests[who]))["item_id"]
                await asyncio.sleep(0.8 if len(ids) == 1 else 0)  # the first one starts playing
            for who, title in VOTES:
                await post("/api/vote", {"item_id": ids[title], "value": 1}, **guests[who])
            token = (await post("/api/host/login", {"pin": self.pin}))["token"]
            await post("/api/host/filler", {"url": "https://open.spotify.com/playlist/37i9dQZF1DX0Yxoavh5qJV"},
                       Authorization=f"Bearer {token}")

    async def command(self, line: str) -> None:
        what, _, arg = line.strip().partition(" ")
        if what == "skip-to" and self.player.cur:
            await self.player.seek(max(0, self.player.cur["duration"] - float(arg or 5)))
        elif what == "agent":
            await (self.agent_off() if arg == "off" else self.agent_on())
        elif what in ("pause", "play"):
            await getattr(self.player, what)()
        elif what == "restart":
            await self.stop_server()
            await self.start_server()
        else:
            print(f"? {line.strip()}", flush=True)
            return
        print(f"done: {line.strip()}", flush=True)


async def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=8100)
    ap.add_argument("--pin", default="demo")
    ap.add_argument("--dist", default=str(ROOT / "web" / "dist"))
    ap.add_argument("--empty", action="store_true", help="start with no guests and no songs")
    a = ap.parse_args()
    logging.basicConfig(level=logging.WARNING, force=True)
    demo = Demo(a.port, a.dist, a.pin)
    for t in fake.TRACKS:
        t.thumbnail = f"{demo.url}/_art/{t.video_id}.svg"
    await demo.start_server()
    await demo.agent_on()
    if not a.empty:
        await demo.fill()
    print(f"ready {demo.url}", flush=True)

    lines: asyncio.Queue[str] = asyncio.Queue()
    loop = asyncio.get_running_loop()

    def read() -> None:
        for line in sys.stdin:
            loop.call_soon_threadsafe(lines.put_nowait, line)
        loop.call_soon_threadsafe(lines.put_nowait, "quit")  # whoever started us is gone

    threading.Thread(target=read, daemon=True).start()
    while (line := await lines.get()).strip() != "quit":
        if line.strip():
            await demo.command(line)
    await demo.agent_off()
    await demo.stop_server()
    demo.state.cleanup()


if __name__ == "__main__":
    asyncio.run(main())
