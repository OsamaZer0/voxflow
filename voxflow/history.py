"""SQLite dictation history, raw transcript recovery, WPM analytics, and correction learning."""

from __future__ import annotations

from contextlib import contextmanager
import difflib
import sqlite3
import time
from pathlib import Path
from typing import Any, Iterator

from .config import HISTORY_DB, add_dictionary_term

SCHEMA = """
CREATE TABLE IF NOT EXISTS dictations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at INTEGER NOT NULL,
    mode TEXT NOT NULL,
    engine TEXT NOT NULL,
    model TEXT NOT NULL,
    app_class TEXT NOT NULL DEFAULT '',
    style TEXT NOT NULL DEFAULT '',
    cleanup_level TEXT NOT NULL DEFAULT 'light',
    duration_ms INTEGER NOT NULL DEFAULT 0,
    latency_ms INTEGER NOT NULL DEFAULT 0,
    raw_text TEXT NOT NULL,
    final_text TEXT NOT NULL,
    word_count INTEGER NOT NULL DEFAULT 0,
    char_count INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_dictations_created ON dictations(created_at DESC);
"""


@contextmanager
def _connect(db_path: Path | None = None) -> Iterator[sqlite3.Connection]:
    target = db_path or HISTORY_DB
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(target), timeout=5.0)
    conn.row_factory = sqlite3.Row
    try:
        conn.executescript(SCHEMA)
        yield conn
        conn.commit()
    finally:
        conn.close()


def log_dictation(
    *,
    mode: str,
    engine: str,
    model: str,
    raw_text: str,
    final_text: str,
    app_class: str = "",
    style: str = "",
    cleanup_level: str = "light",
    duration_ms: int = 0,
    latency_ms: int = 0,
    db_path: Path | None = None,
) -> int:
    """Persist a completed dictation entry and return its row id."""
    clean_final = final_text.strip()
    clean_raw = raw_text.strip()
    words = len(clean_final.split()) if clean_final else 0
    chars = len(clean_final)
    with _connect(db_path) as conn:
        cur = conn.execute(
            """
            INSERT INTO dictations (
                created_at, mode, engine, model, app_class, style, cleanup_level,
                duration_ms, latency_ms, raw_text, final_text, word_count, char_count
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                int(time.time()),
                mode,
                engine,
                model,
                app_class,
                style,
                cleanup_level,
                max(0, int(duration_ms)),
                max(0, int(latency_ms)),
                clean_raw,
                clean_final,
                words,
                chars,
            ),
        )
        return int(cur.lastrowid or 0)


def get_history(limit: int = 100, query: str = "", db_path: Path | None = None) -> list[dict[str, Any]]:
    with _connect(db_path) as conn:
        if query.strip():
            like = f"%{query.strip()}%"
            rows = conn.execute(
                """
                SELECT * FROM dictations
                WHERE final_text LIKE ? OR raw_text LIKE ? OR app_class LIKE ?
                ORDER BY created_at DESC, id DESC
                LIMIT ?
                """,
                (like, like, like, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM dictations ORDER BY created_at DESC, id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]


def get_analytics(db_path: Path | None = None) -> dict[str, Any]:
    """Compute usage stats: total words, average WPM, estimated minutes saved vs 40 WPM typing, streak."""
    with _connect(db_path) as conn:
        row = conn.execute(
            """
            SELECT
                COUNT(*) AS total_sessions,
                COALESCE(SUM(word_count), 0) AS total_words,
                COALESCE(SUM(char_count), 0) AS total_chars,
                COALESCE(SUM(duration_ms), 0) AS total_duration_ms,
                COALESCE(AVG(NULLIF(latency_ms, 0)), 0) AS avg_latency_ms
            FROM dictations
            WHERE word_count > 0
            """
        ).fetchone()
        days_rows = conn.execute(
            "SELECT DISTINCT date(created_at, 'unixepoch', 'localtime') AS d FROM dictations ORDER BY d DESC"
        ).fetchall()

    total_words = int(row["total_words"])
    total_dur_min = max(0.0, float(row["total_duration_ms"]) / 60000.0)
    avg_wpm = round(total_words / total_dur_min, 1) if total_dur_min > 0.05 else 0.0
    # Typing baseline ~40 WPM vs speaking time
    typing_minutes = total_words / 40.0
    minutes_saved = round(max(0.0, typing_minutes - total_dur_min), 1)

    # Calculate consecutive active day streak ending today or yesterday
    streak = 0
    if days_rows:
        day_strs = [r["d"] for r in days_rows if r["d"]]
        today_str = time.strftime("%Y-%m-%d")
        yesterday_str = time.strftime("%Y-%m-%d", time.localtime(time.time() - 86400))
        if day_strs and day_strs[0] in (today_str, yesterday_str):
            prev_ts = time.mktime(time.strptime(day_strs[0], "%Y-%m-%d"))
            streak = 1
            for ds in day_strs[1:]:
                cur_ts = time.mktime(time.strptime(ds, "%Y-%m-%d"))
                if round((prev_ts - cur_ts) / 86400) == 1:
                    streak += 1
                    prev_ts = cur_ts
                else:
                    break

    return {
        "total_sessions": int(row["total_sessions"]),
        "total_words": total_words,
        "total_chars": int(row["total_chars"]),
        "avg_wpm": avg_wpm,
        "avg_latency_ms": int(row["avg_latency_ms"]),
        "minutes_saved": minutes_saved,
        "streak_days": streak,
    }


def extract_corrected_terms(original: str, edited: str) -> list[str]:
    """Identify newly corrected words/names between original and user-edited text."""
    orig_words = original.split()
    edit_words = edited.split()
    matcher = difflib.SequenceMatcher(a=orig_words, b=edit_words)
    learned: list[str] = []
    for tag, _i1, _i2, j1, j2 in matcher.get_opcodes():
        if tag in ("replace", "insert"):
            for w in edit_words[j1:j2]:
                clean = w.strip(".,!?:;\"'()[]{}")
                if len(clean) >= 2 and clean not in learned:
                    learned.append(clean)
    return learned


def learn_from_correction(original: str, edited: str, dict_path: Path | None = None) -> list[str]:
    """Learn corrected terms into personal dictionary and return added words."""
    added: list[str] = []
    for term in extract_corrected_terms(original, edited):
        if add_dictionary_term(term, path=dict_path):
            added.append(term)
    return added
