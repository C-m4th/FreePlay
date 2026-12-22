"""Shared visibility, confirmation, and past-date suspect helpers (Phase 3 & 4)."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.ranking import classify_offer
from app.ingestion.normalizer import (
    extract_gamerpower_slug,
    is_gamerpower_attributed_metadata,
    normalize_title,
    normalize_url,
    parse_published_date,
)
from app.models.audit_log import AuditLog
from app.models.game import Game, utc_now

_RECONCILE_SNAPSHOT_EVENT_TYPE = "reconcile.source_snapshot"
_RECONCILE_RSS_PUBLISHED_EVENT_TYPE = "reconcile.rss_published"
_MERGED_DUPLICATE_EVENT_TYPE = "dedup.duplicate_merged"
_RECONCILE_SOURCES: tuple[str, ...] = ("gamerpower", "cheapshark")

_MONTH_NUMBERS: dict[str, int] = {
    "jan": 1,
    "january": 1,
    "feb": 2,
    "february": 2,
    "mar": 3,
    "march": 3,
    "apr": 4,
    "april": 4,
    "may": 5,
    "jun": 6,
    "june": 6,
    "jul": 7,
    "july": 7,
    "aug": 8,
    "august": 8,
    "sep": 9,
    "sept": 9,
    "september": 9,
    "oct": 10,
    "october": 10,
    "nov": 11,
    "november": 11,
    "dec": 12,
    "december": 12,
}
_MONTH_NAMES_GROUP = "|".join(sorted(_MONTH_NUMBERS, key=len, reverse=True))
_DEADLINE_CUE_PREFIX = (
    r"\b(?:available\s+until|valid\s+until|open\s+until|playtest\s+until|runs?\s+until|"
    r"until|through|thru|ends?(?:\s+(?:on|by))?|ending(?:\s+(?:on|by))?|"
    r"expires?(?:\s+(?:on|by))?|expiring(?:\s+(?:on|by))?)\s+"
    r"(?:the\s+)?"
    r"(?:(?:mon(?:day)?|tue(?:s(?:day)?)?|wed(?:nesday)?|thu(?:rs(?:day)?)?|"
    r"fri(?:day)?|sat(?:urday)?|sun(?:day)?),?\s+)?"
)
_DEADLINE_MONTH_DAY_RE = re.compile(
    rf"{_DEADLINE_CUE_PREFIX}(?P<month>{_MONTH_NAMES_GROUP})\.?\s+"
    rf"(?P<day>\d{{1,2}})(?:st|nd|rd|th)?(?:\s*,?\s*(?P<year>20\d{{2}}))?\b",
    re.IGNORECASE,
)
_DEADLINE_DAY_MONTH_RE = re.compile(
    rf"{_DEADLINE_CUE_PREFIX}(?P<day>\d{{1,2}})(?:st|nd|rd|th)?(?:\s+of)?\s+"
    rf"(?P<month>{_MONTH_NAMES_GROUP})\.?(?:\s*,?\s*(?P<year>20\d{{2}}))?\b",
    re.IGNORECASE,
)
_DEADLINE_ISO_RE = re.compile(
    rf"{_DEADLINE_CUE_PREFIX}(?P<year>20\d{{2}})-(?P<month>\d{{1,2}})-(?P<day>\d{{1,2}})\b",
    re.IGNORECASE,
)
_DEADLINE_SLASH_RE = re.compile(
    rf"{_DEADLINE_CUE_PREFIX}(?P<month>\d{{1,2}})/(?P<day>\d{{1,2}})(?:/(?P<year>20\d{{2}}))?\b",
    re.IGNORECASE,
)


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _resolve_deadline_datetime(
    *,
    year: int | None,
    month: int,
    day: int,
    anchor: datetime,
) -> datetime | None:
    if year is not None:
        try:
            return datetime(year, month, day, 23, 59, 59, tzinfo=UTC)
        except ValueError:
            return None

    candidates: list[datetime] = []
    for cand_year in (anchor.year - 1, anchor.year, anchor.year + 1):
        try:
            candidates.append(datetime(cand_year, month, day, 23, 59, 59, tzinfo=UTC))
        except ValueError:
            continue
    if not candidates:
        return None
    # Pick the closest calendar year to anchor; break exact ties toward the later year.
    return min(candidates, key=lambda cand: (abs((cand - anchor).total_seconds()), -cand.year))


def extract_past_description_deadline(
    description_raw: str | None,
    *,
    now: datetime,
    reference_time: datetime | None = None,
) -> datetime | None:
    """Return the latest parsed deadline from description_raw if it is strictly before now.

    Matches only explicit deadline cues followed by a concrete calendar date
    (e.g. ``"until December 6"``, ``"through Jan 5, 2027"``, ``"ends 2026-12-06"``)
    so bare month names or narrative prose (e.g. ``"March into battle"``) do not trigger.
    """
    text = (description_raw or "").strip()
    if not text:
        return None

    cutoff = _as_utc(now)
    anchor = _as_utc(reference_time) if reference_time is not None else cutoff
    parsed: list[datetime] = []

    for regex in (_DEADLINE_MONTH_DAY_RE, _DEADLINE_DAY_MONTH_RE):
        for match in regex.finditer(text):
            month = _MONTH_NUMBERS.get(match.group("month").lower())
            day = int(match.group("day"))
            year = int(match.group("year")) if match.group("year") else None
            if month is None:
                continue
            dt = _resolve_deadline_datetime(year=year, month=month, day=day, anchor=anchor)
            if dt is not None:
                parsed.append(dt)

    for regex in (_DEADLINE_ISO_RE, _DEADLINE_SLASH_RE):
        for match in regex.finditer(text):
            month = int(match.group("month"))
            day = int(match.group("day"))
            year = int(match.group("year")) if match.group("year") else None
            dt = _resolve_deadline_datetime(year=year, month=month, day=day, anchor=anchor)
            if dt is not None:
                parsed.append(dt)

    if not parsed:
        return None
    latest = max(parsed)
    return latest if latest < cutoff else None


def is_suspect_by_description(
    game: Game,
    *,
    now: datetime,
    api_confirmed: bool,
) -> bool:
    """Return True when an unconfirmed row lacks end_date and carries a past deadline hint."""
    if game.end_date is not None or api_confirmed:
        return False
    return (
        extract_past_description_deadline(
            game.description_raw,
            now=now,
            reference_time=game.first_seen,
        )
        is not None
    )


def _load_merged_duplicate_ids(session: Session) -> frozenset[int]:
    stmt = select(AuditLog.details).where(AuditLog.event_type == _MERGED_DUPLICATE_EVENT_TYPE)
    merged_ids: set[int] = set()
    for details in session.scalars(stmt).all():
        if not isinstance(details, dict):
            continue
        raw_id = details.get("duplicate_id")
        if isinstance(raw_id, int) and not isinstance(raw_id, bool):
            merged_ids.add(raw_id)
        elif isinstance(raw_id, str) and raw_id.strip().isdigit():
            merged_ids.add(int(raw_id.strip()))
    return frozenset(merged_ids)


def _load_rss_published_by_slug(session: Session) -> dict[str, datetime]:
    """Load UTC-normalized RSS published timestamps from the latest reconcile.rss_published row."""
    row = session.scalars(
        select(AuditLog)
        .where(AuditLog.event_type == _RECONCILE_RSS_PUBLISHED_EVENT_TYPE)
        .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
        .limit(1)
    ).first()
    if row is None or not isinstance(row.details, dict):
        return {}
    raw_map = row.details.get("published_by_slug")
    result: dict[str, datetime] = {}
    if isinstance(raw_map, dict):
        for key, val in raw_map.items():
            k = str(key).strip().lower()
            parsed = parse_published_date(val) if isinstance(val, str) else None
            if k and parsed is not None:
                result[k] = parsed
    return result


def _load_snapshot_visibility_metadata(
    session: Session,
) -> tuple[
    frozenset[int],
    dict[str, str],
    dict[str, str],
    dict[str, datetime],
    dict[str, str],
]:
    """Load confirmed game IDs plus GamerPower API types, published times, and slug->ID map."""
    rows = session.scalars(
        select(AuditLog)
        .where(AuditLog.event_type == _RECONCILE_SNAPSHOT_EVENT_TYPE)
        .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
        .limit(100)
    ).all()
    seen_sources: set[str] = set()
    confirmed: set[int] = set()
    gp_types_by_id: dict[str, str] = {}
    gp_types_by_slug: dict[str, str] = {}
    gp_published_by_id: dict[str, datetime] = {}
    gp_slug_to_id: dict[str, str] = {}
    for row in rows:
        details = row.details if isinstance(row.details, dict) else {}
        src = str(details.get("source") or "").strip().lower()
        if src not in _RECONCILE_SOURCES or src in seen_sources:
            continue
        seen_sources.add(src)
        raw_confirmed = details.get("confirmed_game_ids")
        if isinstance(raw_confirmed, list):
            for item in raw_confirmed:
                try:
                    confirmed.add(int(item))
                except (TypeError, ValueError):
                    continue
        if src == "gamerpower":
            raw_by_id = details.get("entry_types_by_id")
            if isinstance(raw_by_id, dict):
                for key, val in raw_by_id.items():
                    k = str(key).strip()
                    v = str(val).strip()
                    if k and v:
                        gp_types_by_id[k] = v
            raw_by_slug = details.get("entry_types_by_slug")
            if isinstance(raw_by_slug, dict):
                for key, val in raw_by_slug.items():
                    k = str(key).strip().lower()
                    v = str(val).strip()
                    if k and v:
                        gp_types_by_slug[k] = v
            raw_pub_by_id = details.get("entry_published_by_id")
            if isinstance(raw_pub_by_id, dict):
                for key, val in raw_pub_by_id.items():
                    k = str(key).strip()
                    parsed_pub = parse_published_date(val) if isinstance(val, str) else None
                    if k and parsed_pub is not None:
                        gp_published_by_id[k] = parsed_pub
            raw_slug_to_id = details.get("slug_to_id")
            if isinstance(raw_slug_to_id, dict):
                for key, val in raw_slug_to_id.items():
                    k = str(key).strip().lower()
                    v = str(val).strip()
                    if k and v:
                        gp_slug_to_id[k] = v
        if len(seen_sources) == len(_RECONCILE_SOURCES):
            break
    return frozenset(confirmed), gp_types_by_id, gp_types_by_slug, gp_published_by_id, gp_slug_to_id


@dataclass(frozen=True)
class VisibilityContext:
    """Shared eligibility evaluator for public lists, /api/games, Q&A, and broadcasts."""

    now: datetime
    confirmed_game_ids: frozenset[int]
    merged_duplicate_ids: frozenset[int]
    api_types_by_id: dict[str, str] = field(default_factory=dict)
    api_types_by_slug: dict[str, str] = field(default_factory=dict)
    api_published_by_id: dict[str, datetime] = field(default_factory=dict)
    slug_to_id: dict[str, str] = field(default_factory=dict)
    rss_published_by_slug: dict[str, datetime] = field(default_factory=dict)
    sibling_api_types_by_norm_title: dict[str, str] = field(default_factory=dict)

    @classmethod
    def load(cls, session: Session, *, now: datetime | None = None) -> VisibilityContext:
        """Load confirmation, API types, published timestamps, and duplicate state once."""
        cutoff = _as_utc(now) if now is not None else utc_now()
        (
            confirmed,
            gp_by_id,
            gp_by_slug,
            gp_pub_by_id,
            gp_slug_to_id,
        ) = _load_snapshot_visibility_metadata(session)
        base_ctx = cls(
            now=cutoff,
            confirmed_game_ids=confirmed,
            merged_duplicate_ids=_load_merged_duplicate_ids(session),
            api_types_by_id=gp_by_id,
            api_types_by_slug=gp_by_slug,
            api_published_by_id=gp_pub_by_id,
            slug_to_id=gp_slug_to_id,
            rss_published_by_slug=_load_rss_published_by_slug(session),
        )
        # Build active sibling API-type map so cross-store rows (e.g. CheapShark Epic)
        # inherit GamerPower's API type even when filtered to a single store.
        sibling_map: dict[str, str] = {}
        active_rows = list(
            session.scalars(
                select(Game).where(Game.status == "active").order_by(Game.id.asc())
            ).all()
        )
        for row in active_rows:
            direct_type = base_ctx._resolve_direct_api_type(row)
            if not direct_type:
                continue
            norm = normalize_title(row.title or "") or (row.normalized_title or "").strip().lower()
            if norm and norm not in sibling_map:
                sibling_map[norm] = direct_type
        return cls(
            now=base_ctx.now,
            confirmed_game_ids=base_ctx.confirmed_game_ids,
            merged_duplicate_ids=base_ctx.merged_duplicate_ids,
            api_types_by_id=base_ctx.api_types_by_id,
            api_types_by_slug=base_ctx.api_types_by_slug,
            api_published_by_id=base_ctx.api_published_by_id,
            slug_to_id=base_ctx.slug_to_id,
            rss_published_by_slug=base_ctx.rss_published_by_slug,
            sibling_api_types_by_norm_title=sibling_map,
        )

    def _is_gp_attributed(self, game: Game) -> bool:
        return game.source == "gamerpower" or (
            game.source == "rss"
            and is_gamerpower_attributed_metadata(
                source=game.source,
                source_attribution=game.source_attribution,
                claim_url=game.claim_url,
            )
        )

    def _resolve_gp_id(self, game: Game) -> str | None:
        sid = (game.source_id or "").strip()
        if sid and (sid in self.api_types_by_id or sid in self.api_published_by_id):
            return sid
        for candidate in (game.claim_url, game.source_id):
            slug = extract_gamerpower_slug(candidate)
            if slug and slug in self.slug_to_id:
                return self.slug_to_id[slug]
        return None

    def _resolve_direct_api_type(self, game: Game) -> str | None:
        if not self._is_gp_attributed(game):
            return None
        resolved_id = self._resolve_gp_id(game)
        if resolved_id and resolved_id in self.api_types_by_id:
            return self.api_types_by_id[resolved_id]
        for candidate in (game.claim_url, game.source_id):
            slug = extract_gamerpower_slug(candidate)
            if slug and slug in self.api_types_by_slug:
                return self.api_types_by_slug[slug]
        return None

    def get_api_type(self, game: Game) -> str | None:
        """Return persisted GamerPower API type (direct match or active sibling by title)."""
        direct = self._resolve_direct_api_type(game)
        if direct is not None:
            return direct
        norm = normalize_title(game.title or "") or (game.normalized_title or "").strip().lower()
        if norm and norm in self.sibling_api_types_by_norm_title:
            return self.sibling_api_types_by_norm_title[norm]
        return None

    def get_listed_time(
        self,
        game: Game,
    ) -> tuple[datetime, Literal["api_published", "rss_pubdate", "first_seen"]]:
        """Return UTC listed time (API published > RSS pubDate > first_seen fallback) and source."""
        if self._is_gp_attributed(game):
            resolved_id = self._resolve_gp_id(game)
            if resolved_id and resolved_id in self.api_published_by_id:
                return _as_utc(self.api_published_by_id[resolved_id]), "api_published"

        if self.rss_published_by_slug:
            for candidate in (game.claim_url, game.source_id):
                slug = extract_gamerpower_slug(candidate)
                if slug and slug in self.rss_published_by_slug:
                    return _as_utc(self.rss_published_by_slug[slug]), "rss_pubdate"
            if game.claim_url:
                try:
                    norm_key = normalize_url(game.claim_url).lower()
                except ValueError:
                    norm_key = ""
                if norm_key and norm_key in self.rss_published_by_slug:
                    return _as_utc(self.rss_published_by_slug[norm_key]), "rss_pubdate"

        fallback = _as_utc(game.first_seen) if game.first_seen is not None else self.now
        return fallback, "first_seen"

    def exclusion_reason(self, game: Game, *, check_end_date: bool = True) -> str | None:
        """Return the exclusion reason string if ineligible, or None when eligible."""
        if game.status != "active":
            return "inactive"
        if game.id in self.merged_duplicate_ids:
            return "merged_duplicate"
        if check_end_date and game.end_date is not None and _as_utc(game.end_date) <= self.now:
            return "expired_end_date"
        api_type = self.get_api_type(game)
        if classify_offer(game, api_type=api_type).category == "non_game":
            return "non_game"
        api_confirmed = game.id in self.confirmed_game_ids
        if game.source == "rss" and not api_confirmed:
            return "unconfirmed_rss"
        if is_suspect_by_description(game, now=self.now, api_confirmed=api_confirmed):
            return "suspect_past_description"
        return None

    def is_visible(self, game: Game, *, check_end_date: bool = True) -> bool:
        """Return True when the giveaway is eligible for public display and Q&A."""
        return self.exclusion_reason(game, check_end_date=check_end_date) is None

    def is_broadcast_eligible(self, game: Game) -> bool:
        """Return True when the giveaway may be broadcast (enforces end_date check too)."""
        return self.is_visible(game, check_end_date=True)

    def filter_games(
        self,
        games: Sequence[Game],
        *,
        check_end_date: bool = True,
    ) -> list[Game]:
        """Return eligible games preserving input ordering."""
        return [game for game in games if self.is_visible(game, check_end_date=check_end_date)]


def filter_public_games(
    session: Session,
    games: Sequence[Game],
    *,
    now: datetime | None = None,
    check_end_date: bool = True,
) -> list[Game]:
    """Filter games using ONE shared VisibilityContext for public lists, API, Q&A, or broadcast."""
    return VisibilityContext.load(session, now=now).filter_games(
        games,
        check_end_date=check_end_date,
    )


def is_game_publicly_visible(
    session: Session,
    game: Game | None,
    *,
    now: datetime | None = None,
    check_end_date: bool = True,
) -> bool:
    """Return True when a single Game row is visible/eligible under shared reconciliation rules."""
    if game is None:
        return False
    return VisibilityContext.load(session, now=now).is_visible(
        game,
        check_end_date=check_end_date,
    )
