r"""Human-reviewed stale-offer detector and reconciliation CLI for FreePlay SQLite DBs.

Dry-run by default: fetches ONE live snapshot each from the official GamerPower
(``?platform=pc``) and CheapShark (``upperPrice=0``) APIs, compares against active
rows in the database (excluding merged duplicates), and reports:
  1. Stale giveaways that would be marked ``status="expired"``.
  2. Active giveaways with missing ``end_date`` that would be enriched from the API.

Passing ``--apply`` verifies FreePlay/Uvicorn is stopped, creates an atomic backup
under ``backups/freeplay-<UTC timestamp>.db``, applies expirations + end-date
enrichments in a single transaction using that human-reviewed snapshot (no two-miss
wait), writes ``expired.missing_from_source`` + ``reconcile.source_snapshot``
``AuditLog`` rows, preserves all ``broadcast_logs``, and never triggers re-broadcasts.

Usage (from ``backend\``, Windows PowerShell):
    .\.venv\Scripts\python.exe ..\scripts\expire_stale.py
    .\.venv\Scripts\python.exe ..\scripts\expire_stale.py --apply
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select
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

from app.core.config import Settings, get_settings
from app.core.db import create_db_engine, create_session_factory
from app.core.logging import build_secret_filter, sanitize_error_message
from app.ingestion.base import SourceActiveSnapshot, SourceFetchError
from app.ingestion.cheapshark import CheapSharkSource
from app.ingestion.gamerpower import GamerPowerSource
from app.ingestion.reconciler import (
    EndDateEnrichment,
    ReconcileCandidate,
    ReconcileReport,
    reconcile_snapshots,
)
from app.models.broadcast_log import BroadcastLog
from app.models.game import utc_now

SCRIPT_ACTOR = "scripts/expire_stale.py"


@dataclass(frozen=True)
class ExpireStaleResult:
    """Outcome summary returned by inspect_stale_offers / apply_expire_stale."""

    applied: bool
    aborted: bool
    abort_reason: str | None
    snapshots: dict[str, SourceActiveSnapshot]
    fetch_errors: dict[str, str]
    total_active_evaluated: int
    candidates_to_expire: list[ReconcileCandidate]
    expired_ids: list[int]
    enriched_end_dates: list[EndDateEnrichment]
    confirmed_ids: list[int]
    skipped_sources: dict[str, str]
    merged_duplicates_excluded: list[int]
    backup_path: Path | None
    broadcast_logs_preserved: int


async def fetch_official_snapshots(
    settings: Settings,
) -> tuple[dict[str, SourceActiveSnapshot], dict[str, str]]:
    """Fetch ONE snapshot each from GamerPower (?platform=pc) and CheapShark (salePrice=0)."""
    gp_source = GamerPowerSource(settings)
    cs_source = CheapSharkSource(settings)

    results = await asyncio.gather(
        gp_source.fetch(),
        cs_source.fetch(),
        return_exceptions=True,
    )

    snapshots: dict[str, SourceActiveSnapshot] = {}
    errors: dict[str, str] = {}
    for src, result in zip((gp_source, cs_source), results, strict=True):
        if isinstance(result, BaseException):
            reason = (
                result.reason
                if isinstance(result, SourceFetchError)
                else sanitize_error_message(result, settings)
            )
            errors[src.name] = reason
            continue
        if isinstance(src.last_active_snapshot, SourceActiveSnapshot):
            snapshots[src.name] = src.last_active_snapshot

    if not snapshots:
        joined = "; ".join(f"{k}: {v}" for k, v in errors.items()) or "no snapshots captured"
        raise RuntimeError(f"Failed to retrieve official API snapshots: {joined}")
    return snapshots, errors


def _build_result(
    report: ReconcileReport,
    *,
    applied: bool,
    snapshots: dict[str, SourceActiveSnapshot],
    fetch_errors: dict[str, str],
    backup_path: Path | None,
    broadcast_logs_preserved: int,
) -> ExpireStaleResult:
    return ExpireStaleResult(
        applied=applied,
        aborted=report.aborted_by_circuit_breaker,
        abort_reason=report.abort_reason,
        snapshots=snapshots,
        fetch_errors=fetch_errors,
        total_active_evaluated=report.total_active_evaluated,
        candidates_to_expire=list(report.candidates_to_expire),
        expired_ids=list(report.expired_ids),
        enriched_end_dates=list(report.enriched_end_dates),
        confirmed_ids=list(report.confirmed_ids),
        skipped_sources=dict(report.skipped_sources),
        merged_duplicates_excluded=list(report.merged_duplicates_excluded),
        backup_path=backup_path,
        broadcast_logs_preserved=broadcast_logs_preserved,
    )


def inspect_stale_offers(
    session_factory: sessionmaker[Session],
    settings: Settings,
    *,
    snapshots: dict[str, SourceActiveSnapshot],
    fetch_errors: dict[str, str] | None = None,
    now: datetime | None = None,
) -> ExpireStaleResult:
    """Inspect active giveaways in dry-run mode without mutating the database."""
    with session_factory() as session:
        logs_count = len(session.scalars(select(BroadcastLog.id)).all())
        report = reconcile_snapshots(
            session,
            snapshots,
            settings,
            now=now,
            actor=SCRIPT_ACTOR,
            miss_threshold=1,
            apply=False,
            enforce_circuit_breaker=True,
        )
    return _build_result(
        report,
        applied=False,
        snapshots=snapshots,
        fetch_errors=fetch_errors or {},
        backup_path=None,
        broadcast_logs_preserved=logs_count,
    )


def apply_expire_stale(
    session_factory: sessionmaker[Session],
    settings: Settings,
    *,
    db_path: Path,
    backup_dir: Path,
    snapshots: dict[str, SourceActiveSnapshot],
    fetch_errors: dict[str, str] | None = None,
    port: int = 8000,
    port_checker: PortChecker = is_port_open,
    now: datetime | None = None,
) -> ExpireStaleResult:
    """Back up SQLite, then expire stale offers & enrich end_dates in ONE transaction."""
    running_error = check_app_not_running(db_path, port=port, port_checker=port_checker)
    if running_error:
        raise RuntimeError(running_error)

    cutoff = now if now is not None else utc_now()
    if cutoff.tzinfo is None:
        cutoff = cutoff.replace(tzinfo=UTC)
    else:
        cutoff = cutoff.astimezone(UTC)

    # Pre-check circuit-breaker / validity before taking a backup or opening a write txn.
    preview = inspect_stale_offers(
        session_factory,
        settings,
        snapshots=snapshots,
        fetch_errors=fetch_errors,
        now=cutoff,
    )
    if preview.aborted:
        raise RuntimeError(preview.abort_reason or "Reconciliation circuit-breaker aborted --apply.")

    backup_path = backup_sqlite_db(db_path, backup_dir, now=cutoff)

    with session_factory() as session:
        logs_before = len(session.scalars(select(BroadcastLog.id)).all())
        report = reconcile_snapshots(
            session,
            snapshots,
            settings,
            now=cutoff,
            actor=SCRIPT_ACTOR,
            miss_threshold=1,
            apply=True,
            enforce_circuit_breaker=True,
        )
        if report.aborted_by_circuit_breaker:
            session.rollback()
            raise RuntimeError(
                report.abort_reason or "Reconciliation circuit-breaker aborted --apply."
            )
        session.commit()
        logs_after = len(session.scalars(select(BroadcastLog.id)).all())

    assert logs_after == logs_before
    return _build_result(
        report,
        applied=True,
        snapshots=snapshots,
        fetch_errors=fetch_errors or {},
        backup_path=backup_path,
        broadcast_logs_preserved=logs_after,
    )


def format_report(result: ExpireStaleResult) -> str:
    """Format a human-readable dry-run or applied reconciliation summary."""
    mode = "APPLIED" if result.applied else "DRY-RUN"
    lines: list[str] = [f"=== FreePlay Stale-Offer Reconciliation ({mode}) ==="]

    for src_name, snap in sorted(result.snapshots.items()):
        lines.append(f"Snapshot [{src_name}]: active_api={snap.active_count}")
    for src_name, err in sorted(result.fetch_errors.items()):
        lines.append(f"Fetch error [{src_name}]: {err} (source skipped cleanly)")
    for src_name, reason in sorted(result.skipped_sources.items()):
        lines.append(f"Skipped [{src_name}]: {reason}")

    lines.append(f"Active rows evaluated: {result.total_active_evaluated}")
    if result.merged_duplicates_excluded:
        lines.append(
            f"Merged duplicates excluded: {result.merged_duplicates_excluded}"
        )

    if result.aborted:
        lines.append("")
        lines.append(f"CIRCUIT-BREAKER ABORTED: {result.abort_reason}")

    exp_label = "Rows EXPIRED" if result.applied else "Rows that WOULD EXPIRE"
    lines.append("")
    lines.append(f"{exp_label}: {len(result.candidates_to_expire)}")
    for c in result.candidates_to_expire:
        end_str = c.end_date.strftime("%Y-%m-%d %H:%M UTC") if c.end_date else "None"
        seen_str = c.first_seen.strftime("%Y-%m-%d %H:%M UTC")
        lines.append(
            f"  - id={c.game_id:<3} | {c.source:<10} | {c.store:<8} | end={end_str} | "
            f"first_seen={seen_str} | reason={c.reason} | {c.title}"
        )

    enr_label = (
        "Active rows end_date ENRICHED" if result.applied else "Active rows to ENRICH end_date"
    )
    lines.append("")
    lines.append(f"{enr_label}: {len(result.enriched_end_dates)}")
    for e in result.enriched_end_dates:
        new_str = e.new_end_date.strftime("%Y-%m-%d %H:%M UTC")
        lines.append(
            f"  - id={e.game_id:<3} | {e.source:<10} | None -> {new_str} | {e.title}"
        )

    confirmed_only = len(result.confirmed_ids) - len(result.enriched_end_dates)
    lines.append("")
    lines.append(
        f"Confirmed active rows: {len(result.confirmed_ids)} "
        f"(unchanged: {max(0, confirmed_only)}, end_date enriched: {len(result.enriched_end_dates)})"
    )

    if result.applied:
        lines.append(f"Backup created: {result.backup_path}")
        lines.append(f"broadcast_logs preserved: {result.broadcast_logs_preserved} (0 re-broadcasts)")
    else:
        lines.append("Dry-run only: 0 database changes made (re-run with --apply to persist).")
    return "\n".join(lines)


def main(
    argv: Sequence[str] | None = None,
    *,
    snapshots: dict[str, SourceActiveSnapshot] | None = None,
    fetch_errors: dict[str, str] | None = None,
) -> int:
    """CLI entrypoint (dry-run by default; --apply required for writes)."""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    parser = argparse.ArgumentParser(description="Inspect and expire stale FreePlay giveaways.")
    parser.add_argument(
        "--db",
        default=str(BACKEND_DIR / "freeplay.db"),
        help="Path to SQLite database file (default: backend/freeplay.db).",
    )
    parser.add_argument(
        "--backup-dir",
        default=str(REPO_ROOT / "backups"),
        help="Directory for pre-apply backups (default: backups/).",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8000,
        help="Uvicorn port to verify is stopped before --apply (default: 8000).",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Persist expirations and end_date enrichments after creating a backup.",
    )
    args = parser.parse_args(argv)

    settings = get_settings()
    secret_filter = build_secret_filter(settings)

    db_path = Path(args.db).resolve()
    if not db_path.exists():
        print(f"Database not found: {db_path}")
        return 1

    db_url = f"sqlite:///{db_path.as_posix()}"
    engine = create_db_engine(db_url)
    factory = create_session_factory(engine)
    try:
        if snapshots is None:
            active_snapshots, active_errors = asyncio.run(fetch_official_snapshots(settings))
        else:
            active_snapshots, active_errors = snapshots, (fetch_errors or {})

        if args.apply:
            result = apply_expire_stale(
                factory,
                settings,
                db_path=db_path,
                backup_dir=Path(args.backup_dir).resolve(),
                snapshots=active_snapshots,
                fetch_errors=active_errors,
                port=args.port,
            )
        else:
            result = inspect_stale_offers(
                factory,
                settings,
                snapshots=active_snapshots,
                fetch_errors=active_errors,
            )
    except RuntimeError as exc:
        print(secret_filter.redact_text(str(exc)))
        return 1
    finally:
        engine.dispose()

    print(secret_filter.redact_text(format_report(result)))
    return 1 if result.aborted and not result.applied else 0


if __name__ == "__main__":
    sys.exit(main())
