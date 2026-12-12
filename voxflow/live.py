"""Gemini Transcribe Live 1 WebSocket streaming daemon + client with Flow Styles, Snippets, and History."""

from __future__ import annotations

import asyncio
import base64
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import websockets

from .audio import boost_pcm, save_pcm_as_wav
from .config import (
    RECORDINGS_DIR,
    SOUNDS_DIR,
    load_dictionary,
    load_keys,
    load_settings,
    load_snippets,
    write_guide_state,
)
from .context import get_active_context
from .formatting import apply_flow_style, expand_snippets
from .history import log_dictation
from .media import pause_playing_media, resume_media

LIVE_MODEL = "gemini-transcribe-live-1"
MAX_SESSION_SECS = 540
CHUNK_BYTES = 3200  # 100ms @ 16kHz * 2 bytes/sample


def _runtime_dir() -> Path:
    xdg = os.environ.get("XDG_RUNTIME_DIR")
    return Path(xdg) if xdg else Path(f"/run/user/{os.getuid()}")


def get_sock_path() -> Path:
    return _runtime_dir() / "live-transcribe.sock"


def log(msg: str) -> None:
    sys.stderr.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}\n")
    sys.stderr.flush()


def play_sound(name: str) -> None:
    wav = SOUNDS_DIR / name
    if wav.exists():
        try:
            subprocess.Popen(["aplay", "-q", str(wav)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            pass


def paste_text(text: str) -> None:
    if not text:
        return
    try:
        p = subprocess.Popen(["wl-copy"], stdin=subprocess.PIPE)
        p.communicate(input=text.encode("utf-8"), timeout=2)
    except Exception as e:
        log(f"wl-copy failed: {e}")
        return
    time.sleep(0.07)
    try:
        subprocess.run(["wtype", "-M", "ctrl", "-k", "v", "-m", "ctrl"], check=True, timeout=2)
    except Exception as e:
        log(f"wtype paste failed (text still in clipboard): {e}")


class LiveSession:
    def __init__(self, gemini_key: str, vocab: list[str], mode_mode: str, mic_gain: float) -> None:
        self.gemini_key = gemini_key
        self.vocab = vocab
        self.transcribe_mode = mode_mode  # "SMART" or "VERBATIM"
        self.mic_gain = mic_gain
        self.stop_event = asyncio.Event()
        self.cancel_event = asyncio.Event()
        self.started_at = time.monotonic()
        self.parec_proc: asyncio.subprocess.Process | None = None
        self.pcm_all = bytearray()
        self.queue: asyncio.Queue[bytes | None] = asyncio.Queue()
        self.final_text = ""
        self.latest_interim = ""
        self.ws = None
        self.stopped_at: float | None = None
        self.paused_players: list[str] = []
        self.task: asyncio.Task | None = None

    async def start(self, pause_media: bool = True) -> None:
        if pause_media:
            self.paused_players = await asyncio.to_thread(pause_playing_media)
        self.parec_proc = await asyncio.create_subprocess_exec(
            "parec",
            "--format=s16le",
            "--rate=16000",
            "--channels=1",
            "--raw",
            "--latency-msec=100",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        self.task = asyncio.create_task(self._run())

    async def stop(self) -> tuple[str, int]:
        self.stopped_at = time.monotonic()
        self.stop_event.set()
        if self.parec_proc and self.parec_proc.returncode is None:
            try:
                self.parec_proc.terminate()
            except ProcessLookupError:
                pass
        if self.task:
            await self.task
        if self.paused_players:
            await asyncio.to_thread(resume_media, self.paused_players)
        dur_ms = int((self.stopped_at - self.started_at) * 1000)
        return (self.final_text or self.latest_interim).strip(), dur_ms

    async def cancel(self) -> None:
        self.cancel_event.set()
        self.stop_event.set()
        if self.parec_proc and self.parec_proc.returncode is None:
            try:
                self.parec_proc.terminate()
            except ProcessLookupError:
                pass
        await self.queue.put(None)
        if self.ws is not None:
            try:
                await self.ws.close()
            except Exception:
                pass
        if self.task:
            await self.task
        if self.paused_players:
            await asyncio.to_thread(resume_media, self.paused_players)

    async def _capture_loop(self) -> None:
        assert self.parec_proc and self.parec_proc.stdout
        buf = bytearray()
        try:
            while not self.stop_event.is_set():
                if time.monotonic() - self.started_at > MAX_SESSION_SECS:
                    log("Max session duration reached; auto-stopping.")
                    self.stop_event.set()
                    break
                try:
                    data = await asyncio.wait_for(self.parec_proc.stdout.read(CHUNK_BYTES), timeout=0.2)
                except asyncio.TimeoutError:
                    continue
                if not data:
                    break
                boosted = boost_pcm(data, gain=self.mic_gain)
                buf.extend(boosted)
                self.pcm_all.extend(boosted)
                while len(buf) >= CHUNK_BYTES:
                    await self.queue.put(bytes(buf[:CHUNK_BYTES]))
                    del buf[:CHUNK_BYTES]
            rest = await self.parec_proc.stdout.read()
            if rest:
                boosted = boost_pcm(rest, gain=self.mic_gain)
                buf.extend(boosted)
                self.pcm_all.extend(boosted)
            if buf:
                await self.queue.put(bytes(buf))
        except Exception as e:
            log(f"Audio capture error: {e}")
        finally:
            await self.queue.put(None)

    async def _run(self) -> None:
        capture_task = asyncio.create_task(self._capture_loop())
        url = (
            "wss://generativelanguage.googleapis.com/ws/"
            f"google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent?key={self.gemini_key}"
        )
        ws = None
        try:
            ws = await websockets.connect(url, family=socket.AF_INET, open_timeout=10, ping_interval=20)
            self.ws = ws
            audio_cfg: dict = {"mode": self.transcribe_mode, "languageCodes": []}
            if self.vocab:
                audio_cfg["customVocabulary"] = self.vocab[:200]
            setup = {
                "setup": {
                    "model": f"models/{LIVE_MODEL}",
                    "generationConfig": {"responseModalities": ["TEXT"]},
                    "inputAudioTranscription": audio_cfg,
                }
            }
            await ws.send(json.dumps(setup))
            ack = await asyncio.wait_for(ws.recv(), timeout=10)
            ack_str = ack.decode("utf-8", "ignore") if isinstance(ack, (bytes, bytearray)) else str(ack)
            if "setupComplete" not in ack_str:
                log(f"Unexpected setup response: {ack_str[:160]}")

            last_preview_at = 0.0
            last_preview = ""

            async def sender() -> None:
                while True:
                    chunk = await self.queue.get()
                    if chunk is None:
                        break
                    if self.cancel_event.is_set():
                        return
                    await ws.send(
                        json.dumps(
                            {
                                "realtimeInput": {
                                    "audio": {
                                        "data": base64.b64encode(chunk).decode("ascii"),
                                        "mimeType": "audio/pcm;rate=16000",
                                    }
                                }
                            }
                        )
                    )
                if not self.cancel_event.is_set():
                    await ws.send(json.dumps({"realtimeInput": {"audioStreamEnd": True}}))

            async def receiver() -> None:
                nonlocal last_preview_at, last_preview
                while not self.cancel_event.is_set():
                    if self.stop_event.is_set() and self.stopped_at and (time.monotonic() - self.stopped_at) > 6.5:
                        break
                    try:
                        raw = await asyncio.wait_for(ws.recv(), timeout=1.0)
                    except asyncio.TimeoutError:
                        if self.stop_event.is_set() and self.stopped_at and (time.monotonic() - self.stopped_at) > 6.0:
                            break
                        continue
                    except websockets.ConnectionClosed:
                        break

                    if isinstance(raw, (bytes, bytearray)):
                        raw = raw.decode("utf-8", "ignore")
                    msg = json.loads(raw)
                    sc = msg.get("serverContent") or {}
                    interim = (sc.get("interimInputTranscription") or {}).get("text")
                    if interim is not None and interim.strip():
                        self.latest_interim = interim.strip()
                        now = time.monotonic()
                        if not self.stop_event.is_set() and self.latest_interim != last_preview and (now - last_preview_at) > 0.18:
                            last_preview = self.latest_interim
                            last_preview_at = now
                            preview = last_preview[-110:] if len(last_preview) > 110 else last_preview
                            write_guide_state("live", "listening", "Live Transcribe  ·  جاري الاستماع لايف (F9 للإيقاف واللصق)", preview)

                    final_obj = sc.get("inputTranscription")
                    if final_obj is not None:
                        txt = (final_obj.get("text") or "").strip()
                        if txt:
                            if self.transcribe_mode == "VERBATIM":
                                self.final_text = f"{self.final_text} {txt}".strip()
                            else:
                                self.final_text = txt
                            if self.stop_event.is_set():
                                break

                    if self.stop_event.is_set() and (sc.get("turnComplete") or sc.get("generationComplete")):
                        if self.final_text:
                            break

            await asyncio.gather(sender(), receiver())
        except Exception as e:
            log(f"Live Transcribe WebSocket error: {e}")
            if not self.cancel_event.is_set():
                write_guide_state("live", "error", f"خطأ في الاتصال: {str(e)[:80]}")
        finally:
            if not capture_task.done():
                self.stop_event.set()
                await capture_task
            if ws:
                try:
                    await ws.close()
                except Exception:
                    pass
            await asyncio.to_thread(save_pcm_as_wav, bytes(self.pcm_all), RECORDINGS_DIR / "latest_live.wav")


class LiveTranscribeDaemon:
    def __init__(self) -> None:
        self.session: LiveSession | None = None
        self.last_toggle_at = 0.0
        self.lock = asyncio.Lock()

    async def handle_cmd(self, cmd: str) -> str:
        async with self.lock:
            now = time.monotonic()
            if cmd == "status":
                return "recording" if self.session else "idle"

            if cmd == "toggle":
                if now - self.last_toggle_at < 0.35:
                    return "debounced"
                self.last_toggle_at = now
                cmd = "stop" if self.session else "start"

            if cmd == "start":
                if self.session:
                    return "already_recording"
                keys = load_keys()
                gem_key = (keys.get("gemini_key") or "").strip()
                if not gem_key:
                    write_guide_state("live", "error", "مفتاح Gemini غير موجود في keys.json")
                    return "error:no_key"
                settings = load_settings()
                cleanup = str(settings.get("cleanup_level", "light"))
                live_mode = "VERBATIM" if cleanup == "none" else "SMART"
                gain = float(settings.get("mic_gain_live", 2.5))
                pause_media = bool(settings.get("pause_media_in_live", True))
                play_sound("start.wav")
                write_guide_state("live", "listening", "Live Transcribe  ·  جاري الاستماع لايف (اضغط F9 للإيقاف واللصق)")
                self.session = LiveSession(gem_key, load_dictionary(), live_mode, gain)
                await self.session.start(pause_media=pause_media)
                log(f"Live Transcribe started (mode={live_mode}, gain={gain})")
                return "started"

            if cmd == "stop":
                if not self.session:
                    return "idle"
                t_stop = time.monotonic()
                play_sound("stop.wav")
                write_guide_state(
                    "live",
                    "finalizing",
                    "Live Transcribe  ·  جاري الإنهاء واللصق...",
                    self.session.latest_interim[-110:],
                )
                sess = self.session
                self.session = None
                raw_text, dur_ms = await sess.stop()

                if raw_text:
                    settings = load_settings()
                    ctx = await get_active_context(settings)
                    final_text = raw_text
                    if settings.get("auto_snippets_enabled", True):
                        final_text = expand_snippets(final_text, load_snippets())
                    final_text = apply_flow_style(final_text, str(ctx.get("style") or "formal"))
                    await asyncio.to_thread(paste_text, final_text)
                    latency_ms = int((time.monotonic() - t_stop) * 1000)
                    await asyncio.to_thread(
                        log_dictation,
                        mode="live",
                        engine="gemini-live",
                        model=LIVE_MODEL,
                        raw_text=raw_text,
                        final_text=final_text,
                        app_class=str(ctx.get("app") or ""),
                        style=str(ctx.get("style") or ""),
                        cleanup_level=str(settings.get("cleanup_level", "light")),
                        duration_ms=dur_ms,
                        latency_ms=latency_ms,
                    )
                    write_guide_state("live", "done", f"✓ تم اللصق ({len(final_text)} حرف)")
                    log(f"Live Transcribe pasted ({len(final_text)} chars in {latency_ms}ms)")
                    return f"ok:{len(final_text)}"

                write_guide_state("live", "empty", "لم يتم التقاط كلام واضح")
                log("Live Transcribe stopped (empty)")
                return "empty"

            if cmd == "cancel":
                if not self.session:
                    return "idle"
                sess = self.session
                self.session = None
                await sess.cancel()
                write_guide_state("live", "cancelled", "تم إلغاء Live Transcribe")
                log("Live Transcribe cancelled")
                return "cancelled"

            return "unknown_cmd"


async def run_daemon() -> None:
    sock_path = get_sock_path()
    sock_path.parent.mkdir(parents=True, exist_ok=True)
    if sock_path.exists():
        sock_path.unlink()

    write_guide_state("live", "idle", "")
    daemon = LiveTranscribeDaemon()

    async def client_cb(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            data = await asyncio.wait_for(reader.readline(), timeout=2.0)
            cmd = data.decode("utf-8", "ignore").strip().lower()
            res = await daemon.handle_cmd(cmd)
            writer.write((res + "\n").encode("utf-8"))
            await writer.drain()
        except Exception as e:
            log(f"Socket handler error: {e}")
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass

    server = await asyncio.start_unix_server(client_cb, path=str(sock_path))
    os.chmod(sock_path, 0o600)
    log(f"Live Transcribe Daemon listening on {sock_path}")
    async with server:
        await server.serve_forever()


def send_client_cmd(cmd: str) -> int:
    sock_path = get_sock_path()
    if not sock_path.exists():
        sys.stderr.write("live-transcribe daemon is not running\n")
        write_guide_state("live", "error", "خدمة Live Transcribe غير شغالة")
        return 1
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(15.0)
        s.connect(str(sock_path))
        s.sendall((cmd + "\n").encode("utf-8"))
        resp = s.recv(1024).decode("utf-8", "ignore").strip()
        if cmd == "status":
            print(resp)
        return 0


def main() -> None:
    if len(sys.argv) < 2:
        print("Usage: live-transcribe <daemon|toggle|start|stop|cancel|status>")
        sys.exit(2)
    cmd = sys.argv[1].lower()
    if cmd == "daemon":
        try:
            asyncio.run(run_daemon())
        except KeyboardInterrupt:
            pass
    elif cmd in ("toggle", "start", "stop", "cancel", "status"):
        sys.exit(send_client_cmd(cmd))
    else:
        print("Unknown command:", cmd)
        sys.exit(2)
