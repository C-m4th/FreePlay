"""APScheduler 3.x factory for FreePlay periodic polling, expiry, and broadcast jobs."""

from collections.abc import Sequence
from datetime import UTC

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger
from sqlalchemy.orm import Session, sessionmaker

from app.ai.client import GeminiClient
from app.broadcast.dispatcher import AdminAlertNotifier, BroadcastDispatcher
from app.channels.manager import ChannelManager
from app.core.config import Settings
from app.ingestion.base import Source
from app.scheduler.jobs import (
    run_broadcast_job,
    run_enrichment_job,
    run_expiry_job,
    run_ingestion_job,
)

POLL_JOB_ID = "ingestion_poll"
EXPIRY_JOB_ID = "game_expiry"
ENRICH_JOB_ID = "game_enrichment"
BROADCAST_JOB_ID = "game_broadcast"


def create_scheduler(
    session_factory: sessionmaker[Session],
    settings: Settings,
    *,
    sources: Sequence[Source] | None = None,
    dispatcher: BroadcastDispatcher | None = None,
    gemini_client: GeminiClient | None = None,
    admin_alerts: AdminAlertNotifier | None = None,
) -> AsyncIOScheduler:
    """Create and configure AsyncIOScheduler with ingestion, expiry, and broadcast jobs."""
    active_dispatcher = dispatcher or BroadcastDispatcher(
        ChannelManager([], settings),
        session_factory,
        settings,
        admin_alerts=admin_alerts,
    )

    scheduler = AsyncIOScheduler(
        timezone=UTC,
        job_defaults={
            "coalesce": True,
            "max_instances": 1,
            "misfire_grace_time": 60,
        },
    )

    scheduler.add_job(
        run_ingestion_job,
        trigger=IntervalTrigger(minutes=settings.poll_interval_minutes, timezone=UTC),
        id=POLL_JOB_ID,
        name="Official giveaway ingestion poll",
        args=[session_factory, settings],
        kwargs={
            "sources": sources,
            "admin_alerts": admin_alerts,
            "dispatcher": active_dispatcher,
            "gemini_client": gemini_client,
        },
        replace_existing=True,
    )

    scheduler.add_job(
        run_expiry_job,
        trigger=IntervalTrigger(minutes=settings.expiry_interval_minutes, timezone=UTC),
        id=EXPIRY_JOB_ID,
        name="Giveaway expiration sweep",
        args=[session_factory],
        replace_existing=True,
    )

    scheduler.add_job(
        run_enrichment_job,
        trigger=IntervalTrigger(minutes=settings.enrich_job_interval_minutes, timezone=UTC),
        id=ENRICH_JOB_ID,
        name="Standalone AI summary enrichment",
        args=[session_factory, settings],
        kwargs={"gemini_client": gemini_client},
        replace_existing=True,
    )

    scheduler.add_job(
        run_broadcast_job,
        trigger=IntervalTrigger(minutes=settings.broadcast_interval_minutes, timezone=UTC),
        id=BROADCAST_JOB_ID,
        name="Channel giveaway broadcast sweep",
        args=[session_factory, settings],
        kwargs={
            "dispatcher": active_dispatcher,
            "gemini_client": gemini_client,
        },
        replace_existing=True,
    )

    return scheduler
