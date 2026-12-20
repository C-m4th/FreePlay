"""Official async Telegram Bot API channel (channel alerts, commands, grounded DM Q&A)."""

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable, Sequence
from datetime import timedelta
from typing import Any

from sqlalchemy.orm import Session, sessionmaker
from telegram import (
    BotCommand,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    LinkPreviewOptions,
    Update,
)
from telegram.constants import ParseMode
from telegram.error import (
    BadRequest,
    Forbidden,
    InvalidToken,
    NetworkError,
    RetryAfter,
    TelegramError,
    TimedOut,
)
from telegram.ext import (
    Application,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from app.ai.catalog_intent import detect_catalog_intent, parse_latest_args
from app.ai.client import GeminiClient
from app.ai.disclaimer import REFUSAL_DISCLAIMER
from app.ai.guardrails import filter_urls, match_feedback_phrase
from app.ai.qa import GroundedQA
from app.channels.base import (
    Channel,
    ChannelError,
    ChannelHealth,
    ChannelPermanentError,
    ChannelRateLimitError,
    ChannelTransientError,
    SendResult,
)
from app.channels.formatting import (
    escape_telegram_html,
    format_telegram_alert,
    format_telegram_game_list_parts,
    format_telegram_qa_reply,
    match_friendly_greeting,
    match_vague_catalog_query,
)
from app.core.config import Settings
from app.core.db import SessionLocal, session_scope
from app.core.logging import sanitize_error_message
from app.core.rate_limit import SlidingWindowRateLimiter
from app.core.repositories import GameRepository, SubscriberRepository
from app.models.game import Game

logger = logging.getLogger("freeplay.channels.telegram")

_HTML_LINK_PREVIEW_DISABLED = LinkPreviewOptions(is_disabled=True)
_ANY_URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)

TELEGRAM_BOT_COMMANDS: tuple[BotCommand, ...] = (
    BotCommand("start", "Welcome message and overview"),
    BotCommand("help", "Commands, privacy, and usage info"),
    BotCommand("latest", "Show latest active free PC games"),
    BotCommand("steam", "Show active free Steam giveaways"),
    BotCommand("epicgames", "Show active free Epic Games giveaways"),
    BotCommand("gog", "Show active free GOG giveaways"),
    BotCommand("subscribe", "Save store preference filter"),
    BotCommand("unsubscribe", "Delete your saved preferences"),
)


class TelegramChannel(Channel):
    """Telegram Bot API adapter using python-telegram-bot v22+ long polling."""

    def __init__(
        self,
        settings: Settings,
        *,
        session_factory: sessionmaker[Session] | None = None,
        gemini_client: GeminiClient | None = None,
        rate_limiter: SlidingWindowRateLimiter | None = None,
        application: Any | None = None,
        bot: Any | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        reply_retry_delay_seconds: float = 0.5,
    ) -> None:
        self._settings = settings
        self._session_factory = session_factory or SessionLocal
        self._gemini_client = gemini_client or GeminiClient(settings)
        self._rate_limiter = rate_limiter or SlidingWindowRateLimiter(
            settings.chat_rate_limit_per_minute
        )
        self._application = application
        self._bot = bot
        self._sleep = sleep
        self._reply_retry_delay_seconds = max(0.0, float(reply_retry_delay_seconds))
        self._started = False
        self._consecutive_failures = 0
        self._last_error: str | None = None

    @property
    def name(self) -> str:
        return "telegram"

    @property
    def enabled(self) -> bool:
        return bool(self._settings.enable_telegram)

    @property
    def active_bot(self) -> Any | None:
        """Return the underlying PTB Bot instance when initialized or injected."""
        if self._bot is not None:
            return self._bot
        if self._application is not None:
            return getattr(self._application, "bot", None)
        return None

    def _build_application(self) -> Any:
        token = (self._settings.telegram_bot_token or "").strip()
        if not token:
            raise ChannelPermanentError(self.name, "TELEGRAM_BOT_TOKEN is not configured.")
        app = (
            Application.builder()
            .token(token)
            .connect_timeout(self._settings.telegram_connect_timeout_seconds)
            .read_timeout(self._settings.telegram_read_timeout_seconds)
            .write_timeout(self._settings.telegram_write_timeout_seconds)
            .get_updates_connect_timeout(self._settings.telegram_connect_timeout_seconds)
            .get_updates_read_timeout(self._settings.telegram_read_timeout_seconds)
            .get_updates_write_timeout(self._settings.telegram_write_timeout_seconds)
            .build()
        )
        self.register_handlers(app)
        return app

    def register_handlers(self, application: Any) -> None:
        """Attach bot command, private-DM Q&A, and error handlers to a PTB Application."""
        application.add_handler(CommandHandler("start", self.handle_start))
        application.add_handler(CommandHandler("help", self.handle_help))
        application.add_handler(CommandHandler("subscribe", self.handle_subscribe))
        application.add_handler(CommandHandler("unsubscribe", self.handle_unsubscribe))
        application.add_handler(CommandHandler("latest", self.handle_latest))
        application.add_handler(CommandHandler("steam", self.handle_steam))
        application.add_handler(CommandHandler("epicgames", self.handle_epicgames))
        application.add_handler(CommandHandler("gog", self.handle_gog))
        application.add_handler(
            MessageHandler(
                filters.ChatType.PRIVATE & filters.TEXT & ~filters.COMMAND,
                self.handle_dm_question,
            )
        )
        application.add_error_handler(self.handle_error)

    def _sanitize_log_reason(self, error: BaseException | str) -> str:
        """Return a single-line, secret-redacted, URL-free diagnostic string."""
        cleaned = sanitize_error_message(error, self._settings)
        no_urls = _ANY_URL_RE.sub("[url]", cleaned)
        stripped, _ = filter_urls(no_urls, allowed_exact=set())
        return stripped

    async def handle_error(
        self,
        _update: object,
        context: ContextTypes.DEFAULT_TYPE,
    ) -> None:
        """Log one sanitized single-line warning without traceback, URLs, or tokens."""
        err = getattr(context, "error", None)
        err_type = type(err).__name__ if isinstance(err, BaseException) else "TelegramError"
        reason = (
            self._sanitize_log_reason(err)
            if err is not None
            else "Unknown Telegram update error"
        )
        logger.warning("Telegram handler error (%s): %s", err_type, reason)

    async def _safe_reply(self, message: Any, text: str, **kwargs: Any) -> bool:
        """Send a reply with one transient retry and never raise on reply timeouts/errors."""
        for attempt in (1, 2):
            try:
                await message.reply_text(text, **kwargs)
                return True
            except (TimedOut, NetworkError, RetryAfter) as exc:
                if attempt == 1:
                    if isinstance(exc, RetryAfter):
                        raw_retry = exc.retry_after
                        seconds = (
                            raw_retry.total_seconds()
                            if isinstance(raw_retry, timedelta)
                            else float(raw_retry)
                        )
                        delay = max(0.0, min(seconds, 2.0))
                    else:
                        delay = self._reply_retry_delay_seconds
                    if delay > 0:
                        await self._sleep(delay)
                    continue
                logger.warning(
                    "Telegram reply failed after retry (%s): %s",
                    type(exc).__name__,
                    self._sanitize_log_reason(exc),
                )
                return False
            except TelegramError as exc:
                logger.warning(
                    "Telegram reply failed (%s): %s",
                    type(exc).__name__,
                    self._sanitize_log_reason(exc),
                )
                return False
        return False

    async def start(self) -> None:
        """Initialize and start non-blocking Telegram polling inside FastAPI lifespan."""
        if not self.enabled:
            logger.info("Telegram channel is disabled; skipping start.")
            return

        try:
            if self._application is None:
                self._application = self._build_application()
            await self._application.initialize()
            await self._application.start()
            updater = getattr(self._application, "updater", None)
            if updater is not None:
                await updater.start_polling(drop_pending_updates=True)
            self._bot = self._bot or getattr(self._application, "bot", None)
            await self._register_bot_commands()
            self._started = True
            self._last_error = None
            logger.info("Telegram bot polling started.")
        except ChannelError as exc:
            self._last_error = exc.sanitized_reason
            self._consecutive_failures += 1
            raise
        except Exception as exc:
            reason = sanitize_error_message(exc, self._settings)
            self._last_error = reason
            self._consecutive_failures += 1
            raise ChannelTransientError(self.name, reason) from exc

    async def _register_bot_commands(self) -> None:
        """Register the official Telegram command menu once at startup; never crash startup."""
        bot = self.active_bot
        set_commands = getattr(bot, "set_my_commands", None)
        if not callable(set_commands):
            return
        try:
            await set_commands(list(TELEGRAM_BOT_COMMANDS))
        except Exception as exc:  # noqa: BLE001 - command menu sync must not block startup
            logger.warning(
                "Telegram setMyCommands failed (%s): %s",
                type(exc).__name__,
                self._sanitize_log_reason(exc),
            )

    async def stop(self) -> None:
        """Gracefully stop Telegram polling and shut down the PTB application."""
        app = self._application
        self._started = False
        if app is None:
            return
        try:
            updater = getattr(app, "updater", None)
            if updater is not None and getattr(updater, "running", True):
                await updater.stop()
        except Exception as exc:  # noqa: BLE001 - continue teardown on updater error
            logger.warning(
                "Error stopping Telegram updater: %s",
                sanitize_error_message(exc, self._settings),
            )
        try:
            if getattr(app, "running", True):
                await app.stop()
        except Exception as exc:  # noqa: BLE001 - continue teardown on stop error
            logger.warning(
                "Error stopping Telegram application: %s",
                sanitize_error_message(exc, self._settings),
            )
        try:
            await app.shutdown()
        except Exception as exc:  # noqa: BLE001 - prevent shutdown crash
            logger.warning(
                "Error shutting down Telegram application: %s",
                sanitize_error_message(exc, self._settings),
            )

    def _map_exception(self, exc: Exception) -> ChannelError:
        reason = sanitize_error_message(exc, self._settings)
        self._consecutive_failures += 1
        self._last_error = reason

        if isinstance(exc, ChannelError):
            return exc
        if isinstance(exc, RetryAfter):
            raw_retry = exc.retry_after
            seconds = (
                raw_retry.total_seconds()
                if isinstance(raw_retry, timedelta)
                else float(raw_retry)
            )
            return ChannelRateLimitError(self.name, reason, retry_after=seconds)
        if isinstance(exc, (TimedOut, NetworkError)):
            return ChannelTransientError(self.name, reason)
        if isinstance(exc, (Forbidden, InvalidToken, BadRequest, TelegramError, ValueError)):
            return ChannelPermanentError(self.name, reason)
        return ChannelTransientError(self.name, reason)

    async def send_alert(self, game: Game) -> SendResult:
        """Post one giveaway card to TELEGRAM_CHANNEL_ID (channel-only, no DM fan-out)."""
        if not self.enabled:
            raise ChannelPermanentError(self.name, "Telegram channel is disabled.")

        channel_id = (self._settings.telegram_channel_id or "").strip()
        bot = self.active_bot
        if bot is None or not channel_id:
            reason = "Telegram bot or TELEGRAM_CHANNEL_ID is not configured."
            self._consecutive_failures += 1
            self._last_error = reason
            raise ChannelPermanentError(self.name, reason)

        try:
            payload = format_telegram_alert(game)
        except ValueError as exc:
            raise self._map_exception(exc) from exc

        reply_markup = InlineKeyboardMarkup(
            [[InlineKeyboardButton(text=payload.button_label, url=payload.claim_url)]]
        )

        message = None
        try:
            if payload.image_url:
                try:
                    message = await bot.send_photo(
                        chat_id=channel_id,
                        photo=payload.image_url,
                        caption=payload.caption_html,
                        parse_mode=ParseMode.HTML,
                        reply_markup=reply_markup,
                    )
                except BadRequest as photo_exc:
                    logger.warning(
                        "Telegram send_photo failed (%s); falling back to text alert.",
                        sanitize_error_message(photo_exc, self._settings),
                    )
                    message = await bot.send_message(
                        chat_id=channel_id,
                        text=payload.text_html,
                        parse_mode=ParseMode.HTML,
                        reply_markup=reply_markup,
                        link_preview_options=_HTML_LINK_PREVIEW_DISABLED,
                    )
            else:
                message = await bot.send_message(
                    chat_id=channel_id,
                    text=payload.text_html,
                    parse_mode=ParseMode.HTML,
                    reply_markup=reply_markup,
                    link_preview_options=_HTML_LINK_PREVIEW_DISABLED,
                )
        except Exception as exc:
            raise self._map_exception(exc) from exc

        self._consecutive_failures = 0
        self._last_error = None
        msg_id = getattr(message, "message_id", None)
        return SendResult(
            channel_name=self.name,
            external_message_id=str(msg_id) if msg_id is not None else None,
            mode="bot",
        )

    async def send_admin_text(self, text: str) -> str | None:
        """Send a plain-text operational alert to TELEGRAM_ADMIN_CHAT_ID."""
        admin_chat_id = (self._settings.telegram_admin_chat_id or "").strip()
        bot = self.active_bot
        if not self.enabled or bot is None or not admin_chat_id:
            return None
        try:
            message = await bot.send_message(
                chat_id=admin_chat_id,
                text=text[:4096],
                link_preview_options=_HTML_LINK_PREVIEW_DISABLED,
            )
            msg_id = getattr(message, "message_id", None)
            return str(msg_id) if msg_id is not None else None
        except Exception as exc:
            raise self._map_exception(exc) from exc

    async def healthcheck(self) -> ChannelHealth:
        """Probe Telegram Bot API connectivity via get_me() without leaking secrets."""
        if not self.enabled:
            return ChannelHealth(
                name=self.name,
                enabled=False,
                status="disabled",
                connected=False,
                mode="disabled",
            )

        channel_id = (self._settings.telegram_channel_id or "").strip()
        bot = self.active_bot
        if bot is None or not channel_id:
            return ChannelHealth(
                name=self.name,
                enabled=True,
                status="degraded",
                connected=False,
                mode="bot",
                consecutive_failures=self._consecutive_failures,
                last_error=self._last_error or "Missing Telegram bot or channel ID.",
            )

        try:
            await bot.get_me()
            self._consecutive_failures = 0
            self._last_error = None
            return ChannelHealth(
                name=self.name,
                enabled=True,
                status="ok",
                connected=True,
                mode="bot",
                consecutive_failures=0,
                last_error=None,
            )
        except Exception as exc:  # noqa: BLE001 - report degraded status safely
            reason = sanitize_error_message(exc, self._settings)
            self._consecutive_failures += 1
            self._last_error = reason
            return ChannelHealth(
                name=self.name,
                enabled=True,
                status="degraded",
                connected=False,
                mode="bot",
                consecutive_failures=self._consecutive_failures,
                last_error=reason,
            )

    async def handle_start(
        self,
        update: Update,
        _context: ContextTypes.DEFAULT_TYPE,
    ) -> None:
        """Respond to /start with an overview of FreePlay commands and DM Q&A."""
        message = update.effective_message
        if message is None:
            return
        channel_ref = (self._settings.telegram_channel_id or "").strip()
        channel_line = (
            f"Public giveaway alerts are posted to {escape_telegram_html(channel_ref)}.\n"
            if channel_ref
            else ""
        )
        list_cap = self._settings.telegram_list_max_items
        reply = (
            "<b>Welcome to FreePlay!</b>\n\n"
            f"{channel_line}"
            "Available commands:\n"
            f"• /latest [store] — Show up to {list_cap} active free PC games\n"
            "• /steam — Show active Steam free giveaways\n"
            "• /epicgames — Show active Epic Games Store giveaways\n"
            "• /gog — Show active GOG free giveaways\n"
            "• /subscribe [stores...] — Save store preferences\n"
            "• /unsubscribe — Delete your saved subscription record immediately\n"
            "• /help — Usage and privacy info\n\n"
            "In a private chat, send any plain-text question about active giveaways "
            "and I will answer from verified store metadata."
        )
        await self._safe_reply(
            message,
            reply,
            parse_mode=ParseMode.HTML,
            link_preview_options=_HTML_LINK_PREVIEW_DISABLED,
        )

    async def handle_help(
        self,
        update: Update,
        _context: ContextTypes.DEFAULT_TYPE,
    ) -> None:
        """Respond to /help with command list, privacy guarantee, and AI notice."""
        message = update.effective_message
        if message is None:
            return
        list_cap = self._settings.telegram_list_max_items
        reply = (
            "<b>FreePlay Bot Help</b>\n\n"
            f"/latest [store] — List up to {list_cap} active free PC game giveaways\n"
            "/steam — List active Steam free giveaways\n"
            "/epicgames — List active Epic Games Store giveaways\n"
            "/gog — List active GOG free giveaways\n"
            "/subscribe [stores...] — Save notification preferences (no phone/email stored)\n"
            "/unsubscribe — Immediately delete your chat ID and preferences\n"
            "/help — Show this help and privacy notice\n\n"
            "<b>Privacy:</b> Only your Telegram chat ID and store preferences are stored.\n"
            "<b>Note:</b> Private DM questions are answered by grounded AI/fallback templates — "
            "always verify final specs and expiry on the official store page."
        )
        await self._safe_reply(
            message,
            reply,
            parse_mode=ParseMode.HTML,
            link_preview_options=_HTML_LINK_PREVIEW_DISABLED,
        )

    async def handle_subscribe(
        self,
        update: Update,
        context: ContextTypes.DEFAULT_TYPE,
    ) -> None:
        """Save chat ID + optional store preferences; note DM push is future work."""
        message = update.effective_message
        chat = update.effective_chat
        if message is None or chat is None:
            return

        stores = [arg.strip() for arg in (getattr(context, "args", None) or []) if arg.strip()]
        preferences = {"stores": stores} if stores else {}
        with session_scope(self._session_factory) as session:
            subscriber, _created = SubscriberRepository.subscribe(
                session,
                platform="telegram",
                chat_id=str(chat.id),
                preferences=preferences,
            )
            saved_stores = list((subscriber.preferences or {}).get("stores") or [])

        store_note = (
            f"Saved store filter: {', '.join(saved_stores)}."
            if saved_stores
            else "Saved preference: all supported PC stores."
        )
        channel_ref = (self._settings.telegram_channel_id or "").strip()
        channel_hint = (
            f" Follow live alerts in {escape_telegram_html(channel_ref)} or use /latest anytime."
            if channel_ref
            else " Use /latest anytime to browse active giveaways."
        )
        await self._safe_reply(
            message,
            f"{escape_telegram_html(store_note)}\n"
            "Note: Direct DM push alerts are not enabled yet (planned future feature) — "
            "alerts are currently broadcast to the public channel."
            f"{channel_hint}\n"
            "Use /unsubscribe anytime to delete your record immediately.",
            parse_mode=ParseMode.HTML,
            link_preview_options=_HTML_LINK_PREVIEW_DISABLED,
        )

    async def handle_unsubscribe(
        self,
        update: Update,
        _context: ContextTypes.DEFAULT_TYPE,
    ) -> None:
        """Immediately delete the subscriber record and confirm to the user."""
        message = update.effective_message
        chat = update.effective_chat
        if message is None or chat is None:
            return

        with session_scope(self._session_factory) as session:
            removed = SubscriberRepository.unsubscribe(
                session,
                platform="telegram",
                chat_id=str(chat.id),
            )

        reply = (
            "You have been unsubscribed and your chat ID and preferences were deleted immediately."
            if removed
            else "You are not currently subscribed; no record exists for your chat ID."
        )
        await self._safe_reply(
            message, reply, link_preview_options=_HTML_LINK_PREVIEW_DISABLED
        )

    async def _send_html_parts(self, message: Any, parts: Sequence[str]) -> bool:
        """Send multi-part HTML replies sequentially, stopping cleanly if a later part fails."""
        pause_seconds = self._settings.telegram_split_pause_seconds
        total_parts = len(parts)
        for index, part in enumerate(parts, start=1):
            if index > 1 and pause_seconds > 0:
                await self._sleep(pause_seconds)
            ok = await self._safe_reply(
                message,
                part,
                parse_mode=ParseMode.HTML,
                link_preview_options=_HTML_LINK_PREVIEW_DISABLED,
            )
            if not ok:
                if total_parts > 1:
                    logger.warning(
                        "Telegram multi-part reply stopped at part %d of %d after retry.",
                        index,
                        total_parts,
                    )
                return False
        return True

    async def _reply_game_list(
        self,
        message: Any,
        *,
        store_slug: str | None,
        category: str | None = None,
    ) -> None:
        """Query ranked active games for store/category filters and send formatted list part(s)."""
        list_cap = self._settings.telegram_list_max_items
        with session_scope(self._session_factory) as session:
            page = GameRepository.list_ranked_games(
                session,
                store=store_slug,
                category=category,
                sort="best",
                limit=list_cap,
                settings=self._settings,
            )
            classifications = {item.game.id: item.classification for item in page.items}
            parts = format_telegram_game_list_parts(
                [item.game for item in page.items],
                total=page.total,
                store_slug=store_slug,
                category=category,
                classifications=classifications,
                hidden_category_counts=page.hidden_category_counts,
                rank_order=self._settings.offer_rank_order_list,
                max_items=list_cap,
                channel_id=self._settings.telegram_channel_id,
                channel_url=self._settings.telegram_channel_url,
            )
        await self._send_html_parts(message, parts)

    async def handle_latest(
        self,
        update: Update,
        context: ContextTypes.DEFAULT_TYPE,
    ) -> None:
        """Return active giveaways directly from DB (0 Gemini calls)."""
        message = update.effective_message
        if message is None:
            return

        args = [arg.strip() for arg in (getattr(context, "args", None) or []) if arg.strip()]
        raw_args = " ".join(args) if args else None
        store_slug, category = parse_latest_args(raw_args)
        await self._reply_game_list(message, store_slug=store_slug, category=category)

    async def handle_steam(
        self,
        update: Update,
        _context: ContextTypes.DEFAULT_TYPE,
    ) -> None:
        """Return active Steam giveaways directly from DB (0 Gemini calls)."""
        message = update.effective_message
        if message is None:
            return
        await self._reply_game_list(message, store_slug="steam")

    async def handle_epicgames(
        self,
        update: Update,
        _context: ContextTypes.DEFAULT_TYPE,
    ) -> None:
        """Return active Epic Games Store giveaways directly from DB (0 Gemini calls)."""
        message = update.effective_message
        if message is None:
            return
        await self._reply_game_list(message, store_slug="epic")

    async def handle_gog(
        self,
        update: Update,
        _context: ContextTypes.DEFAULT_TYPE,
    ) -> None:
        """Return active GOG giveaways directly from DB (0 Gemini calls)."""
        message = update.effective_message
        if message is None:
            return
        await self._reply_game_list(message, store_slug="gog")

    async def handle_dm_question(
        self,
        update: Update,
        _context: ContextTypes.DEFAULT_TYPE,
    ) -> None:
        """Answer private-DM questions through GroundedQA with rate limiting & guardrails."""
        message = update.effective_message
        chat = update.effective_chat
        if message is None or chat is None:
            return
        if getattr(chat, "type", "private") != "private":
            return

        question = (getattr(message, "text", None) or "").strip()
        if not question:
            return

        if not self._rate_limiter.allow(f"telegram:{chat.id}"):
            await self._safe_reply(
                message,
                "You're asking questions too quickly. Please wait a minute and try again.",
                link_preview_options=_HTML_LINK_PREVIEW_DISABLED,
            )
            return

        if (feedback_reply := match_feedback_phrase(question)) is not None:
            rendered_feedback = format_telegram_qa_reply(
                feedback_reply,
                disclaimer=REFUSAL_DISCLAIMER,
            )
            await self._safe_reply(
                message,
                rendered_feedback,
                parse_mode=ParseMode.HTML,
                link_preview_options=_HTML_LINK_PREVIEW_DISABLED,
            )
            return

        if (quick_reply := match_friendly_greeting(question) or match_vague_catalog_query(question)):
            await self._safe_reply(
                message,
                quick_reply,
                link_preview_options=_HTML_LINK_PREVIEW_DISABLED,
            )
            return

        if (catalog_intent := detect_catalog_intent(question)) is not None:
            await self._reply_game_list(
                message,
                store_slug=catalog_intent.store_slug,
                category=catalog_intent.category,
            )
            return

        qa = GroundedQA(self._settings, self._gemini_client)
        with session_scope(self._session_factory) as session:
            result = await qa.answer(session, question=question)
            allowed_urls: set[str] = set()
            for gid in result.game_ids:
                game = GameRepository.get_by_id(session, gid)
                if game is not None and game.claim_url:
                    allowed_urls.add(game.claim_url)

        rendered = format_telegram_qa_reply(
            result.answer,
            disclaimer=result.disclaimer,
            allowed_urls=allowed_urls,
        )
        await self._safe_reply(
            message,
            rendered,
            parse_mode=ParseMode.HTML,
            link_preview_options=_HTML_LINK_PREVIEW_DISABLED,
        )
