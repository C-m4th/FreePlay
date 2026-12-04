"""Pydantic v2 schemas for public and internal game payloads."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict


class GameRead(BaseModel):
    """Serialized representation of a free PC game giveaway."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    normalized_title: str
    store: str
    source: str
    source_id: str
    source_attribution: str | None = None
    claim_url: str
    image_url: str | None = None
    description_raw: str
    end_date: datetime | None = None
    worth: str | None = None
    genres: list[str]
    platforms: list[str]
    min_specs: str | None = None
    ai_summary: str | None = None
    ai_genre_tags: list[str]
    ai_is_fallback: bool
    first_seen: datetime
    updated_at: datetime
    status: str


class GameListResponse(BaseModel):
    """Paginated or filtered collection of game giveaways."""

    items: list[GameRead]
    total: int
