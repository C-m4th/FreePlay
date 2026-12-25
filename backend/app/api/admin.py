"""Admin authentication and JWT-protected operational endpoints."""

import logging
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.ai.fallback import format_end_date, resolve_display_store_name
from app.core.config import Settings, get_settings
from app.core.db import get_db
from app.core.display import format_iso_utc
from app.core.logging import sanitize_error_message
from app.core.repositories import (
    AuditLogRepository,
    BroadcastLogRepository,
    GameRepository,
)
from app.core.security import authenticate_admin, create_access_token, get_current_admin
from app.schemas.admin import (
    AdminSummaryResponse,
    BroadcastHistoryItem,
    BroadcastHistoryResponse,
)
from app.schemas.auth import AdminLoginRequest, TokenResponse
from app.schemas.health import AdminChannelsHealthResponse

logger = logging.getLogger("freeplay.api.admin")
router = APIRouter(prefix="/api/admin", tags=["admin"])


def enforce_admin_login_rate_limit(request: Request) -> None:
    """Rate-limit admin login attempts per client IP to slow credential guessing."""
    limiter = getattr(request.app.state, "admin_login_rate_limiter", None)
    if limiter is None:
        return
    key = f"admin_login:{request.client.host if request.client else 'unknown'}"
    if not limiter.allow(key):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many login attempts. Please wait a minute and try again.",
            headers={"Retry-After": "60"},
        )


@router.post(
    "/login",
    response_model=TokenResponse,
    dependencies=[Depends(enforce_admin_login_rate_limit)],
    responses={
        status.HTTP_401_UNAUTHORIZED: {"description": "Invalid credentials"},
        status.HTTP_429_TOO_MANY_REQUESTS: {"description": "Too many login attempts"},
        status.HTTP_503_SERVICE_UNAVAILABLE: {"description": "Admin login not configured"},
    },
    summary="Authenticate admin user and issue a short-lived JWT",
)
def admin_login(
    payload: AdminLoginRequest,
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> TokenResponse:
    """Verify Argon2id password hash and issue an HS256 JWT bearer token."""
    if not (settings.admin_password_hash or "").strip():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Admin authentication is not configured. Set ADMIN_PASSWORD_HASH in backend/.env.",
        )

    if not authenticate_admin(payload.username, payload.password, settings):
        AuditLogRepository.record(
            db,
            event_type="admin.login_failed",
            actor="anonymous",
            message="Failed admin login attempt",
        )
        try:
            db.commit()
        except Exception:
            db.rollback()
            logger.exception("Failed to commit failed admin login audit row.")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    token = create_access_token(settings.admin_username, settings)
    AuditLogRepository.record(
        db,
        event_type="admin.login_success",
        actor=settings.admin_username,
        message="Admin login succeeded",
    )
    try:
        db.commit()
    except Exception:
        db.rollback()
        logger.exception("Failed to commit admin login audit row.")

    return TokenResponse(
        access_token=token,
        expires_in_minutes=settings.jwt_expire_minutes,
    )


@router.get(
    "/summary",
    response_model=AdminSummaryResponse,
    summary="Return non-secret operational summary for authenticated admins",
)
def get_admin_summary(
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
    _admin: Annotated[str, Depends(get_current_admin)],
) -> AdminSummaryResponse:
    """Expose counts and readiness booleans only — never config values or secrets."""
    database_ok = False
    try:
        db.execute(text("SELECT 1"))
        database_ok = True
    except Exception:
        logger.exception("Admin summary DB probe failed.")

    channel_manager = getattr(request.app.state, "channel_manager", None)
    enabled_channels = (
        [c.name for c in channel_manager.enabled_channels]
        if channel_manager is not None
        else []
    )
    pending_channels = enabled_channels or (["telegram", "discord"] if settings.demo_mode else [])

    active_page = GameRepository.list_ranked_games(
        db,
        sort="best",
        limit=1,
        offset=0,
        settings=settings,
    )
    pending_games = (
        BroadcastLogRepository.list_pending_games_for_channels(
            db,
            channel_names=pending_channels,
            max_age_hours=settings.broadcast_max_age_hours,
            limit=100,
        )
        if pending_channels
        else []
    )
    last_checked = AuditLogRepository.get_latest_timestamp(db, "ingestion.poll")
    return AdminSummaryResponse(
        demo_mode=settings.demo_mode,
        demo_allow_live_send=settings.demo_allow_live_send,
        database_ok=database_ok,
        ai_configured=settings.is_ai_configured,
        active_games_count=active_page.total,
        pending_broadcast_count=len(pending_games),
        enabled_channels=enabled_channels,
        last_checked_at=format_iso_utc(last_checked),
        last_checked_display=format_end_date(last_checked),
    )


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


@router.get(
    "/broadcasts",
    response_model=BroadcastHistoryResponse,
    summary="Inspect recent broadcast delivery history",
)
def get_admin_broadcasts(
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
    _admin: Annotated[str, Depends(get_current_admin)],
    limit: int = Query(default=50, ge=1, le=100),
    channel: str | None = Query(default=None, max_length=32),
    status_filter: str | None = Query(default=None, alias="status", max_length=32),
) -> BroadcastHistoryResponse:
    """Return recent broadcast log rows joined with game titles and sanitized errors."""
    rows, total = BroadcastLogRepository.list_recent_with_games(
        db,
        limit=limit,
        channel_name=channel,
        status=status_filter,
    )
    items: list[BroadcastHistoryItem] = []
    for log_row, game_row in rows:
        title = game_row.title if game_row is not None else f"Game #{log_row.game_id}"
        store_display = (
            resolve_display_store_name(game_row.store, game_row.title)
            if game_row is not None
            else "Unknown"
        )
        safe_error = (
            sanitize_error_message(log_row.error_message, settings)
            if log_row.error_message
            else None
        )
        items.append(
            BroadcastHistoryItem(
                id=log_row.id,
                game_id=log_row.game_id,
                game_title=title,
                store_display=store_display,
                channel_name=log_row.channel_name,
                status=log_row.status,
                attempts=log_row.attempts,
                error_message=safe_error,
                sent_at=log_row.sent_at,
            )
        )
    return BroadcastHistoryResponse(items=items, total=total)
