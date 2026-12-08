"""Service entry points for manual and one-shot broadcast execution."""

from collections.abc import Sequence

from app.broadcast.dispatcher import (
    _UNSET,
    BroadcastDispatcher,
    BroadcastSweepReport,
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
) -> BroadcastSweepReport:
    """Trigger an immediate broadcast sweep with optional flood-guard/retry overrides.

    When specific ``game_ids`` are supplied without explicit ``max_age_hours`` or
    ``limit``, those two flood-guard windows default to ``None`` so explicitly
    targeted active games are not silently filtered out. Active/unexpired checks
    and terminal ``sent`` idempotency are always enforced.
    """
    resolved_max_age = (
        None if (game_ids is not None and max_age_hours is _UNSET) else max_age_hours
    )
    resolved_limit = None if (game_ids is not None and limit is _UNSET) else limit

    return await dispatcher.dispatch_pending(
        actor=actor,
        game_ids=game_ids,
        channel_names=channel_names,
        max_age_hours=resolved_max_age,
        limit=resolved_limit,
        pacing_seconds=pacing_seconds,
        retry_abandoned=retry_abandoned,
    )
