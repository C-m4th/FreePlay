"""Pluggable official messaging channel implementations."""

from app.channels.base import (
    Channel,
    ChannelError,
    ChannelHealth,
    ChannelPermanentError,
    ChannelRateLimitError,
    ChannelStatus,
    ChannelTransientError,
    SendResult,
)
from app.channels.manager import ChannelManager

__all__ = [
    "Channel",
    "ChannelError",
    "ChannelHealth",
    "ChannelManager",
    "ChannelPermanentError",
    "ChannelRateLimitError",
    "ChannelStatus",
    "ChannelTransientError",
    "SendResult",
]
