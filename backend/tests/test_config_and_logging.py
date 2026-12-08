"""Tests for typed configuration loading and secret-redacting logging."""

import logging

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.core.logging import (
    REDACTED_PLACEHOLDER,
    SecretRedactingFilter,
    sanitize_error_message,
    setup_logging,
)


def test_missing_gemini_api_key_runs_in_fallback_mode() -> None:
    """System must boot cleanly and report AI unconfigured unless key and model exist."""
    settings = Settings(gemini_api_key=None, gemini_model=None)
    assert settings.is_ai_configured is False

    whitespace_settings = Settings(gemini_api_key="   ", gemini_model="gemini-3.8-flash")
    assert whitespace_settings.is_ai_configured is False

    missing_model_settings = Settings(gemini_api_key="fake-test-key", gemini_model=None)
    assert missing_model_settings.is_ai_configured is False

    configured_settings = Settings(gemini_api_key="fake-test-key", gemini_model="gemini-3.8-flash")
    assert configured_settings.is_ai_configured is True


def test_cors_and_rss_lists_are_trimmed() -> None:
    """Comma-separated CORS origins and RSS feeds are normalized into clean lists."""
    settings = Settings(
        cors_origins=" http://localhost:5173 , , https://freeplay.example.com ",
        rss_feeds=" https://www.gamerpower.com/rss/pc , ",
    )
    assert settings.cors_origins_list == [
        "http://localhost:5173",
        "https://freeplay.example.com",
    ]
    assert settings.rss_feeds_list == ["https://www.gamerpower.com/rss/pc"]


def test_production_rejects_wildcard_cors() -> None:
    """Production configuration must forbid wildcard '*' CORS origins."""
    with pytest.raises(ValidationError, match="CORS_ORIGINS"):
        Settings(app_env="production", cors_origins="*")


def test_secret_redacting_filter_masks_literals_and_patterns() -> None:
    """Filter scrubs known secret literals, Bearer headers, and key=value pairs."""
    fake_gemini_key = "AIzaSyFakeKeyForTestingOnly123456"
    fake_jwt = "super-secret-jwt-signing-value-999"
    secret_filter = SecretRedactingFilter([fake_gemini_key, fake_jwt])

    record = logging.LogRecord(
        name="freeplay.test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="Calling API with key=%s, auth=%s, token=%s",
        args=(fake_gemini_key, f"Bearer {fake_jwt}", "raw_inline_token_abc"),
        exc_info=None,
    )
    assert secret_filter.filter(record) is True
    rendered = record.getMessage()

    assert fake_gemini_key not in rendered
    assert fake_jwt not in rendered
    assert "raw_inline_token_abc" not in rendered
    assert REDACTED_PLACEHOLDER in rendered


def test_setup_logging_redacts_emitted_log_messages(caplog: pytest.LogCaptureFixture) -> None:
    """Logger configured via setup_logging prevents secret leakage into handlers."""
    secret_key = "secret-gemini-test-value-abcdef"
    settings = Settings(gemini_api_key=secret_key, jwt_secret_key="jwt-secret-value-12345")
    logger = setup_logging(settings)

    with caplog.at_level(logging.INFO, logger="freeplay"):
        logger.info("Debug attempt using %s", secret_key)

    assert secret_key not in caplog.text
    assert REDACTED_PLACEHOLDER in caplog.text


def test_broadcast_and_discord_guild_settings_defaults_and_validation() -> None:
    """Broadcast flood-guard/retry defaults load cleanly and validate DISCORD_GUILD_ID."""
    settings = Settings(_env_file=None, discord_guild_id="   ", discord_channel_id="   ")
    assert settings.discord_guild_id_int is None
    assert settings.discord_channel_id_int is None
    assert settings.broadcast_interval_minutes == 5
    assert settings.broadcast_max_age_hours == 48
    assert settings.broadcast_max_per_sweep == 5
    assert settings.broadcast_send_delay_seconds == 3.0
    assert settings.broadcast_max_retries == 3
    assert settings.broadcast_max_total_attempts == 5
    assert settings.admin_alert_failure_threshold == 3
    assert settings.admin_alert_cooldown_seconds == 900.0

    guild_settings = Settings(
        _env_file=None,
        discord_guild_id="123456789012345678",
        discord_channel_id="987654321098765432",
    )
    assert guild_settings.discord_guild_id_int == 123456789012345678
    assert guild_settings.discord_channel_id_int == 987654321098765432

    with pytest.raises(ValidationError, match="DISCORD_GUILD_ID"):
        Settings(_env_file=None, discord_guild_id="not-a-snowflake")


def test_redaction_and_sanitize_error_scrubs_telegram_discord_and_webhooks() -> None:
    """Telegram bot URLs/tokens, Discord Bot auth, and webhook URLs are always masked."""
    tg_token = "123456789:AAFakeTelegramBotTokenValue987654321"
    dc_token = "MTIzNDU2Nzg5MDEyMzQ1Njc4.FakeDiscord.TokenSecretXYZ123"
    webhook_url = "https://discord.com/api/webhooks/1234567890123/SuperSecretWebhookTokenABC"
    settings = Settings(
        _env_file=None,
        telegram_bot_token=tg_token,
        discord_bot_token=dc_token,
        discord_webhook_url=webhook_url,
    )

    raw_error = (
        f"HTTP error calling https://api.telegram.org/bot{tg_token}/sendMessage\n"
        f"with Bot {dc_token} and webhook {webhook_url}"
    )
    sanitized = sanitize_error_message(RuntimeError(raw_error), settings, max_chars=250)

    assert "\n" not in sanitized
    assert tg_token not in sanitized
    assert dc_token not in sanitized
    assert "SuperSecretWebhookTokenABC" not in sanitized
    assert REDACTED_PLACEHOLDER in sanitized

    # Pattern-based redaction works even without matching literal settings values.
    unconfigured_sanitized = sanitize_error_message(
        "POST https://api.telegram.org/bot998877665:ZZAnotherFakeBotTokenValue12345/getMe "
        "and https://ptb.discord.com/api/v10/webhooks/999/AnotherSecretWebhook",
        max_chars=120,
    )
    assert "ZZAnotherFakeBotTokenValue12345" not in unconfigured_sanitized
    assert "AnotherSecretWebhook" not in unconfigured_sanitized
    assert len(unconfigured_sanitized) <= 120


def test_setup_logging_redacts_third_party_channel_loggers(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Third-party loggers (httpx, telegram, discord, aiohttp) inherit secret redaction."""
    tg_token = "112233445:AAHiddenThirdPartyTokenValue123456"
    webhook_url = "https://discord.com/api/webhooks/555666777/SecretHookToken999"
    settings = Settings(
        _env_file=None,
        telegram_bot_token=tg_token,
        discord_webhook_url=webhook_url,
    )
    setup_logging(settings)

    httpx_logger = logging.getLogger("httpx")
    discord_logger = logging.getLogger("discord")
    assert httpx_logger.level >= logging.WARNING

    with caplog.at_level(logging.WARNING, logger="httpx"):
        httpx_logger.warning("Request failed: https://api.telegram.org/bot%s/sendPhoto", tg_token)
    with caplog.at_level(logging.ERROR, logger="discord"):
        discord_logger.error("Webhook delivery failed for %s", webhook_url)

    assert tg_token not in caplog.text
    assert "SecretHookToken999" not in caplog.text
    assert REDACTED_PLACEHOLDER in caplog.text
