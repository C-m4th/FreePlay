"""Pydantic v2 schemas for public and internal game payloads."""

from datetime import datetime
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, ConfigDict, computed_field, field_validator

from app.ai.disclaimer import disclaimer_for
from app.ai.fallback import format_end_date, resolve_display_store_name
from app.core.display import (
    format_iso_utc,
    plain_source_label,
    resolve_platform_display,
    resolve_summary_display_fields,
    sanitize_claim_url,
    sanitize_image_url,
)
from app.core.ranking import OfferClassification, RankedOffer, classify_offer
from app.ingestion.normalizer import is_gamerpower_attributed_metadata

if TYPE_CHECKING:
    from app.models.game import Game


class GameRead(BaseModel):
    """Serialized representation of a free PC game giveaway with ready-to-render display fields."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    normalized_title: str
    store: str
    source: str
    source_id: str
    source_attribution: str | None = None
    claim_url: str | None = None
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
    offer_category: str = "unclassified_game"
    offer_category_label: str = "Game"
    needs_base_game: bool = False

    @field_validator("claim_url", mode="after")
    @classmethod
    def _validate_claim_url(cls, value: str | None) -> str | None:
        return sanitize_claim_url(value)

    @field_validator("image_url", mode="after")
    @classmethod
    def _validate_image_url(cls, value: str | None) -> str | None:
        return sanitize_image_url(value)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def store_display(self) -> str:
        """Human-readable display storefront label without mutating stored Game.store."""
        return resolve_display_store_name(self.store, self.title)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def platform_display(self) -> str | None:
        """Platform label with redundant store names stripped (None when nothing distinct remains)."""
        return resolve_platform_display(self.platforms, self.store, self.title)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def end_date_iso(self) -> str | None:
        """Strict UTC ISO-8601 end date ('...Z') for live countdown timers."""
        return format_iso_utc(self.end_date)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def end_date_display(self) -> str:
        """Human-readable UTC end date label (or 'Limited time' when absent)."""
        return format_end_date(self.end_date) or "Limited time"

    @computed_field  # type: ignore[prop-decorator]
    @property
    def summary_display(self) -> str:
        """Ready-to-render summary matching Telegram/Discord list formatting rules."""
        summary, _is_fb, _label, _badge = resolve_summary_display_fields(
            title=self.title,
            store=self.store,
            genres=self.genres,
            end_date=self.end_date,
            ai_summary=self.ai_summary,
            ai_is_fallback=self.ai_is_fallback,
            offer_category=self.offer_category,
            needs_base_game=self.needs_base_game,
        )
        return summary

    @computed_field  # type: ignore[prop-decorator]
    @property
    def summary_is_fallback(self) -> bool:
        """True when summary_display comes from deterministic store metadata rather than Gemini."""
        _summary, is_fb, _label, _badge = resolve_summary_display_fields(
            title=self.title,
            store=self.store,
            genres=self.genres,
            end_date=self.end_date,
            ai_summary=self.ai_summary,
            ai_is_fallback=self.ai_is_fallback,
            offer_category=self.offer_category,
            needs_base_game=self.needs_base_game,
        )
        return is_fb

    @computed_field  # type: ignore[prop-decorator]
    @property
    def summary_label(self) -> str:
        """Three-tier disclaimer string matching summary_display."""
        _summary, _is_fb, label, _badge = resolve_summary_display_fields(
            title=self.title,
            store=self.store,
            genres=self.genres,
            end_date=self.end_date,
            ai_summary=self.ai_summary,
            ai_is_fallback=self.ai_is_fallback,
            offer_category=self.offer_category,
            needs_base_game=self.needs_base_game,
        )
        return label

    @computed_field  # type: ignore[prop-decorator]
    @property
    def summary_badge(self) -> Literal["AI summary", "Store data"]:
        """Short provenance pill label for summary_display."""
        _summary, _is_fb, _label, badge = resolve_summary_display_fields(
            title=self.title,
            store=self.store,
            genres=self.genres,
            end_date=self.end_date,
            ai_summary=self.ai_summary,
            ai_is_fallback=self.ai_is_fallback,
            offer_category=self.offer_category,
            needs_base_game=self.needs_base_game,
        )
        return badge

    @computed_field  # type: ignore[prop-decorator]
    @property
    def is_gamerpower_attributed(self) -> bool:
        """True when stored metadata originates from GamerPower API or a gamerpower.com RSS feed."""
        source = (self.source or "").strip().lower()
        if source == "gamerpower":
            return True
        if source != "rss":
            return False
        return is_gamerpower_attributed_metadata(
            source=self.source,
            source_attribution=self.source_attribution,
            claim_url=self.claim_url,
        )

    @computed_field  # type: ignore[prop-decorator]
    @property
    def source_label(self) -> str:
        """Human-readable plain-text source name."""
        return plain_source_label(self.source)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def ai_disclaimer(self) -> str | None:
        """Disclaimer to display alongside ai_summary (AI vs template wording)."""
        if not self.ai_summary:
            return None
        return disclaimer_for(self.ai_is_fallback)

    @classmethod
    def from_classification(cls, game: "Game", classification: OfferClassification) -> "GameRead":
        """Build a GameRead populated with authoritative offer-classification fields."""
        base = cls.model_validate(game)
        return base.model_copy(
            update={
                "offer_category": classification.category,
                "offer_category_label": classification.short_label,
                "needs_base_game": classification.needs_base_game,
            }
        )

    @classmethod
    def from_ranked(cls, ranked: RankedOffer) -> "GameRead":
        """Build a GameRead directly from a RankedOffer."""
        return cls.from_classification(ranked.game, ranked.classification)

    @classmethod
    def from_game(cls, game: "Game", *, api_type: str | None = None) -> "GameRead":
        """Build a GameRead by classifying ``game`` with optional persisted API type."""
        return cls.from_classification(game, classify_offer(game, api_type=api_type))


class GameListResponse(BaseModel):
    """Paginated or filtered collection of game giveaways."""

    items: list[GameRead]
    total: int


class GameFacetsResponse(BaseModel):
    """Filter counts keyed by portal category tab IDs and store chip slugs."""

    total: int
    categories: dict[str, int]
    stores: dict[str, int]
