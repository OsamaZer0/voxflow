"""Tests for active window style mapping and safe IDE file extraction."""

import tempfile
import unittest
from pathlib import Path

from voxflow.config import DEFAULT_SETTINGS
from voxflow.context import classify_app_style, extract_ide_files


class TestContext(unittest.TestCase):
    def test_classify_app_style(self) -> None:
        cat, st = classify_app_style("org.telegram.desktop", "Chat", DEFAULT_SETTINGS)
        self.assertEqual((cat, st), ("chat", "very_casual"))

        cat2, st2 = classify_app_style("antigravity", "proxy.py - voxflow", DEFAULT_SETTINGS)
        self.assertEqual((cat2, st2), ("code", "code"))

        cat3, st3 = classify_app_style("unknown-app", "Window", DEFAULT_SETTINGS)
        self.assertEqual((cat3, st3), ("general", "formal"))

    def test_extract_ide_files_from_title_and_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "main.rs").write_text("", encoding="utf-8")
            (Path(tmp) / ".secret").write_text("", encoding="utf-8")
            files = extract_ide_files(f"proxy.py - {tmp} - Antigravity")
            self.assertIn("proxy.py", files)
            self.assertIn("main.rs", files)
            self.assertNotIn(".secret", files)


if __name__ == "__main__":
    unittest.main()
