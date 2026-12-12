"""CLI tool to manage VoxFlow engines (Gemini & Groq) and API keys."""

from __future__ import annotations

import sys

from .config import DEFAULT_GEMINI_MODEL, load_keys, save_keys


def print_status() -> None:
    cfg = load_keys()
    engine = cfg.get("engine", "gemini")
    gem_key = cfg.get("gemini_key", "")
    gem_model = cfg.get("gemini_model", DEFAULT_GEMINI_MODEL)
    groq_keys = cfg.get("groq_keys", [])
    groq_model = cfg.get("groq_model", "whisper-large-v3-turbo")
    active_groq = cfg.get("active_groq_index", 0)

    print("\n  VoxFlow Multi-Engine Status & Config")
    print("  " + "-" * 54)
    print(f"  Primary Engine : {engine.upper()}")
    gem_masked = gem_key[:6] + "..." + gem_key[-4:] if len(gem_key) > 10 else "(not set)"
    print(f"  [1] Gemini     : {gem_model} | key={gem_masked}")
    print(f"  [2] Groq       : {groq_model} | pool={len(groq_keys)} key(s)")
    for i, k in enumerate(groq_keys):
        marker = "ACTIVE" if i == active_groq else "      "
        raw = k.get("key", "")
        masked = raw[:7] + "..." + raw[-4:] if len(raw) > 12 else "(short)"
        print(f"      {i+1}. [{marker}] {k.get('name', f'Key #{i+1}')}: {masked}")
    print("  " + "-" * 54)
    print("  Commands: status | engine [gemini|groq] | set-gemini <KEY> | add-groq <KEY> [NAME] | next\n")


def main() -> None:
    if len(sys.argv) < 2:
        print_status()
        return

    cmd = sys.argv[1].lower()
    cfg = load_keys()

    if cmd in ("status", "list", "-l", "--status"):
        print_status()
    elif cmd == "engine" and len(sys.argv) >= 3:
        target = sys.argv[2].lower()
        if target in ("gemini", "google"):
            cfg["engine"] = "gemini"
            save_keys(cfg)
            print("Switched primary engine to Google Gemini.")
        elif target in ("groq", "whisper"):
            cfg["engine"] = "groq"
            save_keys(cfg)
            print("Switched primary engine to Groq Whisper.")
        else:
            print("Unknown engine. Choose 'gemini' or 'groq'.")
            sys.exit(1)
    elif cmd in ("set-gemini", "gemini-key") and len(sys.argv) >= 3:
        cfg["gemini_key"] = sys.argv[2].strip()
        save_keys(cfg)
        print("Gemini API key updated.")
    elif cmd in ("add", "add-groq") and len(sys.argv) >= 3:
        key = sys.argv[2].strip()
        name = sys.argv[3] if len(sys.argv) > 3 else f"Groq Account #{len(cfg.get('groq_keys', [])) + 1}"
        keys = cfg.get("groq_keys", [])
        keys.append({"name": name, "key": key, "status": "active"})
        cfg["groq_keys"] = keys
        save_keys(cfg)
        print(f"Added Groq key '{name}'.")
    elif cmd == "next":
        keys = cfg.get("groq_keys", [])
        if keys:
            cfg["active_groq_index"] = (cfg.get("active_groq_index", 0) + 1) % len(keys)
            save_keys(cfg)
            print(f"Rotated to Groq key #{cfg['active_groq_index'] + 1}.")
    else:
        print_status()
