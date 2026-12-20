"""Official Discord API channel (Rich Embed alerts, optional webhook fallback, slash commands)."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from contextlib import suppress
from typing import Any

import aiohttp
import discord
from discord import app_commands
from sqlalchemy.orm import Session, sessionmaker

from app.ai.catalog_intent import detect_catalog_intent, parse_latest_args
from app.ai.client import GeminiClient
from app.ai.disclaimer import REFUSAL_DISCLAIMER
from app.ai.guardrails import match_feedback_phrase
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
    format_discord_embed,
    format_discord_game_list_embeds,
    format_discord_qa_reply,
    match_friendly_greeting,
    match_vague_catalog_query,
)
from app.core.config import Settings
from app.core.db import SessionLocal, session_scope
from app.core.logging import sanitize_error_message
from app.core.rate_limit import SlidingWindowRateLimiter
from app.core.repositories import GameRepository, SubscriberRepository
from app.models.game import Game

logger = logging.getLogger("freeplay.channels.discord")

WebhookSender = Callable[[str, discord.Embed], Awaitable[str | None]]


class ClaimNowView(discord.ui.View):
    """Persistent link-button view attached to bot-sent Discord alert embeds."""

    def __init__(self, claim_url: str) -> None:
        super().__init__(timeout=None)
        self.add_item(
            discord.ui.Button(
                style=discord.ButtonStyle.link,
                label="Claim Now",
                url=claim_url,
            )
        )


class _FreePlayDiscordClient(discord.Client):
    """discord.py Gateway client hosting FreePlay slash commands."""

    def __init__(self, adapter: "DiscordChannel", settings: Settings) -> None:
        super().__init__(intents=discord.Intents.default())
        self._adapter = adapter
        self._settings = settings
        self.tree = app_commands.CommandTree(self)
        self._register_commands()

    def _register_commands(self) -> None:
        @self.tree.command(
            name="ask",
            description="Ask a grounded question about active free PC game giveaways",
        )
        @app_commands.describe(question="Your question about active free PC game giveaways")
        async def ask_cmd(interaction: discord.Interaction, question: str) -> None:
            await self._adapter.handle_ask(interaction, question)

        @self.tree.command(
            name="latest",
            description="Show active free PC game giveaways",
        )
        @app_commands.describe(store="Optional store filter (e.g. steam, epic, gog)")
        async def latest_cmd(
            interaction: discord.Interaction,
            store: str | None = None,
        ) -> None:
            await self._adapter.handle_latest(interaction, store=store)

        @self.tree.command(
            name="steam",
            description="Show active free Steam game giveaways",
        )
        async def steam_cmd(interaction: discord.Interaction) -> None:
            await self._adapter.handle_steam(interaction)

        @self.tree.command(
            name="epicgames",
            description="Show active free Epic Games Store giveaways",
        )
        async def epicgames_cmd(interaction: discord.Interaction) -> None:
            await self._adapter.handle_epicgames(interaction)

        @self.tree.command(
            name="gog",
            description="Show active free GOG game giveaways",
        )
        async def gog_cmd(interaction: discord.Interaction) -> None:
            await self._adapter.handle_gog(interaction)

        @self.tree.command(
            name="subscribe",
            description="Save your Discord alert preferences (IDs only, no personal data)",
        )
        @app_commands.describe(store="Optional preferred store (e.g. steam, epic, gog)")
        async def subscribe_cmd(
            interaction: discord.Interaction,
            store: str | None = None,
        ) -> None:
            await self._adapter.handle_subscribe(interaction, store=store)

        @self.tree.command(
            name="unsubscribe",
            description="Delete your saved FreePlay subscription immediately",
        )
        async def unsubscribe_cmd(interaction: discord.Interaction) -> None:
            await self._adapter.handle_unsubscribe(interaction)

        @self.tree.command(
            name="help",
            description="Show FreePlay Discord commands, privacy info, and AI notice",
        )
        async def help_cmd(interaction: discord.Interaction) -> None:
            await self._adapter.handle_help(interaction)

    async def setup_hook(self) -> None:
        """Sync slash commands to DISCORD_GUILD_ID (instant) or globally."""
        guild_id = self._settings.discord_guild_id_int
        if guild_id is not None:
            guild = discord.Object(id=guild_id)
            self.tree.copy_global_to(guild=guild)
            await self.tree.sync(guild=guild)
            logger.info("Synced Discord slash commands to dev guild.")
        else:
            await self.tree.sync()
            logger.info("Synced Discord slash commands globally.")


class DiscordChannel(Channel):
    """Discord channel adapter supporting Gateway bot embeds + optional webhook fallback."""

    def __init__(
        self,
        settings: Settings,
        *,
        session_factory: sessionmaker[Session] | None = None,
        gemini_client: GeminiClient | None = None,
        rate_limiter: SlidingWindowRateLimiter | None = None,
        client: Any | None = None,
        webhook_sender: WebhookSender | None = None,
    ) -> None:
        self._settings = settings
        self._session_factory = session_factory or SessionLocal
        self._gemini_client = gemini_client or GeminiClient(settings)
        self._rate_limiter = rate_limiter or SlidingWindowRateLimiter(
            settings.chat_rate_limit_per_minute
        )
        self._client = client
        self._webhook_sender = webhook_sender
        self._bot_task: asyncio.Task[None] | None = None
        self._consecutive_failures = 0
        self._last_error: str | None = None

    @property
    def name(self) -> str:
        return "discord"

    @property
    def enabled(self) -> bool:
        return bool(self._settings.enable_discord)

    @property
    def _bot_token(self) -> str:
        return (self._settings.discord_bot_token or "").strip()

    @property
    def _webhook_url(self) -> str:
        return (self._settings.discord_webhook_url or "").strip()

    async def _run_bot(self, token: str) -> None:
        if self._client is None:
            return
        try:
            await self._client.start(token, reconnect=True)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - keep background task isolated from lifespan
            reason = sanitize_error_message(exc, self._settings)
            self._consecutive_failures += 1
            self._last_error = reason
            logger.error("Discord Gateway client exited with error: %s", reason)

    async def start(self) -> None:
        """Start Discord Gateway bot in background task, or run in webhook-only mode."""
        if not self.enabled:
            logger.info("Discord channel is disabled; skipping start.")
            return

        if not self._bot_token:
            if self._webhook_url:
                self._last_error = None
                logger.info("Discord started in webhook-only mode (DISCORD_BOT_TOKEN unset).")
                return
            reason = "Neither DISCORD_BOT_TOKEN nor DISCORD_WEBHOOK_URL is configured."
            self._consecutive_failures += 1
            self._last_error = reason
            raise ChannelPermanentError(self.name, reason)

        if self._client is None:
            self._client = _FreePlayDiscordClient(self, self._settings)
        self._bot_task = asyncio.create_task(self._run_bot(self._bot_token))
        self._last_error = None
        logger.info("Discord Gateway client task started.")

    async def stop(self) -> None:
        """Close the Discord Gateway client and cancel its background task cleanly."""
        if self._client is not None:
            try:
                await self._client.close()
            except Exception as exc:  # noqa: BLE001 - continue shutdown cleanup
                logger.warning(
                    "Error closing Discord client: %s",
                    sanitize_error_message(exc, self._settings),
                )
        if self._bot_task is not None:
            if not self._bot_task.done():
                self._bot_task.cancel()
                with suppress(asyncio.CancelledError, TimeoutError):
                    await asyncio.wait_for(self._bot_task, timeout=5.0)
            self._bot_task = None

    def _map_exception(self, exc: Exception) -> ChannelError:
        reason = sanitize_error_message(exc, self._settings)
        self._consecutive_failures += 1
        self._last_error = reason

        if isinstance(exc, ChannelError):
            return exc
        if isinstance(exc, discord.RateLimited):
            return ChannelRateLimitError(self.name, reason, retry_after=float(exc.retry_after))
        if isinstance(exc, discord.HTTPException):
            status_code = getattr(exc, "status", 0) or 0
            if status_code == 429:
                headers = getattr(getattr(exc, "response", None), "headers", None) or {}
                raw_retry = headers.get("Retry-After", "5.0")
                try:
                    retry_after = float(raw_retry)
                except (TypeError, ValueError):
                    retry_after = 5.0
                return ChannelRateLimitError(self.name, reason, retry_after=retry_after)
            if status_code >= 500:
                return ChannelTransientError(self.name, reason)
            return ChannelPermanentError(self.name, reason)
        if isinstance(exc, (discord.LoginFailure, ValueError)):
            return ChannelPermanentError(self.name, reason)
        if isinstance(exc, (aiohttp.ClientError, TimeoutError)):
            return ChannelTransientError(self.name, reason)
        return ChannelTransientError(self.name, reason)

    async def _send_via_webhook(self, game: Game, webhook_url: str) -> SendResult:
        embed = format_discord_embed(game, include_claim_field=True)
        if self._webhook_sender is not None:
            msg_id = await self._webhook_sender(webhook_url, embed)
            return SendResult(
                channel_name=self.name,
                external_message_id=msg_id,
                mode="webhook",
            )

        async with aiohttp.ClientSession() as http_session:
            webhook = discord.Webhook.from_url(webhook_url, session=http_session)
            msg = await webhook.send(
                embed=embed,
                wait=True,
                allowed_mentions=discord.AllowedMentions.none(),
            )
            msg_id = getattr(msg, "id", None)
            return SendResult(
                channel_name=self.name,
                external_message_id=str(msg_id) if msg_id is not None else None,
                mode="webhook",
            )

    async def _send_via_bot(self, game: Game, channel_id: int) -> SendResult:
        channel = self._client.get_channel(channel_id)
        if channel is None:
            channel = await self._client.fetch_channel(channel_id)
        embed = format_discord_embed(game, include_claim_field=False)
        view = ClaimNowView(game.claim_url.strip())
        msg = await channel.send(
            embed=embed,
            view=view,
            allowed_mentions=discord.AllowedMentions.none(),
        )
        msg_id = getattr(msg, "id", None)
        return SendResult(
            channel_name=self.name,
            external_message_id=str(msg_id) if msg_id is not None else None,
            mode="bot",
        )

    async def send_alert(self, game: Game) -> SendResult:
        """Send Rich Embed via bot channel, falling back optionally to DISCORD_WEBHOOK_URL."""
        if not self.enabled:
            raise ChannelPermanentError(self.name, "Discord channel is disabled.")

        channel_id = self._settings.discord_channel_id_int
        webhook_url = self._webhook_url
        bot_ready = self._client is not None and bool(self._client.is_ready())

        if bot_ready and channel_id is not None:
            try:
                result = await self._send_via_bot(game, channel_id)
                self._consecutive_failures = 0
                self._last_error = None
                return result
            except Exception as exc:
                mapped = self._map_exception(exc)
                if isinstance(mapped, ChannelRateLimitError) or not webhook_url:
                    raise mapped from exc
                logger.warning(
                    "Discord bot alert failed (%s); falling back to webhook.",
                    mapped.sanitized_reason,
                )

        if webhook_url:
            try:
                result = await self._send_via_webhook(game, webhook_url)
                self._consecutive_failures = 0
                self._last_error = None
                return result
            except Exception as exc:
                raise self._map_exception(exc) from exc

        if self._bot_token and channel_id is not None:
            reason = "Discord bot client is not connected yet."
            self._consecutive_failures += 1
            self._last_error = reason
            raise ChannelTransientError(self.name, reason)

        reason = "Discord channel ID or webhook URL is not configured."
        self._consecutive_failures += 1
        self._last_error = reason
        raise ChannelPermanentError(self.name, reason)

    async def healthcheck(self) -> ChannelHealth:
        """Report Discord bot or webhook readiness without leaking tokens or webhook URLs."""
        if not self.enabled:
            return ChannelHealth(
                name=self.name,
                enabled=False,
                status="disabled",
                connected=False,
                mode="disabled",
            )

        if self._client is not None and bool(self._client.is_ready()):
            return ChannelHealth(
                name=self.name,
                enabled=True,
                status="ok",
                connected=True,
                mode="bot",
                consecutive_failures=0,
                last_error=None,
            )

        if not self._bot_token and self._webhook_url:
            return ChannelHealth(
                name=self.name,
                enabled=True,
                status="ok",
                connected=True,
                mode="webhook",
                consecutive_failures=self._consecutive_failures,
                last_error=self._last_error,
            )

        return ChannelHealth(
            name=self.name,
            enabled=True,
            status="degraded",
            connected=False,
            mode="bot" if self._bot_token else "unconfigured",
            consecutive_failures=self._consecutive_failures,
            last_error=self._last_error or "Discord Gateway client is not ready.",
        )

    async def handle_ask(
        self,
        interaction: discord.Interaction,
        question: str,
    ) -> None:
        """Defer immediately (<3s), then answer via GroundedQA with guardrails & rate limit."""
        await interaction.response.defer(thinking=True)
        user_id = str(getattr(getattr(interaction, "user", None), "id", "unknown"))

        if not self._rate_limiter.allow(f"discord:{user_id}"):
            await interaction.followup.send(
                content="You're asking questions too quickly. Please wait a minute and try again.",
                suppress_embeds=True,
                allowed_mentions=discord.AllowedMentions.none(),
            )
            return

        if (feedback_reply := match_feedback_phrase(question)) is not None:
            rendered_feedback = format_discord_qa_reply(
                feedback_reply,
                disclaimer=REFUSAL_DISCLAIMER,
            )
            await interaction.followup.send(
                content=rendered_feedback,
                suppress_embeds=True,
                allowed_mentions=discord.AllowedMentions.none(),
            )
            return

        if (quick_reply := match_friendly_greeting(question) or match_vague_catalog_query(question)):
            await interaction.followup.send(
                content=quick_reply,
                suppress_embeds=True,
                allowed_mentions=discord.AllowedMentions.none(),
            )
            return

        if (catalog_intent := detect_catalog_intent(question)) is not None:
            await self._reply_game_list(
                interaction,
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

        rendered = format_discord_qa_reply(
            result.answer,
            disclaimer=result.disclaimer,
            allowed_urls=allowed_urls,
        )
        await interaction.followup.send(
            content=rendered,
            suppress_embeds=True,
            allowed_mentions=discord.AllowedMentions.none(),
        )

    async def _reply_game_list(
        self,
        interaction: discord.Interaction,
        *,
        store_slug: str | None,
        category: str | None = None,
    ) -> None:
        """Query ranked active games for store/category filters and send Rich Embed list part(s)."""
        list_cap = self._settings.discord_list_max_items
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
            embeds = format_discord_game_list_embeds(
                [item.game for item in page.items],
                total=page.total,
                store_slug=store_slug,
                category=category,
                classifications=classifications,
                hidden_category_counts=page.hidden_category_counts,
                rank_order=self._settings.offer_rank_order_list,
                max_items=list_cap,
                channel_id=self._settings.discord_channel_id,
            )
        for embed in embeds:
            await interaction.followup.send(
                embed=embed,
                allowed_mentions=discord.AllowedMentions.none(),
            )

    async def handle_latest(
        self,
        interaction: discord.Interaction,
        *,
        store: str | None = None,
    ) -> None:
        """Return active giveaways directly from DB as a Rich Embed (0 Gemini calls)."""
        await interaction.response.defer(thinking=True)
        raw_args = store.strip() if store and store.strip() else None
        store_slug, category = parse_latest_args(raw_args)
        await self._reply_game_list(interaction, store_slug=store_slug, category=category)

    async def handle_steam(self, interaction: discord.Interaction) -> None:
        """Return active Steam giveaways directly from DB (0 Gemini calls)."""
        await interaction.response.defer(thinking=True)
        await self._reply_game_list(interaction, store_slug="steam")

    async def handle_epicgames(self, interaction: discord.Interaction) -> None:
        """Return active Epic Games Store giveaways directly from DB (0 Gemini calls)."""
        await interaction.response.defer(thinking=True)
        await self._reply_game_list(interaction, store_slug="epic")

    async def handle_gog(self, interaction: discord.Interaction) -> None:
        """Return active GOG giveaways directly from DB (0 Gemini calls)."""
        await interaction.response.defer(thinking=True)
        await self._reply_game_list(interaction, store_slug="gog")

    async def handle_help(self, interaction: discord.Interaction) -> None:
        """Respond ephemerally with all Discord slash commands, privacy note, and AI notice."""
        list_cap = self._settings.discord_list_max_items
        reply = (
            "**FreePlay Discord Bot Help**\n\n"
            f"• `/latest [store]` — List up to {list_cap} active free PC game giveaways\n"
            "• `/steam` — List active Steam free giveaways\n"
            "• `/epicgames` — List active Epic Games Store giveaways\n"
            "• `/gog` — List active GOG free giveaways\n"
            "• `/ask <question>` — Ask a grounded question about active giveaways\n"
            "• `/subscribe [store]` — Save store preferences (IDs only, no personal data)\n"
            "• `/unsubscribe` — Delete your saved Discord ID and preferences immediately\n"
            "• `/help` — Show this command list and privacy notice\n\n"
            "**Privacy:** Only your Discord user ID, optional server/channel IDs, and store "
            "preferences are stored (no names, emails, or phone numbers). `/unsubscribe` deletes "
            "your record immediately.\n"
            "**AI Verification Notice:** `/ask` answers are generated from stored store data or "
            "grounded AI — always verify final specs and expiry on the official store page."
        )
        await interaction.response.send_message(
            reply,
            ephemeral=True,
            allowed_mentions=discord.AllowedMentions.none(),
        )

    async def handle_subscribe(
        self,
        interaction: discord.Interaction,
        *,
        store: str | None = None,
    ) -> None:
        """Save only platform IDs + store preference; note DM alerts are future work."""
        user_id = str(getattr(getattr(interaction, "user", None), "id", ""))
        guild_id = getattr(interaction, "guild_id", None)
        channel_id = getattr(interaction, "channel_id", None)

        preferences: dict[str, Any] = {}
        if store and store.strip():
            preferences["stores"] = [store.strip()]
        if guild_id is not None:
            preferences["guild_id"] = str(guild_id)
        if channel_id is not None:
            preferences["channel_id"] = str(channel_id)

        with session_scope(self._session_factory) as session:
            subscriber, _created = SubscriberRepository.subscribe(
                session,
                platform="discord",
                chat_id=user_id,
                preferences=preferences,
            )
            saved_stores = list((subscriber.preferences or {}).get("stores") or [])

        store_note = (
            f"Saved store filter: {', '.join(saved_stores)}."
            if saved_stores
            else "Saved preference: all supported PC stores."
        )
        await interaction.response.send_message(
            f"{store_note}\n"
            "Note: Direct DM alerts are not enabled yet (planned future feature) — "
            "live giveaways are posted to the server alert channel. "
            "Use `/latest` anytime or `/unsubscribe` to delete your record immediately.",
            ephemeral=True,
            allowed_mentions=discord.AllowedMentions.none(),
        )

    async def handle_unsubscribe(self, interaction: discord.Interaction) -> None:
        """Immediately delete the subscriber record and confirm ephemerally."""
        user_id = str(getattr(getattr(interaction, "user", None), "id", ""))
        with session_scope(self._session_factory) as session:
            removed = SubscriberRepository.unsubscribe(
                session,
                platform="discord",
                chat_id=user_id,
            )

        reply = (
            "You have been unsubscribed and your ID and preferences were deleted immediately."
            if removed
            else "You are not currently subscribed; no record exists for your Discord ID."
        )
        await interaction.response.send_message(
            reply,
            ephemeral=True,
            allowed_mentions=discord.AllowedMentions.none(),
        )
