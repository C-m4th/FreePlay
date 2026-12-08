"""Structured application logging with automatic secret redaction."""

import logging
import re
import time
from collections.abc import Iterable

from app.core.config import Settings

REDACTED_PLACEHOLDER = "[REDACTED]"
_BEARER_PATTERN = re.compile(r"Bearer\s+[A-Za-z0-9\-._~+/]+=*", re.IGNORECASE)
_KV_SECRET_PATTERN = re.compile(
    r"(api[_-]?key|token|secret|password)(\s*[:=]\s*)([^\s,&\"']+)",
    re.IGNORECASE,
)
_TELEGRAM_BOT_URL_PATTERN = re.compile(
    r"(bot)(\d+:[A-Za-z0-9_-]{10,})",
    re.IGNORECASE,
)
_TELEGRAM_TOKEN_PATTERN = re.compile(r"\b\d{6,12}:[A-Za-z0-9_-]{20,}\b")
_DISCORD_WEBHOOK_URL_PATTERN = re.compile(
    r"https?://(?:(?:ptb|canary)\.)?discord(?:app)?\.com/api(?:/v\d+)?/webhooks/\d+/[^\s\"'<>]+",
    re.IGNORECASE,
)
_DISCORD_BOT_AUTH_PATTERN = re.compile(r"\bBot\s+[A-Za-z0-9._\-]{20,}")
_THIRD_PARTY_LOGGERS = ("httpx", "httpcore", "telegram", "discord", "aiohttp")


class SecretRedactingFilter(logging.Filter):
    """Scrub known secret values and credential patterns from log records."""

    def __init__(self, secrets_to_mask: Iterable[str | None] = ()) -> None:
        super().__init__()
        cleaned = {
            value.strip()
            for value in secrets_to_mask
            if isinstance(value, str) and len(value.strip()) >= 6
        }
        # Mask longest secrets first so shorter substrings do not leave fragments behind.
        self._secrets = sorted(cleaned, key=len, reverse=True)

    def redact_text(self, text: str) -> str:
        """Replace known secret literals and credential patterns with [REDACTED]."""
        sanitized = text
        for secret in self._secrets:
            sanitized = sanitized.replace(secret, REDACTED_PLACEHOLDER)
        sanitized = _DISCORD_WEBHOOK_URL_PATTERN.sub(
            f"https://discord.com/api/webhooks/{REDACTED_PLACEHOLDER}",
            sanitized,
        )
        sanitized = _TELEGRAM_BOT_URL_PATTERN.sub(rf"\1{REDACTED_PLACEHOLDER}", sanitized)
        sanitized = _TELEGRAM_TOKEN_PATTERN.sub(REDACTED_PLACEHOLDER, sanitized)
        sanitized = _DISCORD_BOT_AUTH_PATTERN.sub(f"Bot {REDACTED_PLACEHOLDER}", sanitized)
        sanitized = _BEARER_PATTERN.sub(f"Bearer {REDACTED_PLACEHOLDER}", sanitized)
        sanitized = _KV_SECRET_PATTERN.sub(rf"\1\2{REDACTED_PLACEHOLDER}", sanitized)
        return sanitized

    def filter(self, record: logging.LogRecord) -> bool:
        """Resolve formatted message arguments and scrub secrets before emission."""
        full_message = record.getMessage()
        record.msg = self.redact_text(full_message)
        record.args = ()
        if record.exc_info and not record.exc_text:
            record.exc_text = logging.Formatter().formatException(record.exc_info)
        if record.exc_text:
            record.exc_text = self.redact_text(record.exc_text)
        return True


def build_secret_filter(settings: Settings | None = None) -> SecretRedactingFilter:
    """Build a SecretRedactingFilter loaded with all configured secrets."""
    if settings is None:
        return SecretRedactingFilter()
    return SecretRedactingFilter(
        secrets_to_mask=[
            settings.jwt_secret_key,
            settings.admin_password_hash,
            settings.gemini_api_key,
            settings.telegram_bot_token,
            settings.discord_bot_token,
            settings.discord_webhook_url,
        ]
    )


def sanitize_error_message(
    error: BaseException | str,
    settings: Settings | None = None,
    *,
    max_chars: int = 250,
) -> str:
    """Return a single-line, secret-redacted, length-bounded error string."""
    raw = str(error) if isinstance(error, BaseException) else error
    raw_text = (raw or "").strip()
    if not raw_text and isinstance(error, BaseException):
        raw_text = type(error).__name__
    single_line = re.sub(r"\s+", " ", raw_text).strip()
    redacted = build_secret_filter(settings).redact_text(single_line)
    if len(redacted) > max_chars:
        if max_chars <= 3:
            return redacted[:max_chars]
        return redacted[: max_chars - 3].rstrip() + "..."
    return redacted


def _attach_filter_idempotent(target: logging.Filterer, secret_filter: SecretRedactingFilter) -> None:
    for existing in list(target.filters):
        if isinstance(existing, SecretRedactingFilter):
            target.removeFilter(existing)
    target.addFilter(secret_filter)


def setup_logging(settings: Settings) -> logging.Logger:
    """Configure the root FreePlay logger with UTC timestamps and secret redaction."""
    logger = logging.getLogger("freeplay")
    level = getattr(logging, settings.log_level.strip().upper(), logging.INFO)
    logger.setLevel(level)

    # Clear existing handlers and filters so repeated app factory calls stay idempotent.
    logger.handlers.clear()
    logger.filters.clear()

    secret_filter = build_secret_filter(settings)

    formatter = logging.Formatter(
        fmt="%(asctime)sZ | %(levelname)-8s | %(name)s | %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%S",
    )
    formatter.converter = time.gmtime

    stream_handler = logging.StreamHandler()
    stream_handler.setFormatter(formatter)
    stream_handler.addFilter(secret_filter)

    logger.addFilter(secret_filter)
    logger.addHandler(stream_handler)

    # Protect third-party HTTP/bot loggers (e.g., httpx logging Telegram bot token URLs).
    for ext_name in _THIRD_PARTY_LOGGERS:
        ext_logger = logging.getLogger(ext_name)
        _attach_filter_idempotent(ext_logger, secret_filter)
        for handler in ext_logger.handlers:
            _attach_filter_idempotent(handler, secret_filter)
        if ext_name in ("httpx", "httpcore"):
            ext_logger.setLevel(max(level, logging.WARNING))

    root_logger = logging.getLogger()
    for handler in root_logger.handlers:
        _attach_filter_idempotent(handler, secret_filter)

    return logger
