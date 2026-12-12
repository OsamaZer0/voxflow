"""Active Hyprland window context, app-style mapping, IDE file awareness, and clipboard selection."""

from __future__ import annotations

import asyncio
import json
import subprocess
from pathlib import Path
from typing import Any


def classify_app_style(app_class: str, title: str, settings: dict[str, Any]) -> tuple[str, str]:
    """Return (category, style_name) based on window class/title and user settings."""
    app_styles: dict[str, str] = settings.get("app_styles") or {}
    default_style = str(settings.get("default_style") or "formal")
    lowered = f"{app_class} {title}".lower()

    for needle, style in app_styles.items():
        if needle.lower() in lowered:
            cat = (
                "code"
                if style == "code"
                else "chat"
                if style in ("casual", "very_casual")
                else "notes_or_email"
            )
            return cat, style

    return "general", default_style


def extract_ide_files(title: str, limit: int = 20) -> list[str]:
    """Safely extract visible file hints from an IDE/terminal title without reading file contents."""
    if not title:
        return []
    candidates: list[str] = []
    # Common IDE titles look like: "file.py - project - Antigravity" or "~/Projects/app"
    for token in title.replace("—", " ").replace("-", " ").split():
        clean = token.strip("[](),:;\"'")
        if "." in clean and 2 < len(clean) <= 48 and "/" not in clean:
            candidates.append(clean)
        elif clean.startswith(("~/", "/")) and len(clean) <= 120:
            p = Path(clean).expanduser()
            if p.is_dir():
                try:
                    for entry in sorted(p.iterdir()):
                        if not entry.name.startswith(".") and len(candidates) < limit:
                            candidates.append(entry.name)
                except OSError:
                    pass
    seen: set[str] = set()
    unique: list[str] = []
    for item in candidates:
        if item not in seen:
            seen.add(item)
            unique.append(item)
            if len(unique) >= limit:
                break
    return unique


async def get_active_context(settings: dict[str, Any]) -> dict[str, Any]:
    """Read active Hyprland window info asynchronously (fails open safely)."""
    ctx: dict[str, Any] = {
        "app": "unknown",
        "title": "",
        "category": "general",
        "style": str(settings.get("default_style") or "formal"),
        "ide_files": [],
    }
    try:
        proc = await asyncio.create_subprocess_exec(
            "hyprctl",
            "activewindow",
            "-j",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=0.45)
        if proc.returncode != 0 or not stdout:
            return ctx
        win = json.loads(stdout.decode("utf-8", errors="ignore") or "{}")
        app_class = (win.get("class") or win.get("initialClass") or "").strip()
        title = (win.get("title") or "").strip()[:120]
        category, style = classify_app_style(app_class, title, settings)
        ide_files: list[str] = []
        if category == "code" and settings.get("ide_context_enabled", True):
            ide_files = extract_ide_files(title)
        ctx["app"] = app_class or "unknown"
        ctx["title"] = title
        ctx["category"] = category
        ctx["style"] = style
        ctx["ide_files"] = ide_files
    except Exception:
        pass
    return ctx


def read_selection_or_clipboard() -> tuple[str, str]:
    """Read Wayland primary selection first, falling back to clipboard. Returns (text, source)."""
    for source, args in (("selection", ["wl-paste", "-p", "-n"]), ("clipboard", ["wl-paste", "-n"])):
        try:
            proc = subprocess.run(args, capture_output=True, text=True, timeout=1.0)
            if proc.returncode == 0 and proc.stdout.strip():
                return proc.stdout.strip()[:12000], source
        except Exception:
            continue
    return "", "none"
