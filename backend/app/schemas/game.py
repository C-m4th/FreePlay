"""Pydantic v2 schemas for public and internal game payloads."""

from datetime import datetime
from typing import TYPE_CHECKING

from pydantic import BaseModel, ConfigDict, computed_field

from app.ai.disclaimer import disclaimer_for
from app.ai.fallback import resolve_display_store_name
from app.core.ranking import OfferClassification, RankedOffer, classify_offer

if TYPE_CHECKING:
    from app.models.game import Game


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
    offer_category: str = "unclassified_game"
    offer_category_label: str = "Game"
    needs_base_game: bool = False

    @computed_field  # type: ignore[prop-decorator]
    @property
    def store_display(self) -> str:
        """Human-readable display storefront label without mutating stored Game.store."""
        return resolve_display_store_name(self.store, self.title)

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
