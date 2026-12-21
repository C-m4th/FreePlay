"""Pydantic v2 schemas for safe public Web Portal configuration metadata."""

from pydantic import BaseModel, Field


class PortalCategoryTab(BaseModel):
    """One category filter tab rendered by the public Web Portal."""

    id: str
    label: str
    categories: list[str] = Field(default_factory=list)


class PortalStoreChip(BaseModel):
    """One storefront filter chip rendered by the public Web Portal."""

    slug: str
    label: str


class PortalConfigResponse(BaseModel):
    """Non-secret configuration and freshness metadata for the public Web Portal."""

    app_name: str
    demo_mode: bool
    ai_configured: bool
    gamerpower_url: str
    telegram_channel_url: str | None = None
    discord_invite_url: str | None = None
    last_checked_at: str | None = None
    last_checked_display: str | None = None
    categories: list[PortalCategoryTab] = Field(default_factory=list)
    stores: list[PortalStoreChip] = Field(default_factory=list)
