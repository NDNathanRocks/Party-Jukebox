# Windows Release Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans (the owner approved starting; executed natively).

**Goal:** An installable Windows app that runs the whole jukebox on the host's PC, a GitHub release, and a downloads page.

**Architecture:** `desktop/jukebox_desktop` runs the unchanged FastAPI server and home agent in one process on a background
asyncio thread, wrapped in a local-network-only ASGI guard. A WebView2 window shows a new lazy `/setup` route of the web app.

**Tech Stack:** Python 3.13, pywebview 6.2.1, psutil, PyInstaller 6.22.3, Inno Setup, React, GitHub Actions and Pages.

**Spec:** `docs/superpowers/specs/2026-12-27-windows-release-design.md`

## Global Constraints

- Core behaviour (`server/`, `agent/`, guest, TV and host pages) doesn't change on Render; all existing suites stay green.
- Port 8420 or next free, remembered. Data in `%LOCALAPPDATA%\PartyJukebox\desktop`. Version `1.0.0` everywhere.
- IPv4 only; this PC and its own subnet only. Firewall rule: `localsubnet`, all profiles.
- Never touch Pear's settings, or close it, without a click from the host. Back up `config.json` first.
- No paid services, telemetry or bundled secrets.

## Findings from the risk checks

- YouTube refuses many official videos on `http://127.0.0.1` but plays them on `http://localhost`: the TV always uses `localhost`.
- Pear accepts an edited `config.json`, but doesn't persist its signing secret: write a random one if missing.
- A frozen pywebview + uvicorn + ytmusicapi app works (35 MB).

## Review Focus

1. Wi-Fi changes mid-party: the QR on the TV follows without a reload (Task 3).
2. A second copy of the old agent drives the same Pear: the host is told (Task 2).
3. Pear's config is malformed or half-written: left byte-for-byte alone (Task 2).
4. Port taken by another program: the next one is used and remembered (Task 1).
5. Settings file damaged by a power cut: the app still starts, with new secrets (Task 1).

### Task 1: Settings, network and guard
**Files:** create `desktop/jukebox_desktop/{__init__,store,net}.py`, `desktop/pytest.ini`, `desktop/tests/test_net_store.py`
**Produces:** `Store(path)` with `.data`, `.set(**kw)`; `net.addresses() -> list[Address(name, ip, network)]`, `net.pick(addrs, saved, route) -> Address | None`,
`net.bind(port) -> socket`, `net.LocalOnly(app, port, addrs: Callable[[], list[Address]])`
- [ ] Tests: LAN caller 200; internet, other-subnet and IPv6 callers 403; bad Host 403; foreign Origin 403; WebSocket refused the
  same way; `/tv` on `127.0.0.1` redirects to `localhost`; VPN and virtual adapters skipped; taken port moves on; damaged settings recover
- [ ] Implement, pass, commit

### Task 2: Pear and updates
**Files:** create `desktop/jukebox_desktop/{pear,updates}.py`, `desktop/tests/test_pear_updates.py`
**Produces:** `pear.find(saved) -> Path | None`, `pear.running() -> list[Process]`, `pear.read_api(cfg) -> Api | None`, `pear.configure(cfg)`,
`pear.close(procs)`, `pear.fetch_installer(dir, http) -> Path`, `pear.other_agents() -> bool`, `updates.newer(http) -> str | None`
- [ ] Tests: only the plugin's keys change; first backup kept; malformed or odd config untouched; wrong SHA-256 deletes the file;
  missing digest refused; `1.10.0 > 1.9.0`
- [ ] Implement, pass, commit

### Task 3: The app
**Files:** create `desktop/jukebox_desktop/{app,__main__}.py`, `desktop/tests/test_app.py`; modify `server/app/main.py` (TV state gets `join_url`),
`web/src/tv/Tv.tsx` (use it), `web/src/shared/types.ts`
**Produces:** `Desktop(store, player, dist)` with `run()`, `state()`, `do(action, value)`; `GET /api/desktop/state`, `POST /api/desktop/do`
- [ ] Tests: end to end with the mock player (healthz shows agent and player, a guest joins, adds, song plays); desktop API needs this PC
  and the secret; changing the PIN signs hosts out; a crashed agent restarts; address change reaches the TV state
- [ ] Implement, pass, commit

### Task 4: Setup window
**Files:** create `web/src/setup/{Setup.tsx,setup.css}`; modify `web/src/main.tsx`, `web/src/guest/Add.tsx` (no paste key without clipboard)
- [ ] Browser test with the real desktop server and the mock player; existing e2e green; commit

### Task 5: Installer
**Files:** create `desktop/{requirements.txt,party-jukebox.spec,installer.iss,smoke.ps1,build.ps1,make_icon.py}`
- [ ] Build; run the frozen app headless with the mock player; `/healthz` and `/` answer; commit

### Task 6: Release, page and docs
**Files:** create `.github/workflows/{checks,release,pages}.yml`, `.github/dependabot.yml`, `.github/ISSUE_TEMPLATE/bug.yml`, `LICENSE`,
`THIRD_PARTY_NOTICES.md`, `CHANGELOG.md`, `SECURITY.md`, `site/`; modify `README.md`
- [ ] Page checked in a browser at phone and desktop widths; workflows run on GitHub; draft release's installer tested
- [ ] Whole-branch review, then a pull request. The owner merges, and approves publishing.
