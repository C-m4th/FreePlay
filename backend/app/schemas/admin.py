"""Pydantic v2 schemas for protected admin summary, broadcast history, and manual broadcasts."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.broadcast.dispatcher import BroadcastSweepReport
from app.broadcast.service import BroadcastPreviewTarget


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
    confirm: bool = False
    channel_names: list[str] | None = None
    game_ids: list[int] | None = None
    override_flood_guard: bool = False
    max_age_hours: int | None = Field(default=None, ge=1, le=720)
    limit: int | None = Field(default=None, ge=1, le=25)
    retry_abandoned: bool = False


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
    games_by_channel: dict[str, list[int]] = Field(default_factory=dict)
    total_games: int = 0
    abandoned_retry_count: int = 0


class ChannelSweepSummary(BaseModel):
    """Per-channel outcome counts from one manual broadcast execution."""

    channel_name: str
    sent: int = 0
    failed: int = 0
    abandoned: int = 0
    deferred: int = 0
    skipped: int = 0


class BroadcastExecuteResponse(BaseModel):
    """Result returned after executing a manual Broadcast Now sweep."""

    dry_run: Literal[False] = False
    override_flood_guard: bool
    report: BroadcastSweepReport
    channel_summaries: list[ChannelSweepSummary] = Field(default_factory=list)
