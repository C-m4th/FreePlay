"""Tests for scripts/seed_demo.py safety guards, visibility, facets, edge cases, and unsent rows."""

from __future__ import annotations

import importlib.util
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.core.config import Settings
from app.core.repositories import BroadcastLogRepository
from app.core.visibility import VisibilityContext
from app.main import create_app
from app.models.game import Game

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT_PATH = REPO_ROOT / "scripts" / "seed_demo.py"


def _load_seed_demo() -> Any:
    spec = importlib.util.spec_from_file_location("seed_demo", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    import sys

    sys.modules["seed_demo"] = module
    spec.loader.exec_module(module)
    return module


def test_seed_demo_refuses_real_freeplay_db(tmp_path: Path) -> None:
    """seed_demo.py hard-refuses any path named freeplay.db (exit code 2)."""
    seed_demo = _load_seed_demo()
    bad_path = tmp_path / "freeplay.db"
    assert seed_demo.main(["--db-path", str(bad_path), "--reset"]) == 2
    assert not bad_path.exists()

    with pytest.raises(ValueError, match="freeplay.db"):
        seed_demo.seed_demo_database(REPO_ROOT / "backend" / "FREEPLAY.DB", reset=True)


def test_seed_demo_populates_all_categories_stores_edge_cases_and_three_unsent(
    test_settings: Settings,
    tmp_path: Path,
) -> None:
    """Every row except expired & non_game passes VisibilityContext with full facet coverage."""
    seed_demo = _load_seed_demo()
    now = datetime.now(UTC).replace(microsecond=0)
    demo_db = tmp_path / "freeplay_demo.db"

    rc = seed_demo.main(["--db-path", str(demo_db), "--reset", "--now", now.isoformat()])
    assert rc == 0
    assert demo_db.is_file()

    # Re-running without --reset is idempotent.
    assert seed_demo.main(["--db-path", str(demo_db)]) == 0

    engine = create_engine(
        f"sqlite:///{demo_db.resolve().as_posix()}",
        future=True,
        connect_args={"check_same_thread": False},
    )
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
    try:
        with factory() as session:
            all_rows = list(session.scalars(select(Game).order_by(Game.id.asc())).all())
            assert len(all_rows) == 27

            vis = VisibilityContext.load(session, now=now)
            visible_rows = [row for row in all_rows if vis.is_visible(row)]
            hidden_rows = [row for row in all_rows if not vis.is_visible(row)]
            assert len(visible_rows) == 25
            assert {row.id for row in hidden_rows} == {26, 27}
            assert vis.exclusion_reason(session.get(Game, 26)) == "inactive"
            assert vis.exclusion_reason(session.get(Game, 27)) == "non_game"

            # Every claim URL uses example.com/demo/; images are local SVGs or None.
            for row in all_rows:
                assert row.claim_url.startswith("https://example.com/demo/")
                if row.image_url is not None:
                    assert row.image_url.startswith("/demo-images/demo-")
                    assert row.image_url.endswith(".svg")
                    assert (REPO_ROOT / "frontend" / "public" / row.image_url.lstrip("/")).is_file()

            # Exactly 3 visible active UNSENT demo games for Broadcast Now.
            pending = BroadcastLogRepository.list_pending_games_for_channels(
                session,
                channel_names=["telegram", "discord"],
                now=now,
                max_age_hours=48,
                limit=10,
            )
            assert [g.id for g in pending] == [10, 2, 1]

        demo_settings = test_settings.model_copy(
            update={"demo_mode": True, "demo_allow_live_send": False}
        )
        app = create_app(custom_settings=demo_settings, db_engine=engine)
        with TestClient(app) as client:
            cfg = client.get("/api/portal/config").json()
            assert cfg["demo_mode"] is True
            assert cfg["last_checked_at"] is not None

            games_body = client.get("/api/games", params={"limit": 50}).json()
            assert games_body["total"] == 25
            items = games_body["items"]
            categories = {item["offer_category"] for item in items}
            assert categories == {
                "full_game_store",
                "full_game_key",
                "store_content",
                "early_access",
                "playtest_beta",
                "trial_temporary",
                "unclassified_game",
            }
            # Edge cases present
            assert any(
                item["store"] == "epic" and item["offer_category"] == "store_content"
                for item in items
            )
            assert any(item["needs_base_game"] is True for item in items)
            assert any(item["end_date_iso"] is None for item in items)
            assert any(item["store_display"] == "Microsoft Store (Xbox)" for item in items)
            assert any(item["store_display"] == "PC" for item in items)
            assert any(item["summary_is_fallback"] is False for item in items)
            assert any(item["summary_is_fallback"] is True for item in items)
            assert any(item["image_url"] is None for item in items)
            assert any(len(item["summary_display"]) > 200 for item in items)

            # Every category tab and every store chip has >= 1 result.
            facets = client.get("/api/games/facets").json()
            assert facets["total"] == 25
            for tab, count in facets["categories"].items():
                assert count >= 1, f"Category tab '{tab}' is empty in demo seed"
            for chip, count in facets["stores"].items():
                assert count >= 1, f"Store chip '{chip}' is empty in demo seed"
    finally:
        engine.dispose()


def test_seed_demo_soonest_hours_and_answer_key_output(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """--soonest-hours defaults to 12h, rejects >=24h, and prints facilitator Answer Key."""
    from datetime import timedelta

    seed_demo = _load_seed_demo()
    anchor = datetime(2026, 12, 26, 8, 0, 0, tzinfo=UTC)
    db_default = tmp_path / "demo_default.db"
    db_custom = tmp_path / "demo_custom.db"

    assert seed_demo.main(["--db-path", str(db_default), "--reset", "--now", anchor.isoformat()]) == 0
    out_default = capsys.readouterr().out
    assert "FreePlay Demo Answer Key" in out_default
    assert "soonest 12h" in out_default
    assert "Starward Drift (Steam) Giveaway" in out_default
    assert "Frostline Frontier: Winter Train Pack" in out_default
    assert "Crimson Beacon Steam Key Giveaway" in out_default
    assert "Echo Quarry Playtest (Steam) Giveaway" in out_default
    assert "Baywatch Tactics Free Weekend Giveaway" in out_default
    assert "Pixel Rover (Xbox) Giveaway" in out_default
    assert "December 26, 2026 20:00 UTC" in out_default

    # Custom 8h window updates end_date and Answer Key.
    assert (
        seed_demo.main(
            [
                "--db-path",
                str(db_custom),
                "--reset",
                "--now",
                anchor.isoformat(),
                "--soonest-hours",
                "8",
            ]
        )
        == 0
    )
    out_custom = capsys.readouterr().out
    assert "soonest 8h" in out_custom
    assert "December 26, 2026 16:00 UTC" in out_custom

    engine = create_engine(f"sqlite:///{db_custom.resolve().as_posix()}", future=True)
    try:
        with sessionmaker(bind=engine)() as session:
            soonest = session.get(Game, 1)
            assert soonest is not None and soonest.end_date is not None
            end_utc = soonest.end_date.replace(tzinfo=UTC) if soonest.end_date.tzinfo is None else soonest.end_date.astimezone(UTC)
            assert end_utc == anchor + timedelta(hours=8)
    finally:
        engine.dispose()

    # Reject out-of-range soonest hours so the live seconds countdown always stays active.
    assert seed_demo.main(["--db-path", str(db_custom), "--soonest-hours", "24"]) == 2
    assert seed_demo.main(["--db-path", str(db_custom), "--soonest-hours", "0.2"]) == 2
