"""Admin authentication and JWT-protected operational endpoints."""

import logging
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.ai.fallback import format_end_date, resolve_display_store_name
from app.broadcast.dispatcher import _UNSET
from app.broadcast.service import (
    DEMO_MAX_LIVE_SEND_PER_CALL,
    DemoBroadcastBlockedError,
    broadcast_now,
)
from app.core.config import Settings, get_settings
from app.core.db import get_db
from app.core.display import format_iso_utc
from app.core.logging import sanitize_error_message
from app.core.ranking import classify_offer
from app.core.repositories import (
    AICallLogRepository,
    AuditLogRepository,
    BroadcastLogRepository,
    GameRepository,
)
from app.core.security import authenticate_admin, create_access_token, get_current_admin
from app.core.visibility import VisibilityContext
from app.schemas.admin import (
    AdminSummaryResponse,
    BroadcastDryRunResponse,
    BroadcastExecuteResponse,
    BroadcastHistoryItem,
    BroadcastHistoryResponse,
    BroadcastNowRequest,
    BroadcastPreviewTarget,
)
from app.schemas.auth import AdminLoginRequest, TokenResponse
from app.schemas.health import AdminChannelsHealthResponse

_KNOWN_CHANNELS = frozenset({"telegram", "discord"})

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
    last_ingestion = AuditLogRepository.get_latest_timestamp(db, "ingestion.poll")
    last_enrichment = AICallLogRepository.get_latest_timestamp(db, task_type="summarize")
    last_broadcast = BroadcastLogRepository.get_latest_timestamp(db)
    broadcast_totals = BroadcastLogRepository.count_by_status(db)
    scheduler_obj = getattr(request.app.state, "scheduler", None)
    scheduler_enabled = scheduler_obj is not None and bool(getattr(scheduler_obj, "running", True))
    return AdminSummaryResponse(
        demo_mode=settings.demo_mode,
        demo_allow_live_send=settings.demo_allow_live_send,
        database_ok=database_ok,
        ai_configured=settings.is_ai_configured,
        scheduler_enabled=scheduler_enabled,
        active_games_count=active_page.total,
        pending_broadcast_count=len(pending_games),
        enabled_channels=enabled_channels,
        last_checked_at=format_iso_utc(last_ingestion),
        last_checked_display=format_end_date(last_ingestion),
        last_ingestion_at=format_iso_utc(last_ingestion),
        last_ingestion_display=format_end_date(last_ingestion),
        last_enrichment_at=format_iso_utc(last_enrichment),
        last_enrichment_display=format_end_date(last_enrichment),
        last_broadcast_at=format_iso_utc(last_broadcast),
        last_broadcast_display=format_end_date(last_broadcast),
        broadcast_totals=broadcast_totals,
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
    limit: int = Query(default=25, ge=1, le=50),
    offset: int = Query(default=0, ge=0),
    channel: str | None = Query(default=None, max_length=32),
    status_filter: str | None = Query(default=None, alias="status", max_length=32),
) -> BroadcastHistoryResponse:
    """Return paginated broadcast log rows joined with game titles and sanitized errors."""
    rows, total = BroadcastLogRepository.list_recent_with_games(
        db,
        limit=limit,
        offset=offset,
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
                sent_at_display=format_end_date(log_row.sent_at) or "",
            )
        )
    return BroadcastHistoryResponse(items=items, total=total, limit=limit, offset=offset)


def _normalize_requested_channels(raw_channels: list[str] | None) -> list[str] | None:
    if raw_channels is None:
        return None
    cleaned = list(dict.fromkeys(ch.strip().lower() for ch in raw_channels if ch and ch.strip()))
    if not cleaned:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="channel_names cannot be empty when supplied.",
        )
    unknown = [ch for ch in cleaned if ch not in _KNOWN_CHANNELS]
    if unknown:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unknown channel(s): {', '.join(unknown)}. Allowed: telegram, discord.",
        )
    return cleaned


@router.post(
    "/broadcast",
    response_model=BroadcastDryRunResponse | BroadcastExecuteResponse,
    responses={
        status.HTTP_400_BAD_REQUEST: {"description": "Invalid channel selection"},
        status.HTTP_409_CONFLICT: {"description": "Live sends disabled in DEMO_MODE"},
        status.HTTP_503_SERVICE_UNAVAILABLE: {"description": "Dispatcher unavailable"},
    },
    summary="Preview (dry_run=true) or trigger a manual Broadcast Now sweep",
)
async def trigger_manual_broadcast(
    payload: BroadcastNowRequest,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
    admin: Annotated[str, Depends(get_current_admin)],
) -> BroadcastDryRunResponse | BroadcastExecuteResponse:
    """Safely preview pending broadcast targets or send them with explicit overrides audited."""
    requested_channels = _normalize_requested_channels(payload.channel_names)
    channel_manager = getattr(request.app.state, "channel_manager", None)
    all_enabled = (
        [c.name for c in channel_manager.enabled_channels]
        if channel_manager is not None
        else []
    )
    enabled_names = (
        [name for name in all_enabled if name.lower() in requested_channels]
        if requested_channels is not None
        else all_enabled
    )

    if payload.dry_run:
        if enabled_names:
            preview_channels = list(enabled_names)
        elif settings.demo_mode:
            preview_channels = list(requested_channels or ["telegram", "discord"])
        else:
            preview_channels = []

        flood_guard_applied = not payload.override_flood_guard
        max_age_hours: int | None = (
            None if payload.override_flood_guard else settings.broadcast_max_age_hours
        )
        if settings.demo_mode:
            eff_limit: int | None = DEMO_MAX_LIVE_SEND_PER_CALL
        else:
            eff_limit = None if payload.override_flood_guard else settings.broadcast_max_per_sweep

        targets: list[BroadcastPreviewTarget] = []
        if preview_channels:
            pending_games = BroadcastLogRepository.list_pending_games_for_channels(
                db,
                channel_names=preview_channels,
                max_age_hours=max_age_hours,
                limit=eff_limit,
                game_ids=payload.game_ids,
            )
            vis = VisibilityContext.load(db)
            for game in pending_games:
                target_channels: list[str] = []
                for ch_name in preview_channels:
                    row = BroadcastLogRepository.get_for_game_channel(
                        db,
                        game_id=game.id,
                        channel_name=ch_name,
                    )
                    if row is not None and row.status == "sent":
                        continue
                    if row is not None and row.status == "abandoned" and not payload.retry_abandoned:
                        continue
                    target_channels.append(ch_name)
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

        if settings.demo_mode and not settings.demo_allow_live_send:
            live_send_blocked = True
            blocked_reason: str | None = (
                "Live sends are disabled in DEMO_MODE unless DEMO_ALLOW_LIVE_SEND=true."
            )
        elif not enabled_names:
            live_send_blocked = True
            blocked_reason = "No matching broadcast channels are currently enabled."
        else:
            live_send_blocked = False
            blocked_reason = None

        return BroadcastDryRunResponse(
            demo_mode=settings.demo_mode,
            demo_allow_live_send=settings.demo_allow_live_send,
            live_send_blocked=live_send_blocked,
            blocked_reason=blocked_reason,
            flood_guard_applied=flood_guard_applied,
            max_age_hours=max_age_hours,
            limit=eff_limit,
            enabled_channels=enabled_names,
            targets=targets,
            total_games=len(targets),
        )

    if settings.demo_mode and not settings.demo_allow_live_send:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "Live broadcasts are disabled in DEMO_MODE. "
                "Set DEMO_ALLOW_LIVE_SEND=true to allow capped test-channel sends."
            ),
        )

    dispatcher = getattr(request.app.state, "dispatcher", None)
    if dispatcher is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Broadcast dispatcher is unavailable.",
        )

    if payload.override_flood_guard:
        AuditLogRepository.record(
            db,
            event_type="broadcast.flood_guard_override",
            actor=admin,
            message=f"Admin {admin} overrode broadcast flood guard",
            details={
                "channels": requested_channels,
                "game_ids": payload.game_ids,
                "retry_abandoned": payload.retry_abandoned,
            },
        )
        db.commit()

    try:
        report = await broadcast_now(
            dispatcher,
            actor=admin,
            game_ids=payload.game_ids,
            channel_names=requested_channels,
            max_age_hours=(None if payload.override_flood_guard else _UNSET),
            limit=(None if payload.override_flood_guard else _UNSET),
            retry_abandoned=payload.retry_abandoned,
            settings=settings,
        )
    except DemoBroadcastBlockedError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    AuditLogRepository.record(
        db,
        event_type="admin.broadcast_triggered",
        actor=admin,
        message=(
            f"Admin {admin} executed Broadcast Now: considered={report.games_considered} "
            f"sent={report.sent_count} failed={report.failed_count} deferred={report.deferred_count}"
        ),
        details={
            "override_flood_guard": payload.override_flood_guard,
            "retry_abandoned": payload.retry_abandoned,
            "games_considered": report.games_considered,
            "sent_count": report.sent_count,
            "failed_count": report.failed_count,
            "deferred_count": report.deferred_count,
            "skipped_count": report.skipped_count,
        },
    )
    try:
        db.commit()
    except Exception:
        db.rollback()
        logger.exception("Failed to commit admin.broadcast_triggered audit log.")

    return BroadcastExecuteResponse(
        override_flood_guard=payload.override_flood_guard,
        report=report,
    )
