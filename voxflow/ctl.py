"""Unified dictation coordinator: mutual exclusion, Command Mode, File Import, Retry, and Learn."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from .config import SOUNDS_DIR, write_guide_state, xdg_runtime_dir
from .context import read_selection_or_clipboard
from .history import get_history, learn_from_correction

PROXY_BASE = "http://127.0.0.1:18290"


def _play(name: str) -> None:
    wav = SOUNDS_DIR / name
    if wav.exists():
        try:
            subprocess.Popen(["aplay", "-q", str(wav)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            pass


def voxtype_state() -> str:
    p = xdg_runtime_dir() / "voxtype" / "state"
    try:
        return p.read_text(encoding="utf-8").strip() or "idle"
    except Exception:
        return "idle"


def live_status() -> str:
    try:
        r = subprocess.run(["live-transcribe", "status"], capture_output=True, text=True, timeout=1.5)
        return (r.stdout or "").strip() or "idle"
    except Exception:
        return "idle"


def _cmd_pid_file() -> Path:
    return xdg_runtime_dir() / "voxflow-command.pid"


def _cmd_wav_file() -> Path:
    return xdg_runtime_dir() / "voxflow-command.wav"


def _cmd_meta_file() -> Path:
    return xdg_runtime_dir() / "voxflow-command.json"


def command_active() -> bool:
    pf = _cmd_pid_file()
    if not pf.exists():
        return False
    try:
        pid = int(pf.read_text(encoding="utf-8").strip())
        os.kill(pid, 0)
        return True
    except Exception:
        pf.unlink(missing_ok=True)
        return False


def cancel_command_mode() -> None:
    pf = _cmd_pid_file()
    if pf.exists():
        try:
            pid = int(pf.read_text(encoding="utf-8").strip())
            os.kill(pid, signal.SIGTERM)
        except Exception:
            pass
        pf.unlink(missing_ok=True)
    _cmd_wav_file().unlink(missing_ok=True)
    _cmd_meta_file().unlink(missing_ok=True)


def _paste_text(text: str) -> None:
    if not text:
        return
    p = subprocess.Popen(["wl-copy"], stdin=subprocess.PIPE)
    p.communicate(input=text.encode("utf-8"), timeout=2)
    time.sleep(0.07)
    try:
        subprocess.run(["wtype", "-M", "ctrl", "-k", "v", "-m", "ctrl"], check=True, timeout=2)
    except Exception:
        pass


def _post_command(wav_bytes: bytes, source_text: str) -> str:
    boundary = "----VoxFlowCmd" + hex(int(time.time() * 1000))[2:]
    body = bytearray()
    body.extend(f"--{boundary}\r\n".encode())
    body.extend(b'Content-Disposition: form-data; name="source_text"\r\n\r\n')
    body.extend(source_text.encode("utf-8"))
    body.extend(b"\r\n")
    body.extend(f"--{boundary}\r\n".encode())
    body.extend(b'Content-Disposition: form-data; name="file"; filename="cmd.wav"\r\nContent-Type: audio/wav\r\n\r\n')
    body.extend(wav_bytes)
    body.extend(f"\r\n--{boundary}--\r\n".encode())

    req = urllib.request.Request(
        f"{PROXY_BASE}/v1/command",
        data=bytes(body),
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=45) as resp:
        data = json.loads(resp.read().decode("utf-8"))
        return (data.get("text") or "").strip()


def handle_command_toggle() -> int:
    if command_active():
        _play("stop.wav")
        pf = _cmd_pid_file()
        try:
            pid = int(pf.read_text(encoding="utf-8").strip())
            os.kill(pid, signal.SIGTERM)
        except Exception:
            pass
        pf.unlink(missing_ok=True)
        time.sleep(0.15)

        wav_path = _cmd_wav_file()
        meta_path = _cmd_meta_file()
        source_text = ""
        if meta_path.exists():
            try:
                source_text = json.loads(meta_path.read_text(encoding="utf-8")).get("source_text", "")
            except Exception:
                pass

        if not wav_path.exists() or wav_path.stat().st_size < 2000:
            write_guide_state("command", "empty", "Command Mode  ·  لم يتم التقاط أمر")
            return 0

        write_guide_state("command", "finalizing", "Command Mode  ·  جاري تنفيذ الأمر...")
        try:
            out_text = _post_command(wav_path.read_bytes(), source_text)
            if out_text:
                _paste_text(out_text)
                write_guide_state("command", "done", f"✓ تم تنفيذ الأمر ({len(out_text)} حرف)")
            else:
                write_guide_state("command", "empty", "Command Mode  ·  لم يتم التقاط أمر")
        except Exception as e:
            write_guide_state("command", "error", f"خطأ في Command Mode: {str(e)[:60]}")
        finally:
            wav_path.unlink(missing_ok=True)
            meta_path.unlink(missing_ok=True)
        return 0

    # Ensure mutual exclusion before starting Command Mode
    if voxtype_state() in ("recording", "streaming"):
        subprocess.run(["voxtype", "record", "cancel"], stderr=subprocess.DEVNULL, timeout=2)
    if live_status() == "recording":
        subprocess.run(["live-transcribe", "cancel"], stderr=subprocess.DEVNULL, timeout=3)

    source_text, src_kind = read_selection_or_clipboard()
    if not source_text:
        hist = get_history(limit=1)
        if hist:
            source_text = hist[0].get("final_text") or ""
            src_kind = "last_dictation"

    wav_path = _cmd_wav_file()
    meta_path = _cmd_meta_file()
    wav_path.unlink(missing_ok=True)
    meta_path.write_text(json.dumps({"source_text": source_text, "source": src_kind}), encoding="utf-8")

    _play("start.wav")
    preview = (
        f"نص محدد ({len(source_text)} حرف): {source_text[:70]}"
        if source_text
        else "بدون نص محدد — قُل الأمر مباشرة"
    )
    write_guide_state("command", "listening", "Command Mode  ·  قول أمر التعديل (Alt+Shift+C للتنفيذ)", preview)

    proc = subprocess.Popen(
        ["parec", "--format=s16le", "--rate=16000", "--channels=1", "--file-format=wav", str(wav_path)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    _cmd_pid_file().write_text(str(proc.pid), encoding="utf-8")
    return 0


def transcribe_file_cli(path_str: str) -> int:
    req = urllib.request.Request(
        f"{PROXY_BASE}/v1/transcribe-file",
        data=json.dumps({"path": path_str}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=180) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            print(data.get("text", ""))
            return 0
    except urllib.error.HTTPError as e:
        sys.stderr.write(e.read().decode("utf-8", "ignore") + "\n")
        return 1


def main() -> int:
    if len(sys.argv) < 2:
        print("Usage: dictation-ctl <live-toggle|voxtype <start|stop|toggle>|command-toggle|retry|transcribe-file <path>|learn <orig> <edited>>")
        return 2

    action = sys.argv[1]

    if action == "live-toggle":
        if command_active():
            cancel_command_mode()
        vst = voxtype_state()
        if vst in ("recording", "streaming"):
            subprocess.run(["voxtype", "record", "cancel"], stderr=subprocess.DEVNULL, timeout=2)
            write_guide_state("live", "info", "تم إيقاف Voxtype — بدء Live Transcribe...")
        elif vst == "transcribing":
            write_guide_state("voxtype", "info", "Voxtype جاري المعالجة حالياً، انتظر لحظة...")
            return 0
        subprocess.run(["live-transcribe", "toggle"], check=False)
        return 0

    if action == "voxtype" and len(sys.argv) >= 3:
        sub = sys.argv[2]
        if sub in ("start", "toggle"):
            if command_active():
                cancel_command_mode()
            if live_status() == "recording":
                subprocess.run(["live-transcribe", "cancel"], stderr=subprocess.DEVNULL, timeout=3)
        subprocess.run(["omarchy-dictation", sub], check=False)
        return 0

    if action == "command-toggle":
        return handle_command_toggle()

    if action == "retry":
        if voxtype_state() != "idle" or live_status() == "recording" or command_active():
            write_guide_state("voxtype", "info", "أوقف التسجيل الحالي أولاً قبل إعادة المحاولة")
            return 0
        write_guide_state("voxtype", "retrying", "إعادة إرسال آخر تسجيل محفوظ...")
        proc = subprocess.run(["voxtype-retry"], check=False)
        if proc.returncode == 0:
            write_guide_state("voxtype", "done", "✓ تمت إعادة المحاولة واللصق")
        else:
            write_guide_state("voxtype", "error", "تعذرت إعادة المحاولة")
        return proc.returncode

    if action == "transcribe-file" and len(sys.argv) >= 3:
        return transcribe_file_cli(sys.argv[2])

    if action == "learn" and len(sys.argv) >= 4:
        added = learn_from_correction(sys.argv[2], sys.argv[3])
        print("Learned terms:", added)
        return 0

    return 2
