"""Offline tests for AdminAlertService thresholds, cooldown, recovery reset, and redaction."""

from sqlalchemy import Engine, select

from app.broadcast import AdminAlertService
from app.channels import ChannelTransientError
from app.core.config import Settings
from app.core.db import create_session_factory
from app.core.logging import REDACTED_PLACEHOLDER
from app.models import AuditLog


class _FakeAdminTelegram:
    def __init__(self, *, error: Exception | None = None, return_none: bool = False) -> None:
        self.messages: list[str] = []
        self.error = error
        self.return_none = return_none

    async def send_admin_text(self, text: str) -> str | None:
        if self.error is not None:
            raise self.error
        if self.return_none:
            return None
        self.messages.append(text)
        return f"admin-msg-{len(self.messages)}"


def _alert_settings(
    test_settings: Settings,
    *,
    enable_telegram: bool = True,
    admin_chat_id: str | None = "999888777",
    threshold: int = 3,
    cooldown: float = 900.0,
) -> Settings:
    return test_settings.model_copy(
        update={
            "enable_telegram": enable_telegram,
            "telegram_bot_token": "123456789:AAFakeAdminAlertBotTokenSecret999",
            "telegram_admin_chat_id": admin_chat_id,
            "admin_alert_failure_threshold": threshold,
            "admin_alert_cooldown_seconds": cooldown,
        }
    )


async def test_admin_alert_threshold_cooldown_and_recovery_reset(
    test_settings: Settings,
    db_engine: Engine,
) -> None:
    """Alert fires at threshold, respects cooldown, and resets consecutive count on recovery."""
    now_clock = [1000.0]
    session_factory = create_session_factory(db_engine)
    fake_tg = _FakeAdminTelegram()
    service = AdminAlertService(
        _alert_settings(test_settings, threshold=3, cooldown=900.0),
        telegram_channel=fake_tg,
        session_factory=session_factory,
        monotonic_clock=lambda: now_clock[0],
    )

    assert await service.record_failure("ingestion:gamerpower", "Timeout 1") is False
    assert await service.record_failure("ingestion:gamerpower", "Timeout 2") is False
    assert service.get_failure_count("ingestion:gamerpower") == 2
    assert fake_tg.messages == []

    # 3rd consecutive failure triggers 1 alert and persists admin.alert_sent audit row.
    assert await service.record_failure("ingestion:gamerpower", "Timeout 3") is True
    assert len(fake_tg.messages) == 1
    assert "ingestion:gamerpower" in fake_tg.messages[0]
    assert "3 consecutive times" in fake_tg.messages[0]

    # 4th failure inside cooldown is suppressed.
    now_clock[0] += 300.0
    assert await service.record_failure("ingestion:gamerpower", "Timeout 4") is False
    assert len(fake_tg.messages) == 1

    # Recovery resets consecutive failure count; two new failures must not alert yet.
    service.record_success("ingestion:gamerpower")
    assert service.get_failure_count("ingestion:gamerpower") == 0
    assert await service.record_failure("ingestion:gamerpower", "New err 1") is False
    assert await service.record_failure("ingestion:gamerpower", "New err 2") is False
    assert len(fake_tg.messages) == 1

    # Advancing past cooldown + hitting threshold again fires a second alert.
    now_clock[0] += 700.0
    assert await service.record_failure("ingestion:gamerpower", "New err 3") is True
    assert len(fake_tg.messages) == 2

    with session_factory() as session:
        audits = list(
            session.scalars(
                select(AuditLog).where(AuditLog.event_type == "admin.alert_sent")
            ).all()
        )
        assert len(audits) == 2


async def test_admin_alert_noop_when_telegram_or_chat_id_unset(
    test_settings: Settings,
    db_engine: Engine,
) -> None:
    """Missing Telegram enablement, admin chat ID, or channel instance cleanly no-ops."""
    session_factory = create_session_factory(db_engine)
    fake_tg = _FakeAdminTelegram()

    cases = [
        (
            _alert_settings(test_settings, enable_telegram=False, threshold=1),
            fake_tg,
        ),
        (
            _alert_settings(test_settings, enable_telegram=True, admin_chat_id="", threshold=1),
            fake_tg,
        ),
        (
            _alert_settings(test_settings, enable_telegram=True, threshold=1),
            None,
        ),
        (
            _alert_settings(test_settings, enable_telegram=True, threshold=1),
            _FakeAdminTelegram(return_none=True),
        ),
    ]

    for cfg, tg in cases:
        svc = AdminAlertService(cfg, telegram_channel=tg, session_factory=session_factory)
        sent = await svc.record_failure("channel:discord", "Gateway down")
        assert sent is False

    assert fake_tg.messages == []
    with session_factory() as session:
        assert session.query(AuditLog).count() == 0


async def test_admin_alert_sanitizes_secrets_and_isolates_delivery_errors(
    test_settings: Settings,
    db_engine: Engine,
) -> None:
    """Secrets are redacted from alerts and audits; Telegram send errors never raise."""
    settings = _alert_settings(test_settings, threshold=1)
    token = settings.telegram_bot_token or ""
    session_factory = create_session_factory(db_engine)

    fake_tg = _FakeAdminTelegram()
    svc = AdminAlertService(settings, telegram_channel=fake_tg, session_factory=session_factory)
    sent = await svc.record_failure(
        "channel:telegram",
        RuntimeError(f"POST https://api.telegram.org/bot{token}/sendMessage 502"),
        actor="scheduler",
    )
    assert sent is True
    assert token not in fake_tg.messages[0]
    assert REDACTED_PLACEHOLDER in fake_tg.messages[0]

    broken_tg = _FakeAdminTelegram(
        error=ChannelTransientError(
            "telegram",
            f"Telegram outage with {token}",
        )
    )
    broken_svc = AdminAlertService(
        settings,
        telegram_channel=broken_tg,
        session_factory=session_factory,
    )
    assert await broken_svc.record_failure("ingestion:cheapshark", "HTTP 503") is False

    with session_factory() as session:
        sent_row = session.scalars(
            select(AuditLog).where(AuditLog.event_type == "admin.alert_sent")
        ).one()
        assert token not in str(sent_row.details)
        failed_row = session.scalars(
            select(AuditLog).where(AuditLog.event_type == "admin.alert_failed")
        ).one()
        assert token not in str(failed_row.details)
        assert REDACTED_PLACEHOLDER in str(failed_row.details)
