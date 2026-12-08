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
from app.channels.discord_channel import ClaimNowView, DiscordChannel
from app.channels.manager import ChannelManager
from app.channels.telegram_channel import TelegramChannel

__all__ = [
    "Channel",
    "ChannelError",
    "ChannelHealth",
    "ChannelManager",
    "ChannelPermanentError",
    "ChannelRateLimitError",
    "ChannelStatus",
    "ChannelTransientError",
    "ClaimNowView",
    "DiscordChannel",
    "SendResult",
    "TelegramChannel",
]
