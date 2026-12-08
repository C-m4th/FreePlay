"""Tests for Channel ABC, typed errors, and ChannelManager lifecycle/health isolation."""

import pytest

from app.channels import (
    Channel,
    ChannelHealth,
    ChannelManager,
    ChannelPermanentError,
    ChannelRateLimitError,
    ChannelTransientError,
    SendResult,
)
from app.core.config import Settings
from app.models.game import Game


class _FakeChannel(Channel):
    def __init__(
        self,
        channel_name: str,
        *,
        is_enabled: bool = True,
        fail_start: Exception | None = None,
        fail_stop: Exception | None = None,
        fail_health: Exception | None = None,
    ) -> None:
        self._name = channel_name
        self._enabled = is_enabled
        self._fail_start = fail_start
        self._fail_stop = fail_stop
        self._fail_health = fail_health
        self.started = False
        self.stopped = False
        self.health_checked = False

    @property
    def name(self) -> str:
        return self._name

    @property
    def enabled(self) -> bool:
        return self._enabled

    async def start(self) -> None:
        if self._fail_start is not None:
            raise self._fail_start
        self.started = True

    async def stop(self) -> None:
        if self._fail_stop is not None:
            raise self._fail_stop
        self.stopped = True

    async def send_alert(self, game: Game) -> SendResult:
        return SendResult(channel_name=self._name, external_message_id=str(game.id))

    async def healthcheck(self) -> ChannelHealth:
        self.health_checked = True
        if self._fail_health is not None:
            raise self._fail_health
        return ChannelHealth(
            name=self._name,
            enabled=self._enabled,
            status="ok" if self._enabled else "disabled",
            connected=self._enabled,
            mode="bot" if self._enabled else "disabled",
        )


def test_channel_abc_cannot_be_instantiated_directly() -> None:
    """Channel ABC enforces implementation of abstract properties and methods."""
    with pytest.raises(TypeError):
        Channel()  # type: ignore[abstract]


def test_typed_channel_errors_expose_retry_metadata() -> None:
    """Typed channel exceptions carry retryable and retry_after semantics."""
    rate_err = ChannelRateLimitError("telegram", "Flood limit", retry_after=12.5)
    assert rate_err.retryable is True
    assert rate_err.retry_after == 12.5
    assert rate_err.channel_name == "telegram"

    neg_rate_err = ChannelRateLimitError("discord", "Rate limit", retry_after=-3)
    assert neg_rate_err.retry_after == 0.0

    transient_err = ChannelTransientError("discord", "Upstream timeout")
    assert transient_err.retryable is True
    assert transient_err.retry_after is None

    permanent_err = ChannelPermanentError("telegram", "Forbidden")
    assert permanent_err.retryable is False
    assert permanent_err.retry_after is None


def test_channel_manager_rejects_duplicate_names(test_settings: Settings) -> None:
    """Registering two channels with the same canonical name fails fast."""
    ch1 = _FakeChannel("telegram")
    ch2 = _FakeChannel("telegram")
    with pytest.raises(ValueError, match="Duplicate channel"):
        ChannelManager([ch1, ch2], test_settings)


async def test_channel_manager_skips_disabled_and_isolates_failures(
    test_settings: Settings,
) -> None:
    """Disabled channels are skipped cleanly and failing channels never block healthy ones."""
    secret_token = "123456789:AAFakeChannelManagerSecretToken999"
    settings = test_settings.model_copy(update={"telegram_bot_token": secret_token})

    disabled_tg = _FakeChannel("telegram", is_enabled=False)
    broken_dc = _FakeChannel(
        "discord",
        is_enabled=True,
        fail_start=RuntimeError(f"Connection failed with {secret_token}"),
        fail_stop=RuntimeError("Stop failure"),
        fail_health=RuntimeError(f"Probe failed using {secret_token}"),
    )
    healthy_extra = _FakeChannel("mock_ok", is_enabled=True)

    manager = ChannelManager([disabled_tg, broken_dc, healthy_extra], settings)
    assert [c.name for c in manager.enabled_channels] == ["discord", "mock_ok"]
    assert manager.get("telegram") is disabled_tg
    assert manager.get("unknown") is None

    await manager.start_all()
    assert disabled_tg.started is False
    assert healthy_extra.started is True

    report = await manager.health_report()
    by_name = {item.name: item for item in report}

    assert by_name["telegram"].enabled is False
    assert by_name["telegram"].status == "disabled"
    assert by_name["telegram"].connected is False
    assert disabled_tg.health_checked is False

    assert by_name["discord"].enabled is True
    assert by_name["discord"].status == "degraded"
    assert by_name["discord"].connected is False
    assert by_name["discord"].last_error is not None
    assert secret_token not in by_name["discord"].last_error

    assert by_name["mock_ok"].status == "ok"
    assert by_name["mock_ok"].connected is True

    public_summary = await manager.public_health_summary()
    assert public_summary == {
        "telegram": "disabled",
        "discord": "degraded",
        "mock_ok": "ok",
    }

    await manager.stop_all()
    assert disabled_tg.stopped is False
    assert healthy_extra.stopped is True
