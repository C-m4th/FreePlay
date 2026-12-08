"""Abstract channel interface, health/send schemas, and typed channel errors."""

from abc import ABC, abstractmethod
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.models.game import Game, utc_now

ChannelStatus = Literal["disabled", "ok", "degraded"]


class ChannelError(Exception):
    """Base exception raised by messaging channel adapters."""

    def __init__(
        self,
        channel_name: str,
        sanitized_reason: str,
        *,
        retryable: bool = False,
        retry_after: float | None = None,
    ) -> None:
        self.channel_name = channel_name
        self.sanitized_reason = sanitized_reason
        self.retryable = retryable
        self.retry_after = retry_after
        super().__init__(f"[{channel_name}] {sanitized_reason}")


class ChannelRateLimitError(ChannelError):
    """Raised when an official platform API asks us to slow down (HTTP 429 / RetryAfter)."""

    def __init__(
        self,
        channel_name: str,
        sanitized_reason: str,
        *,
        retry_after: float = 1.0,
    ) -> None:
        super().__init__(
            channel_name,
            sanitized_reason,
            retryable=True,
            retry_after=max(0.0, float(retry_after)),
        )


class ChannelTransientError(ChannelError):
    """Raised on temporary network, timeout, or 5xx upstream errors."""

    def __init__(self, channel_name: str, sanitized_reason: str) -> None:
        super().__init__(channel_name, sanitized_reason, retryable=True, retry_after=None)


class ChannelPermanentError(ChannelError):
    """Raised on invalid credentials, missing permissions, or malformed payloads."""

    def __init__(self, channel_name: str, sanitized_reason: str) -> None:
        super().__init__(channel_name, sanitized_reason, retryable=False, retry_after=None)


class ChannelHealth(BaseModel):
    """Operational health snapshot for a single messaging channel."""

    name: str
    enabled: bool
    status: ChannelStatus
    connected: bool
    mode: str
    consecutive_failures: int = 0
    last_error: str | None = None
    last_checked_at: datetime = Field(default_factory=utc_now)


class SendResult(BaseModel):
    """Successful outbound alert delivery metadata."""

    channel_name: str
    external_message_id: str | None = None
    mode: str = "bot"
    sent_at: datetime = Field(default_factory=utc_now)


class Channel(ABC):
    """Pluggable interface implemented by all official FreePlay broadcast channels."""

    @property
    @abstractmethod
    def name(self) -> str:
        """Canonical channel identifier (e.g. 'telegram', 'discord')."""

    @property
    @abstractmethod
    def enabled(self) -> bool:
        """Return True when the channel feature flag is enabled."""

    @abstractmethod
    async def send_alert(self, game: Game) -> SendResult:
        """Broadcast one active giveaway card to this channel's configured destination."""

    @abstractmethod
    async def healthcheck(self) -> ChannelHealth:
        """Return live readiness and connection status for this channel."""

    async def start(self) -> None:
        """Start background listeners/connections when enabled (optional lifecycle hook)."""
        return None

    async def stop(self) -> None:
        """Gracefully disconnect and release resources (optional lifecycle hook)."""
        return None
