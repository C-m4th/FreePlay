"""CLI runner for executing a live ingestion and expiry pass."""

import argparse
import asyncio
from collections import Counter

from app.core.config import get_settings
from app.core.db import SessionLocal, engine, init_db
from app.core.logging import setup_logging
from app.core.repositories import GameRepository
from app.ingestion.pipeline import IngestionPipeline, IngestionReport


def _print_report(label: str, report: IngestionReport) -> None:
    print(f"\n=== {label} ===")
    for stat in report.sources:
        status_note = f"ERROR: {stat.error}" if stat.error else "OK"
        print(
            f"  - {stat.source}: fetched={stat.fetched}, normalized={stat.normalized}, "
            f"status={status_note}"
        )
    print(
        f"Summary: total_fetched={report.total_fetched}, total_normalized={report.total_normalized}, "
        f"batch_dups_skipped={report.batch_duplicates_skipped}, inserted={report.inserted}, "
        f"updated={report.updated}, unchanged_dups={report.unchanged_duplicates}, "
        f"failed_sources={report.failed_sources}"
    )


async def _run_cli(*, second_pass: bool) -> int:
    settings = get_settings()
    setup_logging(settings)
    init_db(target_engine=engine)
    pipeline = IngestionPipeline(settings)

    with SessionLocal() as session:
        first_report = await pipeline.run(session, actor="cli")
        _print_report("Ingestion Pass 1", first_report)

        if second_pass:
            second_report = await pipeline.run(session, actor="cli")
            _print_report("Ingestion Pass 2 (Idempotency Check)", second_report)

        expired = GameRepository.expire_ended_games(session)
        session.commit()
        print(f"\nExpiry check: expired={len(expired)}")

        active_games, total_active = GameRepository.list_games(
            session, active_only=True, limit=200, offset=0
        )
        store_counts = Counter(game.store for game in active_games)
        print(f"Active games in DB: {total_active} | By store: {dict(store_counts)}")

        print("\nSample active games:")
        for game in active_games[:8]:
            print(
                f"  [{game.id}] ({game.store}) {game.title} | "
                f"source={game.source} | attr={game.source_attribution} | url={game.claim_url}"
            )

    engine.dispose()
    return 1 if len(first_report.failed_sources) == len(first_report.sources) else 0


def main() -> int:
    """Parse CLI arguments and run the live ingestion pipeline."""
    parser = argparse.ArgumentParser(description="Run FreePlay official giveaway ingestion.")
    parser.add_argument(
        "--second-pass",
        action="store_true",
        help="Run a second poll immediately to verify database idempotency.",
    )
    args = parser.parse_args()
    return asyncio.run(_run_cli(second_pass=args.second_pass))


if __name__ == "__main__":
    raise SystemExit(main())
