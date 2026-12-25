"""Service entry points for read-only broadcast preview and manual broadcast execution."""

from collections.abc import Sequence

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.ai.fallback import resolve_display_store_name
from app.broadcast.dispatcher import (
    _UNSET,
    BroadcastAlreadyRunningError,
    BroadcastDispatcher,
    BroadcastSweepReport,
)
from app.core.config import Settings
from app.core.ranking import classify_offer
from app.core.repositories import BroadcastLogRepository
from app.core.visibility import VisibilityContext

DEMO_MAX_LIVE_SEND_PER_CALL = 3
OVERRIDE_MAX_LIMIT = 25


class DemoBroadcastBlockedError(RuntimeError):
    """Raised when a live broadcast is attempted in DEMO_MODE without DEMO_ALLOW_LIVE_SEND."""


class BroadcastPreviewTarget(BaseModel):
    """One active offer that would be delivered during a manual broadcast."""

    game_id: int
    title: str
    store_display: str
    offer_category_label: str
    channels: list[str] = Field(default_factory=list)


class BroadcastPreviewResult(BaseModel):
    """Pure read-only preview of pending broadcast targets (0 sends, 0 writes, 0 AI calls)."""

    demo_mode: bool
    demo_allow_live_send: bool
    live_send_blocked: bool
    blocked_reason: str | None = None
    flood_guard_applied: bool
    max_age_hours: int | None = None
    limit: int | None = None
    enabled_channels: list[str] = Field(default_factory=list)
    targets: list[BroadcastPreviewTarget] = Field(default_factory=list)
    games_by_channel: dict[str, list[int]] = Field(default_factory=dict)
    total_games: int = 0
    abandoned_retry_count: int = 0


def resolve_demo_broadcast_limit(
    settings: Settings,
    requested_limit: int | None | object = _UNSET,
) -> int | None | object:
    """Enforce DEMO_MODE live-send gate and max-3 cap per manual broadcast call."""
    if not settings.demo_mode:
        return requested_limit
    if not settings.demo_allow_live_send:
        raise DemoBroadcastBlockedError(
            "Live broadcasts are disabled in DEMO_MODE. "
            "Set DEMO_ALLOW_LIVE_SEND=true to allow capped test-channel sends."
        )
    if isinstance(requested_limit, int) and not isinstance(requested_limit, bool):
        return max(1, min(requested_limit, DEMO_MAX_LIVE_SEND_PER_CALL))
    return DEMO_MAX_LIVE_SEND_PER_CALL


def preview_broadcast(
    dispatcher: BroadcastDispatcher,
    *,
    session: Session,
    game_ids: Sequence[int] | None = None,
    channel_names: Sequence[str] | None = None,
    max_age_hours: int | None | object = _UNSET,
    limit: int | None | object = _UNSET,
    retry_abandoned: bool = False,
    override_flood_guard: bool = False,
    settings: Settings | None = None,
) -> BroadcastPreviewResult:
    """Compute exact games-per-channel preview without sending, writing, or calling Gemini."""
    active_settings = settings if settings is not None else dispatcher._settings
    selected_channels = dispatcher._select_channels(channel_names)
    enabled_names = [channel.name for channel in selected_channels]

    if enabled_names:
        preview_channels = list(enabled_names)
    elif active_settings.demo_mode:
        preview_channels = list(channel_names or ["telegram", "discord"])
    else:
        preview_channels = []

    flood_guard_applied = not override_flood_guard
    if override_flood_guard:
        eff_max_age: int | None = None if max_age_hours is _UNSET else max_age_hours  # type: ignore[assignment]
        if active_settings.demo_mode:
            if isinstance(limit, int) and not isinstance(limit, bool):
                eff_limit: int | None = max(1, min(limit, DEMO_MAX_LIVE_SEND_PER_CALL))
            else:
                eff_limit = DEMO_MAX_LIVE_SEND_PER_CALL
        else:
            if isinstance(limit, int) and not isinstance(limit, bool):
                eff_limit = max(1, min(limit, OVERRIDE_MAX_LIMIT))
            else:
                eff_limit = OVERRIDE_MAX_LIMIT
    else:
        eff_max_age = active_settings.broadcast_max_age_hours
        eff_limit = (
            DEMO_MAX_LIVE_SEND_PER_CALL
            if active_settings.demo_mode
            else active_settings.broadcast_max_per_sweep
        )

    targets: list[BroadcastPreviewTarget] = []
    games_by_channel: dict[str, list[int]] = {name: [] for name in preview_channels}
    abandoned_retry_count = 0

    if preview_channels:
        pending_games = BroadcastLogRepository.list_pending_games_for_channels(
            session,
            channel_names=preview_channels,
            now=dispatcher._now(),
            max_age_hours=eff_max_age,
            limit=eff_limit,
            game_ids=game_ids,
            include_abandoned=retry_abandoned,
        )
        vis = VisibilityContext.load(session, now=dispatcher._now())
        for game in pending_games:
            target_channels: list[str] = []
            for ch_name in preview_channels:
                row = BroadcastLogRepository.get_for_game_channel(
                    session,
                    game_id=game.id,
                    channel_name=ch_name,
                )
                if row is not None and row.status == "sent":
                    continue
                if row is not None and row.status == "abandoned":
                    if not retry_abandoned:
                        continue
                    abandoned_retry_count += 1
                target_channels.append(ch_name)
                games_by_channel.setdefault(ch_name, []).append(game.id)
            if not target_channels:
                continue
            cls = classify_offer(game, api_type=vis.get_api_type(game))
            targets.append(
                BroadcastPreviewTarget(
                    game_id=game.id,
                    title=game.title,
                    store_display=resolve_display_store_name(game.store, game.title),
                    offer_category_label=cls.short_label,
                    channels=target_channels,
                )
            )

    if active_settings.demo_mode and not active_settings.demo_allow_live_send:
        live_send_blocked = True
        blocked_reason: str | None = (
            "Live sends are disabled in DEMO_MODE unless DEMO_ALLOW_LIVE_SEND=true "
            "and at least one channel is enabled."
        )
    elif active_settings.demo_mode and not enabled_names:
        live_send_blocked = True
        blocked_reason = (
            "Live sends in DEMO_MODE require DEMO_ALLOW_LIVE_SEND=true "
            "AND at least one enabled channel (ENABLE_TELEGRAM or ENABLE_DISCORD)."
        )
    elif not enabled_names:
        live_send_blocked = True
        blocked_reason = "No matching broadcast channels are currently enabled."
    else:
        live_send_blocked = False
        blocked_reason = None

    return BroadcastPreviewResult(
        demo_mode=active_settings.demo_mode,
        demo_allow_live_send=active_settings.demo_allow_live_send,
        live_send_blocked=live_send_blocked,
        blocked_reason=blocked_reason,
        flood_guard_applied=flood_guard_applied,
        max_age_hours=eff_max_age,
        limit=eff_limit,
        enabled_channels=enabled_names,
        targets=targets,
        games_by_channel=games_by_channel,
        total_games=len(targets),
        abandoned_retry_count=abandoned_retry_count,
    )


async def broadcast_now(
    dispatcher: BroadcastDispatcher,
    *,
    game_ids: Sequence[int] | None = None,
    channel_names: Sequence[str] | None = None,
    max_age_hours: int | None | object = _UNSET,
    limit: int | None | object = _UNSET,
    pacing_seconds: float | None = None,
    retry_abandoned: bool = False,
    actor: str = "admin",
    settings: Settings | None = None,
    fail_if_busy: bool = False,
) -> BroadcastSweepReport:
    """Trigger an immediate broadcast sweep with optional flood-guard/retry overrides.

    When specific ``game_ids`` are supplied without explicit ``max_age_hours`` or
    ``limit``, those two flood-guard windows default to ``None`` so explicitly
    targeted active games are not silently filtered out. Active/unexpired checks
    and terminal ``sent`` idempotency are always enforced.
    """
    active_settings = settings if settings is not None else getattr(dispatcher, "_settings", None)
    resolved_max_age = (
        None if (game_ids is not None and max_age_hours is _UNSET) else max_age_hours
    )
    resolved_limit = None if (game_ids is not None and limit is _UNSET) else limit
    if active_settings is not None:
        resolved_limit = resolve_demo_broadcast_limit(active_settings, resolved_limit)

    return await dispatcher.dispatch_pending(
        actor=actor,
        game_ids=game_ids,
        channel_names=channel_names,
        max_age_hours=resolved_max_age,
        limit=resolved_limit,
        pacing_seconds=pacing_seconds,
        retry_abandoned=retry_abandoned,
        fail_if_busy=fail_if_busy,
    )


__all__ = [
    "DEMO_MAX_LIVE_SEND_PER_CALL",
    "OVERRIDE_MAX_LIMIT",
    "BroadcastAlreadyRunningError",
    "BroadcastPreviewResult",
    "BroadcastPreviewTarget",
    "DemoBroadcastBlockedError",
    "broadcast_now",
    "preview_broadcast",
    "resolve_demo_broadcast_limit",
]
