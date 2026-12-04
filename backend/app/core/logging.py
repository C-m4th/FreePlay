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
        sanitized = _BEARER_PATTERN.sub(f"Bearer {REDACTED_PLACEHOLDER}", sanitized)
        sanitized = _KV_SECRET_PATTERN.sub(rf"\1\2{REDACTED_PLACEHOLDER}", sanitized)
        return sanitized

    def filter(self, record: logging.LogRecord) -> bool:
        """Resolve formatted message arguments and scrub secrets before emission."""
        full_message = record.getMessage()
        record.msg = self.redact_text(full_message)
        record.args = ()
        if record.exc_text:
            record.exc_text = self.redact_text(record.exc_text)
        return True


def setup_logging(settings: Settings) -> logging.Logger:
    """Configure the root FreePlay logger with UTC timestamps and secret redaction."""
    logger = logging.getLogger("freeplay")
    level = getattr(logging, settings.log_level.strip().upper(), logging.INFO)
    logger.setLevel(level)

    # Clear existing handlers and filters so repeated app factory calls stay idempotent.
    logger.handlers.clear()
    logger.filters.clear()

    secret_filter = SecretRedactingFilter(
        secrets_to_mask=[
            settings.jwt_secret_key,
            settings.admin_password_hash,
            settings.gemini_api_key,
            settings.telegram_bot_token,
            settings.discord_bot_token,
            settings.discord_webhook_url,
        ]
    )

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
    return logger
