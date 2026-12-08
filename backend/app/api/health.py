"""Public liveness and readiness health check endpoint."""

import logging
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Request, status
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.channels.base import ChannelStatus
from app.core.config import Settings, get_settings
from app.core.db import get_db
from app.schemas.health import HealthResponse

logger = logging.getLogger("freeplay.health")
router = APIRouter(tags=["health"])


@router.get(
    "/health",
    response_model=HealthResponse,
    responses={status.HTTP_503_SERVICE_UNAVAILABLE: {"model": HealthResponse}},
    summary="Check service and database readiness",
)
@router.get(
    "/api/health",
    response_model=HealthResponse,
    responses={status.HTTP_503_SERVICE_UNAVAILABLE: {"model": HealthResponse}},
    include_in_schema=False,
)
async def health_check(
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> HealthResponse | JSONResponse:
    """Verify database and channel readiness without exposing secrets or details."""
    database_ok = False
    try:
        db.execute(text("SELECT 1"))
        database_ok = True
    except Exception:
        logger.exception("Database health check query failed.")

    channels: dict[str, ChannelStatus] = {}
    channel_manager = getattr(request.app.state, "channel_manager", None)
    if channel_manager is not None:
        raw_summary = await channel_manager.public_health_summary()
        channels = {name: status_val for name, status_val in raw_summary.items()}  # type: ignore[misc]

    payload = HealthResponse(
        status="ok" if database_ok else "degraded",
        app_name=settings.app_name,
        environment=settings.app_env,
        database_ok=database_ok,
        ai_configured=settings.is_ai_configured,
        channels=channels,
        timestamp=datetime.now(UTC),
    )
    if not database_ok:
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content=payload.model_dump(mode="json"),
        )
    return payload
