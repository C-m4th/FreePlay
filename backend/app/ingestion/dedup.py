"""Cross-source deduplication and metadata merging for normalized giveaways."""

from collections.abc import Sequence

from app.ingestion.base import NormalizedGame
from app.ingestion.normalizer import (
    GENERIC_STORES,
    extract_gamerpower_slug,
    is_gamerpower_attributed_metadata,
)

SOURCE_PRIORITY: dict[str, int] = {
    "gamerpower": 3,
    "cheapshark": 2,
    "rss": 1,
}


def stores_are_compatible(
    store_a: str,
    store_b: str,
    *,
    both_gamerpower: bool = False,
) -> bool:
    """Allow cross-store merge only when stores match, one is generic, or both are GamerPower."""
    a = (store_a or "").strip().lower()
    b = (store_b or "").strip().lower()
    if a == b:
        return True
    if a in GENERIC_STORES or b in GENERIC_STORES:
        return True
    return both_gamerpower


def merge_string_lists(primary: Sequence[str], secondary: Sequence[str]) -> list[str]:
    """Merge two string sequences preserving order and case-insensitive uniqueness."""
    merged: list[str] = []
    seen: set[str] = set()
    for entry in (*primary, *secondary):
        cleaned = str(entry).strip()
        if not cleaned:
            continue
        key = cleaned.lower()
        if key not in seen:
            seen.add(key)
            merged.append(cleaned)
    return merged


def merge_normalized_games(
    primary: NormalizedGame,
    secondary: NormalizedGame,
) -> NormalizedGame:
    """Enrich a primary giveaway with non-conflicting metadata from a duplicate."""
    end_date = primary.end_date if primary.end_date is not None else secondary.end_date
    status = primary.status
    if primary.end_date is None and secondary.end_date is not None:
        status = secondary.status

    description_raw = (
        primary.description_raw
        if primary.description_raw.strip()
        else secondary.description_raw
    )
    resolved_store = primary.store
    if primary.store in GENERIC_STORES and secondary.store not in GENERIC_STORES:
        resolved_store = secondary.store

    return primary.model_copy(
        update={
            "store": resolved_store,
            "image_url": primary.image_url or secondary.image_url,
            "worth": primary.worth or secondary.worth,
            "end_date": end_date,
            "min_specs": primary.min_specs or secondary.min_specs,
            "description_raw": description_raw,
            "genres": merge_string_lists(primary.genres, secondary.genres),
            "platforms": merge_string_lists(primary.platforms, secondary.platforms),
            "status": status,
        }
    )


def deduplicate_batch(items: Sequence[NormalizedGame]) -> tuple[list[NormalizedGame], int]:
    """Collapse in-batch duplicates via url hash, GamerPower slug, or compatible title."""
    prioritized = sorted(
        enumerate(items),
        key=lambda pair: (-SOURCE_PRIORITY.get(pair[1].source, 0), pair[0]),
    )

    unique_items: list[NormalizedGame] = []
    by_url_hash: dict[str, int] = {}
    by_gp_slug: dict[str, int] = {}
    by_store_title: dict[tuple[str, str], int] = {}
    by_norm_title: dict[str, list[int]] = {}
    duplicates_dropped = 0

    for _orig_idx, item in prioritized:
        store_title_key = (item.store, item.normalized_title)
        gp_slug = extract_gamerpower_slug(item.claim_url)
        item_is_gp = is_gamerpower_attributed_metadata(
            source=item.source,
            source_attribution=item.source_attribution,
            claim_url=item.claim_url,
        )

        existing_idx = by_url_hash.get(item.claim_url_hash)
        if existing_idx is None and gp_slug is not None:
            existing_idx = by_gp_slug.get(gp_slug)
        if existing_idx is None:
            existing_idx = by_store_title.get(store_title_key)
        if existing_idx is None:
            for candidate_idx in by_norm_title.get(item.normalized_title, ()):
                candidate = unique_items[candidate_idx]
                cand_is_gp = is_gamerpower_attributed_metadata(
                    source=candidate.source,
                    source_attribution=candidate.source_attribution,
                    claim_url=candidate.claim_url,
                )
                if stores_are_compatible(
                    candidate.store,
                    item.store,
                    both_gamerpower=(cand_is_gp and item_is_gp),
                ):
                    existing_idx = candidate_idx
                    break

        if existing_idx is not None:
            merged = merge_normalized_games(unique_items[existing_idx], item)
            unique_items[existing_idx] = merged
            by_url_hash.setdefault(item.claim_url_hash, existing_idx)
            if gp_slug is not None:
                by_gp_slug.setdefault(gp_slug, existing_idx)
            by_store_title.setdefault(store_title_key, existing_idx)
            by_store_title.setdefault((merged.store, merged.normalized_title), existing_idx)
            duplicates_dropped += 1
            continue

        new_idx = len(unique_items)
        unique_items.append(item)
        by_url_hash[item.claim_url_hash] = new_idx
        if gp_slug is not None:
            by_gp_slug[gp_slug] = new_idx
        by_store_title[store_title_key] = new_idx
        by_norm_title.setdefault(item.normalized_title, []).append(new_idx)

    return unique_items, duplicates_dropped
