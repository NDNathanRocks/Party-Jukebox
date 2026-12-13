"""Party simulation: ~20 fake guests over a few simulated hours, with failures.

    .venv/Scripts/python sim/party_sim.py                 # 3 simulated hours at 24x (~8 min)
    .venv/Scripts/python sim/party_sim.py --hours 1 --speed 30

What it does
  * Runs the real server (offline fake catalogue) and the real agent code with a
    mock player whose songs play ``speed`` times faster than real time.
  * 20 guests join, search and add songs, paste Spotify links, pick from shared
    playlists, vote, vote to skip, and remove their own songs, with bursts.
  * Chaos: the player drops and comes back at random, the agent loses its
    connection to the cloud twice, and the server restarts once (state must come
    back from the agent's snapshot).

What it checks (and prints as a report)
  * Silence: seconds the player sat idle while it was connected and had music to play.
  * Autoplay intrusions: YouTube "radio" songs that slipped in instead of ours.
  * No lost songs: every accepted song is played, still queued, or was removed on purpose.
  * Rules held: nobody ever had more than the per-guest limit waiting.
  * Server errors in the log.
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import random
import socket
import sys
import time
from collections import Counter
from pathlib import Path

import httpx
import uvicorn

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))
sys.path.insert(0, str(ROOT / "agent"))

from app.catalog.fake import TRACKS, FakeCatalog, FakeSpotify  # noqa: E402
from app.config import Settings  # noqa: E402
from app.main import create_app  # noqa: E402
from jukebox_agent.agent import Agent  # noqa: E402
from jukebox_agent.players.mock import MockPlayer  # noqa: E402

TOKEN = "sim-token"
NAMES = ["Ana", "Ben", "Chloe", "Dev", "Ella", "Finn", "Grace", "Hugo", "Isla", "Jack", "Kira", "Leo",
         "Maya", "Noah", "Omar", "Priya", "Quinn", "Rosa", "Sam", "Tara"]
QUERIES = ["christmas", "last christmas", "jingle", "queen", "dancing", "mariah", "snow", "santa", "abba",
           "britney", "uptown funk", "september", "africa", "toto", "valerie", "levitating", "wham", "bieber",
           "sleigh ride", "rudolph", "espresso", "hey ya", "take on me", "mr brightside", "super long jam"]


class ErrorCounter(logging.Handler):
    def __init__(self):
        super().__init__(logging.ERROR)
        self.records: list[str] = []

    def emit(self, record):
        if record.name == "asyncio" and "10054" in self.format(record):
            return  # Windows socket-reset noise when we kill connections on purpose
        self.records.append(self.format(record)[:300])


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class Sim:
    def __init__(self, hours: float, speed: float, seed: int, state_dir: Path):
        self.hours, self.speed = hours, speed
        self.rng = random.Random(seed)
        self.t0 = time.time()
        self.port = free_port()
        self.url = f"http://127.0.0.1:{self.port}"
        self.state_dir = state_dir
        self.player = MockPlayer(speed=speed, chaos=0.0, autoplay=True, seed=seed)
        self.server = None
        self.server_task = None
        self.agent = None
        self.agent_task = None
        self.app = None
        self.guests: dict[str, dict] = {}
        self.accepted: dict[str, str] = {}  # item_id -> title
        self.removed: set[str] = set()
        self.outcomes = Counter()
        self.silence = 0.0
        self.max_waiting_seen = 0
        self.player_down = 0.0
        self.events: list[str] = []

    def sim_clock(self) -> float:
        return self.t0 + (time.time() - self.t0) * self.speed

    def sim_elapsed(self) -> float:
        return (time.time() - self.t0) * self.speed

    def log(self, msg: str) -> None:
        h = self.sim_elapsed() / 3600
        line = f"[{int(h):d}h{int(h * 60) % 60:02d}] {msg}"
        self.events.append(line)
        print(line, flush=True)

    # ------------------------------------------------------------ infra
    async def start_server(self):
        cfg = Settings(agent_token=TOKEN, host_pin="mistletoe", catalog="fake", lyrics="off", default_filler_url="",
                       static_dir=str(self.state_dir / "nostatic"), secret_key="s" * 32,
                       preload_seconds=max(12.0, self.speed * 1.6))
        self.app = create_app(cfg, catalog=FakeCatalog(), spotify=FakeSpotify(), lyrics=None, clock=self.sim_clock)
        party = self.app.state.party
        # filler so there is never silence
        party.engine.filler.name = "Sim filler"
        party.engine.filler.tracks = [t for t in TRACKS[:27]]
        self.server = uvicorn.Server(uvicorn.Config(self.app, host="127.0.0.1", port=self.port, log_level="warning"))
        self.server_task = asyncio.create_task(self.server.serve())
        while not self.server.started:
            await asyncio.sleep(0.05)

    async def stop_server(self):
        self.server.should_exit = True
        await self.server_task

    async def start_agent(self):
        self.agent = Agent(self.url, TOKEN, self.player, self.state_dir / "agent", keepalive_seconds=999)
        self.agent_task = asyncio.create_task(self.agent.run())

    async def stop_agent(self):
        self.agent.stop()
        await self.agent_task

    @property
    def party(self):
        return self.app.state.party

    # ------------------------------------------------------------ guests
    async def join_all(self, c: httpx.AsyncClient):
        for i, n in enumerate(NAMES):
            r = await c.post("/api/join", json={"name": n}, headers={"X-Forwarded-For": f"10.0.0.{i + 1}"})
            r.raise_for_status()
            self.guests[n] = {"X-Guest-Id": r.json()["guest_id"], "X-Forwarded-For": f"10.0.0.{i + 1}"}

    async def guest_turn(self, c: httpx.AsyncClient, name: str):
        h = self.guests[name]
        roll = self.rng.random()
        try:
            if roll < 0.30:
                q = self.rng.choice(QUERIES)
                r = await c.get("/api/search", params={"q": q}, headers=h)
                if r.status_code != 200:
                    self.outcomes[f"search_{r.status_code}"] += 1
                    return
                res = [x for x in r.json()["results"] if not x.get("status")] or r.json()["results"]
                if res:
                    await self.add(c, h, self.rng.choice(res[:5])["ref"])
            elif roll < 0.40:
                sid = "".join(self.rng.choice("abcdefghijklmnopqrstuvwxyz0123456789") for _ in range(22))
                r = await c.post("/api/resolve", json={"text": f"listen!! https://open.spotify.com/track/{sid}?si=x"}, headers=h)
                if r.status_code == 200 and r.json().get("track"):
                    await self.add(c, h, r.json()["track"]["ref"])
                else:
                    self.outcomes[f"resolve_{r.status_code}"] += 1
            elif roll < 0.43:
                r = await c.post("/api/resolve", json={"text": "https://open.spotify.com/playlist/37i9dQZF1DX0Yxoavh5qJV"}, headers=h)
                if r.status_code == 200:
                    items = r.json()["items"]
                    picks = [i["ref"] for i in self.rng.sample(items, 4)]
                    r2 = await c.post("/api/add_many", json={"refs": picks}, headers=h)
                    for x in r2.json().get("results", []):
                        if x.get("ok"):
                            self.accepted[x["item_id"]] = x["title"]
                            self.outcomes["added"] += 1
                        else:
                            self.outcomes[f"rule:{x.get('code') or x.get('kind')}"] += 1
            elif roll < 0.85:
                st = (await c.get("/api/state", headers=h)).json()
                votable = [q for q in st["queue"] if not q.get("locked") and not q.get("filler") and not q.get("mine")]
                for q in self.rng.sample(votable, min(len(votable), self.rng.randint(1, 3))):
                    v = 1 if self.rng.random() < 0.8 else -1
                    r = await c.post("/api/vote", json={"item_id": q["id"], "value": v}, headers=h)
                    self.outcomes["vote" if r.status_code == 200 else f"vote_{r.status_code}"] += 1
            elif roll < 0.92:
                st = (await c.get("/api/state", headers=h)).json()
                np = st.get("now_playing")
                if np and np.get("source") != "guest" or (np and self.rng.random() < 0.25):
                    r = await c.post("/api/skip", json={"on": True}, headers=h)
                    if r.status_code == 200 and r.json().get("skipped"):
                        self.outcomes["skips"] += 1
                        self.log(f"vote-skip: {np['title']}")
            elif roll < 0.95:
                st = (await c.get("/api/state", headers=h)).json()
                mine = [q for q in st["queue"] if q.get("mine") and not q.get("locked")]
                if mine:
                    q = self.rng.choice(mine)
                    r = await c.post("/api/remove", json={"item_id": q["id"]}, headers=h)
                    if r.status_code == 200:
                        self.removed.add(q["id"])
                        self.outcomes["removed"] += 1
        except (httpx.HTTPError, OSError) as e:
            self.outcomes[f"http_error:{type(e).__name__}"] += 1

    async def add(self, c, h, ref):
        r = await c.post("/api/add", json={"ref": ref}, headers=h)
        d = r.json()
        if r.status_code == 200 and d.get("ok"):
            self.accepted[d["item_id"]] = d["title"]
            self.outcomes["added"] += 1
        elif r.status_code == 200 and d.get("kind") == "choose":
            self.outcomes["asked_to_choose"] += 1
        else:
            code = d.get("code") or (d.get("detail") or {}).get("code")
            self.outcomes[f"rule:{code}"] += 1

    # ------------------------------------------------------------ monitors
    async def monitor(self):
        last = time.time()
        while True:
            await asyncio.sleep(0.25)
            now = time.time()
            dt = (now - last) * self.speed
            last = now
            if not self.player.connected:
                self.player_down += dt
                continue
            if self.party and self.party.conductor.host_paused:
                continue
            idle = self.player.cur is None or not self.player.playing
            if idle and self.sim_elapsed() > 60:
                self.silence += dt
            for g in self.party.engine.guests.values():
                self.max_waiting_seen = max(self.max_waiting_seen, len(self.party.engine.waiting_for(g.id)))

    async def chaos(self):
        total = self.hours * 3600
        plan = sorted([
            (total * 0.15, "player_drop"), (total * 0.30, "agent_drop"), (total * 0.45, "player_drop"),
            (total * 0.55, "server_restart"), (total * 0.70, "agent_drop"), (total * 0.80, "player_drop"),
        ])
        for at, what in plan:
            while self.sim_elapsed() < at:
                await asyncio.sleep(0.2)
            if what == "player_drop":
                self.log("CHAOS: player disconnects for ~2 sim-minutes")
                self.player.connected = False
                self.player._down_until = time.monotonic() + 120 / self.speed
                if self.agent:
                    await self.agent.emit({"type": "player_status", "connected": False})
            elif what == "agent_drop":
                self.log("CHAOS: agent loses its connection to the cloud")
                await self.stop_agent()
                await asyncio.sleep(90 / self.speed)
                await self.start_agent()
            elif what == "server_restart":
                self.log("CHAOS: cloud server restarts (state must come back from the agent)")
                before = (len(self.party.engine.guests), len(self.party.engine.queue))
                await asyncio.sleep(4)  # let a snapshot land
                await self.stop_server()
                await self.start_server()
                for _ in range(200):
                    if self.party.link.connected and self.party.engine.guests:
                        break
                    await asyncio.sleep(0.1)
                after = (len(self.party.engine.guests), len(self.party.engine.queue))
                self.log(f"restored guests/queue: before={before} after={after}")
                self.outcomes["restore_ok" if after[0] == before[0] else "restore_FAILED"] += 1

    # ------------------------------------------------------------ main
    async def run(self):
        errs = ErrorCounter()
        logging.getLogger().addHandler(errs)
        await self.start_server()
        await self.start_agent()
        total = self.hours * 3600
        limits = httpx.Limits(max_connections=12, max_keepalive_connections=12)
        async with httpx.AsyncClient(base_url=self.url, timeout=20, limits=limits) as c:
            await self.join_all(c)
            self.log(f"{len(self.guests)} guests joined")
            mon = asyncio.create_task(self.monitor())
            chaos = asyncio.create_task(self.chaos())
            last_report = 0.0
            while self.sim_elapsed() < total:
                # activity comes in waves: busier in the middle of the party
                phase = self.sim_elapsed() / total
                busy = 0.4 + 0.6 * (1 - abs(phase - 0.5) * 2)
                active = [n for n in NAMES if self.rng.random() < busy * 0.35]
                await asyncio.gather(*(self.guest_turn(c, n) for n in active))
                await asyncio.sleep(max(0.15, 60 / self.speed / 2))  # ~2 guest waves per sim-minute
                if self.sim_elapsed() - last_report > 1800:
                    last_report = self.sim_elapsed()
                    e = self.party.engine
                    np = e.now_playing
                    self.log(f"status: queue={len(e.queue)} playing={np.track.title if np else None} "
                             f"({np.source if np else '-'}) silence={self.silence:.0f}s")
            mon.cancel()
            chaos.cancel()
        played = [vid for _, ev, vid in self.player.log if ev == "start"]
        autoplay = [v for v in played if v.startswith("auto")]
        e = self.party.engine
        queued_titles = {q.id for q in e.queue.values()}
        hist_items = len([h for h in e.history if h.source == "guest"])
        lost = [iid for iid in self.accepted if iid not in queued_titles and iid not in self.removed]
        # accepted items that left the queue must have been played (history / now playing / locked)
        played_ids = set()
        np = e.now_playing
        if np and np.item_id:
            played_ids.add(np.item_id)
        if e.locked_next:
            played_ids.add(e.locked_next.id)
        guest_tracks_played = {h.track.video_id for h in e.history if h.source == "guest"}
        accepted_titles = Counter(self.accepted.values())
        report = {
            "simulated_hours": self.hours,
            "songs_started_by_player": len(played),
            "guest_songs_played": hist_items,
            "songs_accepted": len(self.accepted),
            "still_queued_at_end": len(e.queue),
            "removed_by_guests": len(self.removed),
            "lost_songs": len(self.accepted) - hist_items - len(e.queue) - len(self.removed)
                          - (1 if np and np.source == "guest" else 0) - (1 if e.locked_next else 0),
            "autoplay_intrusions": len(autoplay),
            "silence_seconds_while_player_up": round(self.silence),
            "player_down_seconds": round(self.player_down),
            "max_waiting_per_guest_seen": self.max_waiting_seen,
            "server_errors_logged": len(errs.records),
        }
        await self.stop_agent()
        await self.stop_server()
        return report, self.outcomes, errs.records, guest_tracks_played, accepted_titles, lost


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--hours", type=float, default=3)
    ap.add_argument("--speed", type=float, default=24)
    ap.add_argument("--seed", type=int, default=7)
    args = ap.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    state = ROOT / "sim" / ".state"
    import shutil

    shutil.rmtree(state, ignore_errors=True)
    state.mkdir(parents=True)
    sim = Sim(args.hours, args.speed, args.seed, state)
    report, outcomes, errors, _, _, _ = asyncio.run(sim.run())
    print("\n==== PARTY SIMULATION REPORT ====")
    for k, v in report.items():
        print(f"{k:34} {v}")
    print("\nguest actions / rule outcomes:")
    for k, v in sorted(outcomes.items()):
        print(f"  {k:32} {v}")
    if errors:
        print("\nserver errors:")
        for e in errors[:10]:
            print("  ", e)
    ok = (report["autoplay_intrusions"] == 0 and report["lost_songs"] == 0 and report["server_errors_logged"] == 0
          and report["max_waiting_per_guest_seen"] <= 5 and outcomes.get("restore_FAILED", 0) == 0
          and report["silence_seconds_while_player_up"] < 120)
    print("\nRESULT:", "PASS" if ok else "CHECK ABOVE")
    out = ROOT / "docs" / "SIM_REPORT.md"
    lines = ["# Party simulation report", "", f"`python sim/party_sim.py --hours {args.hours} --speed {args.speed}` "
             f"on {time.strftime('%Y-%m-%d %H:%M')}: **{'PASS' if ok else 'CHECK'}**", "",
             "## Timeline", "", "```", *sim.events, "```", "", "## Results", "", "| Metric | Value |", "|---|---:|"]
    lines += [f"| {k.replace('_', ' ')} | {v} |" for k, v in report.items()]
    lines += ["", "## Guest actions and rule outcomes", "", "| Outcome | Count |", "|---|---:|"]
    lines += [f"| {k} | {v} |" for k, v in sorted(outcomes.items())]
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
