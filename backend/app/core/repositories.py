"""Database repository layer for idempotent game upserts, queries, and audits."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.ingestion.base import NormalizedGame
from app.ingestion.dedup import merge_string_lists
from app.ingestion.normalizer import canonicalize_store_filter
from app.models.ai_call_log import AICallLog
from app.models.audit_log import AuditLog
from app.models.broadcast_log import BroadcastLog
from app.models.game import Game, utc_now
from app.models.subscriber import Subscriber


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
    def list_all_active(session: Session, *, limit: int = 200) -> list[Game]:
        """Return all active games newest-first (bounded) for compact AI catalog indexing."""
        stmt = (
            select(Game)
            .where(Game.status == "active")
            .order_by(Game.first_seen.desc(), Game.id.desc())
            .limit(limit)
        )
        return list(session.scalars(stmt).all())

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


class SubscriberRepository:
    """Privacy-by-design repository storing only platform IDs and preferences."""

    _ALLOWED_PREFERENCE_KEYS = frozenset({"stores", "guild_id", "channel_id"})

    @classmethod
    def sanitize_preferences(cls, preferences: dict[str, Any] | None) -> dict[str, Any]:
        """Keep only safe notification preferences; strip any PII keys."""
        if not preferences:
            return {}
        cleaned: dict[str, Any] = {}
        for key, value in preferences.items():
            if key not in cls._ALLOWED_PREFERENCE_KEYS:
                continue
            if key == "stores":
                if isinstance(value, (list, tuple, set)):
                    stores = sorted(
                        {
                            canonicalize_store_filter(str(item))
                            for item in value
                            if str(item).strip()
                        }
                    )
                    cleaned["stores"] = [store for store in stores if store]
            elif value is not None and str(value).strip():
                cleaned[key] = str(value).strip()
        return cleaned

    @staticmethod
    def get(session: Session, *, platform: str, chat_id: str) -> Subscriber | None:
        """Fetch a subscriber row by (platform, chat_id)."""
        stmt = select(Subscriber).where(
            Subscriber.platform == platform.strip().lower(),
            Subscriber.chat_id == chat_id.strip(),
        )
        return session.scalars(stmt).first()

    @classmethod
    def subscribe(
        cls,
        session: Session,
        *,
        platform: str,
        chat_id: str,
        preferences: dict[str, Any] | None = None,
    ) -> tuple[Subscriber, bool]:
        """Idempotently create or update a subscriber; returns (subscriber, created)."""
        clean_platform = (platform or "").strip().lower()
        clean_chat_id = (chat_id or "").strip()
        if not clean_platform or not clean_chat_id:
            raise ValueError("platform and chat_id must be non-empty.")

        clean_prefs = cls.sanitize_preferences(preferences)
        existing = cls.get(session, platform=clean_platform, chat_id=clean_chat_id)
        if existing is not None:
            if clean_prefs:
                existing.preferences = clean_prefs
                session.flush()
            return existing, False

        row = Subscriber(
            platform=clean_platform,
            chat_id=clean_chat_id,
            preferences=clean_prefs,
        )
        try:
            with session.begin_nested():
                session.add(row)
                session.flush()
            return row, True
        except IntegrityError:
            existing = cls.get(session, platform=clean_platform, chat_id=clean_chat_id)
            if existing is None:
                raise
            if clean_prefs:
                existing.preferences = clean_prefs
                session.flush()
            return existing, False

    @staticmethod
    def unsubscribe(session: Session, *, platform: str, chat_id: str) -> bool:
        """Immediately hard-delete a subscriber record; return True if removed."""
        existing = SubscriberRepository.get(session, platform=platform, chat_id=chat_id)
        if existing is None:
            return False
        session.delete(existing)
        session.flush()
        return True

    @staticmethod
    def list_by_platform(session: Session, platform: str) -> list[Subscriber]:
        """Return subscribers for a given platform ordered by signup time."""
        stmt = (
            select(Subscriber)
            .where(Subscriber.platform == platform.strip().lower())
            .order_by(Subscriber.created_at.asc(), Subscriber.id.asc())
        )
        return list(session.scalars(stmt).all())

    @staticmethod
    def count(session: Session, platform: str | None = None) -> int:
        """Return subscriber count overall or for one platform."""
        stmt = select(func.count()).select_from(Subscriber)
        if platform is not None and platform.strip():
            stmt = stmt.where(Subscriber.platform == platform.strip().lower())
        return int(session.scalar(stmt) or 0)


class BroadcastLogRepository:
    """Repository for per-(game, channel) delivery state and idempotency queries."""

    TERMINAL_STATUSES = frozenset({"sent", "abandoned"})

    @staticmethod
    def get_for_game_channel(
        session: Session,
        *,
        game_id: int,
        channel_name: str,
    ) -> BroadcastLog | None:
        """Fetch the BroadcastLog row for a specific (game_id, channel_name)."""
        stmt = select(BroadcastLog).where(
            BroadcastLog.game_id == game_id,
            BroadcastLog.channel_name == channel_name,
        )
        return session.scalars(stmt).first()

    @classmethod
    def is_sent(cls, session: Session, *, game_id: int, channel_name: str) -> bool:
        """Return True if the game has already been successfully sent to this channel."""
        row = cls.get_for_game_channel(session, game_id=game_id, channel_name=channel_name)
        return row is not None and row.status == "sent"

    @classmethod
    def is_terminal(cls, session: Session, *, game_id: int, channel_name: str) -> bool:
        """Return True if the (game_id, channel_name) pair is sent or abandoned."""
        row = cls.get_for_game_channel(session, game_id=game_id, channel_name=channel_name)
        return row is not None and row.status in cls.TERMINAL_STATUSES

    @classmethod
    def record_outcome(
        cls,
        session: Session,
        *,
        game_id: int,
        channel_name: str,
        status: str,
        attempts_delta: int = 1,
        error_message: str | None = None,
        now: datetime | None = None,
    ) -> BroadcastLog:
        """Insert or update a BroadcastLog row while preserving terminal 'sent' state."""
        cutoff = _as_utc(now) if now is not None else utc_now()
        delta = max(0, int(attempts_delta))
        existing = cls.get_for_game_channel(session, game_id=game_id, channel_name=channel_name)
        if existing is not None:
            # Never overwrite a successful send so re-runs cannot cause duplicates.
            if existing.status == "sent":
                return existing
            existing.attempts = existing.attempts + delta
            existing.status = status
            existing.error_message = error_message
            existing.sent_at = cutoff
            session.flush()
            return existing

        entry = BroadcastLog(
            game_id=game_id,
            channel_name=channel_name,
            status=status,
            attempts=max(1, delta) if delta > 0 else 0,
            error_message=error_message,
            sent_at=cutoff,
        )
        try:
            with session.begin_nested():
                session.add(entry)
                session.flush()
            return entry
        except IntegrityError:
            existing = cls.get_for_game_channel(
                session, game_id=game_id, channel_name=channel_name
            )
            if existing is None:
                raise
            if existing.status == "sent":
                return existing
            existing.attempts = existing.attempts + delta
            existing.status = status
            existing.error_message = error_message
            existing.sent_at = cutoff
            session.flush()
            return existing

    @classmethod
    def list_pending_games_for_channels(
        cls,
        session: Session,
        *,
        channel_names: Sequence[str],
        now: datetime | None = None,
        max_age_hours: int | None = 48,
        limit: int | None = 5,
        game_ids: Sequence[int] | None = None,
    ) -> list[Game]:
        """Return active, unexpired games needing delivery to >= 1 enabled channel, oldest first."""
        unique_channels = list(
            dict.fromkeys(name.strip() for name in channel_names if name and name.strip())
        )
        if not unique_channels:
            return []
        if game_ids is not None and not list(game_ids):
            return []

        cutoff = _as_utc(now) if now is not None else utc_now()
        conditions = [
            Game.status == "active",
            or_(Game.end_date.is_(None), Game.end_date > cutoff),
        ]
        if max_age_hours is not None:
            conditions.append(Game.first_seen >= cutoff - timedelta(hours=max_age_hours))
        if game_ids is not None:
            conditions.append(Game.id.in_(list(game_ids)))

        terminal_count_subq = (
            select(func.count(BroadcastLog.id))
            .where(
                BroadcastLog.game_id == Game.id,
                BroadcastLog.channel_name.in_(unique_channels),
                BroadcastLog.status.in_(cls.TERMINAL_STATUSES),
            )
            .correlate(Game)
            .scalar_subquery()
        )
        conditions.append(terminal_count_subq < len(unique_channels))

        stmt = (
            select(Game)
            .where(*conditions)
            .order_by(Game.first_seen.asc(), Game.id.asc())
        )
        if limit is not None:
            stmt = stmt.limit(limit)
        return list(session.scalars(stmt).all())

    @staticmethod
    def reset_abandoned(
        session: Session,
        *,
        channel_names: Sequence[str],
        game_ids: Sequence[int] | None = None,
        now: datetime | None = None,
    ) -> list[tuple[int, str]]:
        """Re-queue abandoned rows for active, unexpired games without touching 'sent' rows."""
        unique_channels = list(
            dict.fromkeys(name.strip() for name in channel_names if name and name.strip())
        )
        if not unique_channels:
            return []
        if game_ids is not None and not list(game_ids):
            return []

        cutoff = _as_utc(now) if now is not None else utc_now()
        conditions = [
            BroadcastLog.status == "abandoned",
            BroadcastLog.channel_name.in_(unique_channels),
            Game.status == "active",
            or_(Game.end_date.is_(None), Game.end_date > cutoff),
        ]
        if game_ids is not None:
            conditions.append(BroadcastLog.game_id.in_(list(game_ids)))

        stmt = (
            select(BroadcastLog)
            .join(Game, BroadcastLog.game_id == Game.id)
            .where(*conditions)
            .order_by(BroadcastLog.game_id.asc(), BroadcastLog.channel_name.asc())
        )
        rows = list(session.scalars(stmt).all())
        reset_pairs: list[tuple[int, str]] = []
        for row in rows:
            row.status = "failed"
            row.attempts = 0
            row.error_message = None
            row.sent_at = cutoff
            reset_pairs.append((row.game_id, row.channel_name))
        if rows:
            session.flush()
        return reset_pairs

    @staticmethod
    def list_recent(
        session: Session,
        *,
        limit: int = 50,
        channel_name: str | None = None,
        status: str | None = None,
    ) -> list[BroadcastLog]:
        """Return recent broadcast log rows ordered newest-first."""
        stmt = select(BroadcastLog)
        if channel_name:
            stmt = stmt.where(BroadcastLog.channel_name == channel_name)
        if status:
            stmt = stmt.where(BroadcastLog.status == status)
        stmt = stmt.order_by(BroadcastLog.sent_at.desc(), BroadcastLog.id.desc()).limit(limit)
        return list(session.scalars(stmt).all())
