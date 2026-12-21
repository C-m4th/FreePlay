"""Public non-secret configuration endpoint for the FreePlay Web Portal."""

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.ai.fallback import format_end_date
from app.channels.formatting import resolve_telegram_channel_url
from app.core.config import Settings, get_settings
from app.core.db import get_db
from app.core.display import (
    GAMERPOWER_ATTRIBUTION_URL,
    PORTAL_CATEGORY_TABS,
    PRIMARY_STORE_CHIPS,
    format_iso_utc,
    resolve_discord_invite_url,
)
from app.core.repositories import AuditLogRepository
from app.schemas.portal import PortalCategoryTab, PortalConfigResponse, PortalStoreChip

router = APIRouter(prefix="/api", tags=["portal"])


@router.get(
    "/portal/config",
    response_model=PortalConfigResponse,
    summary="Fetch public portal metadata, filter definitions, and last-checked timestamp",
)
def get_portal_config(
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> PortalConfigResponse:
    """Return safe public metadata without exposing secrets, tokens, or internal IDs."""
    last_checked_dt = AuditLogRepository.get_latest_timestamp(db, "ingestion.poll")
    return PortalConfigResponse(
        app_name=settings.app_name,
        demo_mode=settings.demo_mode,
        ai_configured=settings.is_ai_configured,
        gamerpower_url=GAMERPOWER_ATTRIBUTION_URL,
        telegram_channel_url=resolve_telegram_channel_url(
            settings.telegram_channel_id,
            settings.telegram_channel_url,
        ),
        discord_invite_url=resolve_discord_invite_url(settings.discord_invite_url),
        last_checked_at=format_iso_utc(last_checked_dt),
        last_checked_display=format_end_date(last_checked_dt),
        categories=[
            PortalCategoryTab(
                id=str(tab["id"]),
                label=str(tab["label"]),
                categories=list(tab["categories"]),  # type: ignore[arg-type]
            )
            for tab in PORTAL_CATEGORY_TABS
        ],
        stores=[PortalStoreChip(slug=slug, label=label) for slug, label in PRIMARY_STORE_CHIPS],
    )
