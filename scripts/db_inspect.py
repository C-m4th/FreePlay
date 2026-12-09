r"""Read-only SQLite inspector for subscribers, broadcast_logs, and audit_logs (never prints secrets).

Usage (from backend\, Windows PowerShell):
    .\.venv\Scripts\python.exe ..\scripts\db_inspect.py
"""

import argparse
import os
import sqlite3
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"


def _bootstrap_backend() -> None:
    backend_str = str(BACKEND_DIR)
    if backend_str not in sys.path:
        sys.path.insert(0, backend_str)
    os.chdir(BACKEND_DIR)


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Read-only inspection of FreePlay subscribers, broadcast_logs, and audit_logs.",
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=BACKEND_DIR / "freeplay.db",
        help="Path to SQLite database file (default: backend/freeplay.db).",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=15,
        help="Maximum rows to display per table (default: 15).",
    )
    return parser.parse_args()


def main() -> int:
    _bootstrap_backend()
    from app.core.config import get_settings
    from app.core.logging import build_secret_filter

    args = _parse_args()
    db_path = args.db.resolve()
    if not db_path.exists():
        print(f"Database file not found: {db_path}")
        return 1

    limit = max(1, min(100, int(args.limit)))
    redactor = build_secret_filter(get_settings())
    queries = (
        (
            "SUBSCRIBERS",
            (
                "SELECT id, platform, chat_id, preferences, created_at "
                "FROM subscribers ORDER BY id DESC LIMIT ?"
            ),
        ),
        (
            "BROADCAST_LOGS",
            (
                "SELECT id, game_id, channel_name, status, attempts, sent_at "
                "FROM broadcast_logs ORDER BY id DESC LIMIT ?"
            ),
        ),
        (
            "AUDIT_LOGS",
            (
                "SELECT id, event_type, actor, message, created_at "
                "FROM audit_logs ORDER BY id DESC LIMIT ?"
            ),
        ),
        (
            "AI_CALL_LOGS",
            (
                "SELECT id, game_id, task_type, model_name, ROUND(latency_ms, 1), "
                "succeeded, used_fallback, fallback_reason, created_at "
                "FROM ai_call_logs ORDER BY id DESC LIMIT ?"
            ),
        ),
    )

    uri = f"file:{db_path.as_posix()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    try:
        for heading, sql in queries:
            print(f"=== {heading} (latest {limit}) ===")
            try:
                rows = conn.execute(sql, (limit,)).fetchall()
            except sqlite3.OperationalError as exc:
                print(f"  [unavailable] {redactor.redact_text(str(exc))}")
                continue
            if not rows:
                print("  (0 rows)")
                continue
            for row in rows:
                print(" ", redactor.redact_text(repr(row)))
    finally:
        conn.close()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
