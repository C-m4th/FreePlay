"""Admin authentication and JWT-protected operational endpoints."""

import logging
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.ai.fallback import format_end_date, resolve_display_store_name
from app.broadcast.dispatcher import _UNSET, BroadcastAlreadyRunningError
from app.broadcast.service import (
    OVERRIDE_MAX_LIMIT,
    DemoBroadcastBlockedError,
    broadcast_now,
    preview_broadcast,
)
from app.core.config import Settings, get_settings
from app.core.db import get_db
from app.core.display import format_iso_utc
from app.core.logging import sanitize_error_message
from app.core.repositories import (
    AICallLogRepository,
    AuditLogRepository,
    BroadcastLogRepository,
    GameRepository,
)
from app.core.security import authenticate_admin, create_access_token, get_current_admin
from app.schemas.admin import (
    AdminSummaryResponse,
    BroadcastDryRunResponse,
    BroadcastExecuteResponse,
    BroadcastHistoryItem,
    BroadcastHistoryResponse,
    BroadcastNowRequest,
    ChannelSweepSummary,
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


def _build_channel_summaries(
    enabled_channels: list[str],
    outcomes: list,  # type: ignore[type-arg]
) -> list[ChannelSweepSummary]:
    order: list[str] = []
    buckets: dict[str, ChannelSweepSummary] = {}
    for name in enabled_channels:
        if name not in buckets:
            order.append(name)
            buckets[name] = ChannelSweepSummary(channel_name=name)
    for outcome in outcomes:
        name = outcome.channel_name
        if name not in buckets:
            order.append(name)
            buckets[name] = ChannelSweepSummary(channel_name=name)
        bucket = buckets[name]
        if outcome.status == "sent":
            bucket.sent += 1
        elif outcome.status == "failed":
            bucket.failed += 1
        elif outcome.status == "abandoned":
            bucket.abandoned += 1
        elif outcome.status == "deferred":
            bucket.deferred += 1
        else:
            bucket.skipped += 1
    return [buckets[name] for name in order]


@router.post(
    "/broadcast",
    response_model=BroadcastDryRunResponse | BroadcastExecuteResponse,
    responses={
        status.HTTP_400_BAD_REQUEST: {"description": "Invalid broadcast request"},
        status.HTTP_409_CONFLICT: {
            "description": "Live sends disabled in DEMO_MODE or broadcast already running"
        },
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
    if not payload.override_flood_guard and (
        payload.max_age_hours is not None or payload.limit is not None
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="max_age_hours and limit may only be changed when override_flood_guard=true.",
        )

    dispatcher = getattr(request.app.state, "dispatcher", None)
    if dispatcher is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Broadcast dispatcher is unavailable.",
        )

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
        preview = preview_broadcast(
            dispatcher,
            session=db,
            game_ids=payload.game_ids,
            channel_names=requested_channels,
            max_age_hours=(payload.max_age_hours if payload.override_flood_guard else _UNSET),
            limit=(payload.limit if payload.override_flood_guard else _UNSET),
            retry_abandoned=payload.retry_abandoned,
            override_flood_guard=payload.override_flood_guard,
            settings=settings,
        )
        return BroadcastDryRunResponse(
            demo_mode=preview.demo_mode,
            demo_allow_live_send=preview.demo_allow_live_send,
            live_send_blocked=preview.live_send_blocked,
            blocked_reason=preview.blocked_reason,
            flood_guard_applied=preview.flood_guard_applied,
            max_age_hours=preview.max_age_hours,
            limit=preview.limit,
            enabled_channels=preview.enabled_channels,
            targets=preview.targets,
            games_by_channel=preview.games_by_channel,
            total_games=preview.total_games,
            abandoned_retry_count=preview.abandoned_retry_count,
        )

    if not payload.confirm:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Confirmation required: set confirm=true to execute a live broadcast.",
        )

    if settings.demo_mode:
        if not settings.demo_allow_live_send:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    "Live broadcasts are disabled in DEMO_MODE. "
                    "Set DEMO_ALLOW_LIVE_SEND=true and enable at least one test channel "
                    "to send (max 3 games per call)."
                ),
            )
        if not enabled_names:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    "Live broadcasts in DEMO_MODE require DEMO_ALLOW_LIVE_SEND=true "
                    "AND at least one enabled channel (ENABLE_TELEGRAM or ENABLE_DISCORD)."
                ),
            )

    if dispatcher.is_busy:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A live broadcast is already in progress. Please wait for it to finish.",
        )

    actor = f"admin:{admin}"
    eff_max_age: int | None | object = _UNSET
    eff_limit: int | None | object = _UNSET
    if payload.override_flood_guard:
        eff_max_age = payload.max_age_hours
        eff_limit = (
            min(payload.limit, OVERRIDE_MAX_LIMIT)
            if payload.limit is not None
            else OVERRIDE_MAX_LIMIT
        )
        AuditLogRepository.record(
            db,
            event_type="admin.override_flood_guard",
            actor=actor,
            message=f"Admin {admin} overrode broadcast flood guard",
            details={
                "max_age_hours": eff_max_age,
                "limit": eff_limit,
                "channels": requested_channels,
                "game_ids": payload.game_ids,
                "retry_abandoned": payload.retry_abandoned,
            },
        )
        db.commit()

    try:
        report = await broadcast_now(
            dispatcher,
            actor=actor,
            game_ids=payload.game_ids,
            channel_names=requested_channels,
            max_age_hours=eff_max_age,
            limit=eff_limit,
            retry_abandoned=payload.retry_abandoned,
            settings=settings,
            fail_if_busy=True,
        )
    except (DemoBroadcastBlockedError, BroadcastAlreadyRunningError) as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    if report.enrichment_error:
        report.enrichment_error = sanitize_error_message(report.enrichment_error, settings)
    for outcome in report.outcomes:
        if outcome.error:
            outcome.error = sanitize_error_message(outcome.error, settings)

    AuditLogRepository.record(
        db,
        event_type="admin.broadcast_triggered",
        actor=actor,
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
        channel_summaries=_build_channel_summaries(report.enabled_channels, report.outcomes),
    )
