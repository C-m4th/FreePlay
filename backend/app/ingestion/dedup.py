"""Cross-source deduplication and metadata merging for normalized giveaways."""

from collections.abc import Sequence

from app.ingestion.base import NormalizedGame

SOURCE_PRIORITY: dict[str, int] = {
    "gamerpower": 3,
    "cheapshark": 2,
    "rss": 1,
}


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

    return primary.model_copy(
        update={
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
    """Collapse in-batch duplicates using claim_url_hash and (store, normalized_title)."""
    prioritized = sorted(
        enumerate(items),
        key=lambda pair: (-SOURCE_PRIORITY.get(pair[1].source, 0), pair[0]),
    )

    unique_items: list[NormalizedGame] = []
    by_url_hash: dict[str, int] = {}
    by_store_title: dict[tuple[str, str], int] = {}
    duplicates_dropped = 0

    for _orig_idx, item in prioritized:
        store_title_key = (item.store, item.normalized_title)
        existing_idx = by_url_hash.get(item.claim_url_hash)
        if existing_idx is None:
            existing_idx = by_store_title.get(store_title_key)

        if existing_idx is not None:
            unique_items[existing_idx] = merge_normalized_games(unique_items[existing_idx], item)
            by_url_hash.setdefault(item.claim_url_hash, existing_idx)
            by_store_title.setdefault(store_title_key, existing_idx)
            duplicates_dropped += 1
            continue

        new_idx = len(unique_items)
        unique_items.append(item)
        by_url_hash[item.claim_url_hash] = new_idx
        by_store_title[store_title_key] = new_idx

    return unique_items, duplicates_dropped
