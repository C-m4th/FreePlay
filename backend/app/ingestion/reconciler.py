"""Complete-list official source reconciliation, end-date enrichment, and safeguards."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.repositories import (
    EXPIRED_MISSING_EVENT_TYPE,
    RECONCILE_ABORTED_EVENT_TYPE,
    RECONCILE_SKIPPED_EVENT_TYPE,
    RECONCILE_SNAPSHOT_EVENT_TYPE,
    AuditLogRepository,
    GameRepository,
)
from app.core.visibility import (
    VisibilityContext,
    extract_past_description_deadline,
    filter_public_games,
    is_game_publicly_visible,
    is_suspect_by_description,
)
from app.ingestion.base import NormalizedGame, SnapshotEntry, SourceActiveSnapshot
from app.ingestion.normalizer import (
    extract_gamerpower_slug,
    is_gamerpower_attributed_metadata,
    parse_published_date,
)
from app.models.audit_log import AuditLog
from app.models.game import Game, utc_now

logger = logging.getLogger("freeplay.ingestion.reconciler")

RECONCILE_SOURCES: tuple[str, ...] = ("gamerpower", "cheapshark")

__all__ = [
    "RECONCILE_SOURCES",
    "EndDateEnrichment",
    "ReconcileCandidate",
    "ReconcileReport",
    "StoredReconcileState",
    "VisibilityContext",
    "extract_past_description_deadline",
    "filter_public_games",
    "is_game_owned_by_reconcile_source",
    "is_game_publicly_visible",
    "is_suspect_by_description",
    "load_confirmed_game_ids",
    "load_latest_source_state",
    "match_game_in_snapshot",
    "match_normalized_item_in_snapshot",
    "reconcile_snapshots",
    "validate_snapshot",
]


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


@dataclass(frozen=True)
class StoredReconcileState:
    """Latest persisted snapshot & miss-counter state loaded from AuditLog."""

    source: str
    active_count: int
    miss_counts: dict[int, int]
    confirmed_game_ids: set[int]
    entry_types_by_id: dict[str, str] = field(default_factory=dict)
    entry_types_by_slug: dict[str, str] = field(default_factory=dict)
    entry_published_by_id: dict[str, datetime] = field(default_factory=dict)
    slug_to_id: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class ReconcileCandidate:
    """One active giveaway missing from its official API snapshot."""

    game_id: int
    title: str
    source: str
    store: str
    end_date: datetime | None
    first_seen: datetime
    consecutive_misses: int
    reason: str


@dataclass(frozen=True)
class EndDateEnrichment:
    """One active row whose missing end_date can be filled from an official snapshot."""

    game_id: int
    title: str
    source: str
    new_end_date: datetime


@dataclass
class ReconcileReport:
    """Structured outcome returned by reconcile_snapshots."""

    evaluated_sources: list[str] = field(default_factory=list)
    skipped_sources: dict[str, str] = field(default_factory=dict)
    total_active_evaluated: int = 0
    confirmed_ids: list[int] = field(default_factory=list)
    pending_miss_counts: dict[int, int] = field(default_factory=dict)
    enriched_end_dates: list[EndDateEnrichment] = field(default_factory=list)
    candidates_to_expire: list[ReconcileCandidate] = field(default_factory=list)
    expired_ids: list[int] = field(default_factory=list)
    aborted_by_circuit_breaker: bool = False
    abort_reason: str | None = None
    merged_duplicates_excluded: list[int] = field(default_factory=list)


def load_latest_source_state(session: Session, source: str) -> StoredReconcileState | None:
    """Return the latest persisted reconciliation snapshot state for ``source``."""
    target = source.strip().lower()
    rows = session.scalars(
        select(AuditLog)
        .where(AuditLog.event_type == RECONCILE_SNAPSHOT_EVENT_TYPE)
        .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
        .limit(100)
    ).all()
    for row in rows:
        details = row.details if isinstance(row.details, dict) else {}
        if str(details.get("source") or "").strip().lower() != target:
            continue
        raw_misses = details.get("miss_counts")
        miss_counts: dict[int, int] = {}
        if isinstance(raw_misses, dict):
            for key, val in raw_misses.items():
                try:
                    gid = int(key)
                    cnt = int(val)
                except (TypeError, ValueError):
                    continue
                if cnt > 0:
                    miss_counts[gid] = cnt
        raw_confirmed = details.get("confirmed_game_ids")
        confirmed_ids: set[int] = set()
        if isinstance(raw_confirmed, list):
            for item in raw_confirmed:
                try:
                    confirmed_ids.add(int(item))
                except (TypeError, ValueError):
                    continue
        try:
            active_count = int(details.get("active_count") or 0)
        except (TypeError, ValueError):
            active_count = 0
        raw_types_by_id = details.get("entry_types_by_id")
        entry_types_by_id: dict[str, str] = {}
        if isinstance(raw_types_by_id, dict):
            for key, val in raw_types_by_id.items():
                k = str(key).strip()
                v = str(val).strip()
                if k and v:
                    entry_types_by_id[k] = v
        raw_slug_to_id = details.get("slug_to_id")
        slug_to_id: dict[str, str] = {}
        if isinstance(raw_slug_to_id, dict):
            for key, val in raw_slug_to_id.items():
                k = str(key).strip().lower()
                v = str(val).strip()
                if k and v:
                    slug_to_id[k] = v
        raw_types_by_slug = details.get("entry_types_by_slug")
        entry_types_by_slug: dict[str, str] = {}
        if isinstance(raw_types_by_slug, dict):
            for key, val in raw_types_by_slug.items():
                k = str(key).strip().lower()
                v = str(val).strip()
                if k and v:
                    entry_types_by_slug[k] = v
        # Reconstruct slug->type from compact slug_to_id + entry_types_by_id without duplicating JSON.
        for slug, sid in slug_to_id.items():
            if slug not in entry_types_by_slug and sid in entry_types_by_id:
                entry_types_by_slug[slug] = entry_types_by_id[sid]
        raw_published_by_id = details.get("entry_published_by_id")
        entry_published_by_id: dict[str, datetime] = {}
        if isinstance(raw_published_by_id, dict):
            for key, val in raw_published_by_id.items():
                k = str(key).strip()
                parsed_pub = parse_published_date(val) if isinstance(val, str) else None
                if k and parsed_pub is not None:
                    entry_published_by_id[k] = parsed_pub
        return StoredReconcileState(
            source=target,
            active_count=active_count,
            miss_counts=miss_counts,
            confirmed_game_ids=confirmed_ids,
            entry_types_by_id=entry_types_by_id,
            entry_types_by_slug=entry_types_by_slug,
            entry_published_by_id=entry_published_by_id,
            slug_to_id=slug_to_id,
        )
    return None


def load_confirmed_game_ids(session: Session) -> set[int]:
    """Return union of confirmed game IDs across latest official source snapshots."""
    confirmed: set[int] = set()
    for source_name in RECONCILE_SOURCES:
        state = load_latest_source_state(session, source_name)
        if state is not None:
            confirmed.update(state.confirmed_game_ids)
    return confirmed


def is_game_owned_by_reconcile_source(game: Game, source: str) -> bool:
    """Return True if ``game`` reconciles against official API source ``source``."""
    target = source.strip().lower()
    if target == "cheapshark":
        return game.source == "cheapshark"
    if target == "gamerpower":
        if game.source == "gamerpower":
            return True
        if game.source == "rss":
            return is_gamerpower_attributed_metadata(
                source=game.source,
                source_attribution=game.source_attribution,
                claim_url=game.claim_url,
            )
    return False


def match_game_in_snapshot(
    game: Game,
    snapshot: SourceActiveSnapshot,
) -> SnapshotEntry | None:
    """Match an existing DB giveaway against a complete official API snapshot."""
    source_name = snapshot.source.strip().lower()
    sid = (game.source_id or "").strip()
    if sid and sid in snapshot.entries_by_id:
        return snapshot.entries_by_id[sid]

    if source_name == "gamerpower":
        for candidate_url in (game.claim_url, game.source_id):
            slug = extract_gamerpower_slug(candidate_url)
            if slug and slug in snapshot.entries_by_slug:
                return snapshot.entries_by_slug[slug]
    return None


def match_normalized_item_in_snapshot(
    item: NormalizedGame,
    snapshot: SourceActiveSnapshot,
) -> SnapshotEntry | None:
    """Match an incoming normalized giveaway against a complete official API snapshot."""
    sid = (item.source_id or "").strip()
    if sid and sid in snapshot.entries_by_id:
        return snapshot.entries_by_id[sid]

    if snapshot.source.strip().lower() == "gamerpower":
        for candidate_url in (item.claim_url, item.source_id):
            slug = extract_gamerpower_slug(candidate_url)
            if slug and slug in snapshot.entries_by_slug:
                return snapshot.entries_by_slug[slug]
    return None


def validate_snapshot(
    snapshot: SourceActiveSnapshot,
    prev_state: StoredReconcileState | None,
    settings: Settings,
) -> str | None:
    """Validate that an API snapshot is non-empty and not implausibly shrunk."""
    if snapshot.active_count <= 0:
        return "empty_snapshot"
    if prev_state is not None and prev_state.active_count >= 5:
        floor = prev_state.active_count * float(settings.reconcile_min_ratio)
        if snapshot.active_count < floor:
            return (
                f"anomalous_drop ({snapshot.active_count} < {floor:.1f} "
                f"from prior {prev_state.active_count})"
            )
    return None


def reconcile_snapshots(
    session: Session,
    snapshots: dict[str, SourceActiveSnapshot],
    settings: Settings,
    *,
    now: datetime | None = None,
    actor: str = "scheduler",
    miss_threshold: int | None = None,
    apply: bool = True,
    enforce_circuit_breaker: bool = True,
) -> ReconcileReport:
    """Reconcile active DB rows against official API snapshots without DDL changes."""
    cutoff = _as_utc(now) if now is not None else utc_now()
    eff_threshold = max(
        1,
        int(miss_threshold if miss_threshold is not None else settings.reconcile_miss_threshold),
    )

    merged_ids = GameRepository.list_merged_duplicate_ids(session)
    active_games = [
        game
        for game in session.scalars(
            select(Game).where(Game.status == "active").order_by(Game.id.asc())
        ).all()
        if game.id not in merged_ids
    ]

    report = ReconcileReport(
        total_active_evaluated=len(active_games),
        merged_duplicates_excluded=sorted(merged_ids),
    )
    if not snapshots:
        return report

    confirmed_set: set[int] = set()
    next_miss_by_source: dict[str, dict[int, int]] = {}
    confirmed_by_source: dict[str, list[int]] = {}
    evaluated_snapshots: dict[str, SourceActiveSnapshot] = {}

    for source_name, snapshot in snapshots.items():
        norm_source = source_name.strip().lower()
        prev_state = load_latest_source_state(session, norm_source)
        skip_reason = validate_snapshot(snapshot, prev_state, settings)
        if skip_reason is not None:
            report.skipped_sources[norm_source] = skip_reason
            logger.warning(
                "Skipping reconciliation for source '%s': %s.",
                norm_source,
                skip_reason,
            )
            if apply:
                AuditLogRepository.record(
                    session,
                    event_type=RECONCILE_SKIPPED_EVENT_TYPE,
                    actor=actor,
                    message=f"Skipped reconciliation for '{norm_source}': {skip_reason}",
                    details={
                        "source": norm_source,
                        "reason": skip_reason,
                        "active_count": snapshot.active_count,
                        "prev_active_count": prev_state.active_count if prev_state else None,
                    },
                )
            continue

        report.evaluated_sources.append(norm_source)
        evaluated_snapshots[norm_source] = snapshot
        src_misses: dict[int, int] = {}
        src_confirmed: list[int] = []

        for game in active_games:
            if not is_game_owned_by_reconcile_source(game, norm_source):
                continue

            entry = match_game_in_snapshot(game, snapshot)
            if entry is not None:
                confirmed_set.add(game.id)
                src_confirmed.append(game.id)
                if game.end_date is None and entry.end_date is not None:
                    report.enriched_end_dates.append(
                        EndDateEnrichment(
                            game_id=game.id,
                            title=game.title,
                            source=game.source,
                            new_end_date=_as_utc(entry.end_date),
                        )
                    )
                continue

            prior = prev_state.miss_counts.get(game.id, 0) if prev_state is not None else 0
            misses = prior + 1
            if misses >= eff_threshold:
                report.candidates_to_expire.append(
                    ReconcileCandidate(
                        game_id=game.id,
                        title=game.title,
                        source=game.source,
                        store=game.store,
                        end_date=game.end_date,
                        first_seen=game.first_seen,
                        consecutive_misses=misses,
                        reason=f"missing_from_{norm_source}_api",
                    )
                )
            else:
                src_misses[game.id] = misses
                report.pending_miss_counts[game.id] = misses

        next_miss_by_source[norm_source] = src_misses
        confirmed_by_source[norm_source] = src_confirmed

    report.confirmed_ids = sorted(confirmed_set)

    # Circuit-breaker: abort only when expiries exceed BOTH ratio (>30%) AND abs floor (>10).
    total_active = len(active_games)
    would_expire = len(report.candidates_to_expire)
    expire_ratio = (would_expire / total_active) if total_active > 0 else 0.0
    exceeds_abs = would_expire > settings.reconcile_max_expire_abs
    exceeds_ratio = expire_ratio > float(settings.reconcile_max_expire_ratio)
    if enforce_circuit_breaker and exceeds_abs and exceeds_ratio:
        reason = (
            f"Reconciliation circuit-breaker aborted expiry of {would_expire}/{total_active} "
            f"active rows ({expire_ratio:.1%} > {settings.reconcile_max_expire_ratio:.0%} and "
            f"{would_expire} > {settings.reconcile_max_expire_abs})."
        )
        report.aborted_by_circuit_breaker = True
        report.abort_reason = reason
        logger.error(reason)
        if apply:
            AuditLogRepository.record(
                session,
                event_type=RECONCILE_ABORTED_EVENT_TYPE,
                actor=actor,
                message=reason,
                details={
                    "would_expire": would_expire,
                    "total_active": total_active,
                    "expire_ratio": round(expire_ratio, 4),
                    "max_expire_ratio": settings.reconcile_max_expire_ratio,
                    "max_expire_abs": settings.reconcile_max_expire_abs,
                    "candidate_game_ids": [c.game_id for c in report.candidates_to_expire],
                },
            )
            session.flush()
        return report

    if not apply:
        return report

    games_by_id = {game.id: game for game in active_games}
    for enrichment in report.enriched_end_dates:
        row = games_by_id.get(enrichment.game_id)
        if row is not None and row.end_date is None:
            row.end_date = enrichment.new_end_date
            row.updated_at = cutoff

    for candidate in report.candidates_to_expire:
        row = games_by_id.get(candidate.game_id)
        if row is None or row.status == "expired":
            continue
        row.status = "expired"
        row.updated_at = cutoff
        report.expired_ids.append(row.id)
        AuditLogRepository.record(
            session,
            event_type=EXPIRED_MISSING_EVENT_TYPE,
            actor=actor,
            message=(
                f"Expired giveaway id={row.id} ({row.title}) after "
                f"{candidate.consecutive_misses} missing poll(s) ({candidate.reason})"
            ),
            details={
                "game_id": row.id,
                "source": candidate.source,
                "store": candidate.store,
                "consecutive_misses": candidate.consecutive_misses,
                "reason": candidate.reason,
            },
        )

    for norm_source, snapshot in evaluated_snapshots.items():
        details_payload: dict[str, object] = {
            "source": norm_source,
            "active_count": snapshot.active_count,
            "confirmed_game_ids": confirmed_by_source[norm_source],
            "miss_counts": {str(k): v for k, v in next_miss_by_source[norm_source].items()},
        }
        entry_types_by_id = {
            sid: entry.item_type
            for sid, entry in snapshot.entries_by_id.items()
            if entry.item_type
        }
        entry_published_by_id = {
            sid: _as_utc(entry.published_date).isoformat()
            for sid, entry in snapshot.entries_by_id.items()
            if entry.published_date is not None
        }
        slug_to_id = {
            slug.strip().lower(): entry.source_id
            for slug, entry in snapshot.entries_by_slug.items()
            if slug and entry.source_id
        }
        if entry_types_by_id:
            details_payload["entry_types_by_id"] = entry_types_by_id
        if entry_published_by_id:
            details_payload["entry_published_by_id"] = entry_published_by_id
        if slug_to_id:
            details_payload["slug_to_id"] = slug_to_id
        AuditLogRepository.record(
            session,
            event_type=RECONCILE_SNAPSHOT_EVENT_TYPE,
            actor=actor,
            message=(
                f"Recorded reconciliation snapshot for '{norm_source}' "
                f"(active_api={snapshot.active_count}, confirmed={len(confirmed_by_source[norm_source])})"
            ),
            details=details_payload,
        )

    session.flush()
    return report
