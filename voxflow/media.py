"""MPRIS media ducking/pausing helper for Live Transcribe & Command Mode."""

from __future__ import annotations

import shutil
import subprocess


def _playerctl_available() -> bool:
    return shutil.which("playerctl") is not None


def pause_playing_media() -> list[str]:
    """Pause currently playing MPRIS players and return their names so only those resume."""
    if not _playerctl_available():
        return []
    paused: list[str] = []
    try:
        res = subprocess.run(["playerctl", "-l"], capture_output=True, text=True, timeout=1.0)
        for player in (res.stdout or "").splitlines():
            name = player.strip()
            if not name:
                continue
            st = subprocess.run(
                ["playerctl", "-p", name, "status"],
                capture_output=True,
                text=True,
                timeout=1.0,
            )
            if (st.stdout or "").strip() == "Playing":
                subprocess.run(["playerctl", "-p", name, "pause"], capture_output=True, timeout=1.0)
                paused.append(name)
    except Exception:
        pass
    return paused


def resume_media(players: list[str]) -> None:
    if not players or not _playerctl_available():
        return
    for name in players:
        try:
            subprocess.run(["playerctl", "-p", name, "play"], capture_output=True, timeout=1.0)
        except Exception:
            pass
