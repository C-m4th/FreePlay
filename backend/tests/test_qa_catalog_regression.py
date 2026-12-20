"""Regression suite covering 30-game multi-store catalog Q&A, /latest, guardrails, and feedback."""

import json
from datetime import datetime, timedelta
from types import SimpleNamespace
from typing import Any

from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app.ai.client import GeminiClient
from app.ai.disclaimer import AI_DISCLAIMER, REFUSAL_DISCLAIMER, TEMPLATE_DISCLAIMER
from app.ai.fallback import format_end_date
from app.ai.qa import GroundedQA
from app.channels import DiscordChannel, TelegramChannel
from app.channels.formatting import DISCORD_EMBED_MAX_TOTAL, telegram_visible_length
from app.core.config import Settings
from app.core.db import create_session_factory
from app.core.rate_limit import SlidingWindowRateLimiter
from app.models.game import utc_now
from tests.ai_fakes import FakeSDK, make_second_game, respond


class _MessageStub:
    def __init__(self, text: str = "") -> None:
        self.text = text
        self.replies: list[dict[str, Any]] = []

    async def reply_text(self, text: str, **kwargs: Any) -> None:
        self.replies.append({"text": text, **kwargs})


def _tg_update(text: str, *, chat_id: int = 880001) -> Any:
    return SimpleNamespace(
        effective_message=_MessageStub(text=text),
        effective_chat=SimpleNamespace(id=chat_id, type="private"),
    )


class _DiscordInteractionStub:
    def __init__(self, user_id: int = 880002) -> None:
        self.user = SimpleNamespace(id=user_id, name="Tester", display_name="Tester")
        self.guild_id = 777001
        self.channel_id = 666001
        self.events: list[str] = []
        self.followup_messages: list[dict[str, Any]] = []
        outer = self

        class _Response:
            async def defer(self, **kwargs: Any) -> None:
                outer.events.append("defer")

        class _Followup:
            async def send(self, **kwargs: Any) -> None:
                outer.events.append("followup.send")
                outer.followup_messages.append(kwargs)

        self.response = _Response()
        self.followup = _Followup()


def _seed_30_active_games(session: Session) -> datetime:
    """Seed 30 active games across stores (0 GOG, Strange Antiquities oldest Epic at rank 30)."""
    now = utc_now().replace(minute=0, second=0, microsecond=0)
    base_time = now - timedelta(days=9)
    strange_end = now + timedelta(hours=6)
    specs: list[tuple[str, str, str | None, datetime | None]] = [
        # Rank 30 (oldest, beyond old limit=20): Strange Antiquities ending soon.
        (
            "Strange Antiquities (Epic Games) Giveaway",
            "epic",
            "$17.99",
            strange_end,
        ),
        *[
            (f"DRM-Free Classic {i}", "drm-free", "$9.99", now + timedelta(days=8))
            for i in range(1, 7)
        ],
        *[
            (f"Itch Indie Gem {i}", "itch", None, now + timedelta(days=9))
            for i in range(1, 6)
        ],
        *[
            (f"IndieGala Vault {i}", "indiegala", "$4.99", now + timedelta(days=10))
            for i in range(1, 5)
        ],
        *[
            (f"Ubisoft Showcase {i}", "ubisoft", "$29.99", now + timedelta(days=11))
            for i in range(1, 4)
        ],
        *[
            (f"PC Bundle Pick {i}", "pc", "$12.99", now + timedelta(days=12))
            for i in range(1, 3)
        ],
        *[
            (f"Steam Deal {i}", "steam", "$14.99", now + timedelta(days=13))
            for i in range(1, 8)
        ],
        # Two newest Epic games (total Epic = 3, GOG = 0).
        ("Zi (Epic Games) Giveaway", "epic", "$5.99", now + timedelta(days=4)),
        ("Julai (Epic Games) Giveaway", "epic", "$7.99", now + timedelta(days=4)),
    ]
    assert len(specs) == 30

    for idx, (title, store, worth, end_date) in enumerate(specs):
        game = make_second_game(
            session,
            source_id=f"reg-{idx + 1}",
            title=title,
            normalized_title=title.lower().replace("(", "").replace(")", ""),
            store=store,
            worth=worth,
            end_date=end_date,
            claim_url=f"https://www.gamerpower.com/open/reg-{idx + 1}",
        )
        game.first_seen = base_time + timedelta(hours=idx)
    session.commit()
    return strange_end


def _tg_channel(settings: Settings, factory: Any, sdk: FakeSDK) -> TelegramChannel:
    return TelegramChannel(
        settings.model_copy(
            update={
                "enable_telegram": True,
                "telegram_bot_token": "123456789:AAFakeTelegramBotTokenValue123456",
                "telegram_channel_id": "@freeplay_reg_test",
            }
        ),
        session_factory=factory,
        gemini_client=GeminiClient(settings, sdk_client=sdk),
        rate_limiter=SlidingWindowRateLimiter(max_requests=50, window_seconds=60.0),
    )


def _dc_channel(settings: Settings, factory: Any, sdk: FakeSDK) -> DiscordChannel:
    return DiscordChannel(
        settings.model_copy(
            update={
                "enable_discord": True,
                "discord_bot_token": "FakeDiscordBotTokenValueForTests123456",
                "discord_channel_id": "123456789012345678",
            }
        ),
        session_factory=factory,
        gemini_client=GeminiClient(settings, sdk_client=sdk),
        rate_limiter=SlidingWindowRateLimiter(max_requests=50, window_seconds=60.0),
    )


async def test_30_game_regression_catalog_consistency_and_feedback(
    ai_settings: Settings,
    db_engine: Engine,
) -> None:
    """Every observed utterance behaves consistently across GroundedQA, Telegram, and Discord."""
    factory = create_session_factory(db_engine)
    with factory() as session:
        _seed_30_active_games(session)

    sdk = FakeSDK(
        respond('{"status":"off_topic","answer":"Should never be used","cited_fields":[]}')
    )
    qa = GroundedQA(ai_settings, GeminiClient(ai_settings, sdk_client=sdk))
    tg = _tg_channel(ai_settings, factory, sdk)
    dc = _dc_channel(ai_settings, factory, sdk)
    ctx = SimpleNamespace(args=[])

    # 1. Epic queries must include Strange Antiquities (rank 30) alongside Julai and Zi (exact 3).
    for utterance in ("New epic games", "Epic"):
        with factory() as session:
            qa_res = await qa.answer(session, question=utterance)
        assert qa_res.status == "answered"
        assert "3 active Epic Games Store giveaways" in qa_res.answer
        assert "Strange Antiquities" in qa_res.answer
        assert "Julai" in qa_res.answer and "Zi" in qa_res.answer
        assert qa_res.disclaimer == TEMPLATE_DISCLAIMER
        assert AI_DISCLAIMER not in qa_res.answer

        up = _tg_update(utterance)
        await tg.handle_dm_question(up, ctx)
        tg_reply = up.effective_message.replies[0]["text"]
        assert "3 active Epic Games Store giveaways" in tg_reply
        assert "Strange Antiquities" in tg_reply
        assert TEMPLATE_DISCLAIMER in tg_reply and AI_DISCLAIMER not in tg_reply

        ix = _DiscordInteractionStub()
        await dc.handle_ask(ix, utterance)
        dc_embed = ix.followup_messages[0]["embed"]
        assert "3 active Epic Games Store giveaways" in (dc_embed.title or "")
        assert "Strange Antiquities" in str(dc_embed.to_dict())
        assert len(dc_embed) <= DISCORD_EMBED_MAX_TOTAL

    # 2. All Steam catalog utterances produce identical, exact (7) non-off-topic results.
    steam_utterances = (
        "Free steam",
        "Free steam games",
        "New steam games",
        "Steam",
        "Steam games",
        "Steam free",
    )
    qa_steam_answers: set[str] = set()
    tg_steam_answers: set[str] = set()
    dc_steam_answers: set[str] = set()
    for utterance in steam_utterances:
        with factory() as session:
            qa_res = await qa.answer(session, question=utterance)
        assert qa_res.status == "answered"
        assert "7 active Steam giveaways" in qa_res.answer
        assert "...and 2 more, use /latest steam" in qa_res.answer
        body = qa_res.answer.rsplit("\n\n", 1)[0]
        qa_steam_answers.add(body)

        up = _tg_update(utterance)
        await tg.handle_dm_question(up, ctx)
        tg_reply = up.effective_message.replies[0]["text"]
        assert "7 active Steam giveaways" in tg_reply
        assert "Showing 6 of 7 active Steam giveaways." in tg_reply
        assert telegram_visible_length(tg_reply) <= 4000
        tg_steam_answers.add(tg_reply)

        ix = _DiscordInteractionStub()
        await dc.handle_ask(ix, utterance)
        dc_embed = ix.followup_messages[0]["embed"]
        assert "7 active Steam giveaways" in (dc_embed.title or "")
        assert dc_embed.fields[-1].value == (
            "Showing 5 of 7 active Steam giveaways.\n"
            "Also available: 2 full games.\n"
            "For more details, please check the <#123456789012345678> channel."
        )
        dc_steam_answers.add(str(dc_embed.to_dict()))

    assert len(qa_steam_answers) == 1
    assert len(tg_steam_answers) == 1
    assert len(dc_steam_answers) == 1

    # 3. Zero-game store (GOG = 0) reports the exact active-store empty message.
    for utterance in ("Gog free", "Gog games"):
        with factory() as session:
            qa_res = await qa.answer(session, question=utterance)
        assert qa_res.status == "not_in_metadata"
        assert "There are currently no active GOG giveaways in FreePlay." in qa_res.answer
        assert qa_res.disclaimer == TEMPLATE_DISCLAIMER

        up = _tg_update(utterance)
        await tg.handle_dm_question(up, ctx)
        assert (
            "There are currently no active GOG giveaways in FreePlay."
            in up.effective_message.replies[0]["text"]
        )

        ix = _DiscordInteractionStub()
        await dc.handle_ask(ix, utterance)
        assert (
            "There are currently no active GOG giveaways in FreePlay."
            in (ix.followup_messages[0]["embed"].description or "")
        )

    # 4. General full-catalog intents ("what's new", "all games") report exact 30.
    for utterance in ("what's new", "all games"):
        up = _tg_update(utterance)
        await tg.handle_dm_question(up, ctx)
        tg_reply = up.effective_message.replies[0]["text"]
        assert "30 active free PC game giveaways" in tg_reply
        assert "Showing 6 of 30 active free PC game giveaways." in tg_reply

    # 5. Feedback phrases ("Those are wrong", etc.) reply politely without AI calls or off_topic.
    for phrase in ("Those are wrong", "wrong", "incorrect", "that's not right", "thanks"):
        with factory() as session:
            qa_res = await qa.answer(session, question=phrase)
        assert qa_res.status == "answered"
        assert "official store page" in qa_res.answer and "/latest" in qa_res.answer
        assert qa_res.disclaimer == REFUSAL_DISCLAIMER

        up = _tg_update(phrase)
        await tg.handle_dm_question(up, ctx)
        assert REFUSAL_DISCLAIMER in up.effective_message.replies[0]["text"]

        ix = _DiscordInteractionStub()
        await dc.handle_ask(ix, phrase)
        assert REFUSAL_DISCLAIMER in ix.followup_messages[0]["content"]

    # 6. /latest steam and /latest gog behave cleanly with 0 Gemini calls.
    up_latest_steam = _tg_update("/latest steam")
    await tg.handle_latest(up_latest_steam, SimpleNamespace(args=["steam"]))
    steam_latest_text = up_latest_steam.effective_message.replies[0]["text"]
    assert "Steam Deal 7" in steam_latest_text

    up_latest_gog = _tg_update("/latest gog")
    await tg.handle_latest(up_latest_gog, SimpleNamespace(args=["gog"]))
    assert (
        "There are currently no active GOG giveaways in FreePlay."
        in up_latest_gog.effective_message.replies[0]["text"]
    )

    assert sdk.calls == []


async def test_30_game_non_catalog_ai_context_and_count_postcheck(
    ai_settings: Settings,
    db_engine: Engine,
) -> None:
    """Non-catalog AI query gets all 30 games in index, rank-30 in details, and checks counts."""
    factory = create_session_factory(db_engine)
    with factory() as session:
        strange_end = _seed_30_active_games(session)

    bad_sdk = FakeSDK(
        respond(
            '{"status":"answered","answer":"There are two free games available on Epic.",'
            '"cited_fields":["title","store"]}'
        )
    )
    qa = GroundedQA(ai_settings, GeminiClient(ai_settings, sdk_client=bad_sdk))
    with factory() as session:
        res = await qa.answer(session, question="When does Strange Antiquities end?")

    prompt = bad_sdk.calls[0]["contents"]
    index_items = json.loads(
        prompt.split("<active_catalog_index>")[1].split("</active_catalog_index>")[0]
    )
    detail_items = json.loads(prompt.split("<game_metadata>")[1].split("</game_metadata>")[0])
    assert len(index_items) == 30
    assert any("Strange Antiquities" in item["title"] for item in index_items)
    assert len(detail_items) == GroundedQA.RELEVANT_DETAIL_LIMIT
    assert any("Strange Antiquities" in item["title"] for item in detail_items)

    # Hallucinated "two ... Epic" rejected (DB has 3 Epic games) -> deterministic fallback answers end date.
    assert res.is_fallback is True
    assert res.fallback_reason == "ungrounded_answer: mismatched_count"
    assert format_end_date(strange_end) in res.answer
