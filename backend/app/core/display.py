"""Pure backend display and URL validation helpers shared by REST schemas and portal API."""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Literal
from urllib.parse import urlsplit

from app.ai.disclaimer import disclaimer_for
from app.ai.fallback import (
    build_list_template_summary_from_fields,
    has_xbox_title_tag,
    resolve_display_store_name,
    resolve_display_store_slug,
    store_display_name,
)
from app.ai.guardrails import filter_urls, normalize_text

GAMERPOWER_ATTRIBUTION_URL = "https://www.gamerpower.com"

PRIMARY_STORE_CHIPS: tuple[tuple[str, str], ...] = (
    ("steam", "Steam"),
    ("epic", "Epic"),
    ("gog", "GOG"),
    ("itch", "itch.io"),
    ("indiegala", "IndieGala"),
    ("stove", "Stove"),
    ("microsoft", "Microsoft Store"),
    ("other", "Others"),
)

PRIMARY_NAMED_STORE_SLUGS: frozenset[str] = frozenset(
    {"steam", "epic", "gog", "itch", "indiegala", "stove", "microsoft"}
)

PORTAL_CATEGORY_TABS: tuple[dict[str, object], ...] = (
    {"id": "all", "label": "All", "categories": []},
    {"id": "full_games", "label": "Full games", "categories": ["full_game_store"]},
    {"id": "keys", "label": "Keys", "categories": ["full_game_key"]},
    {"id": "dlc", "label": "DLC", "categories": ["store_content"]},
    {"id": "playtests", "label": "Playtests/Betas", "categories": ["playtest_beta"]},
    {
        "id": "early_trials",
        "label": "Early access/Trials",
        "categories": ["early_access", "trial_temporary"],
    },
)

_SOURCE_LABELS: dict[str, str] = {
    "gamerpower": "GamerPower",
    "cheapshark": "CheapShark",
    "rss": "RSS Feed",
}

_STORE_PLATFORM_ALIASES: dict[str, frozenset[str]] = {
    "epic": frozenset({"epic", "epic games", "epic games store", "egs"}),
    "steam": frozenset({"steam"}),
    "gog": frozenset({"gog", "gog.com"}),
    "itch": frozenset({"itch", "itch.io", "itchio"}),
    "indiegala": frozenset({"indiegala", "indie gala"}),
    "stove": frozenset({"stove"}),
    "ubisoft": frozenset({"ubisoft", "ubisoft connect", "uplay"}),
    "ea": frozenset({"ea", "ea app", "origin"}),
    "microsoft": frozenset({"microsoft", "microsoft store"}),
    "drm-free": frozenset({"drm-free", "drm free"}),
    "pc": frozenset({"pc"}),
}

_DISCORD_INVITE_GG_PATH_RE = re.compile(r"^/[A-Za-z0-9_-]{2,64}$")
_DISCORD_INVITE_COM_PATH_RE = re.compile(r"^/invite/[A-Za-z0-9_-]{2,64}$")


def sanitize_claim_url(url: str | None) -> str | None:
    """Allow only clean https:// claim URLs without whitespace or embedded credentials."""
    if not url or not isinstance(url, str):
        return None
    cleaned = url.strip()
    if not cleaned or any(ch.isspace() for ch in cleaned):
        return None
    try:
        parts = urlsplit(cleaned)
    except ValueError:
        return None
    if parts.scheme.lower() != "https":
        return None
    if not parts.hostname or parts.username or parts.password:
        return None
    return cleaned


def sanitize_image_url(url: str | None) -> str | None:
    """Allow clean https:// image URLs or safe root-relative local asset paths only."""
    if not url or not isinstance(url, str):
        return None
    cleaned = url.strip()
    if not cleaned or any(ch.isspace() or ord(ch) < 32 for ch in cleaned):
        return None
    if cleaned.startswith("/"):
        if cleaned.startswith("//") or "\\" in cleaned:
            return None
        try:
            parts = urlsplit(cleaned)
        except ValueError:
            return None
        if parts.scheme or parts.netloc:
            return None
        if ".." in parts.path.split("/"):
            return None
        return cleaned
    return sanitize_claim_url(cleaned)


def resolve_discord_invite_url(raw_url: str | None) -> str | None:
    """Validate an official Discord invite URL strictly; return None when unset or invalid."""
    if not raw_url or not isinstance(raw_url, str):
        return None
    cleaned = raw_url.strip()
    if not cleaned or any(ch.isspace() for ch in cleaned):
        return None
    try:
        parts = urlsplit(cleaned)
    except ValueError:
        return None
    if (
        parts.scheme.lower() != "https"
        or parts.port is not None
        or parts.username
        or parts.password
        or parts.query
        or parts.fragment
    ):
        return None
    host = (parts.hostname or "").lower()
    path = parts.path or ""
    if host == "discord.gg" and _DISCORD_INVITE_GG_PATH_RE.match(path):
        return f"https://discord.gg{path}"
    if host == "discord.com" and _DISCORD_INVITE_COM_PATH_RE.match(path):
        return f"https://discord.com{path}"
    return None


def escape_sql_like(value: str) -> str:
    """Escape SQL LIKE wildcards (\\, %, _) for safe literal substring matching."""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def resolve_effective_store_bucket(store: str | None, title: str | None = None) -> str:
    """Resolve the portal store chip bucket (mapping (Xbox) titles to 'microsoft')."""
    slug = resolve_display_store_slug(store, title)
    if slug == "microsoft":
        return "microsoft"
    if slug in {"pc", "drm-free"} and has_xbox_title_tag(title):
        return "microsoft"
    return slug


def resolve_platform_display(
    platforms: Sequence[str] | None,
    store: str | None,
    title: str | None,
) -> str | None:
    """Return deduplicated platform text with redundant store tokens removed."""
    store_display = resolve_display_store_name(store, title)
    store_slug = resolve_display_store_slug(store, title)
    raw_store = (store or "").strip().lower()

    redundant: set[str] = {
        store_display.strip().lower(),
        store_display_name(store_slug).strip().lower(),
        store_slug.strip().lower(),
    }
    if store_display == "Microsoft Store (Xbox)":
        # Raw store is generic 'pc'/'drm-free'; keep 'PC' and Xbox console names visible.
        redundant = {"microsoft", "microsoft store", "microsoft store (xbox)"}
    else:
        if raw_store and raw_store == store_slug:
            redundant.add(raw_store)
        redundant.update(_STORE_PLATFORM_ALIASES.get(store_slug, frozenset()))

    raw_items = [p.strip() for p in (platforms or []) if isinstance(p, str) and p.strip()]
    if not raw_items:
        return "PC" if store_display.strip().lower() != "pc" else None

    seen_lower: set[str] = set()
    kept: list[str] = []
    for item in raw_items:
        norm = item.lower()
        if norm in redundant or norm in seen_lower:
            continue
        seen_lower.add(norm)
        kept.append(item)

    if not kept:
        return None
    return ", ".join(kept)[:120]


def format_iso_utc(value: datetime | None) -> str | None:
    """Format a datetime strictly as UTC ISO-8601 with a trailing 'Z'."""
    if value is None:
        return None
    utc_dt = value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
    return utc_dt.replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _sanitize_plain_display_text(text: str | None, *, max_chars: int) -> str:
    normalized = normalize_text(text or "", max_chars)
    if not normalized:
        return ""
    cleaned, _removed = filter_urls(normalized, allowed_exact=set())
    return cleaned.strip()


def resolve_summary_display_fields(
    *,
    title: str,
    store: str,
    genres: Sequence[str],
    end_date: datetime | None,
    ai_summary: str | None,
    ai_is_fallback: bool,
    offer_category: str,
    needs_base_game: bool,
) -> tuple[str, bool, str, Literal["AI summary", "Store data"]]:
    """Compute summary text, fallback flag, disclaimer label, and badge matching bot lists."""
    # Lazy import avoids cycle: display -> ai.summarizer -> ai.telemetry -> repositories -> display.
    from app.ai.summarizer import has_ungrounded_summary_date

    use_ai = (
        bool(ai_summary and ai_summary.strip())
        and not ai_is_fallback
        and not has_ungrounded_summary_date(ai_summary, end_date)
    )
    if use_ai:
        summary = _sanitize_plain_display_text(ai_summary, max_chars=2000)
        return summary, False, disclaimer_for(False), "AI summary"

    template = build_list_template_summary_from_fields(
        store=store,
        title=title,
        genres=genres,
        category=offer_category,
        needs_base_game=needs_base_game,
    )
    summary = _sanitize_plain_display_text(template, max_chars=400)
    return summary, True, disclaimer_for(True), "Store data"


def plain_source_label(source: str | None) -> str:
    """Return human-readable plain-text source name."""
    slug = (source or "").strip().lower()
    if slug in _SOURCE_LABELS:
        return _SOURCE_LABELS[slug]
    return (source or "FreePlay").strip() or "FreePlay"
