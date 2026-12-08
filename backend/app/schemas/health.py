"""Pydantic v2 schemas for public health and admin channel health endpoints."""

from datetime import datetime

from pydantic import BaseModel, Field

from app.channels.base import ChannelHealth, ChannelStatus


class HealthResponse(BaseModel):
    """System liveness and readiness status without exposing secrets."""

    status: str
    app_name: str
    environment: str
    database_ok: bool
    ai_configured: bool
    channels: dict[str, ChannelStatus] = Field(default_factory=dict)
    timestamp: datetime


class AdminChannelsHealthResponse(BaseModel):
    """Detailed per-channel readiness payload for authenticated admins only."""

    checked_at: datetime
    channels: list[ChannelHealth] = Field(default_factory=list)
