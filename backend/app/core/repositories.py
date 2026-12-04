"""Database repository layer for idempotent game upserts, queries, and audits."""

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.ingestion.base import NormalizedGame
from app.ingestion.dedup import merge_string_lists
from app.ingestion.normalizer import canonicalize_store_filter
from app.models.ai_call_log import AICallLog
from app.models.audit_log import AuditLog
from app.models.game import Game, utc_now


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


@dataclass(frozen=True)
class UpsertResult:
    """Result returned by GameRepository.upsert_game."""

    game: Game
    created: bool
    updated: bool


class GameRepository:
    """Parameterized SQLAlchemy repository for aggregated game giveaways."""

    @staticmethod
    def get_by_id(session: Session, game_id: int) -> Game | None:
        """Fetch a single Game record by primary key."""
        return session.get(Game, game_id)

    @staticmethod
    def find_by_dedup_keys(
        session: Session,
        *,
        store: str,
        normalized_title: str,
        claim_url_hash: str,
    ) -> Game | None:
        """Find an existing Game matching either claim_url_hash or (store, normalized_title)."""
        stmt = (
            select(Game)
            .where(
                or_(
                    Game.claim_url_hash == claim_url_hash,
                    and_(
                        Game.store == store,
                        Game.normalized_title == normalized_title,
                    ),
                )
            )
            .order_by(Game.id.asc())
        )
        return session.scalars(stmt).first()

    @staticmethod
    def upsert_game(
        session: Session,
        item: NormalizedGame,
        *,
        now: datetime | None = None,
    ) -> UpsertResult:
        """Insert a new giveaway or idempotently merge mutable fields into an existing one."""
        cutoff = _as_utc(now) if now is not None else utc_now()
        existing = GameRepository.find_by_dedup_keys(
            session,
            store=item.store,
            normalized_title=item.normalized_title,
            claim_url_hash=item.claim_url_hash,
        )

        if existing is None:
            game = Game(
                title=item.title,
                normalized_title=item.normalized_title,
                store=item.store,
                source=item.source,
                source_id=item.source_id,
                source_attribution=item.source_attribution,
                claim_url=item.claim_url,
                claim_url_hash=item.claim_url_hash,
                image_url=item.image_url,
                description_raw=item.description_raw,
                end_date=_as_utc(item.end_date) if item.end_date is not None else None,
                worth=item.worth,
                genres=list(item.genres),
                platforms=list(item.platforms),
                min_specs=item.min_specs,
                first_seen=cutoff,
                updated_at=cutoff,
                status=item.status,
            )
            try:
                with session.begin_nested():
                    session.add(game)
                    session.flush()
                return UpsertResult(game=game, created=True, updated=False)
            except IntegrityError:
                existing = GameRepository.find_by_dedup_keys(
                    session,
                    store=item.store,
                    normalized_title=item.normalized_title,
                    claim_url_hash=item.claim_url_hash,
                )
                if existing is None:
                    raise

        changed = GameRepository._merge_existing_game(existing, item, cutoff=cutoff)
        if changed:
            existing.updated_at = cutoff
            session.flush()

        return UpsertResult(game=existing, created=False, updated=changed)

    @staticmethod
    def _merge_existing_game(
        existing: Game,
        item: NormalizedGame,
        *,
        cutoff: datetime,
    ) -> bool:
        changed = False

        if not existing.image_url and item.image_url:
            existing.image_url = item.image_url
            changed = True

        if not existing.worth and item.worth:
            existing.worth = item.worth
            changed = True

        if not existing.min_specs and item.min_specs:
            existing.min_specs = item.min_specs
            changed = True

        if item.description_raw and (
            not existing.description_raw
            or (existing.source == item.source and existing.description_raw != item.description_raw)
        ):
            existing.description_raw = item.description_raw
            changed = True

        if item.end_date is not None:
            incoming_end = _as_utc(item.end_date)
            existing_end = _as_utc(existing.end_date) if existing.end_date is not None else None
            if existing_end is None or (
                existing.source == item.source and existing_end != incoming_end
            ):
                existing.end_date = incoming_end
                changed = True

        merged_genres = merge_string_lists(existing.genres or [], item.genres)
        if merged_genres != list(existing.genres or []):
            existing.genres = merged_genres
            changed = True

        merged_platforms = merge_string_lists(existing.platforms or [], item.platforms)
        if merged_platforms != list(existing.platforms or []):
            existing.platforms = merged_platforms
            changed = True

        incoming_end_utc = _as_utc(item.end_date) if item.end_date is not None else None
        if incoming_end_utc is not None and incoming_end_utc <= cutoff:
            if existing.status != "expired":
                existing.status = "expired"
                changed = True
        elif existing.status == "expired":
            if incoming_end_utc is not None and incoming_end_utc > cutoff:
                existing.status = "active"
                changed = True
        elif item.status == "expired" and existing.status != "expired":
            existing.status = "expired"
            changed = True

        return changed

    @staticmethod
    def list_games(
        session: Session,
        *,
        store: str | None = None,
        active_only: bool = True,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Game], int]:
        """List games filtered by store and active status with deterministic total count."""
        conditions = []
        if active_only:
            conditions.append(Game.status == "active")

        if store is not None and store.strip():
            canonical_store = canonicalize_store_filter(store)
            conditions.append(Game.store == canonical_store)

        count_stmt = select(func.count()).select_from(Game)
        items_stmt = select(Game)
        if conditions:
            count_stmt = count_stmt.where(*conditions)
            items_stmt = items_stmt.where(*conditions)

        total = int(session.scalar(count_stmt) or 0)
        items_stmt = (
            items_stmt.order_by(Game.first_seen.desc(), Game.id.desc())
            .limit(limit)
            .offset(offset)
        )
        items = list(session.scalars(items_stmt).all())
        return items, total

    @staticmethod
    def expire_ended_games(
        session: Session,
        *,
        now: datetime | None = None,
    ) -> list[Game]:
        """Mark active games whose end_date has passed as expired."""
        cutoff = _as_utc(now) if now is not None else utc_now()
        stmt = (
            select(Game)
            .where(
                Game.status == "active",
                Game.end_date.is_not(None),
                Game.end_date <= cutoff,
            )
            .order_by(Game.id.asc())
        )
        expired_games = list(session.scalars(stmt).all())
        for game in expired_games:
            game.status = "expired"
            game.updated_at = cutoff
        if expired_games:
            session.flush()
        return expired_games


class AICallLogRepository:
    """Repository for AI call telemetry (latency, success, fallback usage)."""

    @staticmethod
    def record(
        session: Session,
        *,
        task_type: str,
        model_name: str,
        latency_ms: float,
        succeeded: bool,
        used_fallback: bool,
        fallback_reason: str | None = None,
        game_id: int | None = None,
    ) -> AICallLog:
        """Add an AICallLog row to the current session without committing."""
        entry = AICallLog(
            game_id=game_id,
            task_type=task_type[:32],
            model_name=model_name[:128],
            latency_ms=float(latency_ms),
            succeeded=succeeded,
            used_fallback=used_fallback,
            fallback_reason=fallback_reason[:255] if fallback_reason else None,
        )
        session.add(entry)
        return entry

    @staticmethod
    def list_recent(
        session: Session,
        *,
        limit: int = 50,
        task_type: str | None = None,
    ) -> list[AICallLog]:
        """Return recent AI call logs ordered newest-first."""
        stmt = select(AICallLog)
        if task_type:
            stmt = stmt.where(AICallLog.task_type == task_type)
        stmt = stmt.order_by(AICallLog.created_at.desc(), AICallLog.id.desc()).limit(limit)
        return list(session.scalars(stmt).all())


class AuditLogRepository:
    """Repository for writing and querying system audit events."""

    @staticmethod
    def record(
        session: Session,
        *,
        event_type: str,
        actor: str,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> AuditLog:
        """Add an AuditLog entry to the current session."""
        entry = AuditLog(
            event_type=event_type,
            actor=actor,
            message=message,
            details=details,
        )
        session.add(entry)
        return entry

    @staticmethod
    def list_recent(
        session: Session,
        *,
        limit: int = 50,
        event_type: str | None = None,
    ) -> list[AuditLog]:
        """Return recent audit log rows ordered newest-first."""
        stmt = select(AuditLog)
        if event_type:
            stmt = stmt.where(AuditLog.event_type == event_type)
        stmt = stmt.order_by(AuditLog.created_at.desc(), AuditLog.id.desc()).limit(limit)
        return list(session.scalars(stmt).all())
