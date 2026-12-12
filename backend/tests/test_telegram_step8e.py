"""End-to-end verification tests for Step 8e Telegram commands, menus, splitting, and URL footer."""

import logging
from datetime import UTC, datetime, timedelta
from html.parser import HTMLParser
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import Engine
from telegram import (
    BotCommand,
    Chat,
    LinkPreviewOptions,
    Message,
    MessageEntity,
    Update,
)
from telegram.error import NetworkError
from telegram.ext import CommandHandler

from app.ai.client import GeminiClient
from app.ai.disclaimer import AI_DISCLAIMER, TEMPLATE_DISCLAIMER
from app.channels import DiscordChannel, TelegramChannel
from app.channels.formatting import (
    GAMERPOWER_ATTRIBUTION_URL,
    LATEST_MAX_GAMES,
    TELEGRAM_LIST_HARD_LIMIT,
    format_discord_latest,
    resolve_telegram_channel_url,
    telegram_visible_length,
)
from app.core.config import Settings
from app.core.db import create_session_factory
from app.core.logging import setup_logging
from app.core.rate_limit import SlidingWindowRateLimiter
from tests.ai_fakes import FakeSDK, make_game, respond


class _BalancedHTMLParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.stack: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.stack.append(tag)

    def handle_endtag(self, tag: str) -> None:
        assert self.stack and self.stack[-1] == tag, f"Unbalanced HTML </{tag}>"
        self.stack.pop()


class _MessageStub:
    def __init__(self, text: str = "") -> None:
        self.text = text
        self.replies: list[dict[str, Any]] = []

    async def reply_text(self, text: str, **kwargs: Any) -> None:
        self.replies.append({"text": text, **kwargs})


def _tg_update(text: str = "", *, chat_id: int = 910001) -> Any:
    return SimpleNamespace(
        effective_message=_MessageStub(text=text),
        effective_chat=SimpleNamespace(id=chat_id, type="private"),
    )


class _BotStub:
    def __init__(self) -> None:
        self.set_my_commands_calls: list[list[BotCommand]] = []
        self.set_my_commands_error: Exception | None = None

    async def set_my_commands(self, commands: list[BotCommand], **_kwargs: Any) -> bool:
        if self.set_my_commands_error is not None:
            raise self.set_my_commands_error
        self.set_my_commands_calls.append(list(commands))
        return True


class _AppStub:
    def __init__(self, bot: Any) -> None:
        self.bot = bot
        self.handlers: list[Any] = []
        self.error_handlers: list[Any] = []
        self.updater = SimpleNamespace(
            running=False,
            start_polling=self._noop_async,
            stop=self._noop_async,
        )
        self.running = False

    async def _noop_async(self, *_args: Any, **_kwargs: Any) -> None:
        return None

    def add_handler(self, handler: Any) -> None:
        self.handlers.append(handler)

    def add_error_handler(self, handler: Any) -> None:
        self.error_handlers.append(handler)

    async def initialize(self) -> None:
        return None

    async def start(self) -> None:
        self.running = True

    async def stop(self) -> None:
        self.running = False

    async def shutdown(self) -> None:
        return None


def _tg_settings(settings: Settings, **overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "enable_telegram": True,
        "telegram_bot_token": "123456789:AAFakeStep8eTokenSecretValue12345",
        "telegram_channel_id": "@FreePlayAlerts",
        "telegram_channel_url": None,
        "telegram_split_pause_seconds": 0.0,
    }
    values.update(overrides)
    return settings.model_copy(update=values)


async def test_step8e_list_sizes_8_3_0_and_discord_unchanged(
    ai_settings: Settings,
    db_engine: Engine,
) -> None:
    """7(a): /latest shows 6 of 8 (+ note), 3 of 3 (no note), 0 empty; Discord keeps 5."""
    factory = create_session_factory(db_engine)
    channel = TelegramChannel(_tg_settings(ai_settings), session_factory=factory)
    ctx = SimpleNamespace(args=[])

    # 0 games
    up_empty = _tg_update()
    await channel.handle_latest(up_empty, ctx)
    empty_reply = up_empty.effective_message.replies[0]["text"]
    assert "No active free PC game giveaways" in empty_reply
    assert '<a href="https://t.me/FreePlayAlerts">FreePlay Alerts</a>' in empty_reply
    assert TEMPLATE_DISCLAIMER in empty_reply

    # 3 games -> shows 3 without "Showing" note
    now = datetime(2026, 12, 11, 10, 0, tzinfo=UTC)
    with factory() as session:
        for i in range(1, 4):
            make_game(
                session,
                source_id=f"s8e-3-{i}",
                title=f"Three Pack {i}",
                normalized_title=f"three pack {i}",
                store="steam",
                claim_url=f"https://www.gamerpower.com/open/three-{i}",
                first_seen=now + timedelta(minutes=i),
            )
    up_three = _tg_update()
    await channel.handle_latest(up_three, ctx)
    three_reply = up_three.effective_message.replies[0]["text"]
    assert three_reply.count("Claim Now") == 3
    assert "Showing " not in three_reply

    # 8 games -> Telegram shows 6 + "Showing 6 of 8..."; Discord still caps at 5.
    with factory() as session:
        for i in range(4, 9):
            make_game(
                session,
                source_id=f"s8e-8-{i}",
                title=f"Eight Pack {i}",
                normalized_title=f"eight pack {i}",
                store="steam",
                claim_url=f"https://www.gamerpower.com/open/eight-{i}",
                first_seen=now + timedelta(minutes=i),
            )
    up_eight = _tg_update()
    await channel.handle_latest(up_eight, ctx)
    eight_reply = up_eight.effective_message.replies[0]["text"]
    assert eight_reply.count("Claim Now") == 6
    assert "Showing 6 of 8 active free PC game giveaways." in eight_reply

    with factory() as session:
        from app.core.repositories import GameRepository

        all_games, _ = GameRepository.list_games(session, active_only=True, limit=10)
        dc_embed = format_discord_latest(all_games)
        assert len([f for f in dc_embed.fields if f.name != "\u200b"]) == LATEST_MAX_GAMES == 5
        assert dc_embed.fields[-1].value == "Showing 5 of 8 active free PC game giveaways."


async def test_step8e_mixed_case_commands_and_identical_store_paths(
    ai_settings: Settings,
    db_engine: Engine,
) -> None:
    """7(b) & 7(g): /Steam, /EpicGames, /GOG match case-insensitively and match /latest & DM."""
    factory = create_session_factory(db_engine)
    with factory() as session:
        make_game(
            session,
            source_id="s8e-st-1",
            title="Steam Parity Pick",
            normalized_title="steam parity pick",
            store="steam",
            claim_url="https://www.gamerpower.com/open/steam-parity",
        )
        make_game(
            session,
            source_id="s8e-ep-1",
            title="Epic Parity Pick",
            normalized_title="epic parity pick",
            store="epic",
            claim_url="https://www.gamerpower.com/open/epic-parity",
        )

    sdk = FakeSDK(respond('{"status":"answered","answer":"unused","cited_fields":["title"]}'))
    app = _AppStub(_BotStub())
    channel = TelegramChannel(
        _tg_settings(ai_settings),
        session_factory=factory,
        gemini_client=GeminiClient(ai_settings, sdk_client=sdk),
        application=app,
        rate_limiter=SlidingWindowRateLimiter(max_requests=30, window_seconds=60.0),
    )
    channel.register_handlers(app)
    cmd_handlers = {
        next(iter(h.commands)): h for h in app.handlers if isinstance(h, CommandHandler)
    }
    dummy_bot = SimpleNamespace(username="FreePlayBot")
    for text, key in (("/Steam", "steam"), ("/EpicGames", "epicgames"), ("/GOG", "gog")):
        msg = Message(
            message_id=20,
            date=datetime(2026, 12, 11, 10, 0, tzinfo=UTC),
            chat=Chat(id=910002, type="private"),
            text=text,
            entities=[MessageEntity(type=MessageEntity.BOT_COMMAND, offset=0, length=len(text))],
        )
        msg.set_bot(dummy_bot)
        assert cmd_handlers[key].check_update(Update(update_id=9, message=msg)) is not None

    ctx = SimpleNamespace(args=[])
    up_steam, up_latest, up_dm = _tg_update(), _tg_update(), _tg_update("free steam")
    await channel.handle_steam(up_steam, ctx)
    await channel.handle_latest(up_latest, SimpleNamespace(args=["steam"]))
    await channel.handle_dm_question(up_dm, ctx)
    assert (
        up_steam.effective_message.replies[0]["text"]
        == up_latest.effective_message.replies[0]["text"]
        == up_dm.effective_message.replies[0]["text"]
    )

    up_gog, up_latest_gog, up_dm_gog = _tg_update(), _tg_update(), _tg_update("gog games")
    await channel.handle_gog(up_gog, ctx)
    await channel.handle_latest(up_latest_gog, SimpleNamespace(args=["gog"]))
    await channel.handle_dm_question(up_dm_gog, ctx)
    assert (
        up_gog.effective_message.replies[0]["text"]
        == up_latest_gog.effective_message.replies[0]["text"]
        == up_dm_gog.effective_message.replies[0]["text"]
    )
    assert "There are currently no active GOG giveaways in FreePlay." in up_gog.effective_message.replies[0]["text"]

    # Sanity check Discord stays untouched (does not alter /latest 5-cap).
    dc = DiscordChannel(
        ai_settings.model_copy(update={"enable_discord": False}),
        session_factory=factory,
    )
    assert dc.enabled is False
    assert sdk.calls == []


async def test_step8e_multipart_split_balanced_html_malicious_title_and_footer_variants(
    ai_settings: Settings,
    db_engine: Engine,
) -> None:
    """7(c), 7(d), 7(e): 2-3 valid HTML parts <=4096, 1 footer, GamerPower links, safe against injection."""
    factory = create_session_factory(db_engine)
    now = datetime(2026, 12, 11, 10, 0, tzinfo=UTC)
    with factory() as session:
        for i in range(1, 7):
            title = (
                f'Malicious <Quest> & Game {i} <a href="https://evil.com">FreePlay Alerts</a>'
                if i == 1
                else f"Long <Quest> & Game {i}"
            )
            make_game(
                session,
                source_id=f"mp-{i}",
                title=title,
                normalized_title=f"long quest game {i}",
                store="steam",
                source="gamerpower",
                claim_url=f"https://www.gamerpower.com/open/mp-{i}",
                first_seen=now + timedelta(minutes=6 - i),
                ai_summary=f"Summary & check #{i} for https://evil.org/steal: "
                + ("Tactical combat and exploration across uncharted islands. " * 25),
                ai_is_fallback=False,
            )

    channel = TelegramChannel(_tg_settings(ai_settings), session_factory=factory)
    up = _tg_update(chat_id=910003)
    await channel.handle_steam(up, SimpleNamespace(args=[]))
    replies = up.effective_message.replies
    assert 2 <= len(replies) <= 3

    for r in replies:
        html_part = r["text"]
        assert telegram_visible_length(html_part) <= TELEGRAM_LIST_HARD_LIMIT
        assert r["link_preview_options"] == LinkPreviewOptions(is_disabled=True)
        parser = _BalancedHTMLParser()
        parser.feed(html_part)
        parser.close()
        assert parser.stack == []

    joined = "\n".join(r["text"] for r in replies)
    assert "https://evil.com" not in joined
    assert "https://evil.org" not in joined
    assert joined.count(f'<a href="{GAMERPOWER_ATTRIBUTION_URL}">GamerPower</a>') == 6
    assert joined.count("For more details, please check the ") == 1
    assert '<a href="https://t.me/FreePlayAlerts">FreePlay Alerts</a>' in replies[-1]["text"]
    assert AI_DISCLAIMER in replies[-1]["text"]
    for earlier in replies[:-1]:
        assert "For more details, please check the " not in earlier
    positions = [joined.index(f"<b>{i}. ") for i in range(1, 7)]
    assert positions == sorted(positions)
    for i in range(1, 7):
        part_idx = next(idx for idx, r in enumerate(replies) if f"<b>{i}. " in r["text"])
        assert f"https://www.gamerpower.com/open/mp-{i}" in replies[part_idx]["text"]

    # 7(d): footer URL resolution matrix
    assert resolve_telegram_channel_url("@FreePlayAlerts", None) == "https://t.me/FreePlayAlerts"
    assert resolve_telegram_channel_url("-1001234567890", None) is None
    assert (
        resolve_telegram_channel_url("-1001234567890", "https://t.me/freeplay_official")
        == "https://t.me/freeplay_official"
    )
    assert resolve_telegram_channel_url("-1001234567890", "http://t.me/freeplay") is None
    assert resolve_telegram_channel_url("-1001234567890", "https://evil.example/FreePlay") is None
    assert resolve_telegram_channel_url("-1001234567890", "https://t.me/freeplay?ref=1") is None


async def test_step8e_set_my_commands_and_failure_isolation(
    test_settings: Settings,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """7(f): setMyCommands syncs exact 8 lowercase commands once; failure isolates cleanly."""
    settings = _tg_settings(test_settings)
    setup_logging(settings)
    token = settings.telegram_bot_token or ""

    ok_bot = _BotStub()
    ok_ch = TelegramChannel(settings, application=_AppStub(ok_bot), bot=ok_bot)
    await ok_ch.start()
    assert len(ok_bot.set_my_commands_calls) == 1
    assert [c.command for c in ok_bot.set_my_commands_calls[0]] == [
        "start",
        "help",
        "latest",
        "steam",
        "epicgames",
        "gog",
        "subscribe",
        "unsubscribe",
    ]
    await ok_ch.stop()

    bad_bot = _BotStub()
    bad_bot.set_my_commands_error = NetworkError(
        f"https://api.telegram.org/bot{token}/setMyCommands connection reset"
    )
    bad_ch = TelegramChannel(settings, application=_AppStub(bad_bot), bot=bad_bot)
    with caplog.at_level(logging.WARNING, logger="freeplay"):
        await bad_ch.start()
    assert bad_ch._started is True
    assert token not in caplog.text
    assert "api.telegram.org" not in caplog.text
    assert "[url]" in caplog.text
    assert any("setMyCommands" in r.getMessage() for r in caplog.records)
    await bad_ch.stop()
