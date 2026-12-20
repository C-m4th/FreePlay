"""Common source interface, errors, and DTO models for giveaway ingestion."""

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime

import httpx
from pydantic import BaseModel, ConfigDict, Field

from app.core.config import Settings


class SourceFetchError(Exception):
    """Raised when an official source adapter cannot retrieve or parse data."""

    def __init__(
        self,
        source_name: str,
        reason: str,
        *,
        retryable: bool = True,
    ) -> None:
        self.source_name = source_name
        self.reason = reason
        self.retryable = retryable
        super().__init__(f"[{source_name}] {reason}")


class RawGameItem(BaseModel):
    """Raw giveaway item returned by a source adapter prior to normalization."""

    model_config = ConfigDict(extra="ignore")

    source: str
    source_id: str
    source_attribution: str
    title: str
    store_hint: str | None = None
    claim_url: str
    image_url: str | None = None
    description_raw: str = ""
    end_date_raw: str | datetime | None = None
    worth_raw: str | None = None
    genres_raw: list[str] = Field(default_factory=list)
    platforms_raw: list[str] = Field(default_factory=list)
    min_specs: str | None = None
    status_raw: str | None = None
    item_type: str | None = None
    published_date: datetime | None = None


class NormalizedGame(BaseModel):
    """Canonical giveaway payload ready for deduplication and DB persistence."""

    title: str
    normalized_title: str
    store: str
    source: str
    source_id: str
    source_attribution: str | None = None
    claim_url: str
    claim_url_hash: str
    image_url: str | None = None
    description_raw: str = ""
    end_date: datetime | None = None
    worth: str | None = None
    genres: list[str] = Field(default_factory=list)
    platforms: list[str] = Field(default_factory=list)
    min_specs: str | None = None
    status: str = "active"


class SnapshotEntry(BaseModel):
    """Lightweight representation of one active giveaway in a full official API poll."""

    source_id: str = ""
    slug: str | None = None
    item_type: str | None = None
    end_date: datetime | None = None
    published_date: datetime | None = None
    title: str | None = None


class SourceActiveSnapshot(BaseModel):
    """Complete active-offer snapshot captured from one successful official API poll."""

    source: str
    active_count: int = 0
    active_ids: set[str] = Field(default_factory=set)
    active_slugs: set[str] = Field(default_factory=set)
    entries_by_id: dict[str, SnapshotEntry] = Field(default_factory=dict)
    entries_by_slug: dict[str, SnapshotEntry] = Field(default_factory=dict)


class Source(ABC):
    """Abstract contract implemented by every official FreePlay giveaway source."""

    last_active_snapshot: SourceActiveSnapshot | None = None

    @property
    @abstractmethod
    def name(self) -> str:
        """Return the canonical identifier of this ingestion source."""

    @abstractmethod
    async def fetch(self, client: httpx.AsyncClient | None = None) -> list[RawGameItem]:
        """Fetch raw giveaway items from the official source API or feed."""


@asynccontextmanager
async def open_http_client(
    settings: Settings,
    client: httpx.AsyncClient | None = None,
) -> AsyncIterator[httpx.AsyncClient]:
    """Yield an injected AsyncClient or create a configured temporary client."""
    if client is not None:
        yield client
        return

    async with httpx.AsyncClient(
        timeout=settings.http_timeout_seconds,
        headers={"User-Agent": settings.user_agent},
        follow_redirects=True,
    ) as managed_client:
        yield managed_client
