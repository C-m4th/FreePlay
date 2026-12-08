r"""Run exactly one AI enrichment + channel broadcast cycle against enabled channels.

Stop Uvicorn before running this script so two Telegram pollers do not collide.

Usage (from backend\, Windows PowerShell):
    .\.venv\Scripts\python.exe ..\scripts\live_broadcast_once.py
    .\.venv\Scripts\python.exe ..\scripts\live_broadcast_once.py --discord
"""

import argparse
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


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Trigger one FreePlay broadcast cycle across enabled channels.",
    )
    parser.add_argument(
        "--discord",
        action="store_true",
        help="Wait for Discord Gateway readiness before dispatching alerts.",
    )
    parser.add_argument(
        "--discord-timeout",
        type=float,
        default=15.0,
        help="Maximum seconds to wait for Discord Gateway connection (default: 15.0).",
    )
    return parser.parse_args()


async def _run(args: argparse.Namespace) -> int:
    _bootstrap_backend()
    from app.ai.client import GeminiClient
    from app.broadcast import AdminAlertService, BroadcastDispatcher
    from app.channels import ChannelManager, DiscordChannel, TelegramChannel
    from app.core.config import get_settings
    from app.core.db import SessionLocal, init_db
    from app.core.logging import setup_logging
    from app.scheduler.jobs import run_broadcast_job

    settings = get_settings()
    setup_logging(settings)
    init_db()

    gemini = GeminiClient(settings)
    tg = TelegramChannel(settings, session_factory=SessionLocal, gemini_client=gemini)
    dc = DiscordChannel(settings, session_factory=SessionLocal, gemini_client=gemini)
    manager = ChannelManager([tg, dc], settings)
    alerts = AdminAlertService(settings, telegram_channel=tg, session_factory=SessionLocal)
    dispatcher = BroadcastDispatcher(manager, SessionLocal, settings, admin_alerts=alerts)

    await manager.start_all()
    try:
        if args.discord:
            if not dc.enabled:
                print("Note: --discord was passed, but ENABLE_DISCORD is false in backend/.env.")
            else:
                deadline = asyncio.get_running_loop().time() + max(0.0, float(args.discord_timeout))
                while asyncio.get_running_loop().time() < deadline:
                    if (await dc.healthcheck()).connected:
                        break
                    await asyncio.sleep(0.5)
                else:
                    print(
                        "Note: Discord Gateway did not report ready before timeout; "
                        "continuing (webhook fallback or transient error will apply)."
                    )

        report = await run_broadcast_job(
            SessionLocal,
            settings,
            dispatcher=dispatcher,
            gemini_client=gemini,
            actor="manual_live_test",
        )
        sweep = report.sweep
        print(
            f"Broadcast complete: enriched={report.enriched_count} "
            f"considered={sweep.games_considered} sent={sweep.sent_count} "
            f"failed={sweep.failed_count} deferred={sweep.deferred_count} "
            f"skipped={sweep.skipped_count}"
        )
        for outcome in sweep.outcomes:
            print(
                f"  game={outcome.game_id} channel={outcome.channel_name} "
                f"status={outcome.status} attempts={outcome.total_attempts}"
            )
    finally:
        await manager.stop_all(order=("telegram", "discord"))

    return 0


def main() -> int:
    return asyncio.run(_run(_parse_args()))


if __name__ == "__main__":
    raise SystemExit(main())
