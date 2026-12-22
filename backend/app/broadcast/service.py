"""Service entry points for manual and one-shot broadcast execution."""

from collections.abc import Sequence

from app.broadcast.dispatcher import (
    _UNSET,
    BroadcastDispatcher,
    BroadcastSweepReport,
)
from app.core.config import Settings

DEMO_MAX_LIVE_SEND_PER_CALL = 3


class DemoBroadcastBlockedError(RuntimeError):
    """Raised when a live broadcast is attempted in DEMO_MODE without DEMO_ALLOW_LIVE_SEND."""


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
    )
