"""Pydantic v2 schemas for protected admin summary, broadcast history, and manual broadcasts."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.broadcast.dispatcher import BroadcastSweepReport


class AdminSummaryResponse(BaseModel):
    """Non-secret operational summary for authenticated admins (never exposes config/secrets)."""

    demo_mode: bool
    demo_allow_live_send: bool
    database_ok: bool
    ai_configured: bool
    scheduler_enabled: bool
    active_games_count: int
    pending_broadcast_count: int
    enabled_channels: list[str] = Field(default_factory=list)
    last_checked_at: str | None = None
    last_checked_display: str | None = None
    last_ingestion_at: str | None = None
    last_ingestion_display: str | None = None
    last_enrichment_at: str | None = None
    last_enrichment_display: str | None = None
    last_broadcast_at: str | None = None
    last_broadcast_display: str | None = None
    broadcast_totals: dict[str, int] = Field(
        default_factory=lambda: {"sent": 0, "failed": 0, "abandoned": 0}
    )


class BroadcastHistoryItem(BaseModel):
    """One persisted delivery record joined with safe display metadata."""

    id: int
    game_id: int
    game_title: str
    store_display: str
    channel_name: str
    status: str
    attempts: int
    error_message: str | None = None
    sent_at: datetime
    sent_at_display: str = ""


class BroadcastHistoryResponse(BaseModel):
    """Paginated broadcast delivery log returned to authenticated admins."""

    items: list[BroadcastHistoryItem] = Field(default_factory=list)
    total: int = 0
    limit: int = 25
    offset: int = 0


class BroadcastNowRequest(BaseModel):
    """Request payload for manual Broadcast Now (defaults safely to dry_run=True)."""

    model_config = ConfigDict(extra="forbid")

    dry_run: bool = True
    channel_names: list[str] | None = None
    game_ids: list[int] | None = None
    override_flood_guard: bool = False
    retry_abandoned: bool = False


class BroadcastPreviewTarget(BaseModel):
    """One active offer that would be delivered during a manual broadcast."""

    game_id: int
    title: str
    store_display: str
    offer_category_label: str
    channels: list[str] = Field(default_factory=list)


class BroadcastDryRunResponse(BaseModel):
    """Side-effect-free preview of what a manual broadcast would send."""

    dry_run: Literal[True] = True
    demo_mode: bool
    demo_allow_live_send: bool
    live_send_blocked: bool
    blocked_reason: str | None = None
    flood_guard_applied: bool
    max_age_hours: int | None = None
    limit: int | None = None
    enabled_channels: list[str] = Field(default_factory=list)
    targets: list[BroadcastPreviewTarget] = Field(default_factory=list)
    total_games: int = 0


class BroadcastExecuteResponse(BaseModel):
    """Result returned after executing a manual Broadcast Now sweep."""

    dry_run: Literal[False] = False
    override_flood_guard: bool
    report: BroadcastSweepReport
