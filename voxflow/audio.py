"""Audio extraction, RMS silence detection, PCM gain boost, OGG/Opus compression, and file import."""

from __future__ import annotations

import array
import asyncio
import io
import math
import struct
import subprocess
import time
import wave
from pathlib import Path

from .config import RECORDINGS_DIR


def extract_wav(body: bytes) -> bytes | None:
    """Extract the WAV payload from an HTTP multipart body or raw WAV bytes."""
    riff_idx = body.find(b"RIFF")
    if riff_idx != -1 and len(body) >= riff_idx + 8:
        size = struct.unpack("<I", body[riff_idx + 4 : riff_idx + 8])[0] + 8
        end = min(len(body), riff_idx + size)
        return body[riff_idx:end]
    return None


def wav_metrics(wav_bytes: bytes) -> tuple[float, float]:
    """Return (duration_secs, rms_16bit) for a WAV buffer."""
    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            frames = wf.getnframes()
            rate = max(1, wf.getframerate())
            sampwidth = wf.getsampwidth()
            pcm = wf.readframes(frames)
            dur = frames / rate
            if sampwidth != 2 or len(pcm) < 2:
                return dur, 0.0
            usable = len(pcm) - (len(pcm) % 2)
            samples = struct.unpack(f"<{usable // 2}h", pcm[:usable])
            if not samples:
                return dur, 0.0
            rms = math.sqrt(sum(s * s for s in samples) / len(samples))
            return dur, rms
    except Exception:
        return 0.0, 0.0


def boost_pcm(chunk: bytes, gain: float = 2.5) -> bytes:
    """Apply soft-clamped 16-bit signed PCM gain for quiet laptop microphones."""
    if not chunk or gain == 1.0:
        return chunk
    usable = len(chunk) - (len(chunk) % 2)
    if usable <= 0:
        return chunk
    arr = array.array("h")
    arr.frombytes(chunk[:usable])
    for i, s in enumerate(arr):
        v = int(s * gain)
        if v > 32767:
            v = 32767
        elif v < -32768:
            v = -32768
        arr[i] = v
    return arr.tobytes()


def cleanup_old_recordings(max_keep: int = 25, rec_dir: Path | None = None) -> None:
    target = rec_dir or RECORDINGS_DIR
    try:
        wavs = sorted(
            target.glob("rec_*.wav"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        for old in wavs[max_keep:]:
            try:
                old.unlink()
            except OSError:
                pass
    except Exception:
        pass


def save_audio_sync(body: bytes, rec_dir: Path | None = None) -> tuple[Path | None, bytes | None]:
    """Save raw WAV locally before network transmission (Audio Safe)."""
    target = rec_dir or RECORDINGS_DIR
    target.mkdir(parents=True, exist_ok=True)
    wav_bytes = extract_wav(body)
    if not wav_bytes:
        return None, None

    latest_path = target / "latest.wav"
    timestamp = time.strftime("%Y%m%d_%H%M%S")
    stamped_path = target / f"rec_{timestamp}.wav"
    try:
        latest_path.write_bytes(wav_bytes)
        stamped_path.write_bytes(wav_bytes)
        cleanup_old_recordings(rec_dir=target)
        return latest_path, wav_bytes
    except Exception:
        return None, wav_bytes


def save_pcm_as_wav(pcm_bytes: bytes, out_path: Path) -> None:
    if not pcm_bytes:
        return
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(out_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(pcm_bytes)


async def compress_to_ogg(wav_bytes: bytes, gain: float = 1.8) -> tuple[bytes, str, str]:
    """Normalize quiet voice audio and compress WAV to mono 16kHz 24kbps OGG/Opus."""
    af = f"highpass=f=80,acompressor=threshold=-22dB:ratio=3:attack=5:release=50,volume={gain:.2f}"
    try:
        proc = await asyncio.create_subprocess_exec(
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "wav",
            "-i",
            "pipe:0",
            "-af",
            af,
            "-c:a",
            "libopus",
            "-b:a",
            "24k",
            "-compression_level",
            "0",
            "-application",
            "voip",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-f",
            "ogg",
            "pipe:1",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, _ = await asyncio.wait_for(proc.communicate(input=wav_bytes), timeout=8.0)
        if proc.returncode == 0 and stdout and len(stdout) > 64:
            return stdout, "audio/ogg", "audio.ogg"
    except Exception:
        pass
    return wav_bytes, "audio/wav", "audio.wav"


def transcode_media_file_to_ogg_chunks(file_path: Path, segment_secs: int = 300) -> list[bytes]:
    """Convert any audio/video file to 24kbps mono OGG chunks (safe for long file imports)."""
    if not file_path.exists() or not file_path.is_file():
        raise FileNotFoundError(f"Audio file not found: {file_path}")

    # Probe duration cleanly
    probe = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(file_path),
        ],
        capture_output=True,
        text=True,
        timeout=10,
    )
    try:
        total_secs = max(0.0, float((probe.stdout or "0").strip()))
    except ValueError:
        total_secs = 0.0

    chunks: list[bytes] = []
    if total_secs <= segment_secs or total_secs == 0.0:
        proc = subprocess.run(
            [
                "ffmpeg",
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                str(file_path),
                "-vn",
                "-c:a",
                "libopus",
                "-b:a",
                "24k",
                "-compression_level",
                "0",
                "-application",
                "voip",
                "-ac",
                "1",
                "-ar",
                "16000",
                "-f",
                "ogg",
                "pipe:1",
            ],
            capture_output=True,
            timeout=60,
            check=True,
        )
        if proc.stdout:
            chunks.append(proc.stdout)
        return chunks

    start = 0.0
    while start < total_secs:
        proc = subprocess.run(
            [
                "ffmpeg",
                "-hide_banner",
                "-loglevel",
                "error",
                "-ss",
                str(start),
                "-t",
                str(segment_secs),
                "-i",
                str(file_path),
                "-vn",
                "-c:a",
                "libopus",
                "-b:a",
                "24k",
                "-compression_level",
                "0",
                "-application",
                "voip",
                "-ac",
                "1",
                "-ar",
                "16000",
                "-f",
                "ogg",
                "pipe:1",
            ],
            capture_output=True,
            timeout=60,
            check=True,
        )
        if proc.stdout:
            chunks.append(proc.stdout)
        start += segment_secs
    return chunks
