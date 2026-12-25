"""Pydantic v2 schemas for the grounded chat endpoint."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ChatRequest(BaseModel):
    """Incoming question, optionally scoped to one giveaway."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    question: str = Field(min_length=1, max_length=500)
    game_id: int | None = Field(default=None, ge=1)


class ChatResponse(BaseModel):
    """Grounded answer. Fallback reasons are logged server-side, never exposed."""

    answer: str
    status: Literal["answered", "not_in_metadata", "off_topic", "blocked"]
    game_ids: list[int]
    is_fallback: bool
    disclaimer: str
    claim_urls: list[str] = Field(default_factory=list)
