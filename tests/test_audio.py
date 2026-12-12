"""Tests for WAV parsing, silence metrics, PCM gain clamping, and Opus compression."""

import asyncio
import io
import struct
import unittest
import wave

from voxflow.audio import boost_pcm, compress_to_ogg, extract_wav, wav_metrics


def make_wav(samples: list[int], rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(struct.pack(f"<{len(samples)}h", *samples))
    return buf.getvalue()


class TestAudio(unittest.TestCase):
    def test_extract_wav_and_metrics_silence(self) -> None:
        wav = make_wav([0] * 16000)
        extracted = extract_wav(b"header" + wav + b"tail")
        self.assertEqual(extracted, wav)
        dur, rms = wav_metrics(extracted or b"")
        self.assertAlmostEqual(dur, 1.0, places=2)
        self.assertEqual(rms, 0.0)

    def test_wav_metrics_tone(self) -> None:
        wav = make_wav([2000, -2000] * 4000)
        dur, rms = wav_metrics(wav)
        self.assertAlmostEqual(dur, 0.5, places=2)
        self.assertAlmostEqual(rms, 2000.0, delta=1.0)

    def test_boost_pcm_clamps_without_overflow(self) -> None:
        raw = struct.pack("<3h", 1000, 20000, -20000)
        boosted = boost_pcm(raw, gain=2.5)
        s0, s1, s2 = struct.unpack("<3h", boosted)
        self.assertEqual(s0, 2500)
        self.assertEqual(s1, 32767)
        self.assertEqual(s2, -32768)

    def test_compress_to_ogg(self) -> None:
        wav = make_wav([1500, -1500] * 8000)
        out, mime, fname = asyncio.run(compress_to_ogg(wav, gain=1.5))
        self.assertEqual(mime, "audio/ogg")
        self.assertEqual(fname, "audio.ogg")
        self.assertLess(len(out), len(wav))


if __name__ == "__main__":
    unittest.main()
