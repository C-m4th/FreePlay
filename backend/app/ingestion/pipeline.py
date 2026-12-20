"""Ingestion orchestrator polling official sources, normalizing, deduping, and persisting."""

import asyncio
import logging
from collections.abc import Sequence
from datetime import UTC, datetime

import httpx
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.repositories import (
    INGEST_SKIPPED_UNCONFIRMED_RSS_EVENT_TYPE,
    RECONCILE_RSS_PUBLISHED_EVENT_TYPE,
    AuditLogRepository,
    GameRepository,
)
from app.ingestion.base import (
    NormalizedGame,
    Source,
    SourceActiveSnapshot,
    SourceFetchError,
    open_http_client,
)
from app.ingestion.cheapshark import CheapSharkSource
from app.ingestion.dedup import deduplicate_batch
from app.ingestion.gamerpower import GamerPowerSource
from app.ingestion.normalizer import extract_gamerpower_slug, normalize_raw_item
from app.ingestion.reconciler import (
    load_latest_source_state,
    match_normalized_item_in_snapshot,
    reconcile_snapshots,
    validate_snapshot,
)
from app.ingestion.rss import RSSSource

logger = logging.getLogger("freeplay.ingestion.pipeline")


class SourceRunStats(BaseModel):
    """Per-source telemetry recorded during a single ingestion cycle."""

    source: str
    fetched: int = 0
    normalized: int = 0
    error: str | None = None


class IngestionReport(BaseModel):
    """Aggregate summary returned by IngestionPipeline.run."""

    started_at: datetime
    finished_at: datetime
    sources: list[SourceRunStats] = Field(default_factory=list)
    total_fetched: int = 0
    total_normalized: int = 0
    batch_duplicates_skipped: int = 0
    skipped_unconfirmed_rss: int = 0
    inserted: int = 0
    updated: int = 0
    unchanged_duplicates: int = 0
    failed_sources: list[str] = Field(default_factory=list)
    new_game_ids: list[int] = Field(default_factory=list)
    expired_missing: int = 0
    end_dates_enriched: int = 0
    reconcile_aborted: bool = False
    reconcile_abort_reason: str | None = None


def build_default_sources(settings: Settings) -> list[Source]:
    """Instantiate the default official FreePlay giveaway source adapters."""
    return [
        GamerPowerSource(settings),
        CheapSharkSource(settings),
        RSSSource(settings),
    ]


class IngestionPipeline:
    """Coordinates concurrent source polling, normalization, deduplication, and DB upserts."""

    def __init__(
        self,
        settings: Settings,
        *,
        sources: Sequence[Source] | None = None,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._settings = settings
        self._sources = list(sources) if sources is not None else build_default_sources(settings)
        self._http_client = http_client

    async def run(
        self,
        session: Session,
        *,
        now: datetime | None = None,
        actor: str = "scheduler",
    ) -> IngestionReport:
        """Execute one full ingestion cycle with per-source fault isolation."""
        started_at = datetime.now(UTC)
        cutoff = now if now is not None else started_at
        if cutoff.tzinfo is None:
            cutoff = cutoff.replace(tzinfo=UTC)

        async with open_http_client(self._settings, self._http_client) as active_client:
            results = await asyncio.gather(
                *(source.fetch(client=active_client) for source in self._sources),
                return_exceptions=True,
            )

        source_stats: list[SourceRunStats] = []
        failed_sources: list[str] = []
        all_normalized: list[NormalizedGame] = []
        snapshots: dict[str, SourceActiveSnapshot] = {}
        rss_published_by_slug: dict[str, datetime] = {}
        total_fetched = 0

        for source, result in zip(self._sources, results, strict=True):
            if isinstance(result, BaseException):
                reason = (
                    result.reason
                    if isinstance(result, SourceFetchError)
                    else (str(result) or type(result).__name__)
                )
                logger.warning("Source %s failed during ingestion: %s", source.name, reason)
                failed_sources.append(source.name)
                source_stats.append(
                    SourceRunStats(source=source.name, fetched=0, normalized=0, error=reason)
                )
                AuditLogRepository.record(
                    session,
                    event_type="ingestion.source_error",
                    actor=actor,
                    message=f"Source '{source.name}' failed during ingestion poll",
                    details={"source": source.name, "error": reason},
                )
                continue

            raw_items = list(result)
            total_fetched += len(raw_items)
            normalized_for_source: list[NormalizedGame] = []
            for raw_item in raw_items:
                normalized = normalize_raw_item(raw_item, now=cutoff)
                if normalized is not None:
                    normalized_for_source.append(normalized)

            all_normalized.extend(normalized_for_source)
            snapshot = getattr(source, "last_active_snapshot", None)
            if isinstance(snapshot, SourceActiveSnapshot):
                snapshots[snapshot.source.strip().lower()] = snapshot
            rss_pub = getattr(source, "last_published_by_slug", None)
            if isinstance(rss_pub, dict):
                for key, dt in rss_pub.items():
                    if isinstance(key, str) and isinstance(dt, datetime):
                        rss_published_by_slug[key] = dt.astimezone(UTC) if dt.tzinfo else dt.replace(tzinfo=UTC)
            source_stats.append(
                SourceRunStats(
                    source=source.name,
                    fetched=len(raw_items),
                    normalized=len(normalized_for_source),
                    error=None,
                )
            )

        unique_items, batch_duplicates_skipped = deduplicate_batch(all_normalized)

        gp_snapshot = snapshots.get("gamerpower")
        valid_gp_snapshot: SourceActiveSnapshot | None = None
        if gp_snapshot is not None:
            prev_gp_state = load_latest_source_state(session, "gamerpower")
            if validate_snapshot(gp_snapshot, prev_gp_state, self._settings) is None:
                valid_gp_snapshot = gp_snapshot

        inserted = 0
        updated = 0
        unchanged_duplicates = 0
        skipped_unconfirmed_rss = 0
        new_game_ids: list[int] = []

        for item in unique_items:
            if (
                item.source == "rss"
                and valid_gp_snapshot is not None
                and match_normalized_item_in_snapshot(item, valid_gp_snapshot) is None
            ):
                existing = GameRepository.find_by_dedup_keys(
                    session,
                    store=item.store,
                    normalized_title=item.normalized_title,
                    claim_url_hash=item.claim_url_hash,
                    claim_url=item.claim_url,
                    source=item.source,
                    source_attribution=item.source_attribution,
                )
                if existing is not None and existing.status == "active":
                    unchanged_duplicates += 1
                    continue

                skipped_unconfirmed_rss += 1
                slug = extract_gamerpower_slug(item.claim_url) or extract_gamerpower_slug(
                    item.source_id
                )
                AuditLogRepository.record(
                    session,
                    event_type=INGEST_SKIPPED_UNCONFIRMED_RSS_EVENT_TYPE,
                    actor=actor,
                    message=(
                        f"Skipped unconfirmed RSS entry '{item.title}' "
                        f"(slug={slug or 'unknown'}) absent from valid API snapshot"
                    ),
                    details={
                        "slug": slug,
                        "claim_url": item.claim_url,
                        "title": item.title,
                        "source": item.source,
                        "existing_game_id": existing.id if existing is not None else None,
                        "reason": (
                            "already_expired_not_in_snapshot"
                            if existing is not None
                            else "not_in_valid_api_snapshot"
                        ),
                    },
                )
                continue

            upsert_result = GameRepository.upsert_game(session, item, now=cutoff)
            if upsert_result.created:
                inserted += 1
                new_game_ids.append(upsert_result.game.id)
            elif upsert_result.updated:
                updated += 1
            else:
                unchanged_duplicates += 1

        reconcile_report = reconcile_snapshots(
            session,
            snapshots,
            self._settings,
            now=cutoff,
            actor=actor,
        )

        if rss_published_by_slug:
            AuditLogRepository.record(
                session,
                event_type=RECONCILE_RSS_PUBLISHED_EVENT_TYPE,
                actor=actor,
                message=(
                    f"Recorded RSS published timestamps ({len(rss_published_by_slug)} entries)"
                ),
                details={
                    "published_by_slug": {
                        slug: dt.astimezone(UTC).isoformat()
                        for slug, dt in sorted(rss_published_by_slug.items())
                    }
                },
            )

        finished_at = datetime.now(UTC)
        AuditLogRepository.record(
            session,
            event_type="ingestion.poll",
            actor=actor,
            message=(
                f"Polled {len(self._sources)} sources: fetched={total_fetched}, "
                f"inserted={inserted}, updated={updated}, unchanged={unchanged_duplicates}"
            ),
            details={
                "total_fetched": total_fetched,
                "total_normalized": len(all_normalized),
                "batch_duplicates_skipped": batch_duplicates_skipped,
                "skipped_unconfirmed_rss": skipped_unconfirmed_rss,
                "inserted": inserted,
                "updated": updated,
                "unchanged_duplicates": unchanged_duplicates,
                "failed_sources": failed_sources,
                "expired_missing": len(reconcile_report.expired_ids),
                "end_dates_enriched": len(reconcile_report.enriched_end_dates),
                "reconcile_aborted": reconcile_report.aborted_by_circuit_breaker,
            },
        )
        session.commit()

        return IngestionReport(
            started_at=started_at,
            finished_at=finished_at,
            sources=source_stats,
            total_fetched=total_fetched,
            total_normalized=len(all_normalized),
            batch_duplicates_skipped=batch_duplicates_skipped,
            skipped_unconfirmed_rss=skipped_unconfirmed_rss,
            inserted=inserted,
            updated=updated,
            unchanged_duplicates=unchanged_duplicates,
            failed_sources=failed_sources,
            new_game_ids=new_game_ids,
            expired_missing=len(reconcile_report.expired_ids),
            end_dates_enriched=len(reconcile_report.enriched_end_dates),
            reconcile_aborted=reconcile_report.aborted_by_circuit_breaker,
            reconcile_abort_reason=reconcile_report.abort_reason,
        )
