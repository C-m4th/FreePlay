"""JWT-protected admin endpoints for operational channel health inspection."""

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Request

from app.core.security import get_current_admin
from app.schemas.health import AdminChannelsHealthResponse

router = APIRouter(prefix="/api/admin", tags=["admin"])


@router.get(
    "/channels/health",
    response_model=AdminChannelsHealthResponse,
    summary="Inspect detailed per-channel readiness and failure counters",
)
async def get_admin_channels_health(
    request: Request,
    _admin: Annotated[str, Depends(get_current_admin)],
) -> AdminChannelsHealthResponse:
    """Return full sanitized ChannelHealth snapshots for authenticated admins."""
    channel_manager = getattr(request.app.state, "channel_manager", None)
    channels = await channel_manager.health_report() if channel_manager is not None else []
    return AdminChannelsHealthResponse(
        checked_at=datetime.now(UTC),
        channels=channels,
    )
