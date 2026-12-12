"""Deterministic detection and plain-text formatting for catalog listing queries."""

from __future__ import annotations

import re
from collections.abc import Sequence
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


@dataclass(frozen=True)
class CatalogIntent:
    """Represents a deterministic catalog listing request."""

    store_slug: str | None


def detect_catalog_intent(
    question: str | None,
    *,
    game_scoped: bool = False,
) -> CatalogIntent | None:
    """Return CatalogIntent for store-filtered or full-catalog listing queries, else None."""
    if game_scoped:
        return None
    normalized = normalize_text(question or "", MAX_QUESTION_CHARS)
    if not normalized or detect_prompt_injection(normalized):
        return None

    matched_stores: list[tuple[str, re.Pattern[str]]] = []
    for slug, pattern in _STORE_PATTERNS:
        if pattern.search(normalized):
            matched_stores.append((slug, pattern))

    if len(matched_stores) > 1:
        return None

    if len(matched_stores) == 1:
        slug, pattern = matched_stores[0]
        stripped = pattern.sub(" ", normalized)
        stripped = re.sub(r"\bhow\s+many\b", " ", stripped, flags=re.IGNORECASE)
        tokens = re.findall(r"[a-z0-9']+", stripped.lower())
        remaining = [tok for tok in tokens if tok not in _CATALOG_FILLER_WORDS]
        if not remaining:
            return CatalogIntent(store_slug=slug)
        return None

    cleaned_phrase = " ".join(normalized.lower().strip().rstrip("?!.,;: ").split())
    if cleaned_phrase in _GENERAL_CATALOG_PHRASES:
        return CatalogIntent(store_slug=None)
    return None


def catalog_zero_match_message(store_slug: str | None) -> str:
    """Return the user-facing empty-store message for deterministic catalog queries."""
    if store_slug:
        return f"There are currently no active {store_display_name(store_slug)} giveaways in FreePlay."
    return "There are currently no active free PC game giveaways in FreePlay."


def catalog_header(total: int, store_slug: str | None) -> str:
    """Build a concise count header for deterministic catalog replies."""
    noun = "giveaway" if total == 1 else "giveaways"
    if store_slug:
        return f"{total} active {store_display_name(store_slug)} {noun}:"
    return f"{total} active free PC game {noun}:"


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
) -> str:
    """Format a deterministic plain-text catalog reply for GroundedQA / REST chat."""
    if total <= 0 or not games:
        return catalog_zero_match_message(store_slug)

    selected = list(games)[:CATALOG_LIST_LIMIT]
    lines = [catalog_header(total, store_slug), ""]
    for idx, game in enumerate(selected, start=1):
        store_name = resolve_display_store_name(game.store, game.title)
        worth = f" | Worth: {game.worth}" if game.worth else ""
        expiry = format_end_date(game.end_date)
        claim = (game.claim_url or "").strip() or "Check official store page"
        lines.append(f"{idx}. {game.title} — {store_name}{worth} | Ends: {expiry} | Claim: {claim}")
    more = catalog_more_line(total, len(selected), store_slug)
    if more:
        lines.append("")
        lines.append(more)
    return "\n".join(lines)


__all__ = [
    "CATALOG_LIST_LIMIT",
    "CatalogIntent",
    "build_plain_catalog_reply",
    "catalog_header",
    "catalog_more_line",
    "catalog_zero_match_message",
    "detect_catalog_intent",
]
