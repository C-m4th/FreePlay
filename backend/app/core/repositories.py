"""Database repository layer for idempotent game upserts, queries, and audits."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.ai.fallback import (
    TITLE_DERIVABLE_STORES,
    has_xbox_title_tag,
    resolve_display_store_name,
    resolve_display_store_slug,
)
from app.core.config import Settings, get_settings
from app.core.display import (
    PORTAL_CATEGORY_TABS,
    PRIMARY_NAMED_STORE_SLUGS,
    PRIMARY_STORE_CHIPS,
    escape_sql_like,
    resolve_effective_store_bucket,
    resolve_summary_display_fields,
)
from app.core.ranking import RankedOffer, rank_offers
from app.core.visibility import VisibilityContext
from app.ingestion.base import NormalizedGame
from app.ingestion.dedup import (
    SOURCE_PRIORITY,
    merge_string_lists,
    stores_are_compatible,
)
from app.ingestion.normalizer import (
    GENERIC_STORES,
    canonicalize_store_filter,
    extract_gamerpower_slug,
    is_gamerpower_attributed_metadata,
    normalize_title,
)
from app.models.ai_call_log import AICallLog
from app.models.audit_log import AuditLog
from app.models.broadcast_log import BroadcastLog
from app.models.game import Game, utc_now
from app.models.subscriber import Subscriber

MERGED_DUPLICATE_EVENT_TYPE = "dedup.duplicate_merged"
MERGED_DUPLICATE_REASON = "duplicate_merged"
RECONCILE_EVENT_PREFIX = "reconcile."
RECONCILE_SNAPSHOT_EVENT_TYPE = "reconcile.source_snapshot"
RECONCILE_RSS_PUBLISHED_EVENT_TYPE = "reconcile.rss_published"
RECONCILE_ABORTED_EVENT_TYPE = "reconcile.aborted"
RECONCILE_SKIPPED_EVENT_TYPE = "reconcile.skipped_anomalous"
EXPIRED_MISSING_EVENT_TYPE = "expired.missing_from_source"
INGEST_SKIPPED_UNCONFIRMED_RSS_EVENT_TYPE = "ingest.skipped_unconfirmed_rss"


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


@dataclass(frozen=True)
class RankedGamePage:
    """Ranked page of publicly visible giveaways with total and hidden category counts."""

    items: list[RankedOffer]
    total: int
    category_counts: dict[str, int]
    hidden_category_counts: dict[str, int]
    visibility: VisibilityContext


class GameRepository:
    """Parameterized SQLAlchemy repository for aggregated game giveaways."""

    @staticmethod
    def get_by_id(session: Session, game_id: int) -> Game | None:
        """Fetch a single Game record by primary key."""
        return session.get(Game, game_id)

    @staticmethod
    def list_merged_duplicate_ids(session: Session) -> set[int]:
        """Return Game IDs marked expired by duplicate repair (so stats can exclude them)."""
        stmt = select(AuditLog.details).where(AuditLog.event_type == MERGED_DUPLICATE_EVENT_TYPE)
        merged_ids: set[int] = set()
        for details in session.scalars(stmt).all():
            if not isinstance(details, dict):
                continue
            raw_id = details.get("duplicate_id")
            if isinstance(raw_id, int) and not isinstance(raw_id, bool):
                merged_ids.add(raw_id)
            elif isinstance(raw_id, str) and raw_id.strip().isdigit():
                merged_ids.add(int(raw_id.strip()))
        return merged_ids

    @classmethod
    def is_merged_duplicate(cls, session: Session, game_id: int) -> bool:
        """Return True when audit_logs records game_id as a merged duplicate."""
        return game_id in cls.list_merged_duplicate_ids(session)

    @staticmethod
    def find_by_dedup_keys(
        session: Session,
        *,
        store: str,
        normalized_title: str,
        claim_url_hash: str,
        claim_url: str | None = None,
        source: str | None = None,
        source_attribution: str | None = None,
    ) -> Game | None:
        """Gather candidate matches across all dedup keys, preferring active canonical rows."""
        candidates_by_id: dict[int, Game] = {}

        # Key 1: exact canonical URL hash.
        if claim_url_hash:
            for row in session.scalars(
                select(Game).where(Game.claim_url_hash == claim_url_hash)
            ).all():
                candidates_by_id[row.id] = row

        # Key 2: shared non-sentinel GamerPower slug (/open/<slug> vs /<slug>).
        incoming_slug = extract_gamerpower_slug(claim_url)
        if incoming_slug:
            slug_rows = session.scalars(
                select(Game).where(Game.claim_url.ilike(f"%gamerpower.com/%{incoming_slug}%"))
            ).all()
            for row in slug_rows:
                if extract_gamerpower_slug(row.claim_url) == incoming_slug:
                    candidates_by_id[row.id] = row

        # Keys 3 & 4: exact canonical title within same store or across compatible/GP stores.
        clean_norm = (normalized_title or "").strip()
        if clean_norm:
            incoming_gp = is_gamerpower_attributed_metadata(
                source=source,
                source_attribution=source_attribution,
                claim_url=claim_url,
            )
            title_rows = session.scalars(
                select(Game).where(
                    or_(
                        Game.normalized_title == clean_norm,
                        Game.normalized_title.like(f"{clean_norm} %"),
                    )
                )
            ).all()
            for row in title_rows:
                row_matches_title = (
                    row.normalized_title == clean_norm
                    or normalize_title(row.title) == clean_norm
                )
                if not row_matches_title:
                    continue
                row_gp = is_gamerpower_attributed_metadata(
                    source=row.source,
                    source_attribution=row.source_attribution,
                    claim_url=row.claim_url,
                )
                if row.store == store or stores_are_compatible(
                    row.store,
                    store,
                    both_gamerpower=(incoming_gp and row_gp),
                ):
                    candidates_by_id[row.id] = row

        if not candidates_by_id:
            return None

        ordered = sorted(
            candidates_by_id.values(),
            key=lambda row: (
                0 if row.status == "active" else 1,
                -SOURCE_PRIORITY.get(row.source, 0),
                row.id,
            ),
        )
        return ordered[0]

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
            claim_url=item.claim_url,
            source=item.source,
            source_attribution=item.source_attribution,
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
                    claim_url=item.claim_url,
                    source=item.source,
                    source_attribution=item.source_attribution,
                )
                if existing is None:
                    raise

        changed = GameRepository._merge_existing_game(session, existing, item, cutoff=cutoff)
        if changed:
            existing.updated_at = cutoff
            session.flush()

        return UpsertResult(game=existing, created=False, updated=changed)

    @staticmethod
    def _merge_existing_game(
        session: Session,
        existing: Game,
        item: NormalizedGame,
        *,
        cutoff: datetime,
    ) -> bool:
        # Never reactivate or mutate rows archived as merged duplicates.
        if existing.status == "expired" and GameRepository.is_merged_duplicate(
            session, existing.id
        ):
            return False

        # Never reactivate or mutate an already-expired giveaway from an RSS entry.
        if existing.status == "expired" and item.source == "rss":
            return False

        changed = False
        incoming_prio = SOURCE_PRIORITY.get(item.source, 0)
        existing_prio = SOURCE_PRIORITY.get(existing.source, 0)
        higher_source = incoming_prio > existing_prio
        same_source = existing.source == item.source

        if item.image_url and (not existing.image_url or higher_source) and existing.image_url != item.image_url:
            existing.image_url = item.image_url
            changed = True

        if item.worth and (not existing.worth or higher_source) and existing.worth != item.worth:
            existing.worth = item.worth
            changed = True

        if item.min_specs and (not existing.min_specs or higher_source) and existing.min_specs != item.min_specs:
            existing.min_specs = item.min_specs
            changed = True

        if item.description_raw and (
            not existing.description_raw
            or (
                (same_source or higher_source)
                and existing.description_raw != item.description_raw
            )
        ):
            existing.description_raw = item.description_raw
            changed = True

        if item.end_date is not None:
            incoming_end = _as_utc(item.end_date)
            existing_end = _as_utc(existing.end_date) if existing.end_date is not None else None
            if existing_end is None or ((same_source or higher_source) and existing_end != incoming_end):
                existing.end_date = incoming_end
                changed = True

        genre_args = (item.genres, existing.genres or []) if higher_source else (existing.genres or [], item.genres)
        merged_genres = merge_string_lists(*genre_args)
        if merged_genres != list(existing.genres or []):
            existing.genres = merged_genres
            changed = True

        platform_args = (
            (item.platforms, existing.platforms or [])
            if higher_source
            else (existing.platforms or [], item.platforms)
        )
        merged_platforms = merge_string_lists(*platform_args)
        if merged_platforms != list(existing.platforms or []):
            existing.platforms = merged_platforms
            changed = True

        if higher_source:
            if existing.source != item.source or existing.source_id != item.source_id:
                existing.source = item.source
                existing.source_id = item.source_id
                changed = True
            if item.source_attribution and existing.source_attribution != item.source_attribution:
                existing.source_attribution = item.source_attribution
                changed = True
            if item.claim_url_hash != existing.claim_url_hash:
                conflict_hash = session.scalars(
                    select(Game.id).where(
                        Game.claim_url_hash == item.claim_url_hash,
                        Game.id != existing.id,
                    )
                ).first()
                if conflict_hash is None:
                    existing.claim_url = item.claim_url
                    existing.claim_url_hash = item.claim_url_hash
                    changed = True
            if existing.store in GENERIC_STORES and item.store not in GENERIC_STORES:
                conflict_store_title = session.scalars(
                    select(Game.id).where(
                        Game.store == item.store,
                        Game.normalized_title == existing.normalized_title,
                        Game.id != existing.id,
                    )
                ).first()
                if conflict_store_title is None:
                    existing.store = item.store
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
    def _matches_search_query(item: RankedOffer, clean_search: str) -> bool:
        """Return True when lowercased ``clean_search`` appears literally in display fields."""
        if not clean_search:
            return True
        row = item.game
        summary_text, _is_fb, _label, _badge = resolve_summary_display_fields(
            title=row.title,
            store=row.store,
            genres=row.genres or [],
            end_date=row.end_date,
            ai_summary=row.ai_summary,
            ai_is_fallback=bool(row.ai_is_fallback),
            offer_category=item.classification.category,
            needs_base_game=item.classification.needs_base_game,
        )
        haystack = " ".join(
            (
                row.title or "",
                resolve_display_store_name(row.store, row.title),
                " ".join(row.genres or []),
                " ".join(row.ai_genre_tags or []),
                item.classification.short_label,
                summary_text,
            )
        ).lower()
        return clean_search in haystack

    @staticmethod
    def _matches_store_filter(
        row: Game,
        canonical_store: str | None,
        *,
        allow_other_store_bucket: bool,
    ) -> bool:
        if not canonical_store:
            return True
        if allow_other_store_bucket and canonical_store == "other":
            return resolve_effective_store_bucket(row.store, row.title) not in PRIMARY_NAMED_STORE_SLUGS
        if canonical_store == "microsoft":
            return row.store == "microsoft" or (
                row.store in GENERIC_STORES and has_xbox_title_tag(row.title)
            )
        if canonical_store in TITLE_DERIVABLE_STORES:
            return (
                row.store == canonical_store
                or resolve_display_store_slug(row.store, row.title) == canonical_store
            )
        return row.store == canonical_store

    @staticmethod
    def get_game_facets(
        session: Session,
        *,
        store: str | None = None,
        categories: Sequence[str] | None = None,
        search: str | None = None,
        now: datetime | None = None,
        settings: Settings | None = None,
    ) -> dict[str, Any]:
        """Compute portal category-tab and store-chip facet counts via shared visibility rules."""
        eff_settings = settings if settings is not None else get_settings()
        visibility = VisibilityContext.load(session, now=now)
        all_active = list(session.scalars(select(Game).where(Game.status == "active")).all())
        visible = visibility.filter_games(all_active)

        api_types: dict[int, str | None] = {}
        listed_times: dict[int, datetime] = {}
        listed_time_sources: dict[int, str] = {}
        for row in visible:
            api_types[row.id] = visibility.get_api_type(row)
            listed_dt, listed_src = visibility.get_listed_time(row)
            listed_times[row.id] = listed_dt
            listed_time_sources[row.id] = listed_src

        ranked = rank_offers(
            visible,
            now=visibility.now,
            mode=eff_settings.list_sort_mode,
            order_within_rank=eff_settings.list_order_within_rank,
            store_tiebreak=eff_settings.list_store_tiebreak_list,
            rank_order=eff_settings.offer_rank_order_list,
            api_types=api_types,
            listed_times=listed_times,
            listed_time_sources=listed_time_sources,
            exclude_non_games=True,
            log_unclassified=False,
        )

        clean_search = (search or "").strip().lower()
        if clean_search:
            ranked = [
                item
                for item in ranked
                if GameRepository._matches_search_query(item, clean_search)
            ]

        canonical_store: str | None = None
        if store is not None and store.strip():
            canonical_store = canonicalize_store_filter(store)
        target_cats = {c.strip().lower() for c in (categories or ()) if c and c.strip()}

        store_filtered = [
            item
            for item in ranked
            if GameRepository._matches_store_filter(
                item.game,
                canonical_store,
                allow_other_store_bucket=True,
            )
        ]
        category_counts: dict[str, int] = {}
        for tab in PORTAL_CATEGORY_TABS:
            tab_id = str(tab["id"])
            tab_cats = set(tab["categories"])  # type: ignore[arg-type]
            if not tab_cats:
                category_counts[tab_id] = len(store_filtered)
            else:
                category_counts[tab_id] = sum(
                    1 for item in store_filtered if item.classification.category in tab_cats
                )

        cat_filtered = (
            [item for item in ranked if item.classification.category in target_cats]
            if target_cats
            else ranked
        )
        store_counts: dict[str, int] = {"all": len(cat_filtered)}
        for slug, _label in PRIMARY_STORE_CHIPS:
            store_counts[slug] = sum(
                1
                for item in cat_filtered
                if GameRepository._matches_store_filter(
                    item.game,
                    slug,
                    allow_other_store_bucket=True,
                )
            )

        exact_total = sum(
            1
            for item in store_filtered
            if (not target_cats or item.classification.category in target_cats)
        )
        return {
            "total": exact_total,
            "categories": category_counts,
            "stores": store_counts,
        }

    @staticmethod
    def list_ranked_games(
        session: Session,
        *,
        store: str | None = None,
        category: str | None = None,
        categories: Sequence[str] | None = None,
        search: str | None = None,
        allow_other_store_bucket: bool = False,
        sort: str = "best",
        limit: int = 50,
        offset: int = 0,
        now: datetime | None = None,
        settings: Settings | None = None,
    ) -> RankedGamePage:
        """Return publicly visible games ranked by OFFER_RANK_ORDER, listed_time, and tie-breakers."""
        eff_settings = settings if settings is not None else get_settings()
        visibility = VisibilityContext.load(session, now=now)

        conditions = [Game.status == "active"]
        canonical_store: str | None = None
        if store is not None and store.strip():
            canonical_store = canonicalize_store_filter(store)

        if allow_other_store_bucket and canonical_store == "other":
            candidates = list(session.scalars(select(Game).where(*conditions)).all())
            visible = [
                row
                for row in candidates
                if resolve_effective_store_bucket(row.store, row.title)
                not in PRIMARY_NAMED_STORE_SLUGS
                and visibility.is_visible(row)
            ]
        elif canonical_store == "microsoft":
            conditions.append(
                or_(
                    Game.store == "microsoft",
                    Game.store.in_(tuple(GENERIC_STORES)),
                )
            )
            candidates = list(session.scalars(select(Game).where(*conditions)).all())
            visible = [
                row
                for row in candidates
                if (
                    row.store == "microsoft"
                    or (row.store in GENERIC_STORES and has_xbox_title_tag(row.title))
                )
                and visibility.is_visible(row)
            ]
        elif canonical_store and canonical_store in TITLE_DERIVABLE_STORES:
            conditions.append(
                or_(
                    Game.store == canonical_store,
                    Game.store.in_(tuple(GENERIC_STORES)),
                )
            )
            candidates = list(session.scalars(select(Game).where(*conditions)).all())
            visible = [
                row
                for row in candidates
                if (
                    row.store == canonical_store
                    or resolve_display_store_slug(row.store, row.title) == canonical_store
                )
                and visibility.is_visible(row)
            ]
        else:
            if canonical_store:
                conditions.append(Game.store == canonical_store)
            candidates = list(session.scalars(select(Game).where(*conditions)).all())
            visible = visibility.filter_games(candidates)

        api_types: dict[int, str | None] = {}
        listed_times: dict[int, datetime] = {}
        listed_time_sources: dict[int, str] = {}
        for row in visible:
            api_types[row.id] = visibility.get_api_type(row)
            listed_dt, listed_src = visibility.get_listed_time(row)
            listed_times[row.id] = listed_dt
            listed_time_sources[row.id] = listed_src

        sort_norm = (sort or "best").strip().lower()
        if sort_norm == "best":
            eff_mode = eff_settings.list_sort_mode
            eff_within = eff_settings.list_order_within_rank
        elif sort_norm == "newest":
            eff_mode = "pure_newest"
            eff_within = "time"
        elif sort_norm == "ending":
            eff_mode = "ending"
            eff_within = "time"
        else:
            raise ValueError(f"Unsupported sort '{sort}'. Allowed: best, newest, ending.")

        ranked = rank_offers(
            visible,
            now=visibility.now,
            mode=eff_mode,
            order_within_rank=eff_within,
            store_tiebreak=eff_settings.list_store_tiebreak_list,
            rank_order=eff_settings.offer_rank_order_list,
            api_types=api_types,
            listed_times=listed_times,
            listed_time_sources=listed_time_sources,
            exclude_non_games=True,
        )

        target_cats: set[str] = set()
        if category is not None and category.strip():
            target_cats.add(category.strip().lower())
        if categories:
            target_cats.update(c.strip().lower() for c in categories if c and c.strip())
        if target_cats:
            ranked = [item for item in ranked if item.classification.category in target_cats]

        clean_search = (search or "").strip().lower()
        if clean_search:
            ranked = [
                item
                for item in ranked
                if GameRepository._matches_search_query(item, clean_search)
            ]

        category_counts: dict[str, int] = {}
        for item in ranked:
            cat = item.classification.category
            category_counts[cat] = category_counts.get(cat, 0) + 1

        page_items = ranked[offset : offset + limit]
        hidden_counts: dict[str, int] = {}
        for item in ranked[offset + limit :]:
            cat = item.classification.category
            hidden_counts[cat] = hidden_counts.get(cat, 0) + 1

        return RankedGamePage(
            items=page_items,
            total=len(ranked),
            category_counts=category_counts,
            hidden_category_counts=hidden_counts,
            visibility=visibility,
        )

    @staticmethod
    def list_games(
        session: Session,
        *,
        store: str | None = None,
        active_only: bool = True,
        search: str | None = None,
        limit: int = 50,
        offset: int = 0,
        now: datetime | None = None,
        settings: Settings | None = None,
    ) -> tuple[list[Game], int]:
        """List games filtered by store (ranked and visibility-checked when active_only=True)."""
        if active_only:
            page = GameRepository.list_ranked_games(
                session,
                store=store,
                search=search,
                sort="best",
                limit=limit,
                offset=offset,
                now=now,
                settings=settings,
            )
            return [item.game for item in page.items], page.total

        conditions = []
        clean_search = (search or "").strip()
        if clean_search:
            escaped_pattern = f"%{escape_sql_like(clean_search)}%"
            conditions.append(
                or_(
                    Game.title.ilike(escaped_pattern, escape="\\"),
                    Game.store.ilike(escaped_pattern, escape="\\"),
                    Game.description_raw.ilike(escaped_pattern, escape="\\"),
                )
            )
        canonical_store: str | None = None
        if store is not None and store.strip():
            canonical_store = canonicalize_store_filter(store)

        if canonical_store == "microsoft":
            conditions.append(
                or_(
                    Game.store == "microsoft",
                    Game.store.in_(tuple(GENERIC_STORES)),
                )
            )
            candidates = list(
                session.scalars(
                    select(Game)
                    .where(*conditions)
                    .order_by(Game.first_seen.desc(), Game.id.desc())
                ).all()
            )
            matched = [
                row
                for row in candidates
                if row.store == "microsoft"
                or (row.store in GENERIC_STORES and has_xbox_title_tag(row.title))
            ]
            return matched[offset : offset + limit], len(matched)

        if canonical_store and canonical_store in TITLE_DERIVABLE_STORES:
            conditions.append(
                or_(
                    Game.store == canonical_store,
                    Game.store.in_(tuple(GENERIC_STORES)),
                )
            )
            candidates = list(
                session.scalars(
                    select(Game)
                    .where(*conditions)
                    .order_by(Game.first_seen.desc(), Game.id.desc())
                ).all()
            )
            matched = [
                row
                for row in candidates
                if (
                    row.store == canonical_store
                    or resolve_display_store_slug(row.store, row.title) == canonical_store
                )
            ]
            return matched[offset : offset + limit], len(matched)

        if canonical_store:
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
    def list_all_active(
        session: Session,
        *,
        limit: int = 200,
        now: datetime | None = None,
        settings: Settings | None = None,
    ) -> list[Game]:
        """Return publicly visible active games ordered by offer rank (for AI catalog indexing)."""
        page = GameRepository.list_ranked_games(
            session,
            sort="best",
            limit=limit,
            offset=0,
            now=now,
            settings=settings,
        )
        return [item.game for item in page.items]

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

    @staticmethod
    def get_latest_timestamp(
        session: Session,
        *,
        task_type: str | None = None,
    ) -> datetime | None:
        """Return the UTC timestamp of the newest AI call log row, or None."""
        stmt = select(func.max(AICallLog.created_at))
        if task_type:
            stmt = stmt.where(AICallLog.task_type == task_type)
        ts = session.scalar(stmt)
        return _as_utc(ts) if ts is not None else None


class AuditLogRepository:
    """Repository for writing and querying system audit events."""

    @staticmethod
    def is_reconcile_event(event_type: str | None) -> bool:
        """Return True for internal source-reconciliation audit rows."""
        return bool(event_type and event_type.startswith(RECONCILE_EVENT_PREFIX))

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
        exclude_reconcile: bool = False,
    ) -> list[AuditLog]:
        """Return recent audit log rows ordered newest-first."""
        stmt = select(AuditLog)
        if event_type:
            stmt = stmt.where(AuditLog.event_type == event_type)
        if exclude_reconcile:
            stmt = stmt.where(~AuditLog.event_type.startswith(RECONCILE_EVENT_PREFIX))
        stmt = stmt.order_by(AuditLog.created_at.desc(), AuditLog.id.desc()).limit(limit)
        return list(session.scalars(stmt).all())

    @classmethod
    def list_operational(
        cls,
        session: Session,
        *,
        limit: int = 50,
        event_type: str | None = None,
    ) -> list[AuditLog]:
        """Return recent operational audit rows excluding internal 'reconcile.*' entries."""
        return cls.list_recent(
            session,
            limit=limit,
            event_type=event_type,
            exclude_reconcile=True,
        )

    @staticmethod
    def list_admin_activity(
        session: Session,
        *,
        limit: int = 50,
    ) -> list[AuditLog]:
        """Return admin-facing activity rows excluding reconcile, dedup, cleanup, and skip noise."""
        stmt = (
            select(AuditLog)
            .where(
                ~AuditLog.event_type.startswith(RECONCILE_EVENT_PREFIX),
                ~AuditLog.event_type.startswith("dedup."),
                ~AuditLog.event_type.startswith("cleanup."),
                ~AuditLog.event_type.startswith("ingest.skipped"),
            )
            .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
            .limit(limit)
        )
        return list(session.scalars(stmt).all())

    @staticmethod
    def get_latest_timestamp(session: Session, event_type: str) -> datetime | None:
        """Return the UTC timestamp of the latest audit row for ``event_type``, or None."""
        stmt = (
            select(AuditLog.created_at)
            .where(AuditLog.event_type == event_type)
            .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
            .limit(1)
        )
        ts = session.scalar(stmt)
        return _as_utc(ts) if ts is not None else None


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
        include_abandoned: bool = False,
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

        blocked_statuses = ("sent",) if include_abandoned else tuple(cls.TERMINAL_STATUSES)
        terminal_count_subq = (
            select(func.count(BroadcastLog.id))
            .where(
                BroadcastLog.game_id == Game.id,
                BroadcastLog.channel_name.in_(unique_channels),
                BroadcastLog.status.in_(blocked_statuses),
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
        candidates = list(session.scalars(stmt).all())
        eligible = VisibilityContext.load(session, now=cutoff).filter_games(
            candidates,
            check_end_date=True,
        )
        return eligible[:limit] if limit is not None else eligible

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

    @staticmethod
    def get_latest_timestamp(session: Session) -> datetime | None:
        """Return the UTC timestamp of the newest BroadcastLog row, or None."""
        ts = session.scalar(select(func.max(BroadcastLog.sent_at)))
        return _as_utc(ts) if ts is not None else None

    @staticmethod
    def count_by_status(session: Session) -> dict[str, int]:
        """Return broadcast delivery counts grouped by status."""
        totals: dict[str, int] = {"sent": 0, "failed": 0, "abandoned": 0}
        stmt = select(BroadcastLog.status, func.count(BroadcastLog.id)).group_by(
            BroadcastLog.status
        )
        for status_val, count_val in session.execute(stmt).all():
            totals[str(status_val)] = int(count_val or 0)
        return totals

    @staticmethod
    def list_recent_with_games(
        session: Session,
        *,
        limit: int = 25,
        offset: int = 0,
        channel_name: str | None = None,
        status: str | None = None,
    ) -> tuple[list[tuple[BroadcastLog, Game | None]], int]:
        """Return paginated broadcast logs joined with Game rows plus total matching count."""
        conditions = []
        if channel_name and channel_name.strip():
            conditions.append(BroadcastLog.channel_name == channel_name.strip().lower())
        if status and status.strip():
            conditions.append(BroadcastLog.status == status.strip().lower())

        count_stmt = select(func.count()).select_from(BroadcastLog)
        items_stmt = select(BroadcastLog, Game).outerjoin(Game, BroadcastLog.game_id == Game.id)
        if conditions:
            count_stmt = count_stmt.where(*conditions)
            items_stmt = items_stmt.where(*conditions)

        total = int(session.scalar(count_stmt) or 0)
        items_stmt = (
            items_stmt.order_by(BroadcastLog.sent_at.desc(), BroadcastLog.id.desc())
            .offset(offset)
            .limit(limit)
        )
        rows = [(log_row, game_row) for log_row, game_row in session.execute(items_stmt).all()]
        return rows, total
