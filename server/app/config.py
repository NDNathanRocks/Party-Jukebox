"""Settings from environment variables. Secrets never live in the repo."""
from __future__ import annotations

import os
import secrets
from dataclasses import dataclass, field
from pathlib import Path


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


@dataclass
class Settings:
    host_pin: str = field(default_factory=lambda: os.environ.get("HOST_PIN", "mistletoe"))
    agent_token: str = field(default_factory=lambda: os.environ.get("AGENT_TOKEN", "dev-agent-token"))
    secret_key: str = field(default_factory=lambda: os.environ.get("SECRET_KEY") or secrets.token_hex(32))
    public_url: str = field(default_factory=lambda: os.environ.get("PUBLIC_URL", "").rstrip("/"))
    spotify_client_id: str = field(default_factory=lambda: os.environ.get("SPOTIFY_CLIENT_ID", ""))
    spotify_client_secret: str = field(default_factory=lambda: os.environ.get("SPOTIFY_CLIENT_SECRET", ""))
    default_filler_url: str = field(default_factory=lambda: os.environ.get(
        "FILLER_URL", "https://open.spotify.com/playlist/37i9dQZF1DX0Yxoavh5qJV"))
    fallback_url: str = field(default_factory=lambda: os.environ.get("FALLBACK_URL", ""))
    static_dir: str = field(default_factory=lambda: os.environ.get(
        "STATIC_DIR", str(Path(__file__).resolve().parents[2] / "web" / "dist")))
    catalog: str = field(default_factory=lambda: os.environ.get("CATALOG", "ytmusic"))  # ytmusic | fake
    lyrics: str = field(default_factory=lambda: os.environ.get("LYRICS", "lrclib"))  # lrclib | off
    preload_seconds: float = field(default_factory=lambda: float(os.environ.get("PRELOAD_SECONDS", "12")))

    @property
    def dev_mode(self) -> bool:
        return self.agent_token == "dev-agent-token"


settings = Settings()
