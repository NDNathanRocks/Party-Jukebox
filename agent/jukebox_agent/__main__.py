"""Run the home agent:  python -m jukebox_agent [--player pear|mock]

Configuration comes from environment variables or agent/agent.env:
  SERVER_URL   e.g. https://party-jukebox.onrender.com
  AGENT_TOKEN  must match the server's AGENT_TOKEN
  PEAR_URL     default http://127.0.0.1:26538
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import os
from logging.handlers import RotatingFileHandler
from pathlib import Path

from .agent import Agent, load_catalog

HERE = Path(__file__).resolve().parent.parent  # agent/


def load_env_file(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def main() -> None:
    load_env_file(HERE / "agent.env")
    ap = argparse.ArgumentParser(description="Party Jukebox home agent")
    ap.add_argument("--server", default=os.environ.get("SERVER_URL", "http://127.0.0.1:8000"))
    ap.add_argument("--token", default=os.environ.get("AGENT_TOKEN", "dev-agent-token"))
    ap.add_argument("--player", choices=["pear", "mock"], default=os.environ.get("PLAYER", "pear"))
    ap.add_argument("--pear-url", default=os.environ.get("PEAR_URL", "http://127.0.0.1:26538"))
    ap.add_argument("--mock-speed", type=float, default=1.0)
    ap.add_argument("--mock-chaos", type=float, default=0.0)
    ap.add_argument("--state-dir", default=str(HERE / "state"))
    ap.add_argument("--no-catalog", action="store_true", help="don't offer catalogue lookups to the server")
    args = ap.parse_args()

    state = Path(args.state_dir)
    state.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    sh = logging.StreamHandler()
    sh.setFormatter(fmt)
    fh = RotatingFileHandler(state / "agent.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    fh.setFormatter(fmt)
    root.addHandler(sh)
    root.addHandler(fh)
    logging.getLogger("httpx").setLevel(logging.WARNING)

    class _NoWinResetNoise(logging.Filter):
        """Windows asyncio logs a traceback whenever a server closes an idle connection (WinError 10054)."""

        def filter(self, record: logging.LogRecord) -> bool:
            return not (record.name == "asyncio" and record.exc_info and isinstance(record.exc_info[1], ConnectionResetError))

    logging.getLogger("asyncio").addFilter(_NoWinResetNoise())

    if args.player == "pear":
        from .players.pear import PearPlayer

        player = PearPlayer(args.pear_url, state_dir=state)
    else:
        from .players.mock import MockPlayer

        player = MockPlayer(speed=args.mock_speed, chaos=args.mock_chaos)

    agent = Agent(args.server, args.token, player, state, catalog=None if args.no_catalog else load_catalog())
    logging.getLogger("agent").info("Party Jukebox agent -> %s (player: %s)", args.server, args.player)
    try:
        asyncio.run(agent.run())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
