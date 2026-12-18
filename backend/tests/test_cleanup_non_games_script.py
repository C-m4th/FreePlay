"""Offline unit and integration tests for scripts/cleanup_non_games.py."""

import sqlite3
import sys
from datetime import timedelta
from pathlib import Path

from sqlalchemy import select

SCRIPTS_DIR = Path(__file__).resolve().parents[2] / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import cleanup_non_games

from app.core.db import create_db_engine, create_session_factory, init_db
from app.core.repositories import (
    RECONCILE_SNAPSHOT_EVENT_TYPE,
    BroadcastLogRepository,
)
from app.models import AuditLog, BroadcastLog, Game, compute_url_hash
from app.models.game import utc_now


def _seed_cleanup_db(session) -> None:
    now = utc_now().replace(microsecond=0)
    session.add_all(
        [
            Game(
                id=40,
                title="DungeonLoot: Open Beta Has Arrived!",
                normalized_title="dungeonloot open beta has arrived",
                store="epic",
                source="gamerpower",
                source_id="3293",
                claim_url="https://www.gamerpower.com/open/dungeonloot-open-beta-has-arrived",
                claim_url_hash=compute_url_hash(
                    "https://www.gamerpower.com/open/dungeonloot-open-beta-has-arrived"
                ),
                description_raw=(
                    "The GamerPower team is on a quest to bring more loot to gamers, "
                    "so we created DungeonLoot."
                ),
                first_seen=now - timedelta(hours=4),
                updated_at=now - timedelta(hours=4),
                status="active",
            ),
            Game(
                id=42,
                title="Giveaway Alerts Chrome Extension",
                normalized_title="giveaway alerts chrome extension",
                store="pc",
                source="gamerpower",
                source_id="2409",
                claim_url="https://www.gamerpower.com/open/giveaway-alerts-chrome-extension",
                claim_url_hash=compute_url_hash(
                    "https://www.gamerpower.com/open/giveaway-alerts-chrome-extension"
                ),
                description_raw="GamerPower Giveaway Alerts Chrome Extension.",
                first_seen=now - timedelta(hours=4),
                updated_at=now - timedelta(hours=4),
                status="active",
            ),
            Game(
                id=43,
                title="Bunnyhop (Epic Games) Giveaway",
                normalized_title="bunnyhop",
                store="epic",
                source="gamerpower",
                source_id="3886",
                claim_url="https://www.gamerpower.com/open/bunnyhop-epic-games-giveaway",
                claim_url_hash=compute_url_hash(
                    "https://www.gamerpower.com/open/bunnyhop-epic-games-giveaway"
                ),
                worth="$4.99",
                end_date=now + timedelta(days=7),
                first_seen=now - timedelta(hours=2),
                updated_at=now - timedelta(hours=2),
                status="active",
            ),
        ]
    )
    session.flush()
    session.add_all(
        [
            BroadcastLog(game_id=40, channel_name="telegram", status="sent", attempts=1),
            BroadcastLog(game_id=42, channel_name="discord", status="sent", attempts=1),
            BroadcastLog(game_id=43, channel_name="telegram", status="sent", attempts=1),
            BroadcastLog(game_id=43, channel_name="discord", status="sent", attempts=1),
            AuditLog(
                event_type=RECONCILE_SNAPSHOT_EVENT_TYPE,
                actor="scheduler",
                message="GP snapshot",
                details={
                    "source": "gamerpower",
                    "active_count": 3,
                    "confirmed_game_ids": [40, 42, 43],
                    "miss_counts": {},
                    "entry_types_by_id": {"3293": "Beta", "2409": "Other", "3886": "Game"},
                },
            ),
        ]
    )
    session.commit()


def test_cleanup_non_games_dry_run_refuses_live_server_and_applies_atomically(tmp_path: Path) -> None:
    """Dry-run finds ids 40 & 42 without mutation; --apply backs up, expires, audits, & preserves logs."""
    db_path = tmp_path / "freeplay.db"
    backup_dir = tmp_path / "backups"
    engine = create_db_engine(f"sqlite:///{db_path.as_posix()}")
    init_db(target_engine=engine)
    factory = create_session_factory(engine)
    try:
        with factory() as session:
            _seed_cleanup_db(session)

        dry = cleanup_non_games.inspect_non_games(factory)
        assert dry.applied is False
        assert [c.game_id for c in dry.candidates] == [40, 42]
        dry_text = cleanup_non_games.format_report(dry)
        assert "id=40" in dry_text and "id=42" in dry_text and "Bunnyhop" not in dry_text

        with factory() as session:
            assert session.get(Game, 40).status == "active"
            assert session.get(Game, 42).status == "active"

        # Refuses --apply when local server appears to be listening
        try:
            cleanup_non_games.apply_non_game_cleanup(
                factory,
                db_path=db_path,
                backup_dir=backup_dir,
                port_checker=lambda _h, _p: True,
            )
        except RuntimeError as exc:
            assert "running" in str(exc).lower()
        else:
            raise AssertionError("Expected RuntimeError when server port appears open")

        applied = cleanup_non_games.apply_non_game_cleanup(
            factory,
            db_path=db_path,
            backup_dir=backup_dir,
            port_checker=lambda _h, _p: False,
        )
        assert applied.applied is True
        assert applied.expired_ids == [40, 42]
        assert applied.backup_path is not None and applied.backup_path.exists()
        assert applied.broadcast_logs_preserved == 4

        # Backup reflects pre-cleanup active status
        bak = sqlite3.connect(str(applied.backup_path))
        try:
            bak_statuses = dict(bak.execute("SELECT id, status FROM games").fetchall())
            assert bak_statuses == {40: "active", 42: "active", 43: "active"}
        finally:
            bak.close()

        with factory() as session:
            assert session.get(Game, 40).status == "expired"
            assert session.get(Game, 42).status == "expired"
            assert session.get(Game, 43).status == "active"
            assert session.query(BroadcastLog).count() == 4
            audits = list(
                session.scalars(
                    select(AuditLog).where(
                        AuditLog.event_type == cleanup_non_games.NON_GAME_CLEANUP_EVENT_TYPE
                    )
                ).all()
            )
            assert {a.details["game_id"] for a in audits} == {40, 42}
            assert (
                BroadcastLogRepository.list_pending_games_for_channels(
                    session, channel_names=["telegram", "discord"]
                )
                == []
            )

        # Second dry-run is idempotent (0 candidates left)
        second = cleanup_non_games.inspect_non_games(factory)
        assert second.candidates == []
    finally:
        engine.dispose()
