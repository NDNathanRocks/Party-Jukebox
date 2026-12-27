# pyinstaller desktop/party-jukebox.spec   (build the web app first)
import re
import subprocess
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules
from PyInstaller.utils.win32.versioninfo import (FixedFileInfo, StringFileInfo, StringStruct, StringTable, VarFileInfo, VarStruct,
                                                 VSVersionInfo)

here = Path(SPECPATH)
root = here.parent
version = re.search(r'VERSION = "(.+)"', (here / "jukebox_desktop" / "__init__.py").read_text())[1]
numbers = (*map(int, version.split(".")), 0)
if not (root / "web" / "dist" / "index.html").exists():
    raise SystemExit("Build the web app first: cd web && npm run build")

notices = root / "build" / "THIRD_PARTY_NOTICES.txt"
subprocess.run([sys.executable, str(here / "notices.py"), str(notices)], check=True)

info = VSVersionInfo(
    ffi=FixedFileInfo(filevers=numbers, prodvers=numbers),
    kids=[StringFileInfo([StringTable("040904B0", [
        StringStruct("ProductName", "Party Jukebox"), StringStruct("FileDescription", "Party Jukebox"),
        StringStruct("FileVersion", version), StringStruct("ProductVersion", version),
        StringStruct("LegalCopyright", "MIT License")])]), VarFileInfo([VarStruct("Translation", [1033, 1200])])])

a = Analysis(
    [str(here / "run.py")],
    pathex=[str(here), str(root / "server"), str(root / "agent")],
    datas=[(str(root / "web" / "dist"), "web/dist"), (str(root / "LICENSE"), "."), (str(notices), "."),
           *collect_data_files("ytmusicapi")],
    # imported by name, or only once they're needed
    hiddenimports=[*collect_submodules("app"), *collect_submodules("jukebox_agent"), *collect_submodules("winrt"),
                   *collect_submodules("uvicorn"), "pycaw.pycaw"],
    excludes=["tkinter", "PIL", "numpy", "pytest"],
)
exe = EXE(PYZ(a.pure), a.scripts, exclude_binaries=True, name="PartyJukebox", icon=str(here / "icon.ico"), console=False, upx=False,
          version=info)
COLLECT(exe, a.binaries, a.datas, name="PartyJukebox", upx=False)
