"""Pure offer classification and list-ranking helpers (API type primary + heuristic fallback)."""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal

if TYPE_CHECKING:
    from app.models.game import Game

logger = logging.getLogger("freeplay.core.ranking")

OfferCategory = Literal[
    "full_game_store",
    "store_content",
    "full_game_key",
    "early_access",
    "playtest_beta",
    "trial_temporary",
    "unclassified_game",
    "non_game",
]

DEFAULT_OFFER_RANK_ORDER: tuple[str, ...] = (
    "full_game_store",
    "full_game_key",
    "store_content",
    "early_access",
    "playtest_beta",
    "trial_temporary",
    "unclassified_game",
)
RANKABLE_CATEGORIES: frozenset[str] = frozenset(DEFAULT_OFFER_RANK_ORDER)
DEFAULT_LIST_SORT_MODE = "newest"
VALID_LIST_SORT_MODES: frozenset[str] = frozenset({"ending_soon_then_newest", "newest"})
DEFAULT_LIST_STORE_TIEBREAK: tuple[str, ...] = ("steam", "epic", "gog", "other")
VALID_LIST_ORDER_WITHIN_RANK: frozenset[str] = frozenset({"time", "store_then_time"})
ENDING_SOON_WINDOW_HOURS = 48

CATEGORY_LABELS: dict[str, str] = {
    "full_game_store": "Full game",
    "store_content": "DLC",
    "full_game_key": "Key",
    "early_access": "Early Access",
    "playtest_beta": "Playtest",
    "trial_temporary": "Trial",
    "unclassified_game": "Game",
    "non_game": "Non-game",
}

CATEGORY_PLURALS: dict[str, str] = {
    "full_game_store": "full games",
    "store_content": "DLC/packs",
    "full_game_key": "keys",
    "early_access": "early access",
    "playtest_beta": "playtests/betas",
    "trial_temporary": "trials",
    "unclassified_game": "other games",
}

CATEGORY_SINGULARS: dict[str, str] = {
    "full_game_store": "full game",
    "store_content": "DLC/pack",
    "full_game_key": "key",
    "early_access": "early access",
    "playtest_beta": "playtest/beta",
    "trial_temporary": "trial",
    "unclassified_game": "other game",
}

CATEGORY_COMMAND_HINTS: dict[str, str] = {
    "full_game_store": "games",
    "full_game_key": "keys",
    "store_content": "dlc",
    "early_access": "early access",
    "playtest_beta": "playtests",
    "trial_temporary": "trials",
    "unclassified_game": "other",
}

_CATEGORY_WORD_MAP: dict[str, OfferCategory] = {
    "full game": "full_game_store",
    "full games": "full_game_store",
    "full_game_store": "full_game_store",
    "key": "full_game_key",
    "keys": "full_game_key",
    "full_game_key": "full_game_key",
    "dlc": "store_content",
    "dlcs": "store_content",
    "addon": "store_content",
    "addons": "store_content",
    "add-on": "store_content",
    "add-ons": "store_content",
    "expansion": "store_content",
    "expansions": "store_content",
    "loot": "store_content",
    "bonus": "store_content",
    "bonus code": "store_content",
    "bonus codes": "store_content",
    "pack": "store_content",
    "packs": "store_content",
    "store_content": "store_content",
    "early": "early_access",
    "early access": "early_access",
    "early_access": "early_access",
    "playtest": "playtest_beta",
    "playtests": "playtest_beta",
    "beta": "playtest_beta",
    "betas": "playtest_beta",
    "alpha": "playtest_beta",
    "alphas": "playtest_beta",
    "playtest_beta": "playtest_beta",
    "playtests/betas": "playtest_beta",
    "trial": "trial_temporary",
    "trials": "trial_temporary",
    "demo": "trial_temporary",
    "demos": "trial_temporary",
    "weekend": "trial_temporary",
    "free weekend": "trial_temporary",
    "trial_temporary": "trial_temporary",
    "unclassified_game": "unclassified_game",
}

_KNOWN_GAME_STORE_SLUGS: frozenset[str] = frozenset(
    {
        "epic",
        "steam",
        "gog",
        "itch",
        "ubisoft",
        "ea",
        "indiegala",
        "stove",
        "humble",
        "amazon",
        "microsoft",
        "battlenet",
        "fanatical",
        "greenmangaming",
    }
)

_NEEDS_BASE_GAME_RE = re.compile(
    r"\b(?:base\s+game(?:\s+[^.\n]{0,60})?\s+is\s+required|"
    r"requires\s+(?:the\s+)?base\s+game|base\s+game\s+required)\b",
    re.IGNORECASE,
)

# 1. non_game patterns (extensions, tools, and GamerPower self-promos)
_NON_GAME_TITLE_RE = re.compile(
    r"\b(?:(?:chrome|firefox|edge|safari|browser)\s+(?:extension|plugin|add-?on)|"
    r"giveaway\s+alerts|dungeonloot|"
    r"(?:companion|mobile|desktop)\s+app|"
    r"software\s+license|vpn\s+subscription|antivirus)\b",
    re.IGNORECASE,
)
_NON_GAME_SELF_PROMO_RE = re.compile(
    r"\b(?:the\s+gamerpower\s+team|we\s+created|gamerpower\s+giveaway\s+alerts|"
    r"our\s+chrome\s+extension|dungeonloot)\b",
    re.IGNORECASE,
)

# 2. playtest_beta patterns (takes precedence over early_access & full_game_key)
_PLAYTEST_BETA_RE = re.compile(
    r"\b(?:playtest|closed\s+beta|open\s+beta|beta\s+test|beta\s+key|"
    r"closed\s+alpha|open\s+alpha|alpha\s+test|tech\s+test|stress\s+test)\b|"
    r"[\(\[]\s*(?:beta|alpha|playtest)\s*[\)\]]",
    re.IGNORECASE,
)

# 3. trial_temporary patterns
_TRIAL_RE = re.compile(
    r"\b(?:free\s+weekend|free\s+play\s+days?|free\s+trial|"
    r"trial\s+version|playable\s+demo|\bdemo\b|weekend\s+trial)\b",
    re.IGNORECASE,
)

# 4. store_content patterns (DLC, expansions, packs, in-game loot, bonus codes, cosmetics)
_STORE_CONTENT_TITLE_RE = re.compile(
    r"\b(?:dlc|expansion|add-?on|season\s+pass|bonus\s+code|"
    r"in-game\s+(?:loot|item|content|currency|reward|bundle)|"
    r"cosmetics?|skins?|outfits?|soundtrack|artbook)\b|"
    r"\b(?:train|costume|skin|memory|holiday|starter|booster|loot|item|dlc|"
    r"weapon|character|hero|celebration|anniversary|content|expansion|bonus)\s+pack\b|"
    r"[:\-–—]\s*[^:\n]{0,80}\bpack\b"
    r"(?:\s*[\(\[]\s*[a-z0-9.\s&/-]+\s*[\)\]])*"
    r"(?:\s+(?:steam|epic|gog|pc|ubisoft))?"
    r"(?:\s+(?:free\s+)?(?:giveaway|key|dlc))?\s*$",
    re.IGNORECASE,
)
_STORE_CONTENT_DESC_RE = re.compile(
    r"\(dlc\)|\bdlc\s+content\b|\bthis\s+dlc\b|"
    r"\bin-game\s+(?:loot|item|gear|outfits?|currency|reward|goodies)\b|"
    r"\bbonus\s+code\b|\bholiday\s+ops\b",
    re.IGNORECASE,
)

# 5. early_access pattern
_EARLY_ACCESS_RE = re.compile(r"\bearly\s+access\b", re.IGNORECASE)

# 6. full_game_key patterns (third-party key giveaways vs direct storefront grants)
_KEY_TITLE_RE = re.compile(
    r"\bkey\s+giveaway\b|\b(?:steam|gog|epic|ubisoft)\s+key\b",
    re.IGNORECASE,
)
_KEY_DESC_RE = re.compile(
    r"\bvia\s+(?:fanatical|humble|alienware|steelseries|gleam|"
    r"intel\s+gaming\s+access|lenovo\s+legion)\b|"
    r"\balienware\s+(?:arena|account)\b|\bsteelseries\s+gg\b|"
    r"\barena\s+reward\s+points\b|\bactivate\s+a\s+product\s+on\s+steam\b|"
    r"\bredeem\s+your\s+(?:steam|gog|epic)\s+key\b",
    re.IGNORECASE,
)

# 7. full_game_store description cue
_DIRECT_STORE_DESC_RE = re.compile(
    r"\b(?:add\s+to\s+your\s+library|free\s+to\s+keep|download\s+or\s+claim)\b",
    re.IGNORECASE,
)

_classifier_disagreement_count = 0
_logged_disagreement_keys: set[int | tuple[str, str]] = set()


def get_classifier_disagreement_count() -> int:
    """Return process-wide count of unique API-type vs heuristic classifier disagreements."""
    return _classifier_disagreement_count


def reset_classifier_disagreement_count() -> None:
    """Reset process-wide disagreement counter and logged-ID dedup set (for tests)."""
    global _classifier_disagreement_count
    _classifier_disagreement_count = 0
    _logged_disagreement_keys.clear()


def _record_disagreement(
    game: Game,
    *,
    raw_api: str,
    assigned: str,
    heuristic_cat: str,
    detail: str = "",
) -> None:
    """Log classifier_disagreement at INFO once per game ID per process (DEBUG on repeats)."""
    global _classifier_disagreement_count
    game_id = getattr(game, "id", None)
    key: int | tuple[str, str] = (
        int(game_id) if game_id is not None else ((game.title or "").strip(), raw_api.lower())
    )
    suffix = f" ({detail})" if detail else ""
    msg = (
        "classifier_disagreement: game_id=%s title=%r api_type=%r assigned=%s heuristic=%s%s"
    )
    if key not in _logged_disagreement_keys:
        _logged_disagreement_keys.add(key)
        _classifier_disagreement_count += 1
        logger.info(msg, game_id, game.title, raw_api, assigned, heuristic_cat, suffix)
    else:
        logger.debug(msg, game_id, game.title, raw_api, assigned, heuristic_cat, suffix)


@dataclass(frozen=True)
class OfferClassification:
    """Deterministic classification result for a single giveaway offer."""

    category: OfferCategory
    reason: str
    needs_base_game: bool = False
    signal_source: Literal["api_type", "heuristic"] = "heuristic"
    api_type: str | None = None
    heuristic_category: OfferCategory | None = None
    disagreed: bool = False

    @property
    def label(self) -> str:
        """Short display category label without base-game qualifier."""
        return CATEGORY_LABELS.get(self.category, "Game")

    @property
    def short_label(self) -> str:
        """Compact display badge for list items (adds base-game hint when needed)."""
        if self.category == "store_content" and self.needs_base_game:
            return "DLC (needs base game)"
        return self.label


@dataclass(frozen=True)
class RankedOffer:
    """One ranked offer pairing a Game ORM row with its OfferClassification and listed_time."""

    game: Game
    classification: OfferClassification
    rank_index: int
    listed_time: datetime | None = None
    listed_time_source: str = "first_seen"


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def detect_needs_base_game(description_raw: str | None) -> bool:
    """Return True when description text states the base game is required."""
    return bool(description_raw and _NEEDS_BASE_GAME_RE.search(description_raw))


def classify_offer_heuristic(game: Game) -> OfferClassification:
    """Classify an offer strictly from stored title, description, store, and source fields."""
    from app.ai.fallback import has_xbox_title_tag, resolve_display_store_slug

    title = (game.title or "").strip()
    desc = (game.description_raw or "").strip()
    needs_base = detect_needs_base_game(desc)

    if _NON_GAME_TITLE_RE.search(title) or _NON_GAME_SELF_PROMO_RE.search(desc):
        reason = (
            "GamerPower self-promotion text"
            if _NON_GAME_SELF_PROMO_RE.search(f"{title} {desc}")
            else "Browser extension, app, or tool giveaway"
        )
        return OfferClassification(
            category="non_game",
            reason=reason,
            needs_base_game=False,
            signal_source="heuristic",
            heuristic_category="non_game",
        )

    if _PLAYTEST_BETA_RE.search(title) or _PLAYTEST_BETA_RE.search(desc):
        return OfferClassification(
            category="playtest_beta",
            reason="Playtest, beta, or alpha build access",
            needs_base_game=False,
            signal_source="heuristic",
            heuristic_category="playtest_beta",
        )

    if _TRIAL_RE.search(title) or _TRIAL_RE.search(desc):
        return OfferClassification(
            category="trial_temporary",
            reason="Temporary free weekend, trial, or demo",
            needs_base_game=False,
            signal_source="heuristic",
            heuristic_category="trial_temporary",
        )

    if (
        _STORE_CONTENT_TITLE_RE.search(title)
        or _STORE_CONTENT_DESC_RE.search(desc)
        or needs_base
    ):
        return OfferClassification(
            category="store_content",
            reason="DLC, pack, bonus code, or in-game content",
            needs_base_game=needs_base,
            signal_source="heuristic",
            heuristic_category="store_content",
        )

    if _EARLY_ACCESS_RE.search(title) or _EARLY_ACCESS_RE.search(desc):
        return OfferClassification(
            category="early_access",
            reason="Early access giveaway",
            needs_base_game=False,
            signal_source="heuristic",
            heuristic_category="early_access",
        )

    if _KEY_TITLE_RE.search(title) or _KEY_DESC_RE.search(desc):
        return OfferClassification(
            category="full_game_key",
            reason="Third-party game key giveaway",
            needs_base_game=False,
            signal_source="heuristic",
            heuristic_category="full_game_key",
        )

    display_store = resolve_display_store_slug(game.store, title)
    if (
        display_store in _KNOWN_GAME_STORE_SLUGS
        or has_xbox_title_tag(title)
        or game.source == "cheapshark"
        or _DIRECT_STORE_DESC_RE.search(desc)
    ):
        reason = (
            "Microsoft Store (Xbox) PC giveaway"
            if has_xbox_title_tag(title) and display_store not in _KNOWN_GAME_STORE_SLUGS
            else f"Direct storefront giveaway ({display_store})"
        )
        return OfferClassification(
            category="full_game_store",
            reason=reason,
            needs_base_game=False,
            signal_source="heuristic",
            heuristic_category="full_game_store",
        )

    return OfferClassification(
        category="unclassified_game",
        reason="No strong store, key, DLC, playtest, or trial marker found",
        needs_base_game=False,
        signal_source="heuristic",
        heuristic_category="unclassified_game",
    )


def _map_api_type(
    api_type: str,
    heuristic: OfferClassification,
) -> tuple[OfferCategory, str, bool] | None:
    """Resolve authoritative API type alongside heuristic detail (returns None if unknown)."""
    norm = api_type.strip().lower()
    h_cat = heuristic.category

    if norm == "other":
        return (
            "non_game",
            "GamerPower API type 'Other'",
            h_cat != "non_game",
        )
    if norm in {"dlc", "loot", "in-game loot"}:
        return (
            "store_content",
            f"GamerPower API type '{api_type.strip()}'",
            h_cat != "store_content",
        )
    if norm == "beta":
        return (
            "playtest_beta",
            "GamerPower API type 'Beta'",
            h_cat != "playtest_beta",
        )
    if norm == "early access":
        resolved: OfferCategory = "playtest_beta" if h_cat == "playtest_beta" else "early_access"
        disagreed = h_cat not in {"early_access", "playtest_beta"}
        return (
            resolved,
            f"GamerPower API type '{api_type.strip()}'"
            + (" (playtest marker)" if resolved == "playtest_beta" else ""),
            disagreed,
        )
    if norm == "game":
        if h_cat == "trial_temporary":
            return ("trial_temporary", "GamerPower API 'Game' refined as trial/demo", False)
        if h_cat == "full_game_key":
            return ("full_game_key", "GamerPower API 'Game' refined as third-party key", False)
        disagreed = h_cat not in {"full_game_store", "full_game_key", "trial_temporary"}
        return ("full_game_store", "GamerPower API type 'Game'", disagreed)
    return None


def classify_offer(
    game: Game,
    *,
    api_type: str | None = None,
) -> OfferClassification:
    """Classify a giveaway using stored API type first, falling back to title/text heuristics."""
    heuristic = classify_offer_heuristic(game)
    raw_api = (api_type or "").strip() or None

    # GamerPower self-promotions & browser extensions stay excluded even if mis-tagged upstream.
    if heuristic.category == "non_game":
        disagreed = raw_api is not None and raw_api.lower() != "other"
        if disagreed and raw_api is not None:
            _record_disagreement(
                game,
                raw_api=raw_api,
                assigned="non_game",
                heuristic_cat="non_game",
                detail=f"non_game override: {heuristic.reason}",
            )
        return OfferClassification(
            category="non_game",
            reason=heuristic.reason,
            needs_base_game=False,
            signal_source="heuristic" if raw_api is None else "api_type",
            api_type=raw_api,
            heuristic_category="non_game",
            disagreed=disagreed,
        )

    if raw_api is not None:
        mapped = _map_api_type(raw_api, heuristic)
        if mapped is not None:
            category, reason, disagreed = mapped
            if disagreed:
                _record_disagreement(
                    game,
                    raw_api=raw_api,
                    assigned=category,
                    heuristic_cat=heuristic.category,
                )
            return OfferClassification(
                category=category,
                reason=reason,
                needs_base_game=(
                    heuristic.needs_base_game if category == "store_content" else False
                ),
                signal_source="api_type",
                api_type=raw_api,
                heuristic_category=heuristic.category,
                disagreed=disagreed,
            )

    return OfferClassification(
        category=heuristic.category,
        reason=heuristic.reason,
        needs_base_game=heuristic.needs_base_game,
        signal_source="heuristic",
        api_type=raw_api,
        heuristic_category=heuristic.category,
        disagreed=False,
    )


def parse_offer_rank_order(raw: str | Sequence[str] | None) -> tuple[str, ...]:
    """Strictly parse and validate OFFER_RANK_ORDER (all 7 rankable categories exactly once)."""
    if raw is None:
        return DEFAULT_OFFER_RANK_ORDER
    tokens = (
        [part.strip() for part in raw.split(",")]
        if isinstance(raw, str)
        else [str(part).strip() for part in raw]
    )
    cleaned = [tok for tok in tokens if tok]
    if not cleaned:
        raise ValueError(
            "OFFER_RANK_ORDER must list all 7 categories exactly once: "
            f"{', '.join(DEFAULT_OFFER_RANK_ORDER)}."
        )

    seen: list[str] = []
    duplicates: list[str] = []
    unknown: list[str] = []
    for tok in cleaned:
        norm = tok.lower()
        if norm not in RANKABLE_CATEGORIES:
            unknown.append(tok)
        elif norm in seen:
            if norm not in duplicates:
                duplicates.append(norm)
        else:
            seen.append(norm)

    if unknown:
        raise ValueError(
            f"Invalid OFFER_RANK_ORDER category {', '.join(repr(u) for u in unknown)}. "
            f"Allowed (exactly once each): {', '.join(DEFAULT_OFFER_RANK_ORDER)}."
        )
    if duplicates:
        raise ValueError(
            f"Duplicate OFFER_RANK_ORDER category: {', '.join(duplicates)}. "
            "Each of the 7 categories must appear exactly once."
        )
    missing = [cat for cat in DEFAULT_OFFER_RANK_ORDER if cat not in seen]
    if missing:
        raise ValueError(
            f"OFFER_RANK_ORDER is missing categories: {', '.join(missing)}. "
            "Each of the 7 categories must appear exactly once."
        )
    return tuple(seen)


def parse_store_tiebreak(raw: str | Sequence[str] | None) -> tuple[str, ...]:
    """Parse LIST_STORE_TIEBREAK into lowercase store slugs, deduplicated with 'other' fallback."""
    if raw is None:
        return DEFAULT_LIST_STORE_TIEBREAK
    tokens = (
        [part.strip().lower() for part in raw.split(",")]
        if isinstance(raw, str)
        else [str(part).strip().lower() for part in raw]
    )
    cleaned = [tok for tok in tokens if tok]
    if not cleaned:
        raise ValueError(
            "LIST_STORE_TIEBREAK cannot be empty; "
            f"default is '{','.join(DEFAULT_LIST_STORE_TIEBREAK)}'."
        )
    seen: list[str] = []
    for tok in cleaned:
        if tok not in seen:
            seen.append(tok)
    if "other" not in seen:
        seen.append("other")
    return tuple(seen)


def resolve_category_word(raw: str | None) -> OfferCategory | None:
    """Map a user-typed category keyword (e.g. 'playtests', 'dlc', 'keys') to a category."""
    if not raw:
        return None
    norm = re.sub(r"\s+", " ", raw.strip().lower())
    return _CATEGORY_WORD_MAP.get(norm)


def format_also_available_note(
    hidden_counts: Mapping[str, int] | None,
    *,
    store_slug: str | None = None,
    rank_order: Sequence[str] | str | None = None,
) -> str | None:
    """Build a concise footer note summarizing hidden categories past the list cap."""
    if not hidden_counts:
        return None
    order_tuple = parse_offer_rank_order(rank_order)
    ordered_cats = [cat for cat in order_tuple if hidden_counts.get(cat, 0) > 0]
    for cat, count in hidden_counts.items():
        if count > 0 and cat not in ordered_cats:
            ordered_cats.append(cat)
    if not ordered_cats:
        return None

    segments: list[str] = []
    for cat in ordered_cats:
        count = hidden_counts[cat]
        noun = CATEGORY_SINGULARS.get(cat, "item") if count == 1 else CATEGORY_PLURALS.get(cat, "items")
        segments.append(f"{count} {noun}")

    hint_cat = next(
        (cat for cat in ordered_cats if cat not in {"full_game_store", "unclassified_game"}),
        None,
    )
    if hint_cat:
        hint_word = CATEGORY_COMMAND_HINTS.get(hint_cat, hint_cat)
        cmd = f"/latest {store_slug} {hint_word}" if store_slug else f"/latest {hint_word}"
        return f"Also available: {', '.join(segments)} (try {cmd})."
    return f"Also available: {', '.join(segments)}."


def _safe_epoch_seconds(value: datetime | None, *, fallback: float = 0.0) -> float:
    if value is None:
        return fallback
    return _as_utc(value).timestamp()


def _store_tiebreak_rank(game: Game, tiebreak_map: Mapping[str, int]) -> int:
    """Return store tie-break rank using display store slug (falls back to 'other')."""
    from app.ai.fallback import resolve_display_store_slug

    slug = resolve_display_store_slug(game.store, game.title or "")
    other_rank = tiebreak_map.get("other", len(tiebreak_map))
    return tiebreak_map.get(slug, other_rank)


def resolve_sibling_api_types(
    games: Sequence[Game],
    api_types: Mapping[int, str | None] | None,
) -> dict[int, str | None]:
    """Inherit API type across active sibling rows sharing the same normalized title."""
    from app.ingestion.normalizer import normalize_title

    direct_map: dict[int, str | None] = {}
    by_norm_title: dict[str, str] = {}
    ordered_games = sorted(games, key=lambda row: int(getattr(row, "id", 0) or 0))
    for game in ordered_games:
        gid = int(getattr(game, "id", 0) or 0)
        raw = api_types.get(gid) if api_types is not None else None
        clean = (raw or "").strip() or None
        direct_map[gid] = clean
        if clean is not None and getattr(game, "status", "active") == "active":
            norm = (
                normalize_title(game.title or "")
                or (getattr(game, "normalized_title", "") or "").strip().lower()
            )
            if norm and norm not in by_norm_title:
                by_norm_title[norm] = clean

    resolved: dict[int, str | None] = {}
    for game in games:
        gid = int(getattr(game, "id", 0) or 0)
        if direct_map.get(gid) is not None:
            resolved[gid] = direct_map[gid]
            continue
        norm = (
            normalize_title(game.title or "")
            or (getattr(game, "normalized_title", "") or "").strip().lower()
        )
        resolved[gid] = by_norm_title.get(norm) if norm else None
    return resolved


def rank_offers(
    games: Sequence[Game],
    *,
    now: datetime | None = None,
    mode: str = DEFAULT_LIST_SORT_MODE,
    order_within_rank: str = "time",
    store_tiebreak: Sequence[str] | str | None = None,
    rank_order: Sequence[str] | str | None = None,
    api_types: Mapping[int, str | None] | None = None,
    listed_times: Mapping[int, datetime] | None = None,
    listed_time_sources: Mapping[int, str] | None = None,
    exclude_non_games: bool = True,
    log_unclassified: bool = True,
) -> list[RankedOffer]:
    """Classify and deterministically rank giveaways for list and query surfaces."""
    cutoff = _as_utc(now) if now is not None else datetime.now(UTC)
    soon_cutoff = cutoff + timedelta(hours=ENDING_SOON_WINDOW_HOURS)
    order_tuple = parse_offer_rank_order(rank_order)
    order_map = {cat: idx for idx, cat in enumerate(order_tuple)}
    tiebreak_tuple = parse_store_tiebreak(store_tiebreak)
    tiebreak_map = {slug: idx for idx, slug in enumerate(tiebreak_tuple)}

    eff_mode = (mode or DEFAULT_LIST_SORT_MODE).strip().lower()
    if eff_mode not in {"ending_soon_then_newest", "newest", "pure_newest", "ending"}:
        raise ValueError(
            f"Unsupported list sort mode '{mode}'. "
            "Allowed: ending_soon_then_newest, newest, pure_newest, ending."
        )
    eff_within = (order_within_rank or "time").strip().lower()
    if eff_within not in VALID_LIST_ORDER_WITHIN_RANK:
        allowed_within = ", ".join(sorted(VALID_LIST_ORDER_WITHIN_RANK))
        raise ValueError(
            f"Unsupported list order within rank '{order_within_rank}'. Allowed: {allowed_within}."
        )

    items: list[RankedOffer] = []
    unclassified_titles: list[str] = []
    effective_api_types = resolve_sibling_api_types(games, api_types)

    for game in games:
        api_type = effective_api_types.get(game.id)
        classification = classify_offer(game, api_type=api_type)
        if classification.category == "non_game":
            if exclude_non_games:
                continue
            rank_idx = len(order_tuple)
        else:
            rank_idx = order_map[classification.category]
            if classification.category == "unclassified_game":
                unclassified_titles.append(game.title)

        provided_listed = listed_times.get(game.id) if listed_times is not None else None
        if provided_listed is not None:
            listed_dt = _as_utc(provided_listed)
            listed_src = (
                listed_time_sources.get(game.id, "first_seen")
                if listed_time_sources is not None
                else "api_published"
            )
        else:
            listed_dt = _as_utc(game.first_seen) if game.first_seen is not None else cutoff
            listed_src = "first_seen"

        items.append(
            RankedOffer(
                game=game,
                classification=classification,
                rank_index=rank_idx,
                listed_time=listed_dt,
                listed_time_source=listed_src,
            )
        )

    if log_unclassified and unclassified_titles:
        logger.info(
            "offer_ranking unclassified_game count=%d titles=%s",
            len(unclassified_titles),
            unclassified_titles[:5],
        )

    def _sort_key(item: RankedOffer) -> tuple[Any, ...]:
        game = item.game
        listed_ts = _safe_epoch_seconds(item.listed_time, fallback=0.0)
        store_rank = _store_tiebreak_rank(game, tiebreak_map)
        game_id = int(getattr(game, "id", 0) or 0)
        end_dt = _as_utc(game.end_date) if game.end_date is not None else None

        if eff_mode == "newest":
            if eff_within == "store_then_time":
                return (item.rank_index, store_rank, -listed_ts, -game_id)
            return (item.rank_index, -listed_ts, store_rank, -game_id)

        if eff_mode == "pure_newest":
            return (-listed_ts, item.rank_index, store_rank, -game_id)

        if eff_mode == "ending":
            has_end = end_dt is not None
            end_ts = end_dt.timestamp() if end_dt is not None else float("inf")
            return (
                0 if has_end else 1,
                end_ts,
                item.rank_index,
                -listed_ts,
                store_rank,
                -game_id,
            )

        # "ending_soon_then_newest" — active deadlines within 48h surface first within rank.
        ending_soon = end_dt is not None and cutoff < end_dt <= soon_cutoff
        end_ts = end_dt.timestamp() if ending_soon and end_dt is not None else 0.0
        if eff_within == "store_then_time":
            return (
                item.rank_index,
                store_rank,
                0 if ending_soon else 1,
                end_ts,
                -listed_ts,
                -game_id,
            )
        return (
            item.rank_index,
            0 if ending_soon else 1,
            end_ts,
            -listed_ts,
            store_rank,
            -game_id,
        )

    return sorted(items, key=_sort_key)
