"""Pear Desktop on this PC: finding it, installing it, and switching on the plugin the jukebox drives it through."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import secrets
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, NamedTuple

import httpx
import psutil

log = logging.getLogger("desktop.pear")
NAMES = ("YouTube Music", "Pear Desktop")  # what it calls itself: folder, program and entry in Installed apps
EXES = {f"{n.lower()}.exe" for n in NAMES}
REPO = "pear-devs/pear-desktop"
DOWNLOADS = f"https://github.com/{REPO}/releases/latest"
MAX_INSTALLER = 400 * 1024 * 1024
PORT = 26538


class PearError(Exception):
    """Something to tell the host, in words."""


class Api(NamedTuple):
    ready: bool  # on, only for this PC, and asking before it lets a program in
    port: int


# ----------------------------------------------------------------- finding it
def _registered() -> list[Path]:
    if sys.platform != "win32":
        return []
    import winreg

    out = []
    base = r"Software\Microsoft\Windows\CurrentVersion\Uninstall"
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(hive, base) as root:
                for i in range(winreg.QueryInfoKey(root)[0]):
                    try:
                        with winreg.OpenKey(root, winreg.EnumKey(root, i)) as k:
                            if str(winreg.QueryValueEx(k, "DisplayName")[0]).startswith(NAMES):
                                out.append(Path(str(winreg.QueryValueEx(k, "DisplayIcon")[0]).rsplit(",", 1)[0].strip('"')))
                    except OSError:
                        continue
        except OSError:
            continue
    return out


def find(saved: str = "") -> Path | None:
    programs = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs"
    usual = [programs / d / f"{n}.exe" for n in NAMES for d in ("youtube-music", "pear-desktop", n)]
    for p in ([Path(saved)] if saved else []) + _registered() + usual:
        if p.name.lower() in EXES and p.is_file():
            return p
    return None


def running() -> list[psutil.Process]:
    return [p for p in psutil.process_iter(["name"]) if (p.info["name"] or "").lower() in EXES]


def launch(exe: Path) -> None:
    os.startfile(exe)  # noqa: S606 - the program the host installed; not tied to ours, so it stays open after us


def close(procs: list[psutil.Process], patience: float = 8) -> None:
    """Ask it to close, as the X would, so it saves what it's doing. Only then insist."""
    pids = {p.pid for p in procs}
    for p in procs:
        try:
            if p.ppid() not in pids:
                subprocess.run(["taskkill", "/PID", str(p.pid)], capture_output=True, check=False,  # noqa: S603, S607
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except psutil.Error:
            continue
    _, left = psutil.wait_procs(procs, timeout=patience)
    for p in left:
        try:
            p.kill()
        except psutil.Error:
            continue
    if psutil.wait_procs(left, timeout=5)[1]:
        raise PearError("YouTube Music didn't close. Close it yourself, then try again.")


# ----------------------------------------------------------------- its settings
def config_path() -> Path:
    base = Path(os.environ.get("APPDATA", ""))
    return next((base / n / "config.json" for n in NAMES if (base / n / "config.json").is_file()), base / NAMES[0] / "config.json")


def _load(cfg: Path) -> dict[str, Any]:
    """Raises PearError for anything but the layout we know: then we don't write to it either."""
    try:
        data = json.loads(cfg.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise PearError("YouTube Music's settings can't be read.") from e
    plugins = data.get("plugins", {}) if isinstance(data, dict) else None
    if not isinstance(plugins, dict) or not isinstance(plugins.get("api-server", {}), dict):
        raise PearError("YouTube Music's settings look different from what this version knows.")
    return data


def read_api(cfg: Path) -> Api:
    a = _load(cfg).get("plugins", {}).get("api-server", {})
    port = a.get("port", PORT)
    # Its own defaults, once it's on: every network this PC is on, and a new signing key at each start.
    ready = (a.get("enabled") is True and a.get("hostname") in ("127.0.0.1", "localhost") and not a.get("useHttps")
             and a.get("authStrategy", "AUTH_AT_FIRST") == "AUTH_AT_FIRST" and bool(a.get("secret")))
    return Api(ready, port if type(port) is int and 0 < port < 65536 else PORT)


def configure(cfg: Path) -> None:
    """Switch the API plugin on, for this PC only. Pear must be closed: it writes its settings when it quits."""
    data = _load(cfg)
    a = data.setdefault("plugins", {}).setdefault("api-server", {})
    a |= {"enabled": True, "hostname": "127.0.0.1", "useHttps": False, "authStrategy": "AUTH_AT_FIRST",
          "port": read_api(cfg).port, "secret": a.get("secret") or secrets.token_hex(24)}
    backup = cfg.with_name("config.before-party-jukebox.json")
    if not backup.exists():
        shutil.copy2(cfg, backup)
    tmp = cfg.with_suffix(".party-jukebox.tmp")
    tmp.write_text(json.dumps(data, indent="\t", ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, cfg)


def wait_for_config(timeout: float = 40) -> Path:
    """The first start writes it."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        cfg = config_path()
        if cfg.is_file():
            return cfg
        time.sleep(0.5)
    raise PearError("YouTube Music didn't finish starting. Open it once, then try again.")


# ----------------------------------------------------------------- installing it
async def fetch_installer(folder: Path, http: httpx.AsyncClient) -> Path:
    """Pear's own installer from its own releases, kept only if it is the file GitHub says was published."""
    part = folder / "pear-setup.part"
    try:
        r = await http.get(f"https://api.github.com/repos/{REPO}/releases/latest")
        r.raise_for_status()
        asset = next((a for a in r.json()["assets"] if re.search(r"web-setup.*\.exe$", a["name"], re.I)), None)
        if not asset or not str(asset.get("digest") or "").startswith("sha256:") \
                or not asset["browser_download_url"].startswith(f"https://github.com/{REPO}/"):
            raise PearError("Pear's download has moved. Get it from its own page instead.")
        folder.mkdir(parents=True, exist_ok=True)
        sha, size = hashlib.sha256(), 0
        async with http.stream("GET", asset["browser_download_url"], follow_redirects=True) as s:
            s.raise_for_status()
            with part.open("wb") as f:
                async for chunk in s.aiter_bytes():
                    size += len(chunk)
                    if size > MAX_INSTALLER:
                        raise PearError("Pear's download is larger than it should be, so it was stopped.")
                    sha.update(chunk)
                    f.write(chunk)
        if sha.hexdigest() != asset["digest"].removeprefix("sha256:").lower():
            raise PearError("The download didn't match what Pear published, so it was deleted. Try again.")
        return part.replace(folder / "Pear-Desktop-Setup.exe")
    except (httpx.HTTPError, KeyError, TypeError, ValueError, OSError) as e:
        log.warning("could not download Pear: %r", e)
        raise PearError("The download didn't work. Check the internet connection, or get it from Pear's own page.") from e
    finally:
        part.unlink(missing_ok=True)


def other_agent() -> bool:
    """An agent from the source version (start-agent.cmd): two of them on one Pear undo each other's work."""
    for p in psutil.process_iter(["name"]):
        try:
            if (p.info["name"] or "").lower().startswith("python") and "jukebox_agent" in p.cmdline():
                return True
        except psutil.Error:
            continue
    return False
