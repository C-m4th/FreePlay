"""FastAPI application factory and lifespan management for FreePlay."""

from collections.abc import AsyncGenerator, Generator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import Engine
from sqlalchemy.orm import Session
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.ai.client import GeminiClient
from app.api import admin, chat, games, health, portal
from app.broadcast import AdminAlertService, BroadcastDispatcher
from app.channels import ChannelManager, DiscordChannel, TelegramChannel
from app.core.config import DEFAULT_JWT_PLACEHOLDER, Settings, get_settings
from app.core.db import SessionLocal, create_session_factory, get_db, init_db
from app.core.db import engine as default_engine
from app.core.logging import setup_logging
from app.core.rate_limit import SlidingWindowRateLimiter
from app.scheduler import create_scheduler

DEFAULT_FRONTEND_DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"
PORTAL_CSP = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self'; "
    "img-src 'self' https:; "
    "font-src 'self'; "
    "connect-src 'self'; "
    "object-src 'none'; "
    "base-uri 'self'; "
    "form-action 'self'; "
    "frame-ancestors 'none'"
)
_RESERVED_SPA_PREFIXES = (
    "api",
    "health",
    "docs",
    "redoc",
    "openapi.json",
    ".well-known",
    "assets",
)


def _validate_startup_jwt_secret(settings: Settings) -> None:
    """Refuse to boot with an empty or placeholder JWT secret outside DEMO_MODE."""
    if settings.demo_mode:
        return
    secret = (settings.jwt_secret_key or "").strip()
    if not secret or secret == DEFAULT_JWT_PLACEHOLDER:
        raise RuntimeError(
            "Refusing to start with an empty or placeholder JWT_SECRET_KEY outside DEMO_MODE. "
            "Set a random JWT_SECRET_KEY in backend/.env."
        )


def _register_spa_routes(application: FastAPI, dist_dir: Path) -> None:
    """Serve built Vite assets and SPA fallback via 404 handler without shadowing API routes."""
    resolved_dist = dist_dir.resolve()
    index_file = resolved_dist / "index.html"
    assets_dir = resolved_dist / "assets"
    if assets_dir.is_dir():
        application.mount(
            "/assets",
            StaticFiles(directory=str(assets_dir)),
            name="frontend-assets",
        )

    @application.exception_handler(404)
    async def spa_not_found_handler(request: Request, exc: StarletteHTTPException):  # type: ignore[no-untyped-def]
        if request.method not in ("GET", "HEAD"):
            return await http_exception_handler(request, exc)
        clean_path = request.url.path.strip().lstrip("/")
        first_segment = clean_path.split("/", 1)[0].lower()
        if first_segment in _RESERVED_SPA_PREFIXES:
            return await http_exception_handler(request, exc)
        if clean_path:
            candidate = (resolved_dist / clean_path).resolve()
            if candidate.is_relative_to(resolved_dist) and candidate.is_file():
                return FileResponse(candidate)
        accept = (request.headers.get("accept") or "").lower()
        if "text/html" not in accept or Path(clean_path).suffix != "":
            return await http_exception_handler(request, exc)
        return FileResponse(index_file)


def create_app(
    custom_settings: Settings | None = None,
    db_engine: Engine | None = None,
    start_scheduler: bool | None = None,
    start_channels: bool | None = None,
    channel_manager: ChannelManager | None = None,
    frontend_dist_dir: Path | None = None,
) -> FastAPI:
    """Build and configure the FreePlay FastAPI application instance."""
    active_settings = custom_settings or get_settings()
    active_engine = db_engine or default_engine
    session_factory = (
        create_session_factory(active_engine) if db_engine is not None else SessionLocal
    )
    logger = setup_logging(active_settings)
    is_testing = active_settings.app_env.strip().lower() == "testing"
    if active_settings.demo_mode:
        # DEMO_MODE always forces scheduler, reconciliation, ingestion, and enrichment off.
        should_start_scheduler = False
        should_start_channels = (
            start_channels
            if start_channels is not None
            else (active_settings.demo_allow_live_send and not is_testing)
        )
    else:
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
    admin_login_rate_limiter = SlidingWindowRateLimiter(
        max_requests=active_settings.admin_login_rate_limit_per_minute,
        window_seconds=60.0,
    )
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
        _validate_startup_jwt_secret(active_settings)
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
    application.state.admin_login_rate_limiter = admin_login_rate_limiter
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

    @application.middleware("http")
    async def add_security_headers(request: Request, call_next):  # type: ignore[no-untyped-def]
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        is_prod = active_settings.app_env.strip().lower() == "production"
        is_local_docs = not is_prod and request.url.path in ("/docs", "/redoc")
        if not is_local_docs:
            response.headers.setdefault("Content-Security-Policy", PORTAL_CSP)
        return response

    application.include_router(health.router)
    application.include_router(portal.router)
    application.include_router(games.router)
    application.include_router(chat.router)
    application.include_router(admin.router)

    dist_dir = frontend_dist_dir if frontend_dist_dir is not None else DEFAULT_FRONTEND_DIST
    if active_settings.serve_frontend and (dist_dir / "index.html").is_file():
        _register_spa_routes(application, dist_dir)

    return application


app = create_app()
