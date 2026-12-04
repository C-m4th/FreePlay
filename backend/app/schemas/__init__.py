"""Pydantic v2 API schema exports."""

from app.schemas.auth import AdminLoginRequest, TokenResponse
from app.schemas.game import GameListResponse, GameRead
from app.schemas.health import HealthResponse

__all__ = [
    "AdminLoginRequest",
    "GameListResponse",
    "GameRead",
    "HealthResponse",
    "TokenResponse",
]
