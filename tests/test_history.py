"""Tests for SQLite dictation history, WPM analytics, and auto-learning corrections."""

import tempfile
import unittest
from pathlib import Path

from voxflow.config import load_dictionary
from voxflow.history import (
    extract_corrected_terms,
    get_analytics,
    get_history,
    learn_from_correction,
    log_dictation,
)


class TestHistory(unittest.TestCase):
    def test_log_query_and_analytics(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "history.db"
            row_id = log_dictation(
                mode="batch",
                engine="gemini",
                model="gemini-3-flash-preview",
                raw_text="um hello world test message",
                final_text="hello world test message",
                app_class="antigravity",
                style="code",
                duration_ms=6000,
                latency_ms=1800,
                db_path=db,
            )
            self.assertGreater(row_id, 0)
            rows = get_history(limit=10, query="hello", db_path=db)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["raw_text"], "um hello world test message")

            stats = get_analytics(db_path=db)
            self.assertEqual(stats["total_sessions"], 1)
            self.assertEqual(stats["total_words"], 4)
            self.assertEqual(stats["avg_wpm"], 40.0)
            self.assertEqual(stats["streak_days"], 1)

    def test_learn_from_correction(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dict_file = Path(tmp) / "dictionary.txt"
            terms = extract_corrected_terms("Use grok api with hyperland", "Use Groq API with Hyprland")
            self.assertIn("Groq", terms)
            self.assertIn("Hyprland", terms)
            added = learn_from_correction("Use grok api", "Use Groq API", dict_path=dict_file)
            self.assertEqual(added, ["Groq", "API"])
            self.assertEqual(load_dictionary(path=dict_file), ["Groq", "API"])


if __name__ == "__main__":
    unittest.main()
