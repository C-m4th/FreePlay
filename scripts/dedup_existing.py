r"""Conservative duplicate-game detector and repair tool for FreePlay SQLite databases.

Dry-run by default (reads only, prints candidate groups and canonical selection).
Passing ``--apply`` verifies FreePlay/Uvicorn is stopped, creates an atomic backup
under ``backups/freeplay-<UTC timestamp>.db``, merges missing fields into the
canonical row, preserves all ``broadcast_logs``, marks duplicate rows ``expired``,
and records one ``dedup.duplicate_merged`` ``AuditLog`` row per merged duplicate
inside a single transaction.

Usage (from ``backend\``, Windows PowerShell):
    .\.venv\Scripts\python.exe ..\scripts\dedup_existing.py
    .\.venv\Scripts\python.exe ..\scripts\dedup_existing.py --apply
"""

from __future__ import annotations

import argparse
import socket
import sqlite3
import sys
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

REPO_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.db import create_db_engine, create_session_factory
from app.core.logging import build_secret_filter
from app.core.repositories import (
    MERGED_DUPLICATE_EVENT_TYPE,
    MERGED_DUPLICATE_REASON,
)
from app.ingestion.dedup import (
    SOURCE_PRIORITY,
    merge_string_lists,
    stores_are_compatible,
)
from app.ingestion.normalizer import (
    GENERIC_STORES,
    extract_gamerpower_slug,
    is_gamerpower_attributed_metadata,
    normalize_title,
)
from app.models.audit_log import AuditLog
from app.models.broadcast_log import BroadcastLog
from app.models.game import Game, utc_now

PortChecker = Callable[[str, int], bool]


@dataclass(frozen=True)
class DuplicateGroup:
    """One connected duplicate group of active games and its selected canonical row."""

    group_key: str
    canonical: Game
    duplicates: list[Game]


@dataclass(frozen=True)
class RepairResult:
    """Summary returned after applying (or finding zero) duplicate repairs."""

    groups_found: int
    canonical_ids: list[int]
    merged_duplicate_ids: list[int]
    backup_path: Path | None
    broadcast_logs_preserved: int


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def is_port_open(host: str, port: int, *, timeout: float = 0.3) -> bool:
    """Return True if a local TCP listener accepts connections on host:port."""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def check_app_not_running(
    db_path: Path,
    *,
    port: int = 8000,
    port_checker: PortChecker = is_port_open,
) -> str | None:
    """Return an operator message if Uvicorn appears active or SQLite is write-locked."""
    if port_checker("127.0.0.1", port):
        return (
            f"Refusing --apply: FreePlay appears to be running (port {port} is open). "
            "Please stop Uvicorn (Ctrl+C) before repairing the database."
        )
    if db_path.exists():
        conn: sqlite3.Connection | None = None
        try:
            conn = sqlite3.connect(str(db_path), timeout=0.2, isolation_level=None)
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("ROLLBACK")
        except sqlite3.OperationalError as exc:
            return (
                f"Refusing --apply: database is locked or busy ({exc}). "
                "Please stop Uvicorn (Ctrl+C) before repairing the database."
            )
        finally:
            if conn is not None:
                conn.close()
    return None


def backup_sqlite_db(
    db_path: Path,
    backup_dir: Path,
    *,
    now: datetime | None = None,
) -> Path:
    """Atomically back up a SQLite database file to backups/freeplay-<UTC>.db."""
    if not db_path.exists():
        raise FileNotFoundError(f"Database file not found: {db_path}")
    backup_dir.mkdir(parents=True, exist_ok=True)
    ts = _as_utc(now if now is not None else utc_now()).strftime("%Y%m%dT%H%M%SZ")
    dest = backup_dir / f"freeplay-{ts}.db"
    suffix = 1
    while dest.exists():
        dest = backup_dir / f"freeplay-{ts}-{suffix}.db"
        suffix += 1

    src_conn = sqlite3.connect(f"file:{db_path.resolve().as_posix()}?mode=ro", uri=True)
    dst_conn = sqlite3.connect(str(dest))
    try:
        src_conn.backup(dst_conn)
    finally:
        dst_conn.close()
        src_conn.close()
    return dest


def find_duplicate_groups(session: Session) -> list[DuplicateGroup]:
    """Identify conservative duplicate groups among active games without mutating DB state."""
    games = list(
        session.scalars(
            select(Game).where(Game.status == "active").order_by(Game.id.asc())
        ).all()
    )
    if len(games) < 2:
        return []

    sent_game_ids = {
        gid
        for gid in session.scalars(
            select(BroadcastLog.game_id).where(BroadcastLog.status == "sent")
        ).all()
    }

    parent = list(range(len(games)))

    def _find(idx: int) -> int:
        while parent[idx] != idx:
            parent[idx] = parent[parent[idx]]
            idx = parent[idx]
        return idx

    def _union(i: int, j: int) -> None:
        ri, rj = _find(i), _find(j)
        if ri != rj:
            parent[max(ri, rj)] = min(ri, rj)

    norm_titles = [normalize_title(g.title or "") for g in games]
    gp_slugs = [extract_gamerpower_slug(g.claim_url) for g in games]
    gp_flags = [
        is_gamerpower_attributed_metadata(
            source=g.source,
            source_attribution=g.source_attribution,
            claim_url=g.claim_url,
        )
        for g in games
    ]

    by_url_hash: dict[str, int] = {}
    by_gp_slug: dict[str, int] = {}
    by_norm_title: dict[str, list[int]] = defaultdict(list)

    for idx, game in enumerate(games):
        if game.claim_url_hash:
            prev = by_url_hash.get(game.claim_url_hash)
            if prev is not None:
                _union(prev, idx)
            else:
                by_url_hash[game.claim_url_hash] = idx

        slug = gp_slugs[idx]
        if slug is not None:
            prev = by_gp_slug.get(slug)
            if prev is not None:
                _union(prev, idx)
            else:
                by_gp_slug[slug] = idx

        title_key = norm_titles[idx]
        if title_key:
            for prev in by_norm_title[title_key]:
                if stores_are_compatible(
                    games[prev].store,
                    game.store,
                    both_gamerpower=(gp_flags[prev] and gp_flags[idx]),
                ):
                    _union(prev, idx)
            by_norm_title[title_key].append(idx)

    components: dict[int, list[int]] = defaultdict(list)
    for idx in range(len(games)):
        components[_find(idx)].append(idx)

    groups: list[DuplicateGroup] = []
    for member_indices in components.values():
        if len(member_indices) < 2:
            continue
        members = [games[i] for i in member_indices]
        ranked = sorted(
            members,
            key=lambda g: (
                -SOURCE_PRIORITY.get(g.source, 0),
                0 if g.id in sent_game_ids else 1,
                _as_utc(g.first_seen),
                g.id,
            ),
        )
        canonical = ranked[0]
        duplicates = sorted(ranked[1:], key=lambda g: g.id)
        group_key = (
            normalize_title(canonical.title or "")
            or gp_slugs[games.index(canonical)]
            or f"game-{canonical.id}"
        )
        groups.append(
            DuplicateGroup(group_key=group_key, canonical=canonical, duplicates=duplicates)
        )

    return sorted(groups, key=lambda grp: grp.canonical.id)


def _enrich_canonical_from_duplicate(
    session: Session,
    canonical: Game,
    dup: Game,
    *,
    cutoff: datetime,
) -> None:
    """Copy non-conflicting missing metadata from a duplicate into canonical without breaking uniques."""
    if not canonical.worth and dup.worth:
        canonical.worth = dup.worth
    if not canonical.image_url and dup.image_url:
        canonical.image_url = dup.image_url
    if not canonical.min_specs and dup.min_specs:
        canonical.min_specs = dup.min_specs
    if not (canonical.description_raw or "").strip() and (dup.description_raw or "").strip():
        canonical.description_raw = dup.description_raw
    if canonical.end_date is None and dup.end_date is not None:
        canonical.end_date = dup.end_date
    if canonical.store in GENERIC_STORES and dup.store not in GENERIC_STORES:
        conflict = session.scalars(
            select(Game.id).where(
                Game.store == dup.store,
                Game.normalized_title == canonical.normalized_title,
                Game.id != canonical.id,
            )
        ).first()
        if conflict is None:
            canonical.store = dup.store

    canonical.genres = merge_string_lists(canonical.genres or [], dup.genres or [])
    canonical.platforms = merge_string_lists(canonical.platforms or [], dup.platforms or [])
    if _as_utc(dup.first_seen) < _as_utc(canonical.first_seen):
        canonical.first_seen = dup.first_seen
    canonical.updated_at = cutoff


def apply_dedup_repair(
    session_factory: sessionmaker[Session],
    *,
    db_path: Path,
    backup_dir: Path,
    port: int = 8000,
    port_checker: PortChecker = is_port_open,
    now: datetime | None = None,
) -> RepairResult:
    """Safely back up db_path and merge duplicate active games inside one transaction."""
    block_reason = check_app_not_running(db_path, port=port, port_checker=port_checker)
    if block_reason is not None:
        raise RuntimeError(block_reason)

    cutoff = _as_utc(now if now is not None else utc_now())
    with session_factory() as probe_session:
        initial_groups = find_duplicate_groups(probe_session)

    if not initial_groups:
        return RepairResult(
            groups_found=0,
            canonical_ids=[],
            merged_duplicate_ids=[],
            backup_path=None,
            broadcast_logs_preserved=0,
        )

    backup_path = backup_sqlite_db(db_path, backup_dir, now=cutoff)
    canonical_ids: list[int] = []
    merged_duplicate_ids: list[int] = []
    preserved_logs = 0

    with session_factory() as session, session.begin():
        groups = find_duplicate_groups(session)
        for group in groups:
            canonical = group.canonical
            canonical_ids.append(canonical.id)

            canonical_sent_channels = {
                row.channel_name: row
                for row in session.scalars(
                    select(BroadcastLog).where(BroadcastLog.game_id == canonical.id)
                ).all()
            }

            for dup in group.duplicates:
                _enrich_canonical_from_duplicate(session, canonical, dup, cutoff=cutoff)

                dup_logs = list(
                    session.scalars(
                        select(BroadcastLog).where(BroadcastLog.game_id == dup.id)
                    ).all()
                )
                preserved_logs += len(dup_logs)
                for dup_log in dup_logs:
                    if dup_log.status != "sent":
                        continue
                    canon_log = canonical_sent_channels.get(dup_log.channel_name)
                    if canon_log is None:
                        copied = BroadcastLog(
                            game_id=canonical.id,
                            channel_name=dup_log.channel_name,
                            status="sent",
                            attempts=max(1, dup_log.attempts),
                            sent_at=dup_log.sent_at,
                        )
                        session.add(copied)
                        canonical_sent_channels[dup_log.channel_name] = copied
                    elif canon_log.status != "sent":
                        canon_log.status = "sent"
                        canon_log.error_message = None
                        canon_log.sent_at = dup_log.sent_at

                dup.status = "expired"
                dup.updated_at = cutoff
                merged_duplicate_ids.append(dup.id)

                session.add(
                    AuditLog(
                        event_type=MERGED_DUPLICATE_EVENT_TYPE,
                        actor="scripts/dedup_existing.py",
                        message=(
                            f"Marked duplicate game id={dup.id} expired "
                            f"(merged into canonical game id={canonical.id})"
                        ),
                        details={
                            "duplicate_id": dup.id,
                            "merged_into": canonical.id,
                            "reason": MERGED_DUPLICATE_REASON,
                            "duplicate_source": dup.source,
                            "duplicate_store": dup.store,
                            "canonical_source": canonical.source,
                            "canonical_store": canonical.store,
                            "group_key": group.group_key,
                        },
                    )
                )

    return RepairResult(
        groups_found=len(canonical_ids),
        canonical_ids=canonical_ids,
        merged_duplicate_ids=merged_duplicate_ids,
        backup_path=backup_path,
        broadcast_logs_preserved=preserved_logs,
    )


def _format_broadcasts(session: Session, game_id: int) -> str:
    logs = list(
        session.scalars(
            select(BroadcastLog)
            .where(BroadcastLog.game_id == game_id)
            .order_by(BroadcastLog.channel_name.asc())
        ).all()
    )
    if not logs:
        return "none"
    return ", ".join(f"{log.channel_name}:{log.status}" for log in logs)


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Inspect or safely merge duplicate active giveaways in FreePlay's SQLite DB.",
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=BACKEND_DIR / "freeplay.db",
        help="Path to SQLite database (default: backend/freeplay.db).",
    )
    parser.add_argument(
        "--backup-dir",
        type=Path,
        default=REPO_ROOT / "backups",
        help="Directory for pre-apply backups (default: backups/).",
    )
    parser.add_argument(
        "--app-port",
        type=int,
        default=8000,
        help="Port to probe for a running FreePlay Uvicorn process (default: 8000).",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Back up DB and mark duplicate rows expired in a single transaction.",
    )
    return parser.parse_args(argv)


def _print_groups(
    session: Session,
    groups: list[DuplicateGroup],
    *,
    redact: Callable[[str], str],
) -> None:
    print(f"Duplicate active groups found: {len(groups)}")
    for idx, group in enumerate(groups, start=1):
        c = group.canonical
        print(f"\n[{idx}] Group: {redact(group.group_key)}")
        print(
            redact(
                f"  CANONICAL id={c.id} | source={c.source} | store={c.store} | "
                f"worth={c.worth} | end={c.end_date} | status={c.status} | "
                f"url={c.claim_url} | broadcasts=[{_format_broadcasts(session, c.id)}] | "
                f"title={c.title!r}"
            )
        )
        for d in group.duplicates:
            print(
                redact(
                    f"  DUPLICATE id={d.id} -> will mark status='expired' (merged_into={c.id}) | "
                    f"source={d.source} | store={d.store} | worth={d.worth} | end={d.end_date} | "
                    f"url={d.claim_url} | broadcasts=[{_format_broadcasts(session, d.id)}] | "
                    f"title={d.title!r}"
                )
            )


def _make_readonly_session_factory(db_path: Path) -> tuple[Any, sessionmaker[Session]]:
    uri = f"sqlite:///file:{db_path.resolve().as_posix()}?mode=ro&uri=true"
    engine = create_engine(uri, future=True)
    return engine, sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def _make_rw_session_factory(db_path: Path) -> tuple[Any, sessionmaker[Session]]:
    url = f"sqlite:///{db_path.resolve().as_posix()}"
    engine = create_db_engine(url)
    return engine, create_session_factory(engine)


def main(argv: list[str] | None = None) -> int:
    from app.core.config import get_settings

    args = _parse_args(argv)
    db_path = args.db.resolve()
    if not db_path.exists():
        print(f"Database file not found: {db_path}")
        return 1

    redactor = build_secret_filter(get_settings())
    redact = redactor.redact_text

    if not args.apply:
        engine, ro_factory = _make_readonly_session_factory(db_path)
        try:
            with ro_factory() as session:
                groups = find_duplicate_groups(session)
                _print_groups(session, groups, redact=redact)
        finally:
            engine.dispose()
        print("\nDry-run only: no database changes or backups were made. Pass --apply to repair.")
        return 0

    engine, rw_factory = _make_rw_session_factory(db_path)
    try:
        with rw_factory() as preview_session:
            groups = find_duplicate_groups(preview_session)
            _print_groups(preview_session, groups, redact=redact)

        result = apply_dedup_repair(
            rw_factory,
            db_path=db_path,
            backup_dir=args.backup_dir.resolve(),
            port=args.app_port,
        )
    except RuntimeError as exc:
        print(f"\nERROR: {redact(str(exc))}")
        return 2
    finally:
        engine.dispose()

    if result.groups_found == 0:
        print("\nNo duplicate active groups to repair; database unchanged.")
        return 0

    print(
        f"\nApplied duplicate repair: groups={result.groups_found}, "
        f"canonical_ids={result.canonical_ids}, merged_duplicate_ids={result.merged_duplicate_ids}, "
        f"broadcast_logs_preserved={result.broadcast_logs_preserved}, "
        f"backup={result.backup_path}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
