"""Settings from environment variables. Secrets never live in the repo."""
from __future__ import annotations

import logging
import os
import secrets
from dataclasses import dataclass, field
from pathlib import Path

from .models import CHRISTMAS_HITS


def _load_env_files() -> None:
    """Load .env.local / .env from the repo root for local dev (no extra dependency)."""
    root = Path(__file__).resolve().parents[2]
    for name in (".env.local", ".env"):
        p = root / name
        if not p.exists():
            continue
        for line in p.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_env_files()
log = logging.getLogger("jukebox")

# PINs that have been printed in this (public) repository. They still work, so nobody is locked out on
# the night, but the host page keeps asking for a new one.
PUBLISHED_PINS = {"mistletoe"}


def _secret(name: str) -> str:
    """A required secret. Never fall back to a value from the source: a missing one gets a random value, so
    a forgotten setting locks people out instead of letting everyone in."""
    v = os.environ.get(name, "").strip()
    if v:
        return v
    log.warning("%s is not set: using a random one, so nobody can sign in with it. See .env.example", name)
    return secrets.token_urlsafe(24)


PARTY_PLAYLIST = "https://open.spotify.com/playlist/37i9dQZF1DX7F6T2n2fegs"  # Spotify's "Throwback Party"


def _default_filler() -> str:
    """What plays when nobody has asked for anything. render.yaml used to put the Christmas playlist in the
    settings, so finding it there says nothing about what the host wants (they can still pick it on /host)."""
    v = os.environ.get("FILLER_URL")
    return PARTY_PLAYLIST if v is None or CHRISTMAS_HITS in v else v


@dataclass
class Settings:
    host_pin: str = field(default_factory=lambda: _secret("HOST_PIN"))
    agent_token: str = field(default_factory=lambda: _secret("AGENT_TOKEN"))
    secret_key: str = field(default_factory=lambda: os.environ.get("SECRET_KEY") or secrets.token_hex(32))
    public_url: str = field(default_factory=lambda: os.environ.get("PUBLIC_URL", "").rstrip("/"))
    spotify_client_id: str = field(default_factory=lambda: os.environ.get("SPOTIFY_CLIENT_ID", ""))
    spotify_client_secret: str = field(default_factory=lambda: os.environ.get("SPOTIFY_CLIENT_SECRET", ""))
    default_filler_url: str = field(default_factory=_default_filler)
    fallback_url: str = field(default_factory=lambda: os.environ.get("FALLBACK_URL", ""))
    static_dir: str = field(default_factory=lambda: os.environ.get(
        "STATIC_DIR", str(Path(__file__).resolve().parents[2] / "web" / "dist")))
    catalog: str = field(default_factory=lambda: os.environ.get("CATALOG", "ytmusic"))  # ytmusic | fake
    lyrics: str = field(default_factory=lambda: os.environ.get("LYRICS", "lrclib"))  # lrclib | off
    preload_seconds: float = field(default_factory=lambda: float(os.environ.get("PRELOAD_SECONDS", "12")))

    api_docs: bool = field(default_factory=lambda: os.environ.get("API_DOCS", "") == "1")
    # Render (behind Cloudflare) vouches for the caller's address in CF-Connecting-IP; anyone else could fake it.
    on_render: bool = field(default_factory=lambda: bool(os.environ.get("RENDER")))

    @property
    def pin_is_published(self) -> bool:
        return self.host_pin.strip().lower() in PUBLISHED_PINS


settings = Settings()
