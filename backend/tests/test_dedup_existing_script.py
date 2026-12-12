"""Offline tests for scripts/dedup_existing.py (dry-run, safety guards, backup, audit, and repoll)."""

import sqlite3
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
import respx
from sqlalchemy import Engine, create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.db import Base, create_db_engine, create_session_factory
from app.core.repositories import (
    MERGED_DUPLICATE_EVENT_TYPE,
    MERGED_DUPLICATE_REASON,
    BroadcastLogRepository,
    GameRepository,
)
from app.ingestion.pipeline import IngestionPipeline
from app.models import AuditLog, BroadcastLog, Game, compute_url_hash

SCRIPTS_DIR = Path(__file__).resolve().parent.parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import dedup_existing


def _make_temp_db(tmp_path: Path) -> tuple[Path, Engine, sessionmaker[Session]]:
    db_path = tmp_path / "temp_freeplay.db"
    url = f"sqlite:///{db_path.resolve().as_posix()}"
    engine = create_db_engine(url)
    Base.metadata.create_all(engine)
    factory = create_session_factory(engine)
    return db_path, engine, factory


def _seed_real_shaped_duplicates(session: Session) -> None:
    """Seed ids 1/19 (Die Young) and 27/33 (Will Glow the Wisp) plus non-duplicate Dying Light titles."""
    t_old = datetime(2026, 12, 4, 7, 25, tzinfo=UTC)
    t_new = datetime(2026, 12, 12, 6, 7, tzinfo=UTC)

    g1 = Game(
        id=1,
        title="Die Young (IndieGala) Giveaway",
        normalized_title="die young",
        store="drm-free",
        source="gamerpower",
        source_id="1294",
        source_attribution="GamerPower (https://www.gamerpower.com)",
        claim_url="https://www.gamerpower.com/open/die-young",
        claim_url_hash=compute_url_hash("https://www.gamerpower.com/open/die-young"),
        worth="$19.99",
        platforms=["PC", "DRM-Free"],
        description_raw="API description for Die Young.",
        first_seen=t_old,
        updated_at=t_old,
        status="active",
    )
    g19 = Game(
        id=19,
        title="Die Young (IndieGala) Giveaway",
        normalized_title="die young",
        store="indiegala",
        source="rss",
        source_id="http://www.gamerpower.com/die-young",
        source_attribution="GamerPower (https://www.gamerpower.com)",
        claim_url="https://www.gamerpower.com/die-young",
        claim_url_hash=compute_url_hash("https://www.gamerpower.com/die-young"),
        worth=None,
        platforms=["PC"],
        description_raw="RSS summary for Die Young.",
        first_seen=t_old,
        updated_at=t_old,
        status="active",
    )
    g27 = Game(
        id=27,
        title="Will Glow the Wisp (itchio) Giveaway",
        normalized_title="will glow the wisp itchio",
        store="itch",
        source="gamerpower",
        source_id="1482",
        source_attribution="GamerPower (https://www.gamerpower.com)",
        claim_url="https://www.gamerpower.com/open/will-glow-the-wisp-itchio",
        claim_url_hash=compute_url_hash("https://www.gamerpower.com/open/will-glow-the-wisp-itchio"),
        worth="$2.99",
        platforms=["PC", "Itch.io", "DRM-Free"],
        end_date=datetime(2027, 1, 5, 23, 59, 59, tzinfo=UTC),
        description_raw="API description for Will Glow.",
        first_seen=t_new,
        updated_at=t_new,
        status="active",
    )
    g33 = Game(
        id=33,
        title="Will Glow the Wisp (itchio) Giveaway",
        normalized_title="will glow the wisp itchio",
        store="pc",
        source="rss",
        source_id="http://www.gamerpower.com/will-glow-the-wisp-itchio",
        source_attribution="GamerPower (https://www.gamerpower.com)",
        claim_url="https://www.gamerpower.com/will-glow-the-wisp-itchio",
        claim_url_hash=compute_url_hash("https://www.gamerpower.com/will-glow-the-wisp-itchio"),
        worth=None,
        platforms=["PC"],
        end_date=None,
        description_raw="RSS description for Will Glow.",
        first_seen=t_new,
        updated_at=t_new,
        status="active",
    )
    # Non-duplicate pair that must stay completely untouched.
    g32 = Game(
        id=32,
        title="Dying Light: The Beast - Action Hero Essentials",
        normalized_title="dying light the beast action hero essentials",
        store="epic",
        source="cheapshark",
        source_id="cs-dl-beast",
        claim_url="https://www.cheapshark.com/redirect?dealID=dlbeast",
        claim_url_hash=compute_url_hash("https://www.cheapshark.com/redirect?dealID=dlbeast"),
        worth="$9.99",
        platforms=["PC", "Epic Games Store"],
        first_seen=t_new,
        updated_at=t_new,
        status="active",
    )
    g34 = Game(
        id=34,
        title="Dying Light - Hellraid (Epic Games) Giveaway",
        normalized_title="dying light hellraid",
        store="epic",
        source="rss",
        source_id="http://www.gamerpower.com/dying-light-hellraid-epic-games-giveaway",
        source_attribution="GamerPower (https://www.gamerpower.com)",
        claim_url="https://www.gamerpower.com/dying-light-hellraid-epic-games-giveaway",
        claim_url_hash=compute_url_hash(
            "https://www.gamerpower.com/dying-light-hellraid-epic-games-giveaway"
        ),
        platforms=["PC"],
        first_seen=t_new,
        updated_at=t_new,
        status="active",
    )
    session.add_all([g1, g19, g27, g33, g32, g34])
    session.flush()

    for gid in (1, 19, 27, 33, 32, 34):
        for ch in ("telegram", "discord"):
            session.add(BroadcastLog(game_id=gid, channel_name=ch, status="sent", attempts=1))
    session.commit()


def test_dedup_existing_dry_run_identifies_two_groups_without_changes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Dry-run finds exact canonical + duplicate pairs, prints summary, and leaves DB/backups untouched."""
    db_path, engine, factory = _make_temp_db(tmp_path)
    backup_dir = tmp_path / "backups"
    try:
        with factory() as session:
            _seed_real_shaped_duplicates(session)
    finally:
        engine.dispose()

    exit_code = dedup_existing.main(["--db", str(db_path), "--backup-dir", str(backup_dir)])
    assert exit_code == 0
    captured = capsys.readouterr().out
    assert "Duplicate active groups found: 2" in captured
    assert "CANONICAL id=1" in captured and "DUPLICATE id=19" in captured
    assert "CANONICAL id=27" in captured and "DUPLICATE id=33" in captured
    assert "Dry-run only" in captured
    assert not backup_dir.exists()

    verify_engine = create_engine(f"sqlite:///{db_path.as_posix()}")
    try:
        with Session(verify_engine) as s:
            assert s.query(Game).filter_by(status="active").count() == 6
            assert s.query(AuditLog).count() == 0
    finally:
        verify_engine.dispose()


def test_dedup_existing_canonical_selection_tiebreakers(tmp_path: Path) -> None:
    """Canonical choice obeys API > already broadcast > oldest."""
    _, engine, factory = _make_temp_db(tmp_path)
    t1 = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
    t2 = t1 + timedelta(hours=1)
    try:
        with factory() as session:
            # Group A: both RSS, newer one (#102) already broadcast -> #102 wins over older #101.
            session.add_all(
                [
                    Game(
                        id=101,
                        title="Tie Break One",
                        normalized_title="tie break one",
                        store="pc",
                        source="rss",
                        source_id="r1",
                        claim_url="https://example.org/tb1-a",
                        claim_url_hash=compute_url_hash("https://example.org/tb1-a"),
                        first_seen=t1,
                        status="active",
                    ),
                    Game(
                        id=102,
                        title="Tie Break One (Steam)",
                        normalized_title="tie break one",
                        store="steam",
                        source="rss",
                        source_id="r2",
                        claim_url="https://example.org/tb1-b",
                        claim_url_hash=compute_url_hash("https://example.org/tb1-b"),
                        first_seen=t2,
                        status="active",
                    ),
                ]
            )
            session.flush()
            session.add(BroadcastLog(game_id=102, channel_name="telegram", status="sent", attempts=1))

            # Group B: both RSS, neither broadcast -> older #201 wins over newer #202.
            session.add_all(
                [
                    Game(
                        id=202,
                        title="Tie Break Two (Steam)",
                        normalized_title="tie break two",
                        store="steam",
                        source="rss",
                        source_id="r4",
                        claim_url="https://example.org/tb2-b",
                        claim_url_hash=compute_url_hash("https://example.org/tb2-b"),
                        first_seen=t2,
                        status="active",
                    ),
                    Game(
                        id=201,
                        title="Tie Break Two",
                        normalized_title="tie break two",
                        store="pc",
                        source="rss",
                        source_id="r3",
                        claim_url="https://example.org/tb2-a",
                        claim_url_hash=compute_url_hash("https://example.org/tb2-a"),
                        first_seen=t1,
                        status="active",
                    ),
                ]
            )
            session.commit()

            groups = dedup_existing.find_duplicate_groups(session)
            assert [(g.canonical.id, [d.id for d in g.duplicates]) for g in groups] == [
                (102, [101]),
                (201, [202]),
            ]
    finally:
        engine.dispose()


def test_dedup_existing_apply_refuses_when_port_open_or_db_locked(tmp_path: Path) -> None:
    """--apply refuses cleanly with a stop-Uvicorn message when port 8000 is open or DB is locked."""
    db_path, engine, factory = _make_temp_db(tmp_path)
    backup_dir = tmp_path / "backups"
    try:
        with factory() as session:
            _seed_real_shaped_duplicates(session)

        # Case 1: localhost port open
        with pytest.raises(RuntimeError, match="stop Uvicorn"):
            dedup_existing.apply_dedup_repair(
                factory,
                db_path=db_path,
                backup_dir=backup_dir,
                port=8000,
                port_checker=lambda _h, _p: True,
            )
        assert not backup_dir.exists()

        # Case 2: exclusive SQLite lock held by another connection
        lock_conn = sqlite3.connect(str(db_path), isolation_level=None)
        try:
            lock_conn.execute("BEGIN EXCLUSIVE")
            with pytest.raises(RuntimeError, match="stop Uvicorn"):
                dedup_existing.apply_dedup_repair(
                    factory,
                    db_path=db_path,
                    backup_dir=backup_dir,
                    port=8000,
                    port_checker=lambda _h, _p: False,
                )
        finally:
            lock_conn.execute("ROLLBACK")
            lock_conn.close()
        assert not backup_dir.exists()
    finally:
        engine.dispose()


async def test_dedup_existing_apply_backup_audit_and_end_to_end_repoll_regression(
    tmp_path: Path,
    test_settings: Settings,
) -> None:
    """End-to-end: apply on temp DB creates backup + audit rows, preserves broadcasts, and repoll stays idle."""
    db_path, engine, factory = _make_temp_db(tmp_path)
    backup_dir = tmp_path / "backups"
    repair_time = datetime(2026, 12, 12, 16, 0, tzinfo=UTC)
    repoll_time = repair_time + timedelta(minutes=30)

    try:
        with factory() as session:
            _seed_real_shaped_duplicates(session)
            # Also seed one extra group where ONLY the duplicate was broadcast (canonical unbroadcast)
            # to verify canonical inherits sent protection so --apply never triggers a channel re-send.
            session.add_all(
                [
                    Game(
                        id=50,
                        title="Carry Sent Test (itch.io) Giveaway",
                        normalized_title="carry sent test",
                        store="itch",
                        source="gamerpower",
                        source_id="gp-50",
                        source_attribution="GamerPower (https://www.gamerpower.com)",
                        claim_url="https://www.gamerpower.com/open/carry-sent-test",
                        claim_url_hash=compute_url_hash("https://www.gamerpower.com/open/carry-sent-test"),
                        worth="$4.99",
                        platforms=["PC", "Itch.io"],
                        first_seen=repair_time - timedelta(hours=2),
                        status="active",
                    ),
                    Game(
                        id=51,
                        title="Carry Sent Test (itchio) Giveaway",
                        normalized_title="carry sent test itchio",
                        store="pc",
                        source="rss",
                        source_id="rss-51",
                        source_attribution="GamerPower (https://www.gamerpower.com)",
                        claim_url="https://www.gamerpower.com/carry-sent-test",
                        claim_url_hash=compute_url_hash("https://www.gamerpower.com/carry-sent-test"),
                        platforms=["PC"],
                        first_seen=repair_time - timedelta(hours=2),
                        status="active",
                    ),
                ]
            )
            session.flush()
            session.add(BroadcastLog(game_id=51, channel_name="telegram", status="sent", attempts=1))
            session.add(BroadcastLog(game_id=51, channel_name="discord", status="sent", attempts=1))
            session.commit()
            initial_game_count = session.query(Game).count()

        result = dedup_existing.apply_dedup_repair(
            factory,
            db_path=db_path,
            backup_dir=backup_dir,
            port=8000,
            port_checker=lambda _h, _p: False,
            now=repair_time,
        )

        assert result.groups_found == 3
        assert result.canonical_ids == [1, 27, 50]
        assert result.merged_duplicate_ids == [19, 33, 51]
        assert result.backup_path is not None and result.backup_path.exists()
        assert result.backup_path.name.startswith("freeplay-")
        assert result.backup_path.suffix == ".db"

        # Backup contains pre-repair active state for duplicate ids.
        bak_conn = sqlite3.connect(str(result.backup_path))
        try:
            bak_statuses = dict(bak_conn.execute("SELECT id, status FROM games").fetchall())
            assert bak_statuses[19] == "active"
            assert bak_statuses[33] == "active"
        finally:
            bak_conn.close()

        with factory() as session:
            # Canonical rows active, duplicates expired, broadcast_logs never deleted, 0 pending.
            statuses = {g.id: g.status for g in session.scalars(select(Game)).all()}
            assert statuses[1] == "active" and statuses[27] == "active" and statuses[50] == "active"
            assert statuses[19] == "expired" and statuses[33] == "expired" and statuses[51] == "expired"
            assert GameRepository.list_merged_duplicate_ids(session) == {19, 33, 51}

            audits = list(
                session.scalars(
                    select(AuditLog).where(AuditLog.event_type == MERGED_DUPLICATE_EVENT_TYPE)
                ).all()
            )
            assert len(audits) == 3
            assert {(a.details["duplicate_id"], a.details["merged_into"], a.details["reason"]) for a in audits} == {
                (19, 1, MERGED_DUPLICATE_REASON),
                (33, 27, MERGED_DUPLICATE_REASON),
                (51, 50, MERGED_DUPLICATE_REASON),
            }
            assert session.query(BroadcastLog).filter(BroadcastLog.game_id.in_([19, 33, 51])).count() == 6
            assert (
                BroadcastLogRepository.list_pending_games_for_channels(
                    session,
                    channel_names=["telegram", "discord"],
                    now=repair_time,
                )
                == []
            )
            broadcast_snapshot_before = sorted(
                (row.game_id, row.channel_name, row.status, row.attempts)
                for row in session.scalars(select(BroadcastLog)).all()
            )

        # Re-run full ingestion with matching API + RSS fixtures -> 0 inserts, 0 status changes, 0 broadcasts.
        gp_payload = [
            {
                "id": 1294,
                "title": "Die Young (IndieGala) Giveaway",
                "worth": "$19.99",
                "description": "API description for Die Young.",
                "open_giveaway_url": "https://www.gamerpower.com/open/die-young",
                "platforms": "PC, DRM-Free",
                "type": "Game",
                "status": "Active",
                "end_date": "N/A",
            },
            {
                "id": 1482,
                "title": "Will Glow the Wisp (itchio) Giveaway",
                "worth": "$2.99",
                "description": "API description for Will Glow.",
                "open_giveaway_url": "https://www.gamerpower.com/open/will-glow-the-wisp-itchio",
                "platforms": "PC, Itch.io, DRM-Free",
                "type": "Game",
                "status": "Active",
                "end_date": "2027-01-05 23:59:59",
            },
        ]
        rss_xml = """<?xml version="1.0" encoding="UTF-8" ?>
        <rss version="2.0">
          <channel>
            <item>
              <title>Die Young (IndieGala) Giveaway</title>
              <link>https://www.gamerpower.com/die-young</link>
              <guid>http://www.gamerpower.com/die-young</guid>
              <description>RSS summary for Die Young.</description>
            </item>
            <item>
              <title>Will Glow the Wisp (itchio) Giveaway</title>
              <link>https://www.gamerpower.com/will-glow-the-wisp-itchio</link>
              <guid>http://www.gamerpower.com/will-glow-the-wisp-itchio</guid>
              <description>RSS description for Will Glow.</description>
            </item>
          </channel>
        </rss>"""

        pipeline = IngestionPipeline(test_settings)
        with factory() as session, respx.mock() as mock_http:
            mock_http.get("https://www.gamerpower.com/api/giveaways").mock(
                return_value=httpx.Response(200, json=gp_payload)
            )
            mock_http.get("https://www.cheapshark.com/api/1.0/deals").mock(
                return_value=httpx.Response(200, json=[])
            )
            mock_http.get("https://www.gamerpower.com/rss/pc").mock(
                return_value=httpx.Response(200, text=rss_xml)
            )
            report = await pipeline.run(session, now=repoll_time)
            session.commit()

        assert report.inserted == 0
        with factory() as session:
            assert session.query(Game).count() == initial_game_count
            statuses_after = {g.id: g.status for g in session.scalars(select(Game)).all()}
            assert statuses_after == statuses
            broadcast_snapshot_after = sorted(
                (row.game_id, row.channel_name, row.status, row.attempts)
                for row in session.scalars(select(BroadcastLog)).all()
            )
            assert broadcast_snapshot_after == broadcast_snapshot_before
            assert (
                BroadcastLogRepository.list_pending_games_for_channels(
                    session,
                    channel_names=["telegram", "discord"],
                    now=repoll_time,
                )
                == []
            )
    finally:
        engine.dispose()
