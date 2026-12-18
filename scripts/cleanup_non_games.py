r"""Dry-run-first cleanup CLI to mark non-game offers (extensions, GP promos) expired.

Dry-run by default: scans active rows in the database (excluding merged duplicates)
via the shared ``VisibilityContext`` + ``classify_offer`` classifier and lists any
``non_game`` rows that would be marked ``status="expired"``.

Passing ``--apply`` verifies FreePlay/Uvicorn is stopped, creates an atomic backup
under ``backups/freeplay-<UTC timestamp>.db``, marks the flagged rows ``expired`` in
one transaction, records one ``cleanup.non_game_expired`` ``AuditLog`` row per offer,
preserves all ``broadcast_logs``, and never triggers re-broadcasts.

Usage (from ``backend\``, Windows PowerShell):
    .\.venv\Scripts\python.exe ..\scripts\cleanup_non_games.py
    .\.venv\Scripts\python.exe ..\scripts\cleanup_non_games.py --apply
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

SCRIPTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPTS_DIR.parent
BACKEND_DIR = REPO_ROOT / "backend"
for _path in (str(BACKEND_DIR), str(SCRIPTS_DIR)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from dedup_existing import (
    PortChecker,
    backup_sqlite_db,
    check_app_not_running,
    is_port_open,
)

from app.core.config import get_settings
from app.core.db import create_db_engine, create_session_factory
from app.core.logging import build_secret_filter
from app.core.ranking import classify_offer
from app.core.repositories import AuditLogRepository
from app.core.visibility import VisibilityContext
from app.models.broadcast_log import BroadcastLog
from app.models.game import Game, utc_now

SCRIPT_ACTOR = "scripts/cleanup_non_games.py"
NON_GAME_CLEANUP_EVENT_TYPE = "cleanup.non_game_expired"


@dataclass(frozen=True)
class NonGameCleanupCandidate:
    """One active non-game row flagged for cleanup."""

    game_id: int
    title: str
    store: str
    source: str
    reason: str
    signal_source: str
    api_type: str | None
    broadcast_log_count: int


@dataclass(frozen=True)
class NonGameCleanupResult:
    """Outcome summary returned by inspect_non_games / apply_non_game_cleanup."""

    applied: bool
    total_active_evaluated: int
    candidates: list[NonGameCleanupCandidate]
    expired_ids: list[int]
    merged_duplicates_excluded: list[int]
    backup_path: Path | None
    broadcast_logs_preserved: int


def _resolve_sqlite_path(database_url: str, *, base_dir: Path) -> Path:
    if not database_url.startswith("sqlite:///"):
        raise RuntimeError(
            "cleanup_non_games.py supports SQLite DATABASE_URL only; back up external DBs manually."
        )
    raw = database_url.removeprefix("sqlite:///")
    candidate = Path(raw)
    return candidate if candidate.is_absolute() else (base_dir / candidate).resolve()


def find_active_non_games(
    session: Session,
    *,
    now: datetime | None = None,
) -> tuple[int, list[NonGameCleanupCandidate], list[int]]:
    """Return active row count, flagged non_game candidates, and excluded merged dup IDs."""
    ctx = VisibilityContext.load(session, now=now)
    active_games = [
        game
        for game in session.scalars(
            select(Game).where(Game.status == "active").order_by(Game.id.asc())
        ).all()
        if game.id not in ctx.merged_duplicate_ids
    ]

    candidates: list[NonGameCleanupCandidate] = []
    for game in active_games:
        api_type = ctx.get_api_type(game)
        classified = classify_offer(game, api_type=api_type)
        if classified.category != "non_game":
            continue
        bcount = int(
            session.scalar(
                select(func.count()).select_from(BroadcastLog).where(BroadcastLog.game_id == game.id)
            )
            or 0
        )
        candidates.append(
            NonGameCleanupCandidate(
                game_id=game.id,
                title=game.title,
                store=game.store,
                source=game.source,
                reason=classified.reason,
                signal_source=classified.signal_source,
                api_type=classified.api_type,
                broadcast_log_count=bcount,
            )
        )

    return len(active_games), candidates, sorted(ctx.merged_duplicate_ids)


def inspect_non_games(
    session_factory: sessionmaker[Session],
    *,
    now: datetime | None = None,
) -> NonGameCleanupResult:
    """Inspect active non-game rows in dry-run mode without mutating the database."""
    with session_factory() as session:
        logs_count = int(session.scalar(select(func.count()).select_from(BroadcastLog)) or 0)
        total_active, candidates, merged_ids = find_active_non_games(session, now=now)

    return NonGameCleanupResult(
        applied=False,
        total_active_evaluated=total_active,
        candidates=candidates,
        expired_ids=[],
        merged_duplicates_excluded=merged_ids,
        backup_path=None,
        broadcast_logs_preserved=logs_count,
    )


def apply_non_game_cleanup(
    session_factory: sessionmaker[Session],
    *,
    db_path: Path,
    backup_dir: Path,
    port: int = 8000,
    port_checker: PortChecker = is_port_open,
    now: datetime | None = None,
) -> NonGameCleanupResult:
    """Back up SQLite, then expire flagged non_game rows in a single transaction."""
    running_error = check_app_not_running(db_path, port=port, port_checker=port_checker)
    if running_error:
        raise RuntimeError(running_error)

    cutoff = now if now is not None else utc_now()
    cutoff = cutoff.replace(tzinfo=UTC) if cutoff.tzinfo is None else cutoff.astimezone(UTC)

    preview = inspect_non_games(session_factory, now=cutoff)
    if not preview.candidates:
        return NonGameCleanupResult(
            applied=True,
            total_active_evaluated=preview.total_active_evaluated,
            candidates=[],
            expired_ids=[],
            merged_duplicates_excluded=preview.merged_duplicates_excluded,
            backup_path=None,
            broadcast_logs_preserved=preview.broadcast_logs_preserved,
        )

    backup_path = backup_sqlite_db(db_path, backup_dir, now=cutoff)
    expired_ids: list[int] = []

    with session_factory() as session:
        logs_before = int(session.scalar(select(func.count()).select_from(BroadcastLog)) or 0)
        for item in preview.candidates:
            row = session.get(Game, item.game_id)
            if row is None or row.status == "expired":
                continue
            row.status = "expired"
            row.updated_at = cutoff
            expired_ids.append(row.id)
            AuditLogRepository.record(
                session,
                event_type=NON_GAME_CLEANUP_EVENT_TYPE,
                actor=SCRIPT_ACTOR,
                message=f"Expired non-game row id={row.id} ({row.title}): {item.reason}",
                details={
                    "game_id": row.id,
                    "title": row.title,
                    "store": row.store,
                    "source": row.source,
                    "reason": item.reason,
                    "signal_source": item.signal_source,
                    "api_type": item.api_type,
                },
            )
        session.commit()
        logs_after = int(session.scalar(select(func.count()).select_from(BroadcastLog)) or 0)

    assert logs_after == logs_before
    return NonGameCleanupResult(
        applied=True,
        total_active_evaluated=preview.total_active_evaluated,
        candidates=preview.candidates,
        expired_ids=expired_ids,
        merged_duplicates_excluded=preview.merged_duplicates_excluded,
        backup_path=backup_path,
        broadcast_logs_preserved=logs_after,
    )


def format_report(result: NonGameCleanupResult) -> str:
    """Format a readable dry-run or applied non-game cleanup report without secrets."""
    mode = "APPLIED" if result.applied else "DRY-RUN"
    lines: list[str] = [f"=== FreePlay Non-Game Offer Cleanup ({mode}) ==="]
    lines.append(f"Active rows evaluated: {result.total_active_evaluated}")
    if result.merged_duplicates_excluded:
        lines.append(f"Merged duplicates excluded: {result.merged_duplicates_excluded}")

    if result.candidates:
        action = "Expired" if result.applied else "Would expire"
        lines.append(f"{action} {len(result.candidates)} non-game row(s):")
        for item in result.candidates:
            lines.append(
                f"  - id={item.game_id} | source={item.source} | store={item.store} "
                f"| signal={item.signal_source}"
                + (f" ({item.api_type})" if item.api_type else "")
                + f" | broadcast_logs={item.broadcast_log_count} "
                f"| reason={item.reason} | title={item.title!r}"
            )
    else:
        lines.append("No active non-game rows detected.")

    if result.applied:
        lines.append(
            f"Backup created: {result.backup_path}" if result.backup_path else "Backup created: none (no changes)"
        )
        lines.append(
            f"Broadcast logs preserved: {result.broadcast_logs_preserved} (zero re-broadcasts triggered)."
        )
    else:
        lines.append("Dry-run only: NO database changes written. Re-run with --apply when Uvicorn is stopped.")
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Inspect or expire active non-game offers (extensions, FreePlay promos)."
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Apply expirations in a single transaction after backing up freeplay.db (default: dry-run).",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8000,
        help="Port to check for a running Uvicorn server before --apply (default: 8000).",
    )
    args = parser.parse_args(argv)

    settings = get_settings()
    secret_filter = build_secret_filter(settings)
    db_path = _resolve_sqlite_path(settings.database_url, base_dir=BACKEND_DIR)
    if not db_path.exists():
        print(f"Database not found: {db_path}")
        return 1

    engine = create_db_engine(f"sqlite:///{db_path.as_posix()}")
    factory = create_session_factory(engine)
    try:
        if args.apply:
            result = apply_non_game_cleanup(
                factory,
                db_path=db_path,
                backup_dir=REPO_ROOT / "backups",
                port=args.port,
            )
        else:
            result = inspect_non_games(factory)
        print(secret_filter.redact_text(format_report(result)))
        return 0
    except RuntimeError as exc:
        print(f"ERROR: {secret_filter.redact_text(str(exc))}")
        return 1
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
