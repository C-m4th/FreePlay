"""Step 8j tests for Microsoft Store (Xbox) display label and unchanged PC visibility/filters."""

from __future__ import annotations

from datetime import timedelta

from fastapi.testclient import TestClient
from sqlalchemy import Engine

from app.ai.client import GeminiClient
from app.ai.qa import GroundedQA
from app.channels.formatting import (
    format_discord_embed,
    format_discord_latest,
    format_telegram_alert,
    format_telegram_latest,
)
from app.core.config import Settings
from app.core.db import create_session_factory, get_db
from app.core.ranking import classify_offer
from app.core.repositories import GameRepository
from app.core.visibility import VisibilityContext
from app.main import create_app
from app.models.game import utc_now
from tests.ai_fakes import make_game


async def test_xbox_title_display_visibility_api_channels_and_offline_qa(
    test_settings: Settings,
    db_engine: Engine,
) -> None:
    """(Xbox) PC giveaways stay visible, classify full_game_store, and show Microsoft Store (Xbox)."""
    factory = create_session_factory(db_engine)
    now = utc_now().replace(microsecond=0)

    with factory() as session:
        xbox_game = make_game(
            session,
            id=44,
            title="Bebok Invasion (Xbox) Giveaway",
            normalized_title="bebok invasion",
            store="pc",
            source="gamerpower",
            source_id="3900",
            claim_url="https://www.gamerpower.com/open/bebok-invasion-xbox-giveaway",
            description_raw="Fast-paced retro shooter on PC and Xbox.",
            worth="$4.49",
            platforms=["PC", "Xbox Series X|S", "Xbox One"],
            end_date=None,
            first_seen=now - timedelta(hours=1),
            ai_summary=None,
            ai_is_fallback=True,
        )
        xbox_pc_only = make_game(
            session,
            id=45,
            title="Example Play Anywhere (Xbox) Giveaway",
            normalized_title="example play anywhere",
            store="pc",
            source="gamerpower",
            source_id="3901",
            claim_url="https://www.gamerpower.com/open/example-xbox-pc",
            description_raw="",
            platforms=["PC"],
            end_date=None,
            first_seen=now - timedelta(hours=2),
            ai_summary=None,
            ai_is_fallback=True,
        )
        steam_game = make_game(
            session,
            id=46,
            title="Vampire Party (Steam) Giveaway",
            normalized_title="vampire party",
            store="steam",
            source="gamerpower",
            source_id="3896",
            claim_url="https://www.gamerpower.com/open/vampire-party",
            platforms=["PC", "Steam"],
            end_date=now + timedelta(days=5),
            first_seen=now - timedelta(hours=3),
            ai_summary=None,
            ai_is_fallback=True,
        )
        epic_game = make_game(
            session,
            id=47,
            title="Bunnyhop (Epic Games) Giveaway",
            normalized_title="bunnyhop",
            store="epic",
            source="gamerpower",
            source_id="3886",
            claim_url="https://www.gamerpower.com/open/bunnyhop",
            platforms=["PC", "Epic Games Store"],
            end_date=now + timedelta(days=10),
            first_seen=now - timedelta(hours=4),
            ai_summary=None,
            ai_is_fallback=True,
        )
        generic_pc = make_game(
            session,
            id=48,
            title="World of Tanks Holiday Ops Bonus Code Giveaway",
            normalized_title="world of tanks holiday ops bonus code",
            store="pc",
            source="gamerpower",
            source_id="3875",
            claim_url="https://www.gamerpower.com/open/wot-holiday-ops",
            platforms=["PC"],
            end_date=now + timedelta(days=12),
            first_seen=now - timedelta(hours=5),
            ai_summary=None,
            ai_is_fallback=True,
        )
        session.commit()

        ctx = VisibilityContext.load(session, now=now)
        assert ctx.is_visible(xbox_game) is True
        assert ctx.is_visible(xbox_pc_only) is True
        assert classify_offer(xbox_game, api_type="Game").category == "full_game_store"
        assert classify_offer(xbox_pc_only, api_type=None).category == "full_game_store"
        assert xbox_game.store == "pc"

        # Telegram alerts & lists show Microsoft Store (Xbox) while generic PC stays hidden
        tg_xbox_alert = format_telegram_alert(xbox_game).text_html
        tg_xbox_pc_alert = format_telegram_alert(xbox_pc_only).text_html
        tg_generic_alert = format_telegram_alert(generic_pc).text_html
        assert "<b>Store:</b> Microsoft Store (Xbox)" in tg_xbox_alert
        assert "<b>Store:</b> Microsoft Store (Xbox)" in tg_xbox_pc_alert
        assert "<b>Store:</b>" not in tg_generic_alert

        tg_list = format_telegram_latest([xbox_game, xbox_pc_only, steam_game, epic_game, generic_pc])
        assert "— Microsoft Store (Xbox) ($4.49)" in tg_list
        assert "<b>2. Example Play Anywhere (Xbox) Giveaway</b> — Microsoft Store (Xbox)" in tg_list
        assert "— Steam" in tg_list
        assert "— Epic Games Store" in tg_list
        assert "Giveaway</b> — PC" not in tg_list

        # Discord alerts & lists match display rule cleanly
        assert format_discord_embed(xbox_game).fields[0].value == "Microsoft Store (Xbox)"
        assert format_discord_embed(xbox_pc_only).fields[0].value == "Microsoft Store (Xbox)"
        assert format_discord_embed(steam_game).fields[0].value == "Steam"
        assert format_discord_embed(epic_game).fields[0].value == "Epic Games Store"
        assert "Store" not in [f.name for f in format_discord_embed(generic_pc).fields]

        dc_list = format_discord_latest([xbox_game, xbox_pc_only, steam_game, epic_game, generic_pc])
        assert "**Microsoft Store (Xbox)**" in (dc_list.fields[0].value or "")
        assert "**Microsoft Store (Xbox)**" in (dc_list.fields[1].value or "")
        assert "**Steam**" in (dc_list.fields[2].value or "")
        assert "**Epic Games Store**" in (dc_list.fields[3].value or "")
        assert "**PC**" not in (dc_list.fields[4].value or "")

        # /latest (list_ranked_games) includes Bebok Invasion (Xbox) Giveaway
        page = GameRepository.list_ranked_games(session, store=None, now=now, settings=test_settings)
        assert xbox_game.id in [item.game.id for item in page.items]

        # Offline Q&A typed "free xbox games" surfaces it cleanly with no new command needed
        qa = GroundedQA(test_settings, GeminiClient(test_settings))
        qa_res = await qa.answer(session, question="free xbox games")
        assert qa_res.status == "answered"
        assert "Bebok Invasion (Xbox) Giveaway" in qa_res.answer
        assert "Microsoft Store (Xbox)" in qa_res.answer

    # REST API /api/games exposes store_display without mutating stored store
    app = create_app(test_settings)
    app.state.session_factory = factory

    def _override_db():
        with factory() as s:
            yield s

    app.dependency_overrides[get_db] = _override_db
    with TestClient(app) as client:
        data = client.get("/api/games?limit=10").json()
        by_id = {item["id"]: item for item in data["items"]}
        assert by_id[44]["store"] == "pc"
        assert by_id[44]["store_display"] == "Microsoft Store (Xbox)"
        assert by_id[46]["store_display"] == "Steam"
        assert by_id[47]["store_display"] == "Epic Games Store"
        assert by_id[48]["store_display"] == "PC"
