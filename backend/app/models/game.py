"""SQLAlchemy 2.x model for aggregated and AI-enriched free PC game giveaways."""

import hashlib
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    JSON,
    Boolean,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import Base, UTCDateTime

if TYPE_CHECKING:
    from app.models.ai_call_log import AICallLog
    from app.models.broadcast_log import BroadcastLog


def utc_now() -> datetime:
    """Return the current timezone-aware UTC timestamp."""
    return datetime.now(UTC)


def compute_url_hash(url: str) -> str:
    """Return a fixed 64-char SHA-256 hex digest for claim URL deduplication.

    Storing a fixed-length hash lets both SQLite and MySQL enforce a UNIQUE index
    without hitting MySQL InnoDB's index-length limit on long TEXT URLs.
    """
    return hashlib.sha256(url.strip().encode("utf-8")).hexdigest()


class Game(Base):
    """Unified free PC game giveaway record aggregated from permitted sources."""

    __tablename__ = "games"
    __table_args__ = (
        UniqueConstraint("store", "normalized_title", name="uq_game_store_norm_title"),
        UniqueConstraint("claim_url_hash", name="uq_game_claim_url_hash"),
        Index("ix_games_status_end_date", "status", "end_date"),
        Index("ix_games_status_store", "status", "store"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    normalized_title: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    store: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    source: Mapped[str] = mapped_column(String(64), nullable=False)
    source_id: Mapped[str] = mapped_column(String(128), nullable=False)
    source_attribution: Mapped[str | None] = mapped_column(String(255), nullable=True)

    claim_url: Mapped[str] = mapped_column(Text, nullable=False)
    claim_url_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    image_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    description_raw: Mapped[str] = mapped_column(Text, nullable=False, default="")

    end_date: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True, index=True)
    worth: Mapped[str | None] = mapped_column(String(32), nullable=True)
    genres: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    platforms: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    min_specs: Mapped[str | None] = mapped_column(Text, nullable=True)

    ai_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    ai_genre_tags: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    ai_is_fallback: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    first_seen: Mapped[datetime] = mapped_column(
        UTCDateTime(), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), nullable=False, default=utc_now, onupdate=utc_now
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="active", index=True)

    broadcast_logs: Mapped[list["BroadcastLog"]] = relationship(
        back_populates="game",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    ai_call_logs: Mapped[list["AICallLog"]] = relationship(
        back_populates="game",
        passive_deletes=True,
    )
