"""Pydantic v2 schema for the public health endpoint."""

from datetime import datetime

from pydantic import BaseModel


class HealthResponse(BaseModel):
    """System liveness and readiness status without exposing secrets."""

    status: str
    app_name: str
    environment: str
    database_ok: bool
    ai_configured: bool
    timestamp: datetime
