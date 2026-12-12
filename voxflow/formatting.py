"""Prompt builders (anti-hallucination, cleanup levels, Command Mode) and deterministic formatting."""

from __future__ import annotations

import re
from typing import Any

CLEANUP_RULES: dict[str, str] = {
    "none": (
        "Verbatim mode: keep the speaker's exact words (including conversational phrases), "
        "adding only minimal punctuation."
    ),
    "light": (
        "Light cleanup: remove filler hesitations (um, uh, يعني/بص when purely hesitation noises) "
        "and resolve spoken self-corrections (keep ONLY the speaker's final intended phrasing), "
        "while preserving their exact wording and natural Egyptian Arabic phrasing."
    ),
    "medium": (
        "Medium cleanup: remove fillers, resolve self-corrections, tighten repetitive phrasing into "
        "clear concise sentences while preserving exact meaning, and format spoken enumerations "
        "into clean bullet or numbered lists."
    ),
}

STYLE_RULES: dict[str, str] = {
    "formal": "Formatting style: standard capitalization and complete punctuation.",
    "casual": "Formatting style: conversational punctuation.",
    "very_casual": "Formatting style: light casual messaging punctuation; avoid stiff punctuation.",
    "code": "Formatting style: preserve exact technical identifiers, CLI flags, and code casing.",
}


def build_dictation_prompt(
    ctx: dict[str, Any],
    dictionary: list[str],
    cleanup_level: str = "light",
    is_text_cleanup: bool = False,
) -> str:
    """Build a strict anti-hallucination dictation prompt respecting cleanup level and style."""
    level = cleanup_level if cleanup_level in CLEANUP_RULES else "light"
    style = str(ctx.get("style") or "formal")
    style_hint = STYLE_RULES.get(style, STYLE_RULES["formal"])

    vocab_items = list(dictionary)
    for fname in ctx.get("ide_files") or []:
        if fname not in vocab_items:
            vocab_items.append(fname)

    vocab_block = (
        "\nSpelling reference (ONLY use a term if you clearly hear it spoken in the audio): "
        + ", ".join(vocab_items[:40])
        + "."
        if vocab_items
        else ""
    )

    task = (
        "Clean up ONLY the following raw speech transcript into ready-to-paste text."
        if is_text_cleanup
        else "Transcribe ONLY the exact speech you clearly hear in this audio into clean, "
        "ready-to-paste text in the speaker's original language (natural Egyptian Arabic / English code-switching)."
    )

    return (
        "You are a precision voice dictation engine.\n"
        f"{task}\n\n"
        "Strict Rules:\n"
        "1. NEVER invent, guess, extrapolate, or fabricate words or sentences that were not clearly spoken.\n"
        "2. If the audio is silent, pure noise, clicks, or unintelligible, output an empty string.\n"
        f"3. {CLEANUP_RULES[level]}\n"
        "4. Preserve natural Egyptian Arabic phrasing (عامية مصرية) — NEVER translate and NEVER rewrite Egyptian Arabic into formal MSA (فصحى).\n"
        "5. Keep any English technical terms actually spoken in English script — never transliterate them into Arabic letters.\n"
        f"6. {style_hint}\n"
        "7. Output ONLY the final clean text. No commentary, no markdown fences, no quotes."
        f"{vocab_block}"
    )


def build_command_prompt(source_text: str, custom_instruction: str | None = None) -> str:
    """Build prompt for Wispr-Flow-style Command Mode (voice command editing selected text)."""
    base = (
        "You are an in-place text editor & assistant (Command Mode).\n"
        "Apply the user's spoken instruction to the reference text below (or answer/draft if no reference text is provided).\n"
        "Rules:\n"
        "1. Output ONLY the final resulting text ready to paste. No explanations, no preamble, no quotes.\n"
        "2. Preserve the language/dialect requested or implied by the user.\n"
    )
    if custom_instruction:
        base += f"\nInstruction: {custom_instruction.strip()}\n"
    else:
        base += "\nThe user's spoken instruction is in the attached audio.\n"

    if source_text.strip():
        base += f"\nReference text:\n{source_text.strip()}"
    else:
        base += "\n(No reference text was selected; generate the requested content directly.)"
    return base


def apply_flow_style(text: str, style: str) -> str:
    """Apply deterministic per-app style rules (matching Wispr Flow Casual / Very Casual behavior)."""
    if not text:
        return ""
    out = text.strip()
    if style in ("very_casual", "casual"):
        # Wispr Flow drops trailing period on single-line/chat messages in Casual/Very Casual modes
        if "\n" not in out and out.endswith(".") and not out.endswith(".."):
            out = out[:-1]
    if style == "very_casual":
        # Lowercase leading ASCII letter on short casual chat lines
        if len(out) >= 2 and "A" <= out[0] <= "Z" and out[1].islower():
            out = out[0].lower() + out[1:]
    return out


def expand_snippets(text: str, snippets: dict[str, str]) -> str:
    """Expand voice snippet triggers cleanly (exact phrase or explicit trigger match)."""
    if not text or not snippets:
        return text
    stripped = text.strip()
    normalized = stripped.rstrip(".!?,،؟:;").strip().lower()

    # 1. Exact whole-utterance match (highest safety)
    for trigger, expansion in snippets.items():
        if normalized == trigger.strip().lower():
            return expansion

    # 2. Inline phrase match on word boundaries for multi-word / explicit triggers
    out = stripped
    for trigger, expansion in sorted(snippets.items(), key=lambda kv: len(kv[0]), reverse=True):
        trig = trigger.strip()
        if len(trig) < 4:
            continue
        pattern = re.compile(rf"(?<!\w){re.escape(trig)}(?!\w)", re.IGNORECASE)
        out = pattern.sub(lambda _: expansion, out)
    return out
