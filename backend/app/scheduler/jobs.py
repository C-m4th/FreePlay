"""Background scheduler jobs for periodic ingestion, expiry, enrichment, and broadcast."""

import logging
from collections.abc import Sequence
from datetime import UTC, datetime

import httpx
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session, sessionmaker

from app.ai.client import GeminiClient
from app.broadcast.dispatcher import (
    AdminAlertNotifier,
    BroadcastDispatcher,
    BroadcastSweepReport,
)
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


class BroadcastJobReport(BaseModel):
    """Summary returned by run_broadcast_job."""

    enriched_count: int = 0
    enrichment_error: str | None = None
    sweep: BroadcastSweepReport


async def run_broadcast_job(
    session_factory: sessionmaker[Session],
    settings: Settings,
    *,
    dispatcher: BroadcastDispatcher,
    gemini_client: GeminiClient | None = None,
    actor: str = "scheduler",
) -> BroadcastJobReport:
    """Enrich only the target games about to be sent, then dispatch pending alerts."""
    sweep = await dispatcher.dispatch_pending(actor=actor, gemini_client=gemini_client)
    logger.info(
        "Broadcast job completed: enriched=%d considered=%d sent=%d failed=%d deferred=%d skipped=%d",
        sweep.enriched_count,
        sweep.games_considered,
        sweep.sent_count,
        sweep.failed_count,
        sweep.deferred_count,
        sweep.skipped_count,
    )
    return BroadcastJobReport(
        enriched_count=sweep.enriched_count,
        enrichment_error=sweep.enrichment_error,
        sweep=sweep,
    )


async def _notify_ingestion_alerts(
    admin_alerts: AdminAlertNotifier | None,
    report: IngestionReport,
    *,
    actor: str,
) -> None:
    if admin_alerts is None:
        return
    for source_stat in report.sources:
        component = f"ingestion:{source_stat.source}"
        if source_stat.error:
            try:
                await admin_alerts.record_failure(component, source_stat.error, actor=actor)
            except Exception:
                logger.exception("Failed to record ingestion alert for %s.", source_stat.source)
        else:
            try:
                admin_alerts.record_success(component)
            except Exception:
                logger.exception("Failed to reset ingestion alert state for %s.", source_stat.source)

    if not report.failed_sources:
        try:
            admin_alerts.record_success("ingestion:pipeline")
        except Exception:
            logger.exception("Failed to reset pipeline alert state.")


async def run_ingestion_job(
    session_factory: sessionmaker[Session],
    settings: Settings,
    *,
    sources: Sequence[Source] | None = None,
    http_client: httpx.AsyncClient | None = None,
    actor: str = "scheduler",
    admin_alerts: AdminAlertNotifier | None = None,
    dispatcher: BroadcastDispatcher | None = None,
    gemini_client: GeminiClient | None = None,
) -> IngestionReport:
    """Execute one scheduled giveaway ingestion poll, alert on failures, and trigger broadcast."""
    pipeline = IngestionPipeline(settings, sources=sources, http_client=http_client)
    with session_factory() as session:
        try:
            report = await pipeline.run(session, actor=actor)
        except Exception as exc:
            session.rollback()
            logger.exception("Scheduled ingestion job aborted due to an unexpected error.")
            if admin_alerts is not None:
                try:
                    await admin_alerts.record_failure("ingestion:pipeline", exc, actor=actor)
                except Exception:
                    logger.exception("Failed to record pipeline admin alert.")
            raise

    await _notify_ingestion_alerts(admin_alerts, report, actor=actor)

    if report.reconcile_aborted and report.reconcile_abort_reason and admin_alerts is not None:
        send_alert = getattr(admin_alerts, "send_alert", None)
        if callable(send_alert):
            try:
                await send_alert(
                    "reconcile:circuit_breaker",
                    report.reconcile_abort_reason,
                    actor=actor,
                )
            except Exception:
                logger.exception("Failed to send reconciliation circuit-breaker admin alert.")

    logger.info(
        "Ingestion job completed: fetched=%d inserted=%d updated=%d unchanged=%d failed=%s",
        report.total_fetched,
        report.inserted,
        report.updated,
        report.unchanged_duplicates,
        report.failed_sources,
    )

    if report.inserted > 0 and dispatcher is not None:
        try:
            await run_broadcast_job(
                session_factory,
                settings,
                dispatcher=dispatcher,
                gemini_client=gemini_client,
                actor=actor,
            )
        except Exception:
            logger.exception("Post-ingestion broadcast trigger failed.")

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
