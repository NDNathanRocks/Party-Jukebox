"""The licences of everything inside the packaged program, in full: most of them ask for that.

    python desktop/notices.py OUT.txt"""
from __future__ import annotations

import json
import re
import sys
from importlib.metadata import PackageNotFoundError, distribution
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FILE = re.compile(r"(^|/)(licen[cs]e|copying|notice|authors)[^/]*$", re.I)


def python_packages() -> list[str]:
    """What desktop/requirements.txt brings in, and what that brings in."""
    todo = [line.split("==")[0].split("[")[0].strip() for f in ("server", "agent", "desktop")
            for line in (ROOT / f / "requirements.txt").read_text().splitlines() if "==" in line and line[0] not in "#-"]
    todo += ["uvloop", "watchfiles", "httptools", "python-dotenv", "PyYAML", "pyinstaller"]
    seen: dict[str, str] = {}
    while todo:
        name = todo.pop()
        key = re.sub(r"[-_.]+", "-", name).lower()
        if key in seen:
            continue
        try:
            d = distribution(name)
        except PackageNotFoundError:  # for another system
            continue
        seen[key] = name
        todo += [re.split(r"[^A-Za-z0-9._-]", r, maxsplit=1)[0] for r in d.requires or [] if "extra ==" not in r]
    return sorted(seen.values(), key=str.lower)


def main(out: Path) -> None:
    parts = ["Party Jukebox includes the software below. Thank you to everyone who made it.\n"]
    python = Path(sys.base_prefix) / "LICENSE.txt"
    if python.exists():
        parts.append(f"Python {sys.version.split()[0]}\n\n{python.read_text(encoding='utf-8', errors='replace')}")
    for name in python_packages():
        d = distribution(name)
        texts = [f.locate().read_text(encoding="utf-8", errors="replace") for f in d.files or []
                 if FILE.search(f.as_posix()) and f.suffix not in (".py", ".pyc") and f.locate().is_file()]
        license_ = d.metadata.get("License-Expression") or d.metadata.get("License") or "see its project page"
        parts.append(f"{d.metadata['Name']} {d.version}\n\n" + ("\n\n".join(texts) or license_))
    web = json.loads((ROOT / "web" / "package.json").read_text())["dependencies"]
    for name in web:
        folder = ROOT / "web" / "node_modules" / name
        texts = [f.read_text(encoding="utf-8", errors="replace") for f in sorted(folder.iterdir()) if FILE.search(f.name)]
        parts.append(f"{name} {json.loads((folder / 'package.json').read_text(encoding='utf-8'))['version']}\n\n" + "\n\n".join(texts))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(f"\n{'=' * 78}\n".join(parts), encoding="utf-8")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
