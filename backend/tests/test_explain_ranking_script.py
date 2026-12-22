"""Tests for read-only scripts/explain_ranking.py diagnostic CLI."""

import subprocess
import sys
from datetime import timedelta
from pathlib import Path

from app.core.db import create_db_engine, create_session_factory, init_db
from app.core.ranking import DEFAULT_OFFER_RANK_ORDER
from app.core.repositories import AuditLogRepository
from app.models.game import utc_now
from tests.ai_fakes import make_game

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT_PATH = REPO_ROOT / "scripts" / "explain_ranking.py"


def test_explain_ranking_cli_prints_caps_order_fallback_count_and_no_secrets(tmp_path: Path) -> None:
    """explain_ranking.py reports active settings, cap cut lines, fallback counts, and empty GOG."""
    db_file = tmp_path / "rank_test.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    engine = create_db_engine(db_url)
    init_db(target_engine=engine)
    factory = create_session_factory(engine)

    now = utc_now().replace(microsecond=0)
    with factory() as session:
        # 5 full games + 1 key + 1 DLC + 1 playtest = 8 visible rows (triggers both Discord 5 & TG 6 caps)
        for i in range(1, 6):
            make_game(
                session,
                id=i,
                title=f"Full Game {i} (Epic Games) Giveaway",
                normalized_title=f"full game {i}",
                store="epic",
                source="gamerpower",
                source_id=str(100 + i),
                claim_url=f"https://www.gamerpower.com/open/fg-{i}",
                first_seen=now - timedelta(hours=i),
            )
        make_game(
            session,
            id=6,
            title="Dwarven Realms (Steam) Key Giveaway",
            normalized_title="dwarven realms",
            store="steam",
            source="gamerpower",
            source_id="201",
            claim_url="https://www.gamerpower.com/open/dwarven-realms",
            first_seen=now - timedelta(hours=10),
        )
        make_game(
            session,
            id=7,
            title="3on3 FreeStyle Memory Pack Steam Giveaway",
            normalized_title="3on3 freestyle memory pack",
            store="steam",
            source="gamerpower",
            source_id="202",
            claim_url="https://www.gamerpower.com/open/3on3-memory-pack",
            description_raw="Please note the base game is required to enjoy this DLC content.",
            first_seen=now - timedelta(hours=1),
        )
        make_game(
            session,
            id=8,
            title="Zero King (Beta) Steam Key Giveaway",
            normalized_title="zero king",
            store="steam",
            source="gamerpower",
            source_id="203",
            claim_url="https://www.gamerpower.com/open/zero-king-beta",
            first_seen=now,
        )
        make_game(
            session,
            id=9,
            title="Epic Extras (Epic Games) Giveaway",
            normalized_title="epic extras",
            store="epic",
            source="gamerpower",
            source_id="3890",
            claim_url="https://www.gamerpower.com/open/epic-extras",
            first_seen=now - timedelta(hours=2),
        )
        AuditLogRepository.record(
            session,
            event_type="reconcile.source_snapshot",
            actor="test",
            message="snapshot",
            details={
                "source": "gamerpower",
                "active_count": 9,
                "confirmed_game_ids": [1, 2, 3, 4, 5, 6, 7, 8, 9],
                "entry_types_by_id": {"201": "Game", "202": "DLC", "3890": "DLC"},
                "entry_published_by_id": {"201": (now - timedelta(days=2)).isoformat()},
            },
        )
        session.commit()
    engine.dispose()

    proc = subprocess.run(
        [sys.executable, str(SCRIPT_PATH), "--db-url", db_url],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    out = proc.stdout
    assert f"OFFER_RANK_ORDER: {','.join(DEFAULT_OFFER_RANK_ORDER)}" in out
    assert "=== /latest (all stores) (total=9) ===" in out
    assert "Fallback listed_time (first_seen): 8/9" in out
    assert "Classifier disagreements (API vs heuristic): 1 (ids: 9)" in out
    assert "heuristic-only rows: 6" in out
    assert "Full Game 1 (Epic Games) Giveaway" in out
    assert "(api_published)" in out
    assert "--- Discord cap (5) ---" in out
    assert "--- Telegram cap (6) ---" in out
    assert "=== Store: GOG (gog) (total=0) ===" in out
    assert "(no active giveaways)" in out
    assert "DLC (needs base game)" in out
    # Confirm key ranks before DLC inside Steam section (skip heuristic-only summary header)
    steam_section = out.split("=== Store: Steam (steam)")[1].split("===")[1]
    steam_list = steam_section[steam_section.index(" 1. [") :]
    assert steam_list.index("Dwarven Realms") < steam_list.index("3on3 FreeStyle")
    assert steam_list.index("3on3 FreeStyle") < steam_list.index("Zero King")
    # Never print secrets/tokens
    assert "TOKEN=" not in out
    assert "API_KEY=" not in out
    assert "WEBHOOK_URL=" not in out

    # --store flag filters to a single store section
    steam_only = subprocess.run(
        [sys.executable, str(SCRIPT_PATH), "--db-url", db_url, "--store", "steam"],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert steam_only.returncode == 0, steam_only.stdout + steam_only.stderr
    assert "=== Store: Steam (steam) (total=3) ===" in steam_only.stdout
    assert "=== /latest (all stores)" not in steam_only.stdout
