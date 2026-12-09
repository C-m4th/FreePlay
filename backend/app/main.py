"""FastAPI application factory and lifespan management for FreePlay."""

from collections.abc import AsyncGenerator, Generator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app.ai.client import GeminiClient
from app.api import admin, chat, games, health
from app.broadcast import AdminAlertService, BroadcastDispatcher
from app.channels import ChannelManager, DiscordChannel, TelegramChannel
from app.core.config import Settings, get_settings
from app.core.db import SessionLocal, create_session_factory, get_db, init_db
from app.core.db import engine as default_engine
from app.core.logging import setup_logging
from app.core.rate_limit import SlidingWindowRateLimiter
from app.scheduler import create_scheduler


def create_app(
    custom_settings: Settings | None = None,
    db_engine: Engine | None = None,
    start_scheduler: bool | None = None,
    start_channels: bool | None = None,
    channel_manager: ChannelManager | None = None,
) -> FastAPI:
    """Build and configure the FreePlay FastAPI application instance."""
    active_settings = custom_settings or get_settings()
    active_engine = db_engine or default_engine
    session_factory = (
        create_session_factory(active_engine) if db_engine is not None else SessionLocal
    )
    logger = setup_logging(active_settings)
    is_testing = active_settings.app_env.strip().lower() == "testing"
    should_start_scheduler = (
        start_scheduler
        if start_scheduler is not None
        else (active_settings.enable_scheduler and not is_testing)
    )
    should_start_channels = (
        start_channels if start_channels is not None else (not is_testing)
    )

    gemini_client = GeminiClient(active_settings)
    chat_rate_limiter = SlidingWindowRateLimiter(active_settings.chat_rate_limit_per_minute)
    active_channel_manager = channel_manager or ChannelManager(
        [
            TelegramChannel(
                active_settings,
                session_factory=session_factory,
                gemini_client=gemini_client,
                rate_limiter=chat_rate_limiter,
            ),
            DiscordChannel(
                active_settings,
                session_factory=session_factory,
                gemini_client=gemini_client,
                rate_limiter=chat_rate_limiter,
            ),
        ],
        active_settings,
    )
    telegram_channel = active_channel_manager.get("telegram")
    admin_alerts = AdminAlertService(
        active_settings,
        telegram_channel=telegram_channel if hasattr(telegram_channel, "send_admin_text") else None,  # type: ignore[arg-type]
        session_factory=session_factory,
    )
    dispatcher = BroadcastDispatcher(
        active_channel_manager,
        session_factory,
        active_settings,
        gemini_client=gemini_client,
        admin_alerts=admin_alerts,
    )

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncGenerator[None, None]:
        """Initialize DB, start channels & scheduler, and shut down in exact safe order."""
        init_db(target_engine=active_engine)
        if should_start_channels:
            await active_channel_manager.start_all()

        scheduler = None
        if should_start_scheduler:
            scheduler = create_scheduler(
                session_factory,
                active_settings,
                dispatcher=dispatcher,
                gemini_client=gemini_client,
                admin_alerts=admin_alerts,
            )
            scheduler.start()
        application.state.scheduler = scheduler

        ai_mode = "configured" if active_settings.is_ai_configured else "fallback-only"
        logger.info(
            "Started %s in %s mode (AI: %s, Scheduler: %s, Channels: %s)",
            active_settings.app_name,
            active_settings.app_env,
            ai_mode,
            "active" if scheduler is not None else "disabled",
            [c.name for c in active_channel_manager.enabled_channels]
            if should_start_channels
            else "lifespan-disabled",
        )
        try:
            yield
        finally:
            # Graceful shutdown order: scheduler -> Telegram -> Discord -> DB.
            if scheduler is not None:
                scheduler.shutdown(wait=False)
            if should_start_channels:
                await active_channel_manager.stop_all(order=("telegram", "discord"))
            active_engine.dispose()
            logger.info("Shut down %s cleanly.", active_settings.app_name)

    application = FastAPI(
        title=active_settings.app_name,
        version="0.1.0",
        description="AI-Powered Free PC Game Alert & Broadcasting System",
        lifespan=lifespan,
    )

    if custom_settings is not None:
        application.dependency_overrides[get_settings] = lambda: active_settings

    application.state.gemini_client = gemini_client
    application.state.chat_rate_limiter = chat_rate_limiter
    application.state.channel_manager = active_channel_manager
    application.state.admin_alerts = admin_alerts
    application.state.dispatcher = dispatcher

    if db_engine is not None:

        def _override_get_db() -> Generator[Session, None, None]:
            db = session_factory()
            try:
                yield db
            finally:
                db.close()

        application.dependency_overrides[get_db] = _override_get_db

    application.add_middleware(
        CORSMiddleware,
        allow_origins=active_settings.cors_origins_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type"],
    )

    application.include_router(health.router)
    application.include_router(games.router)
    application.include_router(chat.router)
    application.include_router(admin.router)
    return application


app = create_app()
