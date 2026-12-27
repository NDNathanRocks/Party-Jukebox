"""The app's settings: one small file, with secrets made on this PC the first time."""
from __future__ import annotations

import json
import logging
import os
import secrets
from pathlib import Path
from typing import Any

log = logging.getLogger("desktop.store")
PORT = 8420


def _fresh() -> dict[str, Any]:
    return {
        "agent_token": secrets.token_urlsafe(32),
        "secret_key": secrets.token_hex(32),
        "pin": f"{secrets.randbelow(10**6):06}",
        "port": PORT,
        "network": "",  # the adapter the host picked; empty: the one that leads to the internet
        "pear_exe": "",  # where the host said Pear is; empty: look for it
        "signed_in": False,  # the host says so: Pear has no way to ask
        "open_pear": True,
        "check_updates": True,
    }


class Store:
    def __init__(self, path: Path):
        self.path = path
        self.data = _fresh()
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            saved = {}
        except (OSError, ValueError) as e:  # cut off by a power cut, say: better new secrets than no party
            log.warning("settings unreadable, starting over: %r", e)
            saved = {}
        if isinstance(saved, dict):
            self.data |= {k: v for k, v in saved.items()
                          if k in self.data and type(v) is type(self.data[k]) and (v != "" or self.data[k] == "")}
        if not 1024 <= self.data["port"] <= 65535:
            self.data["port"] = PORT
        self._save()

    def __getitem__(self, key: str) -> Any:
        return self.data[key]

    def set(self, **changes: Any) -> None:
        if any(self.data[k] != v for k, v in changes.items()):
            self.data |= changes
            self._save()

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)
