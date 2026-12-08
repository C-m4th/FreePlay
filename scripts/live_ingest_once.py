r"""Run exactly one official giveaway ingestion poll against the local database.

Usage (from backend\, Windows PowerShell):
    .\.venv\Scripts\python.exe ..\scripts\live_ingest_once.py
"""

import asyncio
import os
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"


def _bootstrap_backend() -> None:
    backend_str = str(BACKEND_DIR)
    if backend_str not in sys.path:
        sys.path.insert(0, backend_str)
    os.chdir(BACKEND_DIR)


async def _run() -> int:
    _bootstrap_backend()
    from app.core.config import get_settings
    from app.core.db import SessionLocal, init_db
    from app.core.logging import setup_logging
    from app.scheduler.jobs import run_ingestion_job

    settings = get_settings()
    setup_logging(settings)
    init_db()

    report = await run_ingestion_job(SessionLocal, settings, actor="manual_live_test")
    print(
        f"Ingestion complete: fetched={report.total_fetched} inserted={report.inserted} "
        f"updated={report.updated} unchanged={report.unchanged_duplicates} "
        f"failed_sources={report.failed_sources}"
    )
    return 0


def main() -> int:
    return asyncio.run(_run())


if __name__ == "__main__":
    raise SystemExit(main())
