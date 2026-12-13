"""Monthly & on-demand diagnostic audit for VoxFlow usage, latency, failover health, and workflow gaps."""

from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import shutil
import subprocess
import time
from typing import Any
import urllib.request

from .config import (
    DEFAULT_GEMINI_MODEL,
    load_dictionary,
    load_keys,
    load_settings,
    load_snippets,
)
from .history import _connect, get_analytics


def _run_cmd(cmd: list[str], timeout: float = 5.0) -> tuple[int, str]:
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
        return proc.returncode, (proc.stdout or proc.stderr or "").strip()
    except Exception as e:
        return 1, str(e)


def collect_period_analytics(days: int = 30, db_path: Path | None = None) -> dict[str, Any]:
    """Summarize overall stats plus a trailing N-day breakdown from SQLite history."""
    overall = get_analytics(db_path=db_path)
    cutoff = int(time.time()) - max(1, days) * 86400

    with _connect(db_path) as conn:
        rows = conn.execute(
            """
            SELECT mode, engine, model, app_class, style, cleanup_level, duration_ms, latency_ms, word_count
            FROM dictations
            WHERE created_at >= ?
            ORDER BY created_at DESC
            """,
            (cutoff,),
        ).fetchall()

    modes: Counter[str] = Counter()
    engines: Counter[str] = Counter()
    models: Counter[str] = Counter()
    apps: Counter[str] = Counter()
    latencies: list[int] = []
    words = 0

    for r in rows:
        modes[r["mode"]] += 1
        engines[r["engine"]] += 1
        if r["model"]:
            models[r["model"]] += 1
        app = (r["app_class"] or "unknown").strip() or "unknown"
        apps[app] += 1
        words += int(r["word_count"] or 0)
        lat = int(r["latency_ms"] or 0)
        if lat > 0:
            latencies.append(lat)

    latencies.sort()
    p50 = latencies[len(latencies) // 2] if latencies else 0
    p95 = latencies[min(len(latencies) - 1, int(len(latencies) * 0.95))] if latencies else 0
    avg_lat = int(sum(latencies) / len(latencies)) if latencies else 0

    return {
        "overall": overall,
        "window_days": days,
        "window_sessions": len(rows),
        "window_words": words,
        "latency_ms": {"avg": avg_lat, "p50": p50, "p95": p95},
        "by_mode": dict(modes.most_common()),
        "by_engine": dict(engines.most_common()),
        "by_model": dict(models.most_common()),
        "top_apps": [{"app": k, "sessions": v} for k, v in apps.most_common(10)],
    }


def collect_journal_signals(days: int = 30) -> dict[str, int]:
    """Count key operational events across VoxFlow systemd journals without dumping noisy logs."""
    since = f"{max(1, days)} days ago"
    signals = {
        "gemini_429": 0,
        "groq_fallbacks": 0,
        "silence_skips": 0,
        "all_failed_errors": 0,
        "live_errors": 0,
    }
    rc_p, out_p = _run_cmd(
        ["journalctl", "--user", "-u", "voxtype-proxy.service", "--since", since, "--no-pager"],
        timeout=8.0,
    )
    if rc_p == 0 and out_p:
        signals["gemini_429"] = out_p.count("HTTP 429")
        signals["groq_fallbacks"] = out_p.count("Falling back to Groq")
        signals["silence_skips"] = out_p.count("Skipping near-silent audio")
        signals["all_failed_errors"] = out_p.count("Transcription failed on all engines")

    rc_l, out_l = _run_cmd(
        ["journalctl", "--user", "-u", "live-transcribe.service", "--since", since, "--no-pager"],
        timeout=8.0,
    )
    if rc_l == 0 and out_l:
        signals["live_errors"] = sum(
            1 for line in out_l.splitlines() if "error" in line.lower() or "traceback" in line.lower()
        )
    return signals


def collect_system_health(days: int = 30, db_path: Path | None = None) -> dict[str, Any]:
    """Assemble full non-secret diagnostic snapshot for manual or scheduled review."""
    settings = load_settings()
    keys = load_keys()
    dictionary = load_dictionary()
    snippets = load_snippets()
    usage = collect_period_analytics(days=days, db_path=db_path)

    services: dict[str, str] = {}
    for svc in ("voxtype.service", "voxtype-proxy.service", "live-transcribe.service"):
        _, state = _run_cmd(["systemctl", "--user", "is-active", svc], timeout=3.0)
        services[svc] = state or "unknown"

    proxy_health = "unreachable"
    try:
        with urllib.request.urlopen("http://127.0.0.1:18290/health", timeout=2) as resp:
            if resp.status == 200:
                proxy_health = "ok"
    except Exception:
        pass

    bins = {
        name: bool(shutil.which(name))
        for name in ("voxtype", "ffmpeg", "parec", "wl-copy", "wtype", "playerctl")
    }

    configured_apps = {k.lower() for k in (settings.get("app_styles") or {})}
    unmapped_apps = [
        item
        for item in usage["top_apps"]
        if item["app"] != "unknown"
        and item["sessions"] >= 3
        and not any(cfg_app in item["app"].lower() for cfg_app in configured_apps)
    ]

    recommendations: list[str] = []
    if not bins["playerctl"] and settings.get("pause_media_in_live", True):
        recommendations.append("Install `playerctl` (`sudo pacman -S playerctl`) to enable live media ducking during F9.")
    if any(v != "active" for v in services.values()):
        recommendations.append(f"One or more systemd user services are not active: {services}")
    if unmapped_apps:
        app_names = ", ".join(a["app"] for a in unmapped_apps[:5])
        recommendations.append(f"Frequent apps lack explicit Flow Style rules in settings.json: {app_names}")
    signals = collect_journal_signals(days=days)
    if signals["gemini_429"] >= 10:
        recommendations.append(
            f"High Gemini 429 rate ({signals['gemini_429']} hits in {days}d); consider switching primary engine/model or keeping Groq warm."
        )
    if usage["latency_ms"]["p95"] > 12000:
        recommendations.append(
            f"High p95 latency ({usage['latency_ms']['p95']} ms); inspect fallback path or model cooldown tuning."
        )

    return {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "services": services,
        "proxy_health": proxy_health,
        "dependencies": bins,
        "config_summary": {
            "engine": keys.get("engine", "gemini"),
            "gemini_configured": bool(str(keys.get("gemini_key", "")).strip()),
            "gemini_model": keys.get("gemini_model", DEFAULT_GEMINI_MODEL),
            "groq_key_count": len([k for k in keys.get("groq_keys", []) if str(k.get("key", "")).strip()]),
            "groq_model": keys.get("groq_model", "whisper-large-v3-turbo"),
            "cleanup_level": settings.get("cleanup_level", "light"),
            "thinking_level": settings.get("thinking_level", "minimal"),
            "default_style": settings.get("default_style", "formal"),
            "dictionary_terms": len(dictionary),
            "snippets_count": len(snippets),
            "app_styles_count": len(configured_apps),
        },
        "usage": usage,
        "journal_signals": signals,
        "unmapped_frequent_apps": unmapped_apps,
        "recommendations": recommendations,
    }


def format_markdown_report(report: dict[str, Any]) -> str:
    usage = report["usage"]
    overall = usage["overall"]
    cfg = report["config_summary"]
    sig = report["journal_signals"]
    lines = [
        f"# VoxFlow Diagnostic Audit ({report['generated_at']})",
        "",
        "## Services & Dependencies",
        f"- **Proxy `/health`**: `{report['proxy_health']}`",
        "- **Services**: " + ", ".join(f"`{k}`={v}" for k, v in report["services"].items()),
        "- **Binaries**: " + ", ".join(f"`{k}`={'ok' if v else 'missing'}" for k, v in report["dependencies"].items()),
        "",
        f"## Usage (Last {usage['window_days']} Days / All-Time)",
        f"- **Window**: {usage['window_sessions']} sessions, {usage['window_words']} words",
        f"- **Latency (avg / p50 / p95)**: {usage['latency_ms']['avg']} ms / {usage['latency_ms']['p50']} ms / {usage['latency_ms']['p95']} ms",
        f"- **All-Time**: {overall['total_sessions']} sessions, {overall['total_words']} words, {overall['avg_wpm']} WPM, {overall['minutes_saved']} min saved",
        f"- **By Mode**: {usage['by_mode']}",
        f"- **By Engine**: {usage['by_engine']}",
        f"- **By Model**: {usage['by_model']}",
        f"- **Top Apps**: {usage['top_apps']}",
        "",
        "## Journal Signals & Config",
        f"- **Config**: engine=`{cfg['engine']}` ({cfg['gemini_model']}), groq_keys={cfg['groq_key_count']}, cleanup=`{cfg['cleanup_level']}`, dict={cfg['dictionary_terms']}, snippets={cfg['snippets_count']}",
        f"- **Journal ({usage['window_days']}d)**: gemini_429={sig['gemini_429']}, groq_fallbacks={sig['groq_fallbacks']}, silence_skips={sig['silence_skips']}, failed_all={sig['all_failed_errors']}, live_errors={sig['live_errors']}",
        "",
        "## Recommendations",
    ]
    if report["recommendations"]:
        lines.extend(f"- {rec}" for rec in report["recommendations"])
    else:
        lines.append("- Everything looks healthy and tuned cleanly.")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Inspect VoxFlow analytics, service health, and workflow gaps.")
    parser.add_argument("--days", type=int, default=30, help="Trailing days window to summarize (default: 30)")
    parser.add_argument("--json", action="store_true", help="Emit structured JSON instead of Markdown")
    args = parser.parse_args(argv)

    report = collect_system_health(days=args.days)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(format_markdown_report(report))
    return 0
