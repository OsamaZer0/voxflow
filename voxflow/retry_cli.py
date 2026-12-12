"""Retry & recovery CLI for re-transcribing the last saved WAV recording."""

from __future__ import annotations

import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from .config import RECORDINGS_DIR, SOUNDS_DIR

PROXY_URL = "http://127.0.0.1:18290/v1/audio/transcriptions"


def _notify(title: str, message: str, urgency: str = "normal") -> None:
    try:
        subprocess.Popen(["notify-send", "-a", "VoxFlow", "-u", urgency, title, message])
    except Exception:
        pass


def _play_sound(name: str) -> None:
    wav = SOUNDS_DIR / name
    if wav.exists():
        try:
            subprocess.Popen(["aplay", "-q", str(wav)])
        except Exception:
            pass


def find_target_wav() -> Path | None:
    failed = RECORDINGS_DIR / "last_failed.wav"
    latest = RECORDINGS_DIR / "latest.wav"
    if failed.exists() and failed.stat().st_size > 1000:
        return failed
    if latest.exists() and latest.stat().st_size > 1000:
        return latest
    return None


def build_multipart(fields: dict[str, str], files: dict[str, tuple[str, bytes, str]]) -> tuple[bytes, str]:
    boundary = "----VoxFlowRetry" + hex(int(time.time() * 1000))[2:]
    body = bytearray()
    for name, value in fields.items():
        body.extend(f"--{boundary}\r\n".encode())
        body.extend(f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode())
        body.extend(str(value).encode("utf-8"))
        body.extend(b"\r\n")
    for name, (filename, file_bytes, content_type) in files.items():
        body.extend(f"--{boundary}\r\n".encode())
        body.extend(f'Content-Disposition: form-data; name="{name}"; filename="{filename}"\r\n'.encode())
        body.extend(f"Content-Type: {content_type}\r\n\r\n".encode())
        body.extend(file_bytes)
        body.extend(b"\r\n")
    body.extend(f"--{boundary}--\r\n".encode())
    return bytes(body), f"multipart/form-data; boundary={boundary}"


def paste_text(text: str) -> None:
    p = subprocess.Popen(["wl-copy"], stdin=subprocess.PIPE)
    p.communicate(input=text.encode("utf-8"), timeout=2)
    time.sleep(0.08)
    try:
        subprocess.run(["wtype", "-M", "ctrl", "-k", "v", "-m", "ctrl"], check=True, timeout=2)
    except Exception:
        pass


def main() -> int:
    target_wav = find_target_wav()
    if not target_wav:
        _notify("⚠️ لا يوجد تسجيل سابق", "لم يتم العثور على ملف تسجيل صوتي لإعادة تحويله.", "low")
        return 1

    _play_sound("start.wav")
    body, content_type = build_multipart(
        {"model": "whisper-large-v3"},
        {"file": ("audio.wav", target_wav.read_bytes(), "audio/wav")},
    )
    req = urllib.request.Request(
        PROXY_URL,
        data=body,
        headers={"Content-Type": content_type, "Authorization": "Bearer local"},
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=90) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            text = (data.get("text") or "").strip()
            if text:
                paste_text(text)
                _play_sound("complete.wav")
                failed = RECORDINGS_DIR / "last_failed.wav"
                if failed.exists():
                    failed.unlink(missing_ok=True)
                _notify("✅ تم استرجاع التسجيل", text[:160])
                return 0
            _notify("⚠️ لا يوجد كلام مكتشف", "لم يتم رصد كلمات واضحة في التسجيل.")
            return 1
    except (urllib.error.HTTPError, Exception) as e:
        _play_sound("error.wav")
        _notify("❌ فشلت إعادة المحاولة", str(e)[:120], "critical")
        return 1
