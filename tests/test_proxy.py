"""Integration tests for VoxFlow proxy HTTP endpoints (mocked Gemini/Groq upstream)."""

import io
import struct
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import AsyncMock, patch

from aiohttp import FormData
from aiohttp.test_utils import AioHTTPTestCase

from voxflow.proxy import create_app


def make_wav(samples: list[int], rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(struct.pack(f"<{len(samples)}h", *samples))
    return buf.getvalue()


class TestProxyEndpoints(AioHTTPTestCase):
    async def get_application(self):
        return create_app()

    async def test_health(self) -> None:
        resp = await self.client.get("/health")
        self.assertEqual(resp.status, 200)
        data = await resp.json()
        self.assertEqual(data["status"], "ok")

    async def test_silence_guard_returns_empty_without_api(self) -> None:
        silent = make_wav([0] * 16000)
        form = FormData()
        form.add_field("file", silent, filename="a.wav", content_type="audio/wav")
        with tempfile.TemporaryDirectory() as tmp:
            with patch("voxflow.proxy.save_audio_sync", return_value=(Path(tmp) / "latest.wav", silent)):
                resp = await self.client.post("/v1/audio/transcriptions", data=form)
                self.assertEqual(resp.status, 200)
                data = await resp.json()
                self.assertEqual(data["text"], "")

    async def test_transcribe_applies_snippets_and_flow_style(self) -> None:
        speech = make_wav([1500, -1500] * 8000)
        form = FormData()
        form.add_field("file", speech, filename="a.wav", content_type="audio/wav")
        with tempfile.TemporaryDirectory() as tmp:
            tmp_db = Path(tmp) / "hist.db"
            with (
                patch("voxflow.proxy.save_audio_sync", return_value=(Path(tmp) / "latest.wav", speech)),
                patch("voxflow.proxy.get_active_context", AsyncMock(return_value={"app": "whatsapp", "title": "Chat", "style": "very_casual", "ide_files": []})),
                patch("voxflow.proxy.load_keys", return_value={"engine": "gemini", "gemini_key": "fake", "gemini_model": "gemini-3-flash-preview", "groq_keys": []}),
                patch("voxflow.proxy.load_snippets", return_value={"calendly link": "https://cal.test/me"}),
                patch("voxflow.proxy.gemini_with_failover", AsyncMock(return_value=("Book calendly link.", "gemini-3-flash-preview"))),
                patch("voxflow.proxy.log_dictation") as mock_log,
            ):
                resp = await self.client.post("/v1/audio/transcriptions", data=form)
                self.assertEqual(resp.status, 200)
                data = await resp.json()
                self.assertEqual(data["text"], "book https://cal.test/me")
                mock_log.assert_called_once()

    async def test_transform_endpoint(self) -> None:
        with (
            patch("voxflow.proxy.load_keys", return_value={"engine": "gemini", "gemini_key": "fake", "gemini_model": "gemini-3-flash-preview"}),
            patch("voxflow.proxy.gemini_with_failover", AsyncMock(return_value=("Polished text.", "gemini-3-flash-preview"))),
            patch("voxflow.proxy.log_dictation"),
        ):
            resp = await self.client.post("/v1/transform", json={"text": "rough text", "preset": "polish"})
            self.assertEqual(resp.status, 200)
            data = await resp.json()
            self.assertEqual(data["text"], "Polished text.")


if __name__ == "__main__":
    unittest.main()
