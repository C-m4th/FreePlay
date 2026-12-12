"""Offline tests for scripts/resummarize.py (flagged-dates, dry-run, --apply, and audit)."""

import sys
from pathlib import Path

import pytest
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session, sessionmaker

from app.ai.client import GeminiClient
from app.core.config import Settings
from app.core.db import Base, create_db_engine, create_session_factory
from app.models import AuditLog, Game, compute_url_hash
from tests.ai_fakes import FakeSDK, respond

SCRIPTS_DIR = Path(__file__).resolve().parent.parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import resummarize


def _make_temp_db(tmp_path: Path) -> tuple[Path, Engine, sessionmaker[Session]]:
    db_path = tmp_path / "temp_resum.db"
    url = f"sqlite:///{db_path.resolve().as_posix()}"
    engine = create_db_engine(url)
    Base.metadata.create_all(engine)
    return db_path, engine, create_session_factory(engine)


def _seed_dunk_and_clean(session: Session) -> None:
    session.add_all(
        [
            Game(
                id=18,
                title="DUNK Playtest Steam Key Giveaway",
                normalized_title="dunk playtest steam key",
                store="steam",
                source="rss",
                source_id="dunk-18",
                source_attribution="GamerPower (https://www.gamerpower.com)",
                claim_url="https://www.gamerpower.com/dunk-playtest-steam-key-giveaway",
                claim_url_hash=compute_url_hash(
                    "https://www.gamerpower.com/dunk-playtest-steam-key-giveaway"
                ),
                description_raw=(
                    "Claim free DUNK Closed Playtest Steam Key and join the playtest until December 6."
                ),
                end_date=None,
                platforms=["PC"],
                genres=["Sports"],
                ai_summary=(
                    "Claim a free Steam key to join the DUNK closed playtest. "
                    "Experience the game and participate in the testing period available until December 6."
                ),
                ai_is_fallback=False,
                status="active",
            ),
            Game(
                id=19,
                title="Clean Adventure Giveaway",
                normalized_title="clean adventure",
                store="steam",
                source="gamerpower",
                source_id="gp-19",
                claim_url="https://www.gamerpower.com/open/clean-adventure",
                claim_url_hash=compute_url_hash("https://www.gamerpower.com/open/clean-adventure"),
                description_raw="Explore dungeons for free.",
                end_date=None,
                platforms=["PC", "Steam"],
                ai_summary="Explore atmospheric dungeons and solve puzzles in this free Steam giveaway.",
                ai_is_fallback=False,
                status="active",
            ),
        ]
    )
    session.commit()


def test_resummarize_cli_dry_run_and_flagged_dates(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Dry-run detects DUNK id=18 via --flagged-dates without Gemini calls or DB writes."""
    db_path, engine, factory = _make_temp_db(tmp_path)
    try:
        with factory() as session:
            _seed_dunk_and_clean(session)
            flagged = resummarize.select_flagged_date_ids(session)
            assert flagged == [18]
    finally:
        engine.dispose()

    exit_code = resummarize.main(["--db", str(db_path), "--flagged-dates"])
    assert exit_code == 0
    out = capsys.readouterr().out
    assert "[DRY-RUN] Games processed: 1" in out
    assert "id=18 | date_flagged=True" in out
    assert "id=19" not in out
    assert "Dry-run only: 0 Gemini calls and 0 database changes" in out

    # Confirm DB unchanged.
    check_engine = create_db_engine(f"sqlite:///{db_path.as_posix()}")
    try:
        with Session(check_engine) as s:
            dunk = s.get(Game, 18)
            assert dunk is not None and "December 6" in (dunk.ai_summary or "")
            assert s.query(AuditLog).count() == 0
    finally:
        check_engine.dispose()


async def test_resummarize_apply_and_template_only(
    tmp_path: Path,
    ai_settings: Settings,
) -> None:
    """--apply refreshes stored summary & writes AuditLog; --template-only works with 0 SDK calls."""
    _db_path, engine, factory = _make_temp_db(tmp_path)
    try:
        with factory() as session:
            _seed_dunk_and_clean(session)

        # 1. FakeSDK returns a valid date-free AI summary -> saved and audit logged.
        good_sdk = FakeSDK(
            respond(
                '{"summary": "Claim a free Steam key to try DUNK closed playtest basketball matches.", '
                '"genre_tags": ["Sports"], "platform": "PC, Steam", "expiry": null}'
            )
        )
        outcomes = await resummarize.resummarize_games(
            factory,
            ai_settings,
            game_ids=[18],
            apply=True,
            gemini_client=GeminiClient(ai_settings, sdk_client=good_sdk),
        )
        assert len(outcomes) == 1
        assert outcomes[0].applied is True
        assert outcomes[0].date_flagged is True
        assert outcomes[0].used_fallback is False
        assert "December 6" not in outcomes[0].new_summary
        assert len(good_sdk.calls) == 1

        with factory() as session:
            dunk = session.get(Game, 18)
            assert dunk is not None and dunk.ai_summary == outcomes[0].new_summary
            assert dunk.ai_is_fallback is False
            audits = list(
                session.scalars(
                    select(AuditLog).where(AuditLog.event_type == "ai.resummarize")
                ).all()
            )
            assert len(audits) == 1
            assert audits[0].details == {"game_ids": [18], "template_only": False}

        # 2. --apply --template-only overwrites with deterministic fallback and 0 SDK calls.
        zero_sdk = FakeSDK(respond("unused"))
        tpl_outcomes = await resummarize.resummarize_games(
            factory,
            ai_settings,
            game_ids=[18],
            apply=True,
            template_only=True,
            gemini_client=GeminiClient(ai_settings, sdk_client=zero_sdk),
        )
        assert zero_sdk.calls == []
        assert tpl_outcomes[0].used_fallback is True
        with factory() as session:
            dunk = session.get(Game, 18)
            assert dunk is not None and dunk.ai_is_fallback is True
    finally:
        engine.dispose()
