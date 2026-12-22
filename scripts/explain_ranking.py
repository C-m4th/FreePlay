r"""Read-only diagnostic CLI showing offer classification and list ranking.

Never mutates the database and never prints tokens, API keys, or webhook URLs.

Usage (from ``backend\``, Windows PowerShell):
    .\.venv\Scripts\python.exe ..\scripts\explain_ranking.py
    .\.venv\Scripts\python.exe ..\scripts\explain_ranking.py --store steam
"""

from __future__ import annotations

import argparse
import sys
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy.orm import Session

SCRIPTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPTS_DIR.parent
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.ai.fallback import resolve_display_store_slug, store_display_name
from app.core.config import Settings, get_settings
from app.core.db import create_db_engine, create_session_factory
from app.core.repositories import GameRepository, RankedGamePage

_DEFAULT_STORES: tuple[str, ...] = ("steam", "epic", "gog")


def _format_utc(value: datetime | None) -> str:
    if value is None:
        return "unknown"
    aware = value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
    return aware.strftime("%Y-%m-%dT%H:%M:%SZ")


def _format_section(
    heading: str,
    page: RankedGamePage,
    *,
    discord_cap: int,
    telegram_cap: int,
) -> list[str]:
    lines: list[str] = [f"\n=== {heading} (total={page.total}) ==="]
    if not page.items:
        lines.append("  (no active giveaways)")
        return lines

    fallback_count = sum(1 for item in page.items if item.listed_time_source == "first_seen")
    disagreed = [item for item in page.items if item.classification.disagreed]
    heuristic_only = [
        item for item in page.items if item.classification.signal_source == "heuristic"
    ]
    dis_suffix = (
        f" (ids: {', '.join(str(item.game.id) for item in disagreed)})"
        if disagreed
        else ""
    )
    cat_summary = ", ".join(f"{cat}={cnt}" for cat, cnt in page.category_counts.items())
    lines.append(f"  Categories: {cat_summary}")
    lines.append(f"  Fallback listed_time (first_seen): {fallback_count}/{len(page.items)}")
    lines.append(f"  Classifier disagreements (API vs heuristic): {len(disagreed)}{dis_suffix}")
    lines.append(f"  heuristic-only rows: {len(heuristic_only)}")
    for item in heuristic_only:
        lines.append(f"    - id={item.game.id}: {item.game.title}")

    for pos, item in enumerate(page.items, start=1):
        rank_num = item.rank_index + 1
        cls = item.classification
        lines.append(
            f"  {pos:2d}. [rank={rank_num} {cls.category} | {cls.short_label}] "
            f"id={item.game.id} | {_format_utc(item.listed_time)} ({item.listed_time_source}) "
            f"| {item.game.title}"
        )
        if pos == discord_cap and len(page.items) > discord_cap:
            lines.append(f"  --- Discord cap ({discord_cap}) ---")
        if pos == telegram_cap and len(page.items) > telegram_cap:
            lines.append(f"  --- Telegram cap ({telegram_cap}) ---")
    return lines


def build_ranking_report(
    session: Session,
    settings: Settings,
    *,
    store: str | None = None,
    now: datetime | None = None,
) -> str:
    """Build a human-readable, secret-free ranking report from a read-only session."""
    discord_cap = settings.discord_list_max_items
    telegram_cap = settings.telegram_list_max_items

    lines: list[str] = [
        "FreePlay Offer Ranking Report (read-only)",
        f"  OFFER_RANK_ORDER: {','.join(settings.offer_rank_order_list)}",
        f"  LIST_SORT_MODE: {settings.list_sort_mode}",
        f"  LIST_ORDER_WITHIN_RANK: {settings.list_order_within_rank}",
        f"  LIST_STORE_TIEBREAK: {','.join(settings.list_store_tiebreak_list)}",
        f"  DISCORD_LIST_MAX_ITEMS: {discord_cap}",
        f"  TELEGRAM_LIST_MAX_ITEMS: {telegram_cap}",
    ]

    if store and store.strip():
        target = store.strip().lower()
        page = GameRepository.list_ranked_games(
            session,
            store=target,
            sort="best",
            limit=500,
            now=now,
            settings=settings,
        )
        lines.extend(
            _format_section(
                f"Store: {store_display_name(target)} ({target})",
                page,
                discord_cap=discord_cap,
                telegram_cap=telegram_cap,
            )
        )
        return "\n".join(lines)

    all_page = GameRepository.list_ranked_games(
        session,
        store=None,
        sort="best",
        limit=500,
        now=now,
        settings=settings,
    )
    lines.extend(
        _format_section(
            "/latest (all stores)",
            all_page,
            discord_cap=discord_cap,
            telegram_cap=telegram_cap,
        )
    )

    stores_seen: list[str] = list(_DEFAULT_STORES)
    for item in all_page.items:
        display_slug = resolve_display_store_slug(item.game.store, item.game.title)
        if display_slug and display_slug not in stores_seen:
            stores_seen.append(display_slug)

    for slug in stores_seen:
        page = GameRepository.list_ranked_games(
            session,
            store=slug,
            sort="best",
            limit=500,
            now=now,
            settings=settings,
        )
        lines.extend(
            _format_section(
                f"Store: {store_display_name(slug)} ({slug})",
                page,
                discord_cap=discord_cap,
                telegram_cap=telegram_cap,
            )
        )

    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Explain FreePlay offer ranking (read-only).")
    parser.add_argument("--store", default=None, help="Optional single store slug (e.g. steam).")
    parser.add_argument("--db-url", default=None, help="Optional SQLAlchemy database URL override.")
    args = parser.parse_args(argv)

    base_settings = get_settings()
    settings = (
        base_settings.model_copy(update={"database_url": args.db_url})
        if args.db_url
        else base_settings
    )
    engine = create_db_engine(settings.database_url)
    session_factory = create_session_factory(engine)
    try:
        with session_factory() as session:
            print(build_ranking_report(session, settings, store=args.store))
    finally:
        engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
