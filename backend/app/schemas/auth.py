"""Pydantic v2 schemas for admin authentication."""

from pydantic import BaseModel, Field


class AdminLoginRequest(BaseModel):
    """Admin credential payload submitted to the login endpoint."""

    username: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=1, max_length=256)


class TokenResponse(BaseModel):
    """JWT bearer token returned upon successful admin authentication."""

    access_token: str
    token_type: str = "bearer"
    expires_in_minutes: int
