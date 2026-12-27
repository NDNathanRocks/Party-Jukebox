# Party Jukebox

Guests scan a QR code on the TV, add songs from their phones (search, Spotify or YouTube links, shared playlists) and vote on what plays next. The TV shows the official music video with time-synced lyrics.

### [Download for Windows](https://ndnathanrocks.github.io/Party-Jukebox/)

You need Windows 11, YouTube Music Premium, and everyone on the same Wi-Fi. The app sets up the rest, including [Pear Desktop](https://github.com/pear-devs/pear-desktop), which plays the music. Everything runs on your PC: no accounts, and guests can't look in once they've left.

![The TV screen, with lyrics, the queue and a code to scan](site/img/tv.webp)

Party Jukebox is unofficial. It isn't connected to YouTube, Google, Spotify or Pear Desktop, and can stop working when one of them changes something. [MIT licence](LICENSE) · [Changes](CHANGELOG.md) · [Security](SECURITY.md)

---

# For developers

The same server and agent run in two ways:

```
 Windows app    phones and TV ──http/ws on your Wi-Fi──▶ one program: server + agent ──▶ Pear Desktop ──▶ speakers

 Hosted         phones and TV ──https/wss──▶ server on Render ◀──wss (outbound)── agent on your PC ──▶ Pear Desktop
```

- **Hosting it yourself:** [DEPLOY.md](DEPLOY.md) · **Why it's built this way:** [DECISIONS.md](DECISIONS.md)

## Pieces

| Folder | What | Notes |
|---|---|---|
| `server/` | FastAPI app: rules engine, conductor, realtime hub, guest/host/agent APIs | Python 3.13, single process, state in memory, backed up to the agent |
| `web/` | React + Vite: guest phone app (`/`), TV (`/tv`), host (`/host`) | about 80 KB of script gzipped for guests, fonts included in the app, installable PWA with an Android share target |
| `agent/` | Home agent: connects *out* to the cloud and drives Pear | `start-agent.cmd`, auto-start at login, mock player for testing |
| `desktop/` | The Windows app: server and agent in one program, setup window, installer | pywebview, PyInstaller, Inno Setup |
| `site/` | The downloads page | static, GitHub Pages |
| `sim/` | Party simulation: 20 guests, hours of play, failures injected | see [docs/SIM_REPORT.md](docs/SIM_REPORT.md) |
| `docs/` | Match-rate report, simulation report, agent protocol | |

## Main choices (short version)

- **Python + FastAPI on the server.** The best unofficial YouTube Music library (`ytmusicapi`) is Python, and FastAPI handles WebSockets natively. The rules engine (`server/app/engine.py`) is pure Python with no I/O, so it's easy to test and to reuse.
- **React + Vite on the front end.** Small bundles, code-split per screen. The TV screen and the phone join flow (`web/src/shared/`, `web/src/tv/`) are written so they can be lifted into Jingle Freeze.
- **Render free tier** for hosting. It runs a single long-lived process with native WebSockets, deploys from git, and costs $0. Its catch is that the free instance sleeps after 15 minutes idle and has no disk. The agent pings the server every 4 minutes, so it stays awake as long as the agent is running, and it stores the server's state snapshots so a restart loses nothing. Details in DECISIONS.md.
- **A home agent instead of opening ports.** Your PC only makes outbound connections. It's authenticated with a bearer token, reconnects by itself, and carries on through the next dozen songs on its own if the internet drops.
- **Unofficial libraries sit behind interfaces:** `MusicCatalog` (YouTube Music), `SpotifySource` (Web API, or the keyless embed page), and `Player` (Pear or mock). Swap one file if YouTube changes something.

## Local development

```powershell
powershell -ExecutionPolicy Bypass -File agent\setup.ps1      # creates .venv, installs Python deps
.venv\Scripts\pip install -r server\requirements-dev.txt
cd web; npm ci; npm run build; cd ..

# server (fake offline catalogue; drop CATALOG=fake to use real YouTube Music)
$env:CATALOG="fake"; cd server; ..\.venv\Scripts\python -m uvicorn app.main:app --port 8000
# agent with the mock player (another terminal)
cd agent; ..\.venv\Scripts\python -m jukebox_agent --server http://127.0.0.1:8000 --player mock
# or the real player: --player pear
```

The quickest way to see all of it is a pretend party, with made-up songs and nothing leaving your PC:

```powershell
.venv\Scripts\python server\tools\demo_party.py     # then open http://127.0.0.1:8100, /tv and /host (PIN: demo)
```

With the server and agent started by hand, open http://127.0.0.1:8000 (guest), `/tv` and `/host` (PIN from `HOST_PIN` in `.env.local`; without one, nobody can sign in). For hot reload, run `npm run dev` in `web/` (it proxies to :8000).

### The Windows app

```powershell
.venv\Scripts\pip install -r desktop\requirements.txt -r desktop\requirements-build.txt
cd desktop; ..\.venv\Scripts\python -m jukebox_desktop --player mock --catalog fake   # a window with a pretend player
cd ..; .venv\Scripts\pyinstaller --noconfirm --distpath dist --workpath build desktop\party-jukebox.spec
```

**Releasing:** set the version in `desktop/jukebox_desktop/__init__.py`, `agent/jukebox_agent/agent.py` and `web/package.json` (a test checks that they match), add it to `CHANGELOG.md`, and push a tag such as `v1.0.1`. GitHub builds the installer, installs and runs it, and drafts a release. Try the draft, then publish it.

## Tests

```powershell
.venv\Scripts\python -m ruff check .                     # lint
cd server; ..\.venv\Scripts\python -m pytest -q -n 4     # rules, ordering, links, matching, lyrics, restarts, full houses
..\.venv\Scripts\python tools\match_report.py           # live matching accuracy vs real Spotify/YouTube links
cd ..\desktop; ..\.venv\Scripts\python -m pytest -q                     # the Windows app: network guard, Pear setup, updates
cd ..\web; npm run lint; npm test; npm run build
npm run e2e                                             # phones, host and TV in a real browser (needs Chrome and a build)
cd ..; .venv\Scripts\python sim\party_sim.py             # 3 simulated party hours with failures (~8 min)
```

Latest results: link matching gave the guest the right song for **94%** of 168 real links, and was **98.7%** precise when it picked on its own ([report](docs/MATCH_REPORT.md)).

In the committed simulation run ([report](docs/SIM_REPORT.md)), across player drops, agent drops and a server restart, **no songs were lost**, the restore was exact, and the per-guest limit held. It also recorded **8 s of silence and 1 autoplay intrusion** while the agent was cut off from the cloud. That led to the agent's offline autopilot, which an integration test now covers (`test_agent_autopilot_when_cloud_unreachable`). The full rerun after that fix was stopped at 1h30 of 3h because the PC ran low on memory; up to then it showed 0 s of silence. Rerun it with `.venv\Scripts\python sim\party_sim.py`.
