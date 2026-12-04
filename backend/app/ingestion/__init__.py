"""Official giveaway source adapters, normalization, and deduplication."""

from typing import Any

from app.ingestion.base import NormalizedGame, RawGameItem, Source, SourceFetchError
from app.ingestion.cheapshark import CheapSharkSource
from app.ingestion.dedup import SOURCE_PRIORITY, deduplicate_batch, merge_normalized_games
from app.ingestion.gamerpower import GamerPowerSource
from app.ingestion.normalizer import (
    canonicalize_store_filter,
    clean_display_title,
    normalize_raw_item,
    normalize_store,
    normalize_title,
    normalize_url,
    normalize_worth,
    parse_end_date,
    strip_html_tags,
)
from app.ingestion.rss import RSSSource

_PIPELINE_EXPORTS = frozenset(
    {
        "IngestionPipeline",
        "IngestionReport",
        "SourceRunStats",
        "build_default_sources",
    }
)


def __getattr__(name: str) -> Any:
    """Lazily resolve pipeline exports to avoid circular imports with repositories."""
    if name in _PIPELINE_EXPORTS:
        from app.ingestion import pipeline

        return getattr(pipeline, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

__all__ = [
    "CheapSharkSource",
    "GamerPowerSource",
    "IngestionPipeline",
    "IngestionReport",
    "NormalizedGame",
    "RSSSource",
    "RawGameItem",
    "SOURCE_PRIORITY",
    "Source",
    "SourceFetchError",
    "SourceRunStats",
    "build_default_sources",
    "canonicalize_store_filter",
    "clean_display_title",
    "deduplicate_batch",
    "merge_normalized_games",
    "normalize_raw_item",
    "normalize_store",
    "normalize_title",
    "normalize_url",
    "normalize_worth",
    "parse_end_date",
    "strip_html_tags",
]
