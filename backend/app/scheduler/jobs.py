"""Background scheduler jobs for periodic giveaway polling and expiry checks."""

from collections.abc import Sequence
from datetime import UTC, datetime
import logging

import httpx
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.db import session_scope
from app.core.repositories import AuditLogRepository, GameRepository
from app.ingestion.base import Source
from app.ingestion.pipeline import IngestionPipeline, IngestionReport

logger = logging.getLogger("freeplay.scheduler.jobs")


class ExpiryReport(BaseModel):
    """Summary returned by run_expiry_job."""

    checked_at: datetime
    expired_count: int = 0
    expired_game_ids: list[int] = Field(default_factory=list)


async def run_ingestion_job(
    session_factory: sessionmaker[Session],
    settings: Settings,
    *,
    sources: Sequence[Source] | None = None,
    http_client: httpx.AsyncClient | None = None,
    actor: str = "scheduler",
) -> IngestionReport:
    """Execute one scheduled giveaway ingestion poll in a scoped DB session."""
    pipeline = IngestionPipeline(settings, sources=sources, http_client=http_client)
    with session_factory() as session:
        try:
            report = await pipeline.run(session, actor=actor)
        except Exception:
            session.rollback()
            logger.exception("Scheduled ingestion job aborted due to an unexpected error.")
            raise

    logger.info(
        "Ingestion job completed: fetched=%d inserted=%d updated=%d unchanged=%d failed=%s",
        report.total_fetched,
        report.inserted,
        report.updated,
        report.unchanged_duplicates,
        report.failed_sources,
    )
    return report


async def run_expiry_job(
    session_factory: sessionmaker[Session],
    *,
    now: datetime | None = None,
    actor: str = "scheduler",
) -> ExpiryReport:
    """Expire active giveaways whose end_date has passed and record an audit log."""
    cutoff = now if now is not None else datetime.now(UTC)
    if cutoff.tzinfo is None:
        cutoff = cutoff.replace(tzinfo=UTC)
    else:
        cutoff = cutoff.astimezone(UTC)

    with session_scope(session_factory) as session:
        expired_games = GameRepository.expire_ended_games(session, now=cutoff)
        expired_ids = [game.id for game in expired_games]
        AuditLogRepository.record(
            session,
            event_type="scheduler.expiry",
            actor=actor,
            message=f"Expiry check marked {len(expired_ids)} giveaways as expired",
            details={
                "checked_at": cutoff.isoformat(),
                "expired_count": len(expired_ids),
                "expired_game_ids": expired_ids,
            },
        )

    logger.info("Expiry job completed: expired=%d", len(expired_ids))
    return ExpiryReport(
        checked_at=cutoff,
        expired_count=len(expired_ids),
        expired_game_ids=expired_ids,
    )
