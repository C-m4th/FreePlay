"""Shared visibility, confirmation, and past-date suspect helpers (Phase 3 & 4)."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.audit_log import AuditLog
from app.models.game import Game, utc_now

_RECONCILE_SNAPSHOT_EVENT_TYPE = "reconcile.source_snapshot"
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


def _load_confirmed_game_ids(session: Session) -> frozenset[int]:
    rows = session.scalars(
        select(AuditLog)
        .where(AuditLog.event_type == _RECONCILE_SNAPSHOT_EVENT_TYPE)
        .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
        .limit(100)
    ).all()
    seen_sources: set[str] = set()
    confirmed: set[int] = set()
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
        if len(seen_sources) == len(_RECONCILE_SOURCES):
            break
    return frozenset(confirmed)


@dataclass(frozen=True)
class VisibilityContext:
    """Shared eligibility evaluator for public lists, /api/games, Q&A, and broadcasts."""

    now: datetime
    confirmed_game_ids: frozenset[int]
    merged_duplicate_ids: frozenset[int]

    @classmethod
    def load(cls, session: Session, *, now: datetime | None = None) -> VisibilityContext:
        """Load reconciliation confirmation & duplicate-exclusion state once for a query."""
        cutoff = _as_utc(now) if now is not None else utc_now()
        return cls(
            now=cutoff,
            confirmed_game_ids=_load_confirmed_game_ids(session),
            merged_duplicate_ids=_load_merged_duplicate_ids(session),
        )

    def exclusion_reason(self, game: Game, *, check_end_date: bool = False) -> str | None:
        """Return the exclusion reason string if ineligible, or None when eligible."""
        if game.status != "active":
            return "inactive"
        if game.id in self.merged_duplicate_ids:
            return "merged_duplicate"
        if check_end_date and game.end_date is not None and _as_utc(game.end_date) <= self.now:
            return "expired_end_date"
        api_confirmed = game.id in self.confirmed_game_ids
        if game.source == "rss" and not api_confirmed:
            return "unconfirmed_rss"
        if is_suspect_by_description(game, now=self.now, api_confirmed=api_confirmed):
            return "suspect_past_description"
        return None

    def is_visible(self, game: Game, *, check_end_date: bool = False) -> bool:
        """Return True when the giveaway is eligible for public display and Q&A."""
        return self.exclusion_reason(game, check_end_date=check_end_date) is None

    def is_broadcast_eligible(self, game: Game) -> bool:
        """Return True when the giveaway may be broadcast (enforces end_date check too)."""
        return self.is_visible(game, check_end_date=True)

    def filter_games(
        self,
        games: Sequence[Game],
        *,
        check_end_date: bool = False,
    ) -> list[Game]:
        """Return eligible games preserving input ordering."""
        return [game for game in games if self.is_visible(game, check_end_date=check_end_date)]


def filter_public_games(
    session: Session,
    games: Sequence[Game],
    *,
    now: datetime | None = None,
    check_end_date: bool = False,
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
    check_end_date: bool = False,
) -> bool:
    """Return True when a single Game row is visible/eligible under shared reconciliation rules."""
    if game is None:
        return False
    return VisibilityContext.load(session, now=now).is_visible(
        game,
        check_end_date=check_end_date,
    )
