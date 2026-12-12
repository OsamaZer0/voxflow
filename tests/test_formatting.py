"""Tests for Flow Styles, Snippets expansion, and anti-hallucination prompt builders."""

import unittest

from voxflow.formatting import (
    apply_flow_style,
    build_command_prompt,
    build_dictation_prompt,
    expand_snippets,
)


class TestFormatting(unittest.TestCase):
    def test_very_casual_drops_period_and_lowercases_start(self) -> None:
        self.assertEqual(apply_flow_style("Hello there.", "very_casual"), "hello there")
        self.assertEqual(apply_flow_style("تمام يا معلم.", "very_casual"), "تمام يا معلم")

    def test_casual_keeps_cap_but_drops_single_line_period(self) -> None:
        self.assertEqual(apply_flow_style("On my way.", "casual"), "On my way")
        self.assertEqual(apply_flow_style("Line one.\nLine two.", "casual"), "Line one.\nLine two.")

    def test_formal_preserves_punctuation(self) -> None:
        self.assertEqual(apply_flow_style("Please review this.", "formal"), "Please review this.")

    def test_expand_snippets_exact_and_inline(self) -> None:
        snips = {
            "my email signature": "Best regards,\nUsama",
            "calendly link": "https://cal.example/u",
        }
        self.assertEqual(expand_snippets("My email signature.", snips), "Best regards,\nUsama")
        self.assertEqual(
            expand_snippets("Book via calendly link please.", snips),
            "Book via https://cal.example/u please.",
        )

    def test_prompt_has_anti_hallucination_and_dialect_rules(self) -> None:
        p = build_dictation_prompt({"style": "code", "ide_files": ["app.py"]}, ["VoxFlow"], cleanup_level="medium")
        self.assertIn("NEVER invent", p)
        self.assertIn("عامية مصرية", p)
        self.assertIn("app.py", p)
        self.assertIn("VoxFlow", p)
        self.assertIn("Medium cleanup", p)

    def test_command_prompt_includes_reference(self) -> None:
        p = build_command_prompt("Draft email body", "Make it concise")
        self.assertIn("Draft email body", p)
        self.assertIn("Make it concise", p)


if __name__ == "__main__":
    unittest.main()
