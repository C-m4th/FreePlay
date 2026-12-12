r"""Inspect or refresh stored AI summaries for specific game IDs (dry-run by default).

Dry-run inspects selected games and reports ungrounded summary date violations plus a
deterministic template preview without calling Gemini or writing to SQLite.
Passing ``--apply`` re-summarizes the selected rows (enforcing the ``end_date``-only
guardrail) and writes one ``ai.resummarize`` ``AuditLog`` entry.

Usage (from ``backend\``, Windows PowerShell):
    .\.venv\Scripts\python.exe ..\scripts\resummarize.py --flagged-dates
    .\.venv\Scripts\python.exe ..\scripts\resummarize.py --ids 18
    .\.venv\Scripts\python.exe ..\scripts\resummarize.py --ids 18 --apply
    .\.venv\Scripts\python.exe ..\scripts\resummarize.py --ids 18 --apply --template-only
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

REPO_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.ai.client import GeminiClient
from app.ai.fallback import build_fallback_summary, format_end_date
from app.ai.summarizer import GameSummarizer, has_ungrounded_summary_date
from app.core.config import Settings, get_settings
from app.core.db import create_db_engine, create_session_factory
from app.core.logging import build_secret_filter
from app.models.audit_log import AuditLog
from app.models.game import Game


@dataclass(frozen=True)
class ResummarizeItemResult:
    """Dry-run or applied outcome for a single game summary."""

    game_id: int
    title: str
    end_date_display: str | None
    date_flagged: bool
    old_summary: str | None
    new_summary: str
    used_fallback: bool
    applied: bool


def parse_game_ids(raw_values: Sequence[str]) -> list[int]:
    """Parse --ids tokens supporting comma-separated and space-separated positive integers."""
    parsed: list[int] = []
    seen: set[int] = set()
    for token in raw_values:
        for part in token.split(","):
            cleaned = part.strip()
            if not cleaned:
                continue
            if not cleaned.isdigit() or int(cleaned) <= 0:
                raise ValueError(f"Invalid game id {cleaned!r}; expected positive integers.")
            gid = int(cleaned)
            if gid not in seen:
                seen.add(gid)
                parsed.append(gid)
    return parsed


def select_flagged_date_ids(session: Session) -> list[int]:
    """Return active game IDs whose stored ai_summary violates has_ungrounded_summary_date."""
    games = list(
        session.scalars(
            select(Game)
            .where(Game.status == "active", Game.ai_summary.is_not(None))
            .order_by(Game.id.asc())
        ).all()
    )
    return [
        game.id
        for game in games
        if has_ungrounded_summary_date(game.ai_summary, game.end_date)
    ]


async def resummarize_games(
    session_factory: sessionmaker[Session],
    settings: Settings,
    *,
    game_ids: Sequence[int],
    apply: bool = False,
    template_only: bool = False,
    gemini_client: GeminiClient | None = None,
) -> list[ResummarizeItemResult]:
    """Inspect or refresh stored summaries for game_ids under a bounded flow."""
    ordered_ids = list(dict.fromkeys(int(gid) for gid in game_ids))
    if not ordered_ids:
        return []

    results: list[ResummarizeItemResult] = []
    if not apply:
        with session_factory() as session:
            rows = list(session.scalars(select(Game).where(Game.id.in_(ordered_ids))).all())
            by_id = {row.id: row for row in rows}
            for gid in ordered_ids:
                game = by_id.get(gid)
                if game is None:
                    continue
                preview = build_fallback_summary(game)
                results.append(
                    ResummarizeItemResult(
                        game_id=game.id,
                        title=game.title,
                        end_date_display=format_end_date(game.end_date),
                        date_flagged=has_ungrounded_summary_date(game.ai_summary, game.end_date),
                        old_summary=game.ai_summary,
                        new_summary=preview.summary,
                        used_fallback=True,
                        applied=False,
                    )
                )
        return results

    client = gemini_client or GeminiClient(settings)
    summarizer = GameSummarizer(settings, client)

    with session_factory() as session:
        rows = list(session.scalars(select(Game).where(Game.id.in_(ordered_ids))).all())
        by_id = {row.id: row for row in rows}
        applied_ids: list[int] = []

        for gid in ordered_ids:
            game = by_id.get(gid)
            if game is None:
                continue
            old_summary = game.ai_summary
            date_flagged = has_ungrounded_summary_date(old_summary, game.end_date)
            if template_only:
                fb = build_fallback_summary(game)
                game.ai_summary = fb.summary
                game.ai_genre_tags = list(fb.genre_tags)
                game.ai_is_fallback = True
                used_fallback = True
                new_summary = fb.summary
            else:
                outcome = await summarizer.enrich_game(session, game, force=True)
                used_fallback = outcome.is_fallback
                new_summary = outcome.summary
            applied_ids.append(game.id)
            results.append(
                ResummarizeItemResult(
                    game_id=game.id,
                    title=game.title,
                    end_date_display=format_end_date(game.end_date),
                    date_flagged=date_flagged,
                    old_summary=old_summary,
                    new_summary=new_summary,
                    used_fallback=used_fallback,
                    applied=True,
                )
            )

        if applied_ids:
            session.add(
                AuditLog(
                    event_type="ai.resummarize",
                    actor="scripts/resummarize.py",
                    message=f"Refreshed {len(applied_ids)} stored game summaries.",
                    details={"game_ids": applied_ids, "template_only": template_only},
                )
            )
            session.commit()

    return results


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Inspect or refresh stored AI summaries enforcing the end_date-only date rule.",
    )
    parser.add_argument(
        "--ids",
        nargs="+",
        default=[],
        help="One or more game IDs (comma or space separated, e.g. --ids 18 or --ids 18,25).",
    )
    parser.add_argument(
        "--flagged-dates",
        action="store_true",
        help="Auto-select active games whose stored ai_summary contains an ungrounded date.",
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=BACKEND_DIR / "freeplay.db",
        help="Path to SQLite database (default: backend/freeplay.db).",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Persist refreshed summaries to SQLite (omit for read-only dry-run).",
    )
    parser.add_argument(
        "--template-only",
        action="store_true",
        help="With --apply, regenerate summaries using deterministic templates without calling Gemini.",
    )
    return parser.parse_args(argv)


def _make_readonly_session_factory(db_path: Path) -> tuple[Any, sessionmaker[Session]]:
    uri = f"sqlite:///file:{db_path.resolve().as_posix()}?mode=ro&uri=true"
    engine = create_engine(uri, future=True)
    return engine, sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    db_path = args.db.resolve()
    if not db_path.exists():
        print(f"Database file not found: {db_path}")
        return 1

    try:
        explicit_ids = parse_game_ids(args.ids)
    except ValueError as exc:
        print(f"ERROR: {exc}")
        return 2

    if not explicit_ids and not args.flagged_dates:
        print("Specify --ids <id...> and/or --flagged-dates.")
        return 2

    settings = get_settings()
    redactor = build_secret_filter(settings)
    redact = redactor.redact_text

    if args.apply:
        url = f"sqlite:///{db_path.as_posix()}"
        engine = create_db_engine(url)
        factory = create_session_factory(engine)
    else:
        engine, factory = _make_readonly_session_factory(db_path)

    try:
        target_ids = list(explicit_ids)
        if args.flagged_dates:
            with factory() as session:
                for gid in select_flagged_date_ids(session):
                    if gid not in target_ids:
                        target_ids.append(gid)

        if not target_ids:
            print("No matching games found.")
            return 0

        items = asyncio.run(
            resummarize_games(
                factory,
                settings,
                game_ids=target_ids,
                apply=bool(args.apply),
                template_only=bool(args.template_only),
            )
        )
    finally:
        engine.dispose()

    if not items:
        print("No rows matched the requested game IDs.")
        return 0

    mode = "APPLIED" if args.apply else "DRY-RUN"
    print(f"[{mode}] Games processed: {len(items)}")
    for item in items:
        print(
            redact(
                f"\n- id={item.game_id} | date_flagged={item.date_flagged} | "
                f"end_date={item.end_date_display or 'None'} | title={item.title!r}"
            )
        )
        print(redact(f"  old_summary: {item.old_summary!r}"))
        label = "new_summary" if item.applied else "template_preview"
        print(redact(f"  {label} (fallback={item.used_fallback}): {item.new_summary!r}"))

    if not args.apply:
        print(
            "\nDry-run only: 0 Gemini calls and 0 database changes were made. "
            "Pass --apply with --ids <id> to refresh."
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
