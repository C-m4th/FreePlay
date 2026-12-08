"""Lifecycle and health coordinator for registered messaging channels."""

import logging
from collections.abc import Sequence

from app.channels.base import Channel, ChannelHealth
from app.core.config import Settings
from app.core.logging import sanitize_error_message

logger = logging.getLogger("freeplay.channels.manager")


class ChannelManager:
    """Manages startup, shutdown, and isolated health checks across channels."""

    def __init__(self, channels: Sequence[Channel], settings: Settings) -> None:
        self._settings = settings
        self._channels: tuple[Channel, ...] = tuple(channels)
        by_name: dict[str, Channel] = {}
        for channel in self._channels:
            if channel.name in by_name:
                raise ValueError(f"Duplicate channel registered: {channel.name!r}")
            by_name[channel.name] = channel
        self._by_name = by_name

    @property
    def all_channels(self) -> tuple[Channel, ...]:
        """All registered channels, including disabled ones."""
        return self._channels

    @property
    def enabled_channels(self) -> list[Channel]:
        """Return only channels whose feature flag is currently enabled."""
        return [channel for channel in self._channels if channel.enabled]

    def get(self, name: str) -> Channel | None:
        """Look up a registered channel by canonical name."""
        return self._by_name.get(name)

    async def start_all(self) -> None:
        """Start each enabled channel in isolation; failures never block other channels."""
        for channel in self._channels:
            if not channel.enabled:
                logger.info("Channel '%s' is disabled; skipping startup.", channel.name)
                continue
            try:
                await channel.start()
                logger.info("Channel '%s' started.", channel.name)
            except Exception as exc:  # noqa: BLE001 - isolate per-channel startup faults
                reason = sanitize_error_message(exc, self._settings)
                logger.error("Failed to start channel '%s': %s", channel.name, reason)

    async def stop_all(self, *, order: Sequence[str] | None = None) -> None:
        """Stop enabled channels in an explicit order (or reverse registration order)."""
        ordered_channels: list[Channel] = []
        seen_names: set[str] = set()
        if order:
            for name in order:
                channel = self._by_name.get(name)
                if channel is not None and channel.name not in seen_names:
                    ordered_channels.append(channel)
                    seen_names.add(channel.name)
        for channel in reversed(self._channels):
            if channel.name not in seen_names:
                ordered_channels.append(channel)
                seen_names.add(channel.name)

        for channel in ordered_channels:
            if not channel.enabled:
                continue
            try:
                await channel.stop()
                logger.info("Channel '%s' stopped cleanly.", channel.name)
            except Exception as exc:  # noqa: BLE001 - isolate per-channel shutdown faults
                reason = sanitize_error_message(exc, self._settings)
                logger.error("Error stopping channel '%s': %s", channel.name, reason)

    async def health_report(self) -> list[ChannelHealth]:
        """Collect per-channel health snapshots without letting disabled/failing channels crash."""
        report: list[ChannelHealth] = []
        for channel in self._channels:
            if not channel.enabled:
                report.append(
                    ChannelHealth(
                        name=channel.name,
                        enabled=False,
                        status="disabled",
                        connected=False,
                        mode="disabled",
                    )
                )
                continue
            try:
                health = await channel.healthcheck()
            except Exception as exc:  # noqa: BLE001 - isolate per-channel probe faults
                reason = sanitize_error_message(exc, self._settings)
                logger.warning("Healthcheck failed for channel '%s': %s", channel.name, reason)
                health = ChannelHealth(
                    name=channel.name,
                    enabled=True,
                    status="degraded",
                    connected=False,
                    mode="error",
                    last_error=reason,
                )
            report.append(health)
        return report

    async def public_health_summary(self) -> dict[str, str]:
        """Return safe non-secret status strings ('disabled', 'ok', or 'degraded') per channel."""
        items = await self.health_report()
        return {item.name: item.status for item in items}
