"""The music app's volume in Windows itself (the same slider as in the Volume Mixer).

Pear 3.12.1 answers its own volume command with "done" and changes nothing, so this is what the host's slider moves."""
from __future__ import annotations

import logging
from collections.abc import Iterator
from typing import Any

log = logging.getLogger("agent.volume")
APPS = {"youtube music.exe", "youtube-music.exe", "pear desktop.exe", "pear-desktop.exe", "pear.exe"}


class WindowsVolume:
    def __init__(self) -> None:
        import comtypes
        import psutil
        from pycaw import pycaw

        self._com, self._ps, self._caw = comtypes, psutil, pycaw

    def _sessions(self) -> Iterator[Any]:
        """The app's sound on every output that's on: it may not be playing through the default one."""
        caw = self._caw
        outputs = caw.AudioUtilities.GetDeviceEnumerator().EnumAudioEndpoints(0, 1)  # playback, active
        for i in range(outputs.GetCount()):
            manager = outputs.Item(i).Activate(caw.IAudioSessionManager2._iid_, self._com.CLSCTX_ALL, None)
            sessions = manager.QueryInterface(caw.IAudioSessionManager2).GetSessionEnumerator()
            for j in range(sessions.GetCount()):
                s = sessions.GetSession(j).QueryInterface(caw.IAudioSessionControl2)
                try:
                    name = self._ps.Process(s.GetProcessId()).name().lower()
                except self._ps.Error:
                    continue
                if name in APPS:
                    yield s.QueryInterface(caw.ISimpleAudioVolume)

    def get(self) -> int | None:
        """0-100, or None while the app hasn't made a sound since it was opened (Windows has no slider for it yet)."""
        try:
            levels = [0 if v.GetMute() else round(v.GetMasterVolume() * 100) for v in self._sessions()]
        except (OSError, self._com.COMError) as e:
            log.debug("could not read the volume: %s", e)
            return None
        return max(levels, default=None)

    def set(self, volume: int) -> bool:
        """False if there is nothing to turn up or down yet."""
        found = False
        try:
            for v in self._sessions():
                v.SetMasterVolume(max(0, min(100, volume)) / 100, None)
                if volume > 0:
                    v.SetMute(0, None)
                found = True
        except (OSError, self._com.COMError) as e:
            log.warning("could not set the volume: %s", e)
            return False
        return found


def windows_volume() -> WindowsVolume | None:
    try:
        return WindowsVolume()
    except Exception as e:  # noqa: BLE001 - not Windows, or not installed: the player's own control is tried instead
        log.warning("no Windows volume control (%r). Run agent\\setup.ps1 again to install it.", e)
        return None
