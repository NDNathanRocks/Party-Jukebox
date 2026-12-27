"""Where the music app really is in the song, from Windows (what the media keys' pop-up shows).

Pear announces a new song only once it has fetched the cover, 1 to 3 s after the song began, and after a song that
followed another by itself its own positions still count from the last one. Windows' are right in both cases."""
from __future__ import annotations

import datetime
import logging
from typing import Any, NamedTuple

log = logging.getLogger("agent.clock")
APPS = ("youtube-music", "youtube music", "pear-desktop", "pear desktop")
PLAYING = 4


class Reading(NamedTuple):
    position: float  # at this moment
    length: float  # of the song (or video) it's in
    playing: bool


class WindowsClock:
    def __init__(self) -> None:
        import winrt.windows.foundation  # noqa: F401 - the control module needs both when it's used
        import winrt.windows.foundation.collections  # noqa: F401
        from winrt.windows.media import control

        self._api = control.GlobalSystemMediaTransportControlsSessionManager
        self._manager: Any = None

    async def open(self) -> None:
        self._manager = await self._api.request_async()

    def read(self) -> Reading | None:
        if not self._manager:
            return None
        try:
            for s in self._manager.get_sessions():
                if not any(a in s.source_app_user_model_id.lower() for a in APPS):
                    continue
                t, info = s.get_timeline_properties(), s.get_playback_info()
                playing = bool(info) and int(info.playback_status) == PLAYING
                pos = t.position.total_seconds()
                if playing:
                    pos += max(0.0, (datetime.datetime.now(datetime.UTC) - t.last_updated_time).total_seconds())
                return Reading(pos, t.end_time.total_seconds(), playing)
        except (OSError, OverflowError, ValueError) as e:
            log.debug("could not read the position: %s", e)
        return None


def windows_clock() -> WindowsClock | None:
    try:
        return WindowsClock()
    except Exception as e:  # noqa: BLE001 - not Windows, or not installed: the player's announcements have to do
        log.warning("no Windows song clock (%r): lyrics may be late. Run agent\\setup.ps1 again to install it.", e)
        return None
