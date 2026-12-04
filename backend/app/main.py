"""FastAPI application factory and lifespan management for FreePlay."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import Engine

from app.api import health
from app.core.config import Settings, get_settings
from app.core.db import engine as default_engine
from app.core.db import init_db
from app.core.logging import setup_logging


def create_app(
    custom_settings: Settings | None = None,
    db_engine: Engine | None = None,
) -> FastAPI:
    """Build and configure the FreePlay FastAPI application instance."""
    active_settings = custom_settings or get_settings()
    active_engine = db_engine or default_engine
    logger = setup_logging(active_settings)

    @asynccontextmanager
    async def lifespan(_application: FastAPI) -> AsyncGenerator[None, None]:
        """Initialize database tables on startup and dispose pools on shutdown."""
        init_db(target_engine=active_engine)
        ai_mode = "configured" if active_settings.is_ai_configured else "fallback-only"
        logger.info(
            "Started %s in %s mode (AI: %s)",
            active_settings.app_name,
            active_settings.app_env,
            ai_mode,
        )
        try:
            yield
        finally:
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

    application.add_middleware(
        CORSMiddleware,
        allow_origins=active_settings.cors_origins_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type"],
    )

    application.include_router(health.router)
    return application


app = create_app()
