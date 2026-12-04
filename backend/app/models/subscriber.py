"""SQLAlchemy 2.x model for privacy-preserving messaging channel subscribers."""

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, DateTime, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base
from app.models.game import utc_now


class Subscriber(Base):
    """Stores only platform chat/channel/guild IDs and store preferences.

    Privacy-by-design: no personal names, emails, or phone numbers are collected
    or stored for Telegram/Discord notifications. `/unsubscribe` hard-deletes rows.
    """

    __tablename__ = "subscribers"
    __table_args__ = (
        UniqueConstraint("platform", "chat_id", name="uq_subscriber_platform_chat"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    platform: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    chat_id: Mapped[str] = mapped_column(String(128), nullable=False)
    preferences: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
