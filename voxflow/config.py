"""XDG paths, settings, credentials, dictionary, and snippets configuration."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

DEFAULT_GEMINI_MODEL = "gemini-3-flash-preview"
GEMINI_FALLBACK_MODEL = "gemini-3.5-flash-lite"
GROQ_WHISPER_MODEL = "whisper-large-v3-turbo"
GROQ_CLEANUP_MODEL = "openai/gpt-oss-20b"


def xdg_config_home() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config"))


def xdg_data_home() -> Path:
    return Path(os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share"))


def xdg_runtime_dir() -> Path:
    xdg = os.environ.get("XDG_RUNTIME_DIR")
    return Path(xdg) if xdg else Path(f"/run/user/{os.getuid()}")


CONFIG_DIR = xdg_config_home() / "voxtype"
DATA_DIR = xdg_data_home() / "voxtype"
RECORDINGS_DIR = DATA_DIR / "recordings"
KEYS_FILE = CONFIG_DIR / "keys.json"
SETTINGS_FILE = CONFIG_DIR / "settings.json"
DICTIONARY_FILE = CONFIG_DIR / "dictionary.txt"
SNIPPETS_FILE = CONFIG_DIR / "snippets.json"
HISTORY_DB = DATA_DIR / "history.db"
SOUNDS_DIR = CONFIG_DIR / "sounds" / "haptic"

DEFAULT_SETTINGS: dict[str, Any] = {
    "cleanup_level": "light",  # none | light | medium
    "thinking_level": "minimal",  # minimal | low
    "default_style": "formal",  # formal | casual | very_casual | code
    "ide_context_enabled": True,
    "auto_snippets_enabled": True,
    "pause_media_in_live": True,
    "mic_gain_live": 2.5,
    "mic_gain_batch": 1.8,
    "silence_rms_threshold": 18.0,
    "app_styles": {
        "whatsapp": "very_casual",
        "telegram": "very_casual",
        "signal": "very_casual",
        "discord": "casual",
        "slack": "casual",
        "teams": "casual",
        "thunderbird": "formal",
        "gmail": "formal",
        "obsidian": "formal",
        "notion": "formal",
        "antigravity": "code",
        "code": "code",
        "cursor": "code",
        "zed": "code",
        "nvim": "code",
        "foot": "code",
        "kitty": "code",
        "alacritty": "code",
        "ghostty": "code",
    },
    "transforms": {
        "polish": "Improve clarity, grammar, and flow while preserving the original language and tone.",
        "formal": "Rewrite in a clear, polite, professional tone.",
        "summarize": "Summarize the key points concisely in clean bullet points.",
        "prompt_engineer": "Turn these rough thoughts into a structured, clear, actionable AI prompt.",
    },
}


def ensure_dirs() -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    RECORDINGS_DIR.mkdir(parents=True, exist_ok=True)


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = dict(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(merged.get(k), dict):
            merged[k] = _deep_merge(merged[k], v)
        else:
            merged[k] = v
    return merged


def load_settings(path: Path | None = None) -> dict[str, Any]:
    target = path or SETTINGS_FILE
    if not target.exists():
        return json.loads(json.dumps(DEFAULT_SETTINGS))
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return json.loads(json.dumps(DEFAULT_SETTINGS))
        return _deep_merge(DEFAULT_SETTINGS, raw)
    except Exception:
        return json.loads(json.dumps(DEFAULT_SETTINGS))


def save_settings(settings: dict[str, Any], path: Path | None = None) -> None:
    target = path or SETTINGS_FILE
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(settings, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, target)


def load_keys(path: Path | None = None) -> dict[str, Any]:
    default_cfg: dict[str, Any] = {
        "engine": "gemini",
        "gemini_key": os.environ.get("VOXFLOW_GEMINI_KEY", "").strip(),
        "gemini_model": DEFAULT_GEMINI_MODEL,
        "groq_model": GROQ_WHISPER_MODEL,
        "active_groq_index": 0,
        "groq_keys": [],
    }
    target = path or KEYS_FILE
    if not target.exists():
        return default_cfg
    try:
        cfg = json.loads(target.read_text(encoding="utf-8"))
        if "keys" in cfg and "groq_keys" not in cfg:
            cfg["groq_keys"] = cfg.pop("keys")
        for key, val in default_cfg.items():
            cfg.setdefault(key, val)
        return cfg
    except Exception:
        return default_cfg


def save_keys(cfg: dict[str, Any], path: Path | None = None) -> None:
    target = path or KEYS_FILE
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, target)


def load_dictionary(limit: int = 80, path: Path | None = None) -> list[str]:
    target = path or DICTIONARY_FILE
    if not target.exists():
        return []
    terms: list[str] = []
    seen: set[str] = set()
    try:
        for line in target.read_text(encoding="utf-8").splitlines():
            clean = line.strip()
            if clean and not clean.startswith("#") and clean.lower() not in seen:
                seen.add(clean.lower())
                terms.append(clean)
                if len(terms) >= limit:
                    break
    except Exception:
        pass
    return terms


def save_dictionary(terms: list[str], path: Path | None = None) -> None:
    target = path or DICTIONARY_FILE
    target.parent.mkdir(parents=True, exist_ok=True)
    header = (
        "# Personal VoxFlow Dictation Dictionary\n"
        "# Add ONLY specific custom names or rare words you frequently dictate (one per line).\n"
    )
    cleaned = [t.strip() for t in terms if t.strip() and not t.strip().startswith("#")]
    target.write_text(header + ("\n".join(cleaned) + "\n" if cleaned else ""), encoding="utf-8")


def add_dictionary_term(term: str, path: Path | None = None) -> bool:
    clean = term.strip()
    if not clean or "\n" in clean:
        return False
    terms = load_dictionary(limit=500, path=path)
    if any(t.lower() == clean.lower() for t in terms):
        return False
    terms.append(clean)
    save_dictionary(terms, path=path)
    return True


def load_snippets(path: Path | None = None) -> dict[str, str]:
    target = path or SNIPPETS_FILE
    if not target.exists():
        return {}
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            return {str(k).strip(): str(v) for k, v in raw.items() if str(k).strip()}
    except Exception:
        pass
    return {}


def save_snippets(snippets: dict[str, str], path: Path | None = None) -> None:
    target = path or SNIPPETS_FILE
    target.parent.mkdir(parents=True, exist_ok=True)
    clean = {str(k).strip(): str(v) for k, v in snippets.items() if str(k).strip()}
    tmp = target.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(clean, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, target)


def write_guide_state(mode: str, status: str, title: str, preview: str = "") -> None:
    """Atomically update $XDG_RUNTIME_DIR/dictation-guide.json for the Quickshell OSD."""
    rdir = xdg_runtime_dir()
    rdir.mkdir(parents=True, exist_ok=True)
    path = rdir / "dictation-guide.json"
    tmp = rdir / "dictation-guide.json.tmp"
    payload = {
        "mode": mode,
        "status": status,
        "title": title,
        "preview": preview,
        "updated_ms": int(time.time() * 1000),
    }
    try:
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
    except Exception:
        pass
