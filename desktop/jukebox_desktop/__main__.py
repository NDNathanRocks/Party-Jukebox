"""Party Jukebox for Windows.  From source:  python -m jukebox_desktop  (in desktop/)"""
from __future__ import annotations

import argparse
import asyncio
import ctypes
import logging
import os
import sys
import threading
import webbrowser
from logging.handlers import RotatingFileHandler
from pathlib import Path

FROZEN = getattr(sys, "frozen", False)
ROOT = Path(sys._MEIPASS) if FROZEN else Path(__file__).resolve().parents[2]
TITLE = "Party Jukebox"
CLOSE = "Closing this stops the jukebox: guests can't add songs any more. Close it?"
IN_BROWSER = ("Party Jukebox is running, and its page is open in your browser.\n\n"
              "Leave this message open during the party. Clicking OK stops the jukebox.")


def data_dir() -> Path:
    return Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "PartyJukebox" / "desktop"


def start_log(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(folder / "jukebox.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    handlers: list[logging.Handler] = [handler] + ([logging.StreamHandler()] if sys.stderr else [])
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s", handlers=handlers)
    logging.getLogger("httpx").setLevel(logging.WARNING)  # it logs whole addresses

    class NoResetNoise(logging.Filter):
        """asyncio on Windows logs a traceback each time a phone drops its connection."""

        def filter(self, r: logging.LogRecord) -> bool:
            return not (r.exc_info and isinstance(r.exc_info[1], ConnectionResetError))

    logging.getLogger("asyncio").addFilter(NoResetNoise())


def say(text: str) -> None:
    if sys.platform == "win32":
        ctypes.windll.user32.MessageBoxW(None, text, TITLE, 0x40)


class OnlyOne:
    """A second start shows the window that's open instead of a second jukebox."""

    def __init__(self) -> None:
        k = self.k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateEventW.restype = ctypes.c_void_p
        k.SetEvent.argtypes = [ctypes.c_void_p]
        k.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        self.mutex = k.CreateMutexW(None, False, "PartyJukeboxRunning")  # the installer asks to close us first
        self.event = k.CreateEventW(None, False, False, "Local\\PartyJukeboxShow")
        self.first = ctypes.get_last_error() != 183  # ERROR_ALREADY_EXISTS
        if not self.first:
            k.SetEvent(self.event)

    def when_asked(self, show) -> None:
        def wait() -> None:
            while self.k.WaitForSingleObject(self.event, 0xFFFFFFFF) == 0:
                show()

        threading.Thread(target=wait, daemon=True).start()


def has_webview2() -> bool:
    import winreg

    key = r"Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
    for hive, base in ((winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node"), (winreg.HKEY_LOCAL_MACHINE, "SOFTWARE"),
                       (winreg.HKEY_CURRENT_USER, "Software")):
        try:
            with winreg.OpenKey(hive, rf"{base}\{key}") as k:
                if winreg.QueryValueEx(k, "pv")[0] not in ("", "0.0.0.0"):  # noqa: S104 - a version, not an address
                    return True
        except OSError:
            continue
    return False


class Background:
    """The jukebox on its own thread: the window needs the main one."""

    def __init__(self, make) -> None:
        self.make, self.app, self.error = make, None, None
        self.ready = threading.Event()
        self.thread = threading.Thread(target=self._run)

    def _run(self) -> None:
        from .app import awake

        async def main() -> None:
            self.loop = asyncio.get_running_loop()
            self.app = self.make()
            run = asyncio.create_task(self.app.run())
            up = asyncio.create_task(self.app.started.wait())
            await asyncio.wait({run, up}, return_when=asyncio.FIRST_COMPLETED)
            up.cancel()
            if not run.done():
                self.ready.set()
            await run

        try:
            with awake():
                asyncio.run(main())
        except Exception as e:  # noqa: BLE001
            logging.getLogger("desktop").exception("the jukebox stopped")
            self.error = e
        finally:
            self.ready.set()

    def start(self) -> bool:
        self.thread.start()
        self.ready.wait(60)
        return self.error is None and self.app is not None and self.app.started.is_set()

    def stop(self) -> None:
        if self.thread.is_alive():
            self.loop.call_soon_threadsafe(self.app.stop)
            self.thread.join(15)


def main() -> None:
    ap = argparse.ArgumentParser(prog="PartyJukebox")
    ap.add_argument("--headless", action="store_true", help="no window: for tests")
    ap.add_argument("--player", choices=["pear", "mock"], default="pear")
    ap.add_argument("--catalog", choices=["ytmusic", "fake"], default="ytmusic")
    ap.add_argument("--data-dir", type=Path, default=None)
    a = ap.parse_args()
    folder = a.data_dir or data_dir()
    start_log(folder)
    if not FROZEN:
        sys.path[:0] = [str(ROOT / "server"), str(ROOT / "agent")]

    only = None
    if not a.headless:
        only = OnlyOne()
        if not only.first:
            return

    from .store import Store

    store = Store(folder / "settings.json")
    os.environ.update(HOST_PIN=store["pin"], AGENT_TOKEN=store["agent_token"])  # the server module looks for them as it loads
    from .app import Desktop

    window = None

    def choose_file() -> str | None:
        import webview

        got = window.create_file_dialog(webview.FileDialog.OPEN, file_types=("Programs (*.exe)",)) if window else None
        return got[0] if got else None

    bg = Background(lambda: Desktop(store, ROOT / "web" / "dist", a.player, a.catalog, choose_file=choose_file))
    if not bg.start():
        bg.stop()
        if not a.headless:
            say(f"Party Jukebox couldn't start. Restart the PC and try again.\n\nIf it keeps happening, the log is here:\n{folder}")
        sys.exit(1)
    if a.headless:
        if sys.stdout:
            print(f"ready {bg.app.window_url}", flush=True)
        try:
            while bg.thread.is_alive():
                bg.thread.join(1)
        except KeyboardInterrupt:
            bg.stop()
        return

    try:
        if has_webview2():
            import webview

            window = webview.create_window(TITLE, bg.app.window_url, width=940, height=760, min_size=(560, 560),
                                           background_color="#151b38", confirm_close=True)
            only.when_asked(lambda: (window.restore(), window.show()))
            webview.start(localization={"global.quitConfirmation": CLOSE},
                          storage_path=str(folder / "window"), private_mode=False)
        else:  # part of Windows 11; without it, the browser does
            webbrowser.open(bg.app.window_url)
            only.when_asked(lambda: webbrowser.open(bg.app.window_url))
            say(IN_BROWSER)
    finally:
        bg.stop()


if __name__ == "__main__":
    main()
