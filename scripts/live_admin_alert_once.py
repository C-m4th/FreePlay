r"""Verify AdminAlertService sends one Telegram admin alert and suppresses cooldown duplicates.

Usage (from backend\, Windows PowerShell):
    .\.venv\Scripts\python.exe ..\scripts\live_admin_alert_once.py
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
    from app.broadcast import AdminAlertService
    from app.channels import TelegramChannel
    from app.core.config import get_settings
    from app.core.db import SessionLocal, init_db
    from app.core.logging import setup_logging

    settings = get_settings()
    setup_logging(settings)
    init_db()

    admin_chat_id = (settings.telegram_admin_chat_id or "").strip()
    if not settings.enable_telegram or not admin_chat_id:
        print(
            "Admin alert test skipped: set ENABLE_TELEGRAM=true and "
            "TELEGRAM_ADMIN_CHAT_ID in backend/.env first."
        )
        return 1

    # Temporarily lower threshold to 1 in memory so a single simulated error alerts once.
    test_settings = settings.model_copy(update={"admin_alert_failure_threshold": 1})
    tg = TelegramChannel(test_settings, session_factory=SessionLocal)
    await tg.start()
    try:
        service = AdminAlertService(
            test_settings,
            telegram_channel=tg,
            session_factory=SessionLocal,
        )
        first_sent = await service.record_failure(
            "manual:smoke",
            "Simulated single outage (manual live test)",
            actor="manual_live_test",
        )
        second_sent = await service.record_failure(
            "manual:smoke",
            "Simulated repeat failure (should be suppressed by cooldown)",
            actor="manual_live_test",
        )
        service.record_success("manual:smoke")
        print(
            f"Admin alert test complete: first_alert_sent={first_sent} "
            f"second_suppressed_by_cooldown={not second_sent}"
        )
    finally:
        await tg.stop()

    return 0 if first_sent else 1


def main() -> int:
    return asyncio.run(_run())


if __name__ == "__main__":
    raise SystemExit(main())
