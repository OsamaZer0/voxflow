import tempfile
import unittest
from pathlib import Path

from voxflow.audit import collect_period_analytics, format_markdown_report
from voxflow.history import log_dictation


class TestAudit(unittest.TestCase):
    def test_period_analytics_and_markdown(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "history.db"
            log_dictation(
                mode="batch",
                engine="gemini",
                model="gemini-3-flash-preview",
                raw_text="hello world test",
                final_text="Hello world test.",
                app_class="antigravity",
                style="code",
                duration_ms=2000,
                latency_ms=1100,
                db_path=db,
            )
            log_dictation(
                mode="live",
                engine="gemini-live",
                model="gemini-transcribe-live-1",
                raw_text="quick live note",
                final_text="Quick live note",
                app_class="whatsapp",
                style="very_casual",
                duration_ms=1500,
                latency_ms=400,
                db_path=db,
            )
            summary = collect_period_analytics(days=30, db_path=db)
            self.assertEqual(summary["window_sessions"], 2)
            self.assertEqual(summary["window_words"], 6)
            self.assertEqual(summary["by_mode"]["batch"], 1)
            self.assertEqual(summary["by_mode"]["live"], 1)

            md = format_markdown_report(
                {
                    "generated_at": "2026-12-13 08:00:00",
                    "services": {"voxtype.service": "active"},
                    "proxy_health": "ok",
                    "dependencies": {"playerctl": False, "ffmpeg": True},
                    "config_summary": {
                        "engine": "gemini",
                        "gemini_model": "gemini-3-flash-preview",
                        "groq_key_count": 2,
                        "cleanup_level": "light",
                        "dictionary_terms": 10,
                        "snippets_count": 3,
                    },
                    "usage": summary,
                    "journal_signals": {
                        "gemini_429": 0,
                        "groq_fallbacks": 0,
                        "silence_skips": 1,
                        "all_failed_errors": 0,
                        "live_errors": 0,
                    },
                    "recommendations": ["Install playerctl"],
                }
            )
            self.assertIn("# VoxFlow Diagnostic Audit", md)
            self.assertIn("Install playerctl", md)


if __name__ == "__main__":
    unittest.main()
