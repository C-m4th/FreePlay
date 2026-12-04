"""APScheduler 3.x factory for FreePlay periodic polling and expiry jobs."""

from collections.abc import Sequence
from datetime import UTC

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.ingestion.base import Source
from app.scheduler.jobs import run_expiry_job, run_ingestion_job

POLL_JOB_ID = "ingestion_poll"
EXPIRY_JOB_ID = "game_expiry"


def create_scheduler(
    session_factory: sessionmaker[Session],
    settings: Settings,
    *,
    sources: Sequence[Source] | None = None,
) -> AsyncIOScheduler:
    """Create and configure the AsyncIOScheduler with ingestion and expiry jobs."""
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
        kwargs={"sources": sources},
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

    return scheduler
