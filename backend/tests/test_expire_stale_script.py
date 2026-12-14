"""Offline tests for scripts/expire_stale.py (dry-run, --apply, backup, audit, circuit-breaker)."""

import sqlite3
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.db import Base, create_db_engine, create_session_factory
from app.core.repositories import (
    EXPIRED_MISSING_EVENT_TYPE,
    MERGED_DUPLICATE_EVENT_TYPE,
    MERGED_DUPLICATE_REASON,
    RECONCILE_SNAPSHOT_EVENT_TYPE,
    BroadcastLogRepository,
)
from app.ingestion.base import SnapshotEntry, SourceActiveSnapshot
from app.models import AuditLog, BroadcastLog, Game, compute_url_hash
from app.models.game import utc_now

SCRIPTS_DIR = Path(__file__).resolve().parent.parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import expire_stale


def _make_temp_db(tmp_path: Path) -> tuple[Path, Engine, sessionmaker[Session]]:
    db_path = tmp_path / "temp_stale.db"
    engine = create_db_engine(f"sqlite:///{db_path.resolve().as_posix()}")
    Base.metadata.create_all(engine)
    return db_path, engine, create_session_factory(engine)


def _seed_live_shaped_db(session: Session, now: datetime) -> dict[str, SourceActiveSnapshot]:
    """Seed exact live-shaped mix: 6 stale, 5 RSS DLCs (end_date=None), 1 active Game, 1 merged dup."""
    seen_old = now - timedelta(days=10)
    seen_recent = now - timedelta(days=2)

    games = [
        # 6 stale giveaways absent from official snapshots
        Game(
            id=1,
            title="Die Young (IndieGala) Giveaway",
            normalized_title="die young",
            store="drm-free",
            source="gamerpower",
            source_id="1294",
            source_attribution="GamerPower (https://www.gamerpower.com)",
            claim_url="https://www.gamerpower.com/open/die-young",
            claim_url_hash=compute_url_hash("https://www.gamerpower.com/open/die-young"),
            end_date=None,
            first_seen=seen_old,
            updated_at=seen_old,
            status="active",
        ),
        Game(
            id=18,
            title="DUNK Playtest Steam Key Giveaway",
            normalized_title="dunk playtest steam key",
            store="steam",
            source="rss",
            source_id="http://www.gamerpower.com/dunk-playtest-steam-key-giveaway",
            source_attribution="GamerPower (https://www.gamerpower.com)",
            claim_url="https://www.gamerpower.com/dunk-playtest-steam-key-giveaway",
            claim_url_hash=compute_url_hash("https://www.gamerpower.com/dunk-playtest-steam-key-giveaway"),
            description_raw="Join the playtest until December 6.",
            end_date=None,
            first_seen=seen_old,
            updated_at=seen_old,
            status="active",
        ),
        Game(
            id=23,
            title="OUTBREAK BREAKER (itch.io) Giveaway",
            normalized_title="outbreak breaker",
            store="itch",
            source="rss",
            source_id="http://www.gamerpower.com/outbreak-breaker-itch-io-giveaway",
            source_attribution="GamerPower (https://www.gamerpower.com)",
            claim_url="https://www.gamerpower.com/outbreak-breaker-itch-io-giveaway",
            claim_url_hash=compute_url_hash("https://www.gamerpower.com/outbreak-breaker-itch-io-giveaway"),
            end_date=None,
            first_seen=seen_old,
            updated_at=seen_old,
            status="active",
        ),
        Game(
            id=32,
            title="Dying Light: The Beast - Action Hero Essentials",
            normalized_title="dying light the beast action hero essentials",
            store="epic",
            source="cheapshark",
            source_id="cs-beast-gone",
            source_attribution="CheapShark (https://www.cheapshark.com)",
            claim_url="https://www.cheapshark.com/redirect?dealID=cs-beast-gone",
            claim_url_hash=compute_url_hash("https://www.cheapshark.com/redirect?dealID=cs-beast-gone"),
            end_date=None,
            first_seen=seen_recent,
            updated_at=seen_recent,
            status="active",
        ),
        Game(
            id=34,
            title="Dying Light - Hellraid (Epic Games) Giveaway",
            normalized_title="dying light hellraid",
            store="epic",
            source="rss",
            source_id="http://www.gamerpower.com/dying-light-hellraid-epic-games-giveaway",
            source_attribution="GamerPower (https://www.gamerpower.com)",
            claim_url="https://www.gamerpower.com/dying-light-hellraid-epic-games-giveaway",
            claim_url_hash=compute_url_hash("https://www.gamerpower.com/dying-light-hellraid-epic-games-giveaway"),
            end_date=None,
            first_seen=seen_recent,
            updated_at=seen_recent,
            status="active",
        ),
        Game(
            id=36,
            title="Call of Juarez: Gunslinger (Steam) Giveaway",
            normalized_title="call of juarez gunslinger",
            store="steam",
            source="rss",
            source_id="http://www.gamerpower.com/call-of-juarez-gunslinger",
            source_attribution="GamerPower (https://www.gamerpower.com)",
            claim_url="https://www.gamerpower.com/call-of-juarez-gunslinger",
            claim_url_hash=compute_url_hash("https://www.gamerpower.com/call-of-juarez-gunslinger"),
            end_date=None,
            first_seen=seen_recent,
            updated_at=seen_recent,
            status="active",
        ),
        # 5 RSS DLCs active in official ?platform=pc snapshot
        *[
            Game(
                id=gid,
                title=f"DLC Offer {gid}",
                normalized_title=f"dlc offer {gid}",
                store="pc",
                source="rss",
                source_id=f"http://www.gamerpower.com/{slug}",
                source_attribution="GamerPower (https://www.gamerpower.com)",
                claim_url=f"https://www.gamerpower.com/{slug}",
                claim_url_hash=compute_url_hash(f"https://www.gamerpower.com/{slug}"),
                end_date=None,
                first_seen=seen_old,
                updated_at=seen_old,
                status="active",
            )
            for gid, slug in (
                (20, "world-of-warships-holiday-pack-giveaway"),
                (21, "3on3-freestyle-10th-anniversary-memory-pack-steam-giveaway"),
                (22, "edge-of-memories-legacy-costume-pack-steam-giveaway"),
                (24, "the-sims-4-free-maker-packs"),
                (35, "world-of-tanks-holiday-ops-bonus-code-giveaway"),
            )
        ],
        # Plus active API games (keeping stale <= 30% or testing floor<=10) & CheapShark active deals
        *[
            Game(
                id=100 + idx,
                title=f"Active GP Game {idx}",
                normalized_title=f"active gp game {idx}",
                store="epic",
                source="gamerpower",
                source_id=f"gp-active-{idx}",
                source_attribution="GamerPower (https://www.gamerpower.com)",
                claim_url=f"https://www.gamerpower.com/open/active-gp-{idx}",
                claim_url_hash=compute_url_hash(f"https://www.gamerpower.com/open/active-gp-{idx}"),
                end_date=(now + timedelta(days=10)).replace(minute=0, second=0, microsecond=0),
                first_seen=seen_recent,
                updated_at=seen_recent,
                status="active",
            )
            for idx in range(1, 17)
        ],
        Game(
            id=200,
            title="Active CheapShark Deal",
            normalized_title="active cheapshark deal",
            store="epic",
            source="cheapshark",
            source_id="cs-active-1",
            source_attribution="CheapShark (https://www.cheapshark.com)",
            claim_url="https://www.cheapshark.com/redirect?dealID=cs-active-1",
            claim_url_hash=compute_url_hash("https://www.cheapshark.com/redirect?dealID=cs-active-1"),
            first_seen=seen_recent,
            updated_at=seen_recent,
            status="active",
        ),
        # Merged duplicate must stay untouched and excluded.
        Game(
            id=19,
            title="Die Young RSS Merged Dup",
            normalized_title="die young rss merged dup",
            store="indiegala",
            source="rss",
            source_id="http://www.gamerpower.com/die-young",
            claim_url="https://www.gamerpower.com/die-young",
            claim_url_hash=compute_url_hash("https://www.gamerpower.com/die-young"),
            first_seen=seen_old,
            updated_at=seen_old,
            status="expired",
        ),
    ]
    session.add_all(games)
    session.flush()

    for g in games:
        session.add(BroadcastLog(game_id=g.id, channel_name="telegram", status="sent", attempts=1))
        session.add(BroadcastLog(game_id=g.id, channel_name="discord", status="sent", attempts=1))
    session.add(
        AuditLog(
            event_type=MERGED_DUPLICATE_EVENT_TYPE,
            actor="scripts/dedup_existing.py",
            message="Merged duplicate",
            details={"duplicate_id": 19, "merged_into": 1, "reason": MERGED_DUPLICATE_REASON},
        )
    )
    session.commit()

    dlc_end = (now + timedelta(days=17)).replace(hour=23, minute=59, second=0, microsecond=0)
    gp_entries: dict[str, SnapshotEntry] = {}
    gp_by_slug: dict[str, SnapshotEntry] = {}
    gp_ids: set[str] = set()
    gp_slugs: set[str] = set()

    for idx in range(1, 17):
        sid = f"gp-active-{idx}"
        slug = f"active-gp-{idx}"
        e = SnapshotEntry(source_id=sid, slug=slug, item_type="Game", end_date=dlc_end + timedelta(days=5))
        gp_ids.add(sid)
        gp_slugs.add(slug)
        gp_entries[sid] = e
        gp_by_slug[slug] = e

    for idx, slug in enumerate(
        (
            "world-of-warships-holiday-pack-giveaway",
            "3on3-freestyle-10th-anniversary-memory-pack-steam-giveaway",
            "edge-of-memories-legacy-costume-pack-steam-giveaway",
            "the-sims-4-free-maker-packs",
            "world-of-tanks-holiday-ops-bonus-code-giveaway",
        )
    ):
        sid = f"dlc-api-{idx}"
        e = SnapshotEntry(source_id=sid, slug=slug, item_type="DLC", end_date=dlc_end)
        gp_ids.add(sid)
        gp_slugs.add(slug)
        gp_entries[sid] = e
        gp_by_slug[slug] = e

    return {
        "gamerpower": SourceActiveSnapshot(
            source="gamerpower",
            active_count=len(gp_ids),
            active_ids=gp_ids,
            active_slugs=gp_slugs,
            entries_by_id=gp_entries,
            entries_by_slug=gp_by_slug,
        ),
        "cheapshark": SourceActiveSnapshot(
            source="cheapshark",
            active_count=1,
            active_ids={"cs-active-1"},
            entries_by_id={"cs-active-1": SnapshotEntry(source_id="cs-active-1")},
        ),
    }


def test_expire_stale_dry_run_makes_zero_db_or_backup_changes(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Dry-run lists the 6 stale rows & 5 DLC end_date enrichments with 0 DB writes."""
    db_path, engine, factory = _make_temp_db(tmp_path)
    backup_dir = tmp_path / "backups"
    now = utc_now().replace(microsecond=0)
    try:
        with factory() as session:
            snapshots = _seed_live_shaped_db(session, now)
    finally:
        engine.dispose()

    rc = expire_stale.main(
        ["--db", str(db_path), "--backup-dir", str(backup_dir)],
        snapshots=snapshots,
    )
    assert rc == 0
    out = capsys.readouterr().out
    assert "Rows that WOULD EXPIRE: 6" in out
    for stale_id in ("id=1 ", "id=18 ", "id=23 ", "id=32 ", "id=34 ", "id=36 "):
        assert stale_id in out
    assert "Active rows to ENRICH end_date: 5" in out
    assert "Merged duplicates excluded: [19]" in out
    assert not backup_dir.exists()

    verify_engine = create_db_engine(f"sqlite:///{db_path.as_posix()}")
    try:
        with Session(verify_engine) as s:
            assert s.query(Game).filter_by(status="active").count() == 28
            assert s.query(AuditLog).filter_by(event_type=EXPIRED_MISSING_EVENT_TYPE).count() == 0
    finally:
        verify_engine.dispose()


def test_expire_stale_apply_refuses_when_running_and_otherwise_applies_safely(
    tmp_path: Path,
    test_settings: Settings,
) -> None:
    """--apply checks app-stopped, creates backup, expires in 1 tx, preserves broadcasts, and is idempotent."""
    db_path, engine, factory = _make_temp_db(tmp_path)
    backup_dir = tmp_path / "backups"
    now = utc_now().replace(microsecond=0)
    try:
        with factory() as session:
            snapshots = _seed_live_shaped_db(session, now)
            initial_logs = session.query(BroadcastLog).count()

        # 1. Refuses if Uvicorn port is open or exclusive DB lock held.
        with pytest.raises(RuntimeError, match="stop Uvicorn"):
            expire_stale.apply_expire_stale(
                factory,
                test_settings,
                db_path=db_path,
                backup_dir=backup_dir,
                snapshots=snapshots,
                port=8000,
                port_checker=lambda _h, _p: True,
                now=now,
            )
        assert not backup_dir.exists()

        lock_conn = sqlite3.connect(str(db_path), isolation_level=None)
        try:
            lock_conn.execute("BEGIN EXCLUSIVE")
            with pytest.raises(RuntimeError, match="stop Uvicorn"):
                expire_stale.apply_expire_stale(
                    factory,
                    test_settings,
                    db_path=db_path,
                    backup_dir=backup_dir,
                    snapshots=snapshots,
                    port=8000,
                    port_checker=lambda _h, _p: False,
                    now=now,
                )
        finally:
            lock_conn.execute("ROLLBACK")
            lock_conn.close()
        assert not backup_dir.exists()

        # 2. Apply cleanly -> backup + 6 expired + 5 end_date enriched + 0 deleted broadcast_logs.
        res = expire_stale.apply_expire_stale(
            factory,
            test_settings,
            db_path=db_path,
            backup_dir=backup_dir,
            snapshots=snapshots,
            port=8000,
            port_checker=lambda _h, _p: False,
            now=now,
        )
        assert res.applied is True
        assert sorted(res.expired_ids) == [1, 18, 23, 32, 34, 36]
        assert sorted(e.game_id for e in res.enriched_end_dates) == [20, 21, 22, 24, 35]
        assert res.backup_path is not None and res.backup_path.exists()
        assert res.broadcast_logs_preserved == initial_logs

        # Backup still holds pre-apply active state.
        bak_conn = sqlite3.connect(str(res.backup_path))
        try:
            bak_statuses = dict(bak_conn.execute("SELECT id, status FROM games").fetchall())
            assert all(bak_statuses[gid] == "active" for gid in (1, 18, 23, 32, 34, 36))
        finally:
            bak_conn.close()

        with factory() as session:
            for stale_id in (1, 18, 23, 32, 34, 36):
                assert session.get(Game, stale_id).status == "expired"
            for dlc_id in (20, 21, 22, 24, 35):
                row = session.get(Game, dlc_id)
                assert row is not None and row.status == "active" and row.end_date is not None
            assert session.get(Game, 19).status == "expired"
            assert session.query(BroadcastLog).count() == initial_logs
            assert (
                BroadcastLogRepository.list_pending_games_for_channels(
                    session,
                    channel_names=["telegram", "discord"],
                    now=now,
                )
                == []
            )
            assert session.query(AuditLog).filter_by(event_type=EXPIRED_MISSING_EVENT_TYPE).count() == 6
            assert (
                session.query(AuditLog).filter_by(event_type=RECONCILE_SNAPSHOT_EVENT_TYPE).count()
                == 2
            )

        # 3. Re-running dry-run / --apply is idempotent (0 expired, 0 enriched).
        repoll = expire_stale.inspect_stale_offers(
            factory,
            test_settings,
            snapshots=snapshots,
            now=now + timedelta(minutes=5),
        )
        assert repoll.candidates_to_expire == []
        assert repoll.enriched_end_dates == []
    finally:
        engine.dispose()


def test_expire_stale_apply_aborts_on_circuit_breaker_without_backup(
    tmp_path: Path,
    test_settings: Settings,
) -> None:
    """When >30% AND >10 active rows would expire, --apply aborts before creating a backup."""
    db_path, engine, factory = _make_temp_db(tmp_path)
    backup_dir = tmp_path / "backups"
    now = utc_now().replace(microsecond=0)
    try:
        with factory() as session:
            for i in range(1, 21):
                session.add(
                    Game(
                        id=i,
                        title=f"CB Game {i}",
                        normalized_title=f"cb game {i}",
                        store="steam",
                        source="gamerpower",
                        source_id=f"cb-{i}",
                        claim_url=f"https://www.gamerpower.com/open/cb-{i}",
                        claim_url_hash=compute_url_hash(f"https://www.gamerpower.com/open/cb-{i}"),
                        first_seen=now,
                        updated_at=now,
                        status="active",
                    )
                )
            session.commit()

        # Only 5 remain active -> 15 (>10 and 75% > 30%) would expire -> abort!
        small_gp = SourceActiveSnapshot(
            source="gamerpower",
            active_count=5,
            active_ids={f"cb-{i}" for i in range(1, 6)},
            entries_by_id={f"cb-{i}": SnapshotEntry(source_id=f"cb-{i}") for i in range(1, 6)},
        )
        with pytest.raises(RuntimeError, match="circuit-breaker aborted"):
            expire_stale.apply_expire_stale(
                factory,
                test_settings,
                db_path=db_path,
                backup_dir=backup_dir,
                snapshots={"gamerpower": small_gp},
                port=8000,
                port_checker=lambda _h, _p: False,
                now=now,
            )
        assert not backup_dir.exists()
        with factory() as session:
            assert session.query(Game).filter_by(status="active").count() == 20
    finally:
        engine.dispose()
