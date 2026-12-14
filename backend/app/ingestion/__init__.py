"""Official giveaway source adapters, normalization, and deduplication."""

from typing import Any

from app.ingestion.base import (
    NormalizedGame,
    RawGameItem,
    SnapshotEntry,
    Source,
    SourceActiveSnapshot,
    SourceFetchError,
)
from app.ingestion.cheapshark import CheapSharkSource
from app.ingestion.dedup import (
    SOURCE_PRIORITY,
    deduplicate_batch,
    merge_normalized_games,
)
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
_RECONCILER_EXPORTS = frozenset(
    {
        "RECONCILE_SOURCES",
        "ReconcileCandidate",
        "ReconcileReport",
        "StoredReconcileState",
        "VisibilityContext",
        "extract_past_description_deadline",
        "filter_public_games",
        "is_game_publicly_visible",
        "is_suspect_by_description",
        "load_confirmed_game_ids",
        "load_latest_source_state",
        "match_normalized_item_in_snapshot",
        "reconcile_snapshots",
    }
)


def __getattr__(name: str) -> Any:
    """Lazily resolve pipeline/reconciler exports to avoid circular imports with repositories."""
    if name in _PIPELINE_EXPORTS:
        from app.ingestion import pipeline

        return getattr(pipeline, name)
    if name in _RECONCILER_EXPORTS:
        from app.ingestion import reconciler

        return getattr(reconciler, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

__all__ = [
    "RECONCILE_SOURCES",
    "SOURCE_PRIORITY",
    "CheapSharkSource",
    "GamerPowerSource",
    "IngestionPipeline",
    "IngestionReport",
    "NormalizedGame",
    "RSSSource",
    "RawGameItem",
    "ReconcileCandidate",
    "ReconcileReport",
    "SnapshotEntry",
    "Source",
    "SourceActiveSnapshot",
    "SourceFetchError",
    "SourceRunStats",
    "StoredReconcileState",
    "VisibilityContext",
    "build_default_sources",
    "canonicalize_store_filter",
    "clean_display_title",
    "deduplicate_batch",
    "extract_past_description_deadline",
    "filter_public_games",
    "is_game_publicly_visible",
    "is_suspect_by_description",
    "load_confirmed_game_ids",
    "load_latest_source_state",
    "match_normalized_item_in_snapshot",
    "merge_normalized_games",
    "normalize_raw_item",
    "normalize_store",
    "normalize_title",
    "normalize_url",
    "normalize_worth",
    "parse_end_date",
    "reconcile_snapshots",
    "strip_html_tags",
]
