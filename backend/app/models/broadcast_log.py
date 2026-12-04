"""SQLAlchemy 2.x model tracking per-channel broadcast delivery and idempotency."""

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import Base
from app.models.game import utc_now

if TYPE_CHECKING:
    from app.models.game import Game


class BroadcastLog(Base):
    """Records each channel broadcast attempt so games are never double-posted."""

    __tablename__ = "broadcast_logs"
    __table_args__ = (
        UniqueConstraint("game_id", "channel_name", name="uq_broadcast_game_channel"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    game_id: Mapped[int] = mapped_column(
        ForeignKey("games.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    channel_name: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    sent_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    game: Mapped["Game"] = relationship(back_populates="broadcast_logs")
