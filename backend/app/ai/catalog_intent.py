"""Deterministic detection and plain-text formatting for catalog listing queries."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from app.ai.fallback import (
    format_end_date,
    resolve_display_store_name,
    store_display_name,
)
from app.ai.guardrails import (
    MAX_QUESTION_CHARS,
    detect_prompt_injection,
    normalize_text,
)
from app.core.ranking import (
    CATEGORY_PLURALS,
    OfferClassification,
    classify_offer,
    format_also_available_note,
    resolve_category_word,
)
from app.models.game import Game

CATALOG_LIST_LIMIT = 5

_STORE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("epic", re.compile(r"\b(?:epic(?:\s*games?(?:\s+store)?)?|egs)\b", re.IGNORECASE)),
    ("steam", re.compile(r"\bsteam(?!\s+deck\b)\b", re.IGNORECASE)),
    ("gog", re.compile(r"\bgog(?:\.com)?\b", re.IGNORECASE)),
    ("itch", re.compile(r"\bitch(?:\.?io)?\b", re.IGNORECASE)),
    ("indiegala", re.compile(r"\bindie\s*gala\b", re.IGNORECASE)),
    ("stove", re.compile(r"\bstove\b", re.IGNORECASE)),
    ("ubisoft", re.compile(r"\b(?:ubisoft(?:\s+connect)?|uplay)\b", re.IGNORECASE)),
    ("drm-free", re.compile(r"\bdrm[-\s]?free\b", re.IGNORECASE)),
    ("humble", re.compile(r"\bhumble(?:\s+(?:bundle|store|games?))?\b", re.IGNORECASE)),
    ("ea", re.compile(r"\b(?:ea(?:\s+app)?|origin)\b", re.IGNORECASE)),
    ("fanatical", re.compile(r"\bfanatical\b", re.IGNORECASE)),
    ("greenmangaming", re.compile(r"\b(?:green\s*man\s*gaming|gmg)\b", re.IGNORECASE)),
    ("battlenet", re.compile(r"\b(?:battle\.?net|blizzard)\b", re.IGNORECASE)),
    ("amazon", re.compile(r"\b(?:prime\s+gaming|amazon(?:\s+games)?)\b", re.IGNORECASE)),
    ("microsoft", re.compile(r"\b(?:microsoft\s+store|xbox\s+pc)\b", re.IGNORECASE)),
)

_CATEGORY_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("playtest_beta", re.compile(r"\b(?:playtests?|betas?|alphas?)\b", re.IGNORECASE)),
    (
        "store_content",
        re.compile(
            r"\b(?:dlcs?|add-?ons?|expansions?|bonus\s+codes?|in-game\s+loot|loot)\b",
            re.IGNORECASE,
        ),
    ),
    ("full_game_key", re.compile(r"\bkeys?\b", re.IGNORECASE)),
    ("trial_temporary", re.compile(r"\b(?:free\s+weekends?|trials?|demos?)\b", re.IGNORECASE)),
    ("early_access", re.compile(r"\bearly\s+access\b", re.IGNORECASE)),
)

_GENERAL_CATALOG_PHRASES = frozenset(
    {
        "whats new",
        "what's new",
        "what is new",
        "whats new today",
        "what's new today",
        "what is new today",
        "all games",
        "all free games",
        "all giveaways",
        "all free giveaways",
        "all active games",
        "all active giveaways",
        "all current games",
        "all current giveaways",
        "list all games",
        "list all free games",
        "list all giveaways",
        "show all games",
        "show all free games",
        "show me all games",
        "show me all free games",
        "what free games are available",
        "what free games are available right now",
        "what games are free",
        "what games are free right now",
        "what games are available",
        "what games are available right now",
        "what giveaways are available",
        "what giveaways are active",
        "what's free right now",
        "whats free right now",
        "what is free right now",
        "any free games available",
        "are there any free games",
        "are there any free games right now",
        "are there any active giveaways",
        "what's available",
        "whats available",
        "what is available",
    }
)

_CATALOG_FILLER_WORDS = frozenset(
    {
        "a",
        "active",
        "all",
        "an",
        "any",
        "are",
        "at",
        "available",
        "best",
        "can",
        "check",
        "current",
        "currently",
        "deal",
        "deals",
        "do",
        "find",
        "for",
        "free",
        "from",
        "game",
        "games",
        "get",
        "give",
        "giveaway",
        "giveaways",
        "got",
        "have",
        "here",
        "here's",
        "heres",
        "in",
        "is",
        "latest",
        "list",
        "listing",
        "me",
        "new",
        "newest",
        "now",
        "offer",
        "offers",
        "on",
        "pc",
        "platform",
        "please",
        "pls",
        "right",
        "see",
        "show",
        "store",
        "tell",
        "the",
        "there",
        "there's",
        "theres",
        "today",
        "what",
        "what's",
        "whats",
        "which",
        "you",
    }
)

GREETING_PHRASES = frozenset(
    {
        "hi",
        "hii",
        "hiii",
        "hello",
        "hey",
        "heyy",
        "hiya",
        "yo",
        "sup",
        "greetings",
        "hi there",
        "hello there",
        "hey there",
        "good morning",
        "good afternoon",
        "good evening",
    }
)

_VAGUE_WEB_CATALOG_PHRASES = frozenset(
    {
        "latest",
        "latest game",
        "latest games",
        "latest deal",
        "latest deals",
        "latest offer",
        "latest offers",
        "latest giveaway",
        "latest giveaways",
        "new",
        "new game",
        "new games",
        "new deal",
        "new deals",
        "new offer",
        "new offers",
        "new giveaway",
        "new giveaways",
        "newest",
        "newest game",
        "newest games",
        "newest deal",
        "newest deals",
        "newest offer",
        "newest offers",
        "newest giveaway",
        "newest giveaways",
        "best",
        "best game",
        "best games",
        "best deal",
        "best deals",
        "best offer",
        "best offers",
        "best giveaway",
        "best giveaways",
        "what's new",
        "whats new",
        "what is new",
        "show all",
        "show games",
        "show free games",
        "show deals",
        "show offers",
        "show giveaways",
        "list",
        "list all",
        "list games",
        "list deals",
        "list offers",
        "game",
        "games",
        "free",
        "free game",
        "free games",
        "deals",
        "free deals",
        "giveaways",
        "free giveaways",
        "any games",
        "any new games",
        "any free games",
        "what games",
        "what's free",
        "whats free",
        "what is free",
        "top games",
        "top giveaways",
    }
)

_SLASH_STORE_COMMANDS: dict[str, str] = {
    "steam": "steam",
    "epic": "epic",
    "epicgames": "epic",
    "gog": "gog",
    "itch": "itch",
    "itchio": "itch",
    "indiegala": "indiegala",
    "stove": "stove",
    "microsoft": "microsoft",
    "xbox": "microsoft",
    "ubisoft": "ubisoft",
}


def match_web_greeting(text: str | None) -> str | None:
    """Return a friendly web-chat greeting suggesting starter prompts, else None."""
    cleaned = " ".join((text or "").strip().lower().split()).rstrip("!?.,;: ")
    if cleaned in GREETING_PHRASES:
        return (
            "Hi! I'm the FreePlay assistant. Ask me about active free PC game giveaways — "
            'for example, try "Which full games end soonest?", "Show playtests", '
            '"Steam games", or ask about a game\'s normal price, category, or end date.'
        )
    return None


@dataclass(frozen=True)
class CatalogIntent:
    """Represents a deterministic store- and/or category-filtered catalog request."""

    store_slug: str | None
    category: str | None = None


def parse_latest_args(raw_args: str | None) -> tuple[str | None, str | None]:
    """Parse `/latest [store] [category]` arguments without inventing unknown categories."""
    from app.ingestion.normalizer import canonicalize_store_filter

    cleaned = " ".join((raw_args or "").strip().split())
    if not cleaned:
        return None, None

    # Exact category keyword first (e.g. "playtests", "dlc", "keys", "early access")
    exact_cat = resolve_category_word(cleaned)
    if exact_cat is not None:
        return None, exact_cat

    matched_stores: list[tuple[str, re.Pattern[str]]] = [
        (slug, pat) for slug, pat in _STORE_PATTERNS if pat.search(cleaned)
    ]
    matched_cats: list[tuple[str, re.Pattern[str]]] = [
        (cat, pat) for cat, pat in _CATEGORY_PATTERNS if pat.search(cleaned)
    ]

    if len(matched_stores) == 1 and len(matched_cats) == 1:
        s_slug, s_pat = matched_stores[0]
        c_slug, c_pat = matched_cats[0]
        leftover = c_pat.sub(" ", s_pat.sub(" ", cleaned))
        if not re.findall(r"[a-z0-9]+", leftover.lower()):
            return s_slug, c_slug

    if len(matched_cats) == 1 and not matched_stores:
        c_slug, c_pat = matched_cats[0]
        leftover = c_pat.sub(" ", cleaned)
        if not re.findall(r"[a-z0-9]+", leftover.lower()):
            return None, c_slug

    return canonicalize_store_filter(cleaned), None


def detect_catalog_intent(
    question: str | None,
    *,
    game_scoped: bool = False,
    include_vague_and_slash: bool = False,
) -> CatalogIntent | None:
    """Return CatalogIntent for store, category, or full-catalog listing queries, else None."""
    normalized = normalize_text(question or "", MAX_QUESTION_CHARS)
    if not normalized or detect_prompt_injection(normalized):
        return None

    if include_vague_and_slash and normalized.startswith("/"):
        body = normalized.lstrip("/").strip()
        if not body:
            return None
        parts = body.split(None, 1)
        cmd_low = parts[0].lower().rstrip("?!.,;:")
        rest = parts[1].strip() if len(parts) > 1 else ""
        if cmd_low == "latest":
            if rest:
                s_slug, c_slug = parse_latest_args(rest)
                return CatalogIntent(store_slug=s_slug, category=c_slug)
            return CatalogIntent(store_slug=None, category=None)
        if cmd_low in _SLASH_STORE_COMMANDS and not rest:
            return CatalogIntent(store_slug=_SLASH_STORE_COMMANDS[cmd_low], category=None)
        normalized = body
        game_scoped = False

    if game_scoped:
        return None

    cleaned_phrase = " ".join(normalized.lower().strip().rstrip("?!.,;: ").split())
    if include_vague_and_slash and cleaned_phrase in _VAGUE_WEB_CATALOG_PHRASES:
        return CatalogIntent(store_slug=None, category=None)

    matched_stores: list[tuple[str, re.Pattern[str]]] = [
        (slug, pattern) for slug, pattern in _STORE_PATTERNS if pattern.search(normalized)
    ]
    matched_cats: list[tuple[str, re.Pattern[str]]] = [
        (cat, pattern) for cat, pattern in _CATEGORY_PATTERNS if pattern.search(normalized)
    ]

    if len(matched_stores) > 1 or len(matched_cats) > 1:
        return None

    if matched_stores or matched_cats:
        stripped = normalized
        store_slug: str | None = None
        category: str | None = None
        if matched_stores:
            store_slug, s_pattern = matched_stores[0]
            stripped = s_pattern.sub(" ", stripped)
        if matched_cats:
            category, c_pattern = matched_cats[0]
            stripped = c_pattern.sub(" ", stripped)
        stripped = re.sub(r"\bhow\s+many\b", " ", stripped, flags=re.IGNORECASE)
        tokens = re.findall(r"[a-z0-9']+", stripped.lower())
        remaining = [tok for tok in tokens if tok not in _CATALOG_FILLER_WORDS]
        if not remaining:
            return CatalogIntent(store_slug=store_slug, category=category)
        return None

    if cleaned_phrase in _GENERAL_CATALOG_PHRASES:
        return CatalogIntent(store_slug=None, category=None)
    return None


def catalog_zero_match_message(
    store_slug: str | None,
    *,
    category: str | None = None,
) -> str:
    """Return the user-facing empty message for deterministic catalog queries."""
    if category:
        cat_plural = CATEGORY_PLURALS.get(category, "offers")
        if store_slug:
            return (
                f"There are currently no active {store_display_name(store_slug)} "
                f"{cat_plural} in FreePlay."
            )
        return f"There are currently no active {cat_plural} in FreePlay."
    if store_slug:
        return f"There are currently no active {store_display_name(store_slug)} giveaways in FreePlay."
    return "There are currently no active free PC game giveaways in FreePlay."


def catalog_header(
    total: int,
    store_slug: str | None,
    *,
    category: str | None = None,
) -> str:
    """Build a concise count header for deterministic catalog replies."""
    if category:
        cat_plural = CATEGORY_PLURALS.get(category, "offers")
        if store_slug:
            return f"{total} active {store_display_name(store_slug)} {cat_plural}:"
        return f"{total} active {cat_plural}:"
    noun = "giveaway" if total == 1 else "giveaways"
    if store_slug:
        return f"{total} active {store_display_name(store_slug)} {noun}:"
    return f"{total} active free PC game {noun}:"


def plain_showing_note(
    total: int,
    shown: int,
    store_slug: str | None,
    *,
    category: str | None = None,
) -> str | None:
    """Return the shared 'Showing X of Y active ...' line when more giveaways exist."""
    if total <= shown:
        return None
    if category:
        cat_plural = CATEGORY_PLURALS.get(category, "offers")
        if store_slug:
            return (
                f"Showing {shown} of {total} active "
                f"{store_display_name(store_slug)} {cat_plural}."
            )
        return f"Showing {shown} of {total} active {cat_plural}."
    if store_slug:
        return f"Showing {shown} of {total} active {store_display_name(store_slug)} giveaways."
    return f"Showing {shown} of {total} active free PC game giveaways."


def catalog_more_line(total: int, shown: int, store_slug: str | None) -> str | None:
    """Return the overflow hint line when more items exist than shown."""
    remaining = total - shown
    if remaining <= 0:
        return None
    command = f"/latest {store_slug}" if store_slug else "/latest"
    return f"...and {remaining} more, use {command}"


def build_plain_catalog_reply(
    games: Sequence[Game],
    total: int,
    *,
    store_slug: str | None,
    category: str | None = None,
    classifications: Mapping[int, OfferClassification] | None = None,
    hidden_category_counts: Mapping[str, int] | None = None,
    rank_order: Sequence[str] | str | None = None,
) -> str:
    """Format a deterministic plain-text catalog reply for GroundedQA / REST chat."""
    if total <= 0 or not games:
        return catalog_zero_match_message(store_slug, category=category)

    selected = list(games)[:CATALOG_LIST_LIMIT]
    lines = [catalog_header(total, store_slug, category=category), ""]
    for idx, game in enumerate(selected, start=1):
        cls = (
            classifications.get(game.id) if classifications is not None else None
        ) or classify_offer(game)
        store_name = resolve_display_store_name(game.store, game.title)
        worth = f" | Worth: {game.worth}" if game.worth else ""
        expiry = format_end_date(game.end_date) or "Limited time (check store page)"
        claim = (game.claim_url or "").strip() or "Check official store page"
        lines.append(
            f"{idx}. {game.title} [{cls.short_label}] — {store_name}{worth} | "
            f"Ends: {expiry} | Claim: {claim}"
        )
    showing = plain_showing_note(total, len(selected), store_slug, category=category)
    more = catalog_more_line(total, len(selected), store_slug)
    also = format_also_available_note(
        hidden_category_counts,
        store_slug=store_slug,
        rank_order=rank_order,
    )
    if showing or more or also:
        lines.append("")
        if showing:
            lines.append(showing)
        if more:
            lines.append(more)
        if also:
            lines.append(also)
    return "\n".join(lines)


__all__ = [
    "CATALOG_LIST_LIMIT",
    "GREETING_PHRASES",
    "CatalogIntent",
    "build_plain_catalog_reply",
    "catalog_header",
    "catalog_more_line",
    "catalog_zero_match_message",
    "detect_catalog_intent",
    "match_web_greeting",
    "parse_latest_args",
    "plain_showing_note",
]
