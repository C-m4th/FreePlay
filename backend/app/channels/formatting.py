"""Safe Telegram HTML and Discord Rich Embed formatters for giveaway alerts and replies.

Outbound alert and game-list URL & channel-link rule:
    The ONLY outbound URLs and clickable channel pointers permitted in alerts and game lists are:
    1. The stored ``claim_url`` per game.
    2. Static links/pointers owned by this deterministic formatter:
       - ``https://www.gamerpower.com`` attribution (when ``game.source == "gamerpower"``
         or when ``game.source == "rss"`` and stored feed/claim metadata indicates a
         ``gamerpower.com`` feed, never from AI output).
       - The config-derived Telegram ``FreePlay Alerts`` channel footer link
         (``https://t.me/<name>`` from valid ``TELEGRAM_CHANNEL_ID`` or valid
         ``TELEGRAM_CHANNEL_URL`` ``https://t.me/...``, never from AI or user text).
       - The config-derived Discord channel pointer (``<#DISCORD_CHANNEL_ID>`` built
         strictly from numeric ``DISCORD_CHANNEL_ID``, never from AI or user text;
         untrusted ``<#ID>`` channel mentions in titles, summaries, or Q&A replies are
         neutralized).
    AI/LLM output remains strictly limited to stored ``claim_url`` via ``app.ai.guardrails``.
"""

import html
import re
from collections.abc import Mapping, Sequence
from urllib.parse import urlsplit

import discord
from pydantic import BaseModel

from app.ai.catalog_intent import (
    catalog_header,
    catalog_more_line,
    catalog_zero_match_message,
)
from app.ai.disclaimer import (
    AI_DISCLAIMER,
    FALLBACK_DISCLAIMER,
    REFUSAL_DISCLAIMER,
    TEMPLATE_DISCLAIMER,
    disclaimer_for,
)
from app.ai.fallback import (
    build_fallback_summary,
    build_list_template_summary,
    format_end_date,
    resolve_display_store_name,
    store_display_name,
)
from app.ai.guardrails import filter_urls, match_feedback_phrase, normalize_text
from app.ai.summarizer import has_ungrounded_summary_date
from app.core.ranking import (
    CATEGORY_PLURALS,
    OfferClassification,
    classify_offer,
    format_also_available_note,
)
from app.models.game import Game

GAMERPOWER_ATTRIBUTION_URL = "https://www.gamerpower.com"
LATEST_MAX_GAMES = 5
TELEGRAM_LIST_DEFAULT_MAX_ITEMS = 6
TELEGRAM_LIST_SPLIT_BUDGET = 3900
TELEGRAM_LIST_MAX_PARTS = 3
TELEGRAM_LIST_HARD_LIMIT = 4096

_TELEGRAM_SUMMARY_LADDER: tuple[tuple[int, int], ...] = (
    (1500, 120),
    (1000, 110),
    (700, 100),
    (450, 90),
    (250, 90),
    (140, 80),
    (70, 70),
    (30, 60),
    (0, 60),
    (0, 40),
)

# Official platform character limits with conservative safety headroom.
TELEGRAM_CAPTION_MAX_VISIBLE = 1000  # Telegram Bot API limit: 1024
TELEGRAM_MESSAGE_MAX_VISIBLE = 4000  # Telegram Bot API limit: 4096

DISCORD_TITLE_LIMIT = 200  # Discord Embed API limit: 256
DISCORD_DESCRIPTION_LIMIT = 4096  # Discord Embed API limit: 4096
DISCORD_FIELD_VALUE_LIMIT = 1024  # Discord Embed API limit: 1024
DISCORD_FOOTER_LIMIT = 2048  # Discord Embed API limit: 2048
DISCORD_EMBED_MAX_TOTAL = 5800  # Discord Embed API limit: 6000
DISCORD_LIST_MAX_EMBEDS = 2
DISCORD_MESSAGE_MAX_CHARS = 1950  # Discord message content limit: 2000

_DISCORD_SUMMARY_LADDER: tuple[tuple[int, int], ...] = (
    (300, 120),
    (180, 100),
    (100, 90),
    (50, 80),
    (0, 80),
    (0, 60),
)

_HTML_TAG_RE = re.compile(r"</?(?:b|i|code|a(?:\s+[^>]*)?)>")
_PAREN_CONTENT_RE = re.compile(r"\(([^)]+)\)")
_ATTRIBUTION_URL_RE = re.compile(r"https?://[^\s<>\"')]+", re.IGNORECASE)
_DISCORD_CHANNEL_MENTION_RE = re.compile(r"<#(\d+)>")
_TELEGRAM_CHANNEL_USERNAME_RE = re.compile(r"^@([A-Za-z][A-Za-z0-9_]{4,31})$")
_TELEGRAM_CHANNEL_URL_PATH_RE = re.compile(
    r"^/(?:[A-Za-z][A-Za-z0-9_]{4,31}|\+[A-Za-z0-9_-]{8,64}|joinchat/[A-Za-z0-9_-]{8,64})$"
)
_SOURCE_LABELS: dict[str, str] = {
    "gamerpower": "GamerPower",
    "cheapshark": "CheapShark",
    "rss": "RSS Feed",
}


class TelegramAlertPayload(BaseModel):
    """Rendered Telegram alert content ready for send_photo or send_message."""

    caption_html: str
    text_html: str
    claim_url: str
    image_url: str | None = None
    button_label: str = "Claim Now"


def is_safe_https_url(url: str | None) -> bool:
    """Return True when url is a clean https:// URL without whitespace or credentials."""
    if not url or not isinstance(url, str):
        return False
    cleaned = url.strip()
    if not cleaned or any(ch.isspace() for ch in cleaned):
        return False
    try:
        parts = urlsplit(cleaned)
    except ValueError:
        return False
    if parts.scheme.lower() != "https":
        return False
    return bool(parts.hostname and not parts.username and not parts.password)


def telegram_visible_length(html_text: str) -> int:
    """Measure character count after Telegram strips HTML tags and decodes entities."""
    without_tags = _HTML_TAG_RE.sub("", html_text)
    return len(html.unescape(without_tags))


def sanitize_untrusted_field(
    text: str | None,
    *,
    allowed_urls: set[str] | None = None,
    max_chars: int = 2000,
) -> str:
    """Normalize text and strip any URLs outside ``allowed_urls``."""
    normalized = normalize_text(text or "", max_chars)
    if not normalized:
        return ""
    cleaned, _removed = filter_urls(normalized, allowed_exact=allowed_urls or set())
    return cleaned.strip()


def escape_telegram_html(text: str) -> str:
    """Escape text for Telegram ParseMode.HTML (`&`, `<`, `>`, `\"`, `'`)."""
    return html.escape(text, quote=True)


def _neutralize_discord_channel_mentions(text: str) -> str:
    """Break <#CHANNEL_ID> mentions in untrusted text (discord.py escape_mentions keeps them)."""
    return _DISCORD_CHANNEL_MENTION_RE.sub("<\u200b#\\1>", text)


def escape_discord_text(text: str) -> str:
    """Escape Discord Markdown syntax, masked links, @mentions, and <#channel> mentions."""
    return _neutralize_discord_channel_mentions(
        discord.utils.escape_mentions(discord.utils.escape_markdown(text))
    )


def resolve_discord_channel_pointer(channel_id: str | int | None) -> str | None:
    """Build clickable <#CHANNEL_ID> footer pointer strictly from numeric DISCORD_CHANNEL_ID."""
    if isinstance(channel_id, bool) or channel_id is None:
        return None
    raw = str(channel_id).strip()
    if not raw or not raw.isascii() or not raw.isdigit() or int(raw) <= 0:
        return None
    return f"For more details, please check the <#{raw}> channel."


def _truncate_plain(text: str, max_chars: int) -> str:
    if max_chars <= 0:
        return ""
    if len(text) <= max_chars:
        return text
    if max_chars <= 3:
        return text[:max_chars]
    cut = text[: max_chars - 3].rstrip()
    return f"{cut}..." if cut else text[: max_chars - 3] + "..."


def _plain_source_label(source: str | None) -> str:
    slug = (source or "").strip().lower()
    if slug in _SOURCE_LABELS:
        return _SOURCE_LABELS[slug]
    return (source or "FreePlay").strip() or "FreePlay"


def _resolve_card_fields(
    game: Game,
) -> tuple[str, str, list[str], str, str, str | None, str, bool, str]:
    """Extract sanitized display fields using stored AI summary or deterministic fallback."""
    if (
        game.ai_summary
        and game.ai_summary.strip()
        and not has_ungrounded_summary_date(game.ai_summary, game.end_date)
    ):
        raw_summary = game.ai_summary
        raw_tags = list(game.ai_genre_tags or game.genres or [])
        is_fallback = bool(game.ai_is_fallback)
        raw_platforms = [
            p.strip() for p in (game.platforms or []) if isinstance(p, str) and p.strip()
        ]
        raw_platform = ", ".join(raw_platforms) or "PC"
        raw_expiry = format_end_date(game.end_date)
    else:
        fallback = build_fallback_summary(game)
        raw_summary = fallback.summary
        raw_tags = list(fallback.genre_tags)
        raw_platform = fallback.platform
        raw_expiry = fallback.expiry
        is_fallback = True

    title = sanitize_untrusted_field(game.title or "Free PC Game", max_chars=255) or "Free PC Game"
    summary = sanitize_untrusted_field(raw_summary, max_chars=2000)
    tags = [
        cleaned
        for tag in raw_tags[:5]
        if (cleaned := sanitize_untrusted_field(str(tag), max_chars=40))
    ]
    platform = sanitize_untrusted_field(raw_platform, max_chars=120) or "PC"
    expiry = (
        sanitize_untrusted_field(raw_expiry, max_chars=100)
        if raw_expiry
        else "Limited time (check store page)"
    )
    worth = sanitize_untrusted_field(game.worth, max_chars=40) if game.worth else None
    store_name = resolve_display_store_name(game.store, game.title)
    disclaimer = disclaimer_for(is_fallback)
    return title, summary, tags, platform, expiry, worth, store_name, is_fallback, disclaimer


def _store_equals_platform(store_name: str, platform: str) -> bool:
    """Return True when display Store text duplicates the Platform text case-insensitively."""
    return store_name.strip().lower() == platform.strip().lower()


def _is_gamerpower_hostname(host: str | None) -> bool:
    """Return True when host is exactly gamerpower.com or a subdomain thereof."""
    if not host or not isinstance(host, str):
        return False
    cleaned = host.strip().lower().rstrip(".")
    if not cleaned or any(ch.isspace() or ch in "/:@" for ch in cleaned):
        return False
    return cleaned == "gamerpower.com" or cleaned.endswith(".gamerpower.com")


def _url_has_gamerpower_host(url: str | None) -> bool:
    """Return True when url is an http(s) URL whose host belongs to gamerpower.com."""
    if not url or not isinstance(url, str):
        return False
    cleaned = url.strip()
    if not cleaned or any(ch.isspace() for ch in cleaned):
        return False
    try:
        parts = urlsplit(cleaned)
    except ValueError:
        return False
    if parts.scheme.lower() not in ("http", "https"):
        return False
    return _is_gamerpower_hostname(parts.hostname)


def _attribution_has_gamerpower_host(source_attribution: str | None) -> bool:
    """Return True when stored source_attribution references a gamerpower.com feed host."""
    if not source_attribution or not isinstance(source_attribution, str):
        return False
    cleaned = source_attribution.strip()
    if not cleaned:
        return False
    if _url_has_gamerpower_host(cleaned):
        return True
    for matched_url in _ATTRIBUTION_URL_RE.findall(cleaned):
        if _url_has_gamerpower_host(matched_url):
            return True
    for candidate in _PAREN_CONTENT_RE.findall(cleaned):
        if _url_has_gamerpower_host(candidate) or _is_gamerpower_hostname(candidate):
            return True
    return False


def is_gamerpower_attributed(game: Game) -> bool:
    """Return True for gamerpower API items or RSS items from a gamerpower.com feed.

    Determined strictly from stored source, source_attribution, and claim_url metadata,
    never from AI-generated fields.
    """
    source = (game.source or "").strip().lower()
    if source == "gamerpower":
        return True
    if source != "rss":
        return False
    return _url_has_gamerpower_host(game.claim_url) or _attribution_has_gamerpower_host(
        game.source_attribution
    )


def _telegram_source_line(game: Game) -> str:
    if is_gamerpower_attributed(game):
        return f'Source: <a href="{GAMERPOWER_ATTRIBUTION_URL}">GamerPower</a>'
    return f"Source: {escape_telegram_html(_plain_source_label(game.source))}"


def _discord_source_value(game: Game) -> str:
    if is_gamerpower_attributed(game):
        return f"[GamerPower]({GAMERPOWER_ATTRIBUTION_URL})"
    return escape_discord_text(_plain_source_label(game.source))


def format_telegram_alert(game: Game) -> TelegramAlertPayload:
    """Format a giveaway into Telegram HTML caption and full-text payloads."""
    if not is_safe_https_url(game.claim_url):
        raise ValueError("Game claim_url must be a valid https:// URL.")
    claim_url = game.claim_url.strip()

    title, summary, tags, platform, expiry, worth, store_name, _is_fb, disclaimer = (
        _resolve_card_fields(game)
    )
    safe_title = escape_telegram_html(_truncate_plain(title, 140))
    meta_parts: list[str] = []
    if not _store_equals_platform(store_name, platform):
        meta_parts.append(f"<b>Store:</b> {escape_telegram_html(store_name)}")
    if worth:
        meta_parts.append(f"<b>Worth:</b> {escape_telegram_html(worth)}")
    meta_parts.append(f"<b>Platform:</b> {escape_telegram_html(_truncate_plain(platform, 60))}")
    meta_parts.append(f"<b>Ends:</b> {escape_telegram_html(_truncate_plain(expiry, 60))}")
    if tags:
        meta_parts.append(f"<b>Genres:</b> {escape_telegram_html(', '.join(tags[:5]))}")

    header_html = f"<b>{safe_title}</b>\n" + "\n".join(meta_parts)
    footer_html = f"{_telegram_source_line(game)}\n<i>{escape_telegram_html(disclaimer)}</i>"

    def _assemble(max_visible: int) -> str:
        fixed_visible = telegram_visible_length(f"{header_html}\n\n\n\n{footer_html}")
        budget = max(0, max_visible - fixed_visible)
        if budget == 0:
            return f"{header_html}\n\n{footer_html}"
        clipped_summary = _truncate_plain(summary, budget)
        if not clipped_summary:
            return f"{header_html}\n\n{footer_html}"
        return f"{header_html}\n\n{escape_telegram_html(clipped_summary)}\n\n{footer_html}"

    image_url = game.image_url.strip() if is_safe_https_url(game.image_url) else None
    return TelegramAlertPayload(
        caption_html=_assemble(TELEGRAM_CAPTION_MAX_VISIBLE),
        text_html=_assemble(TELEGRAM_MESSAGE_MAX_VISIBLE),
        claim_url=claim_url,
        image_url=image_url,
    )


def list_showing_note(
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


def telegram_showing_note(
    total: int,
    shown: int,
    store_slug: str | None,
    *,
    category: str | None = None,
) -> str | None:
    """Return the Telegram 'Showing X of Y active ...' line when more giveaways exist."""
    return list_showing_note(total, shown, store_slug, category=category)


def resolve_telegram_channel_url(
    channel_id: str | None,
    channel_url: str | None = None,
) -> str | None:
    """Build a safe https://t.me/... URL strictly from configured Telegram channel settings."""
    raw_id = (channel_id or "").strip()
    username_match = _TELEGRAM_CHANNEL_USERNAME_RE.match(raw_id)
    if username_match:
        return f"https://t.me/{username_match.group(1)}"

    raw_url = (channel_url or "").strip()
    if not raw_url or any(ch.isspace() for ch in raw_url):
        return None
    try:
        parts = urlsplit(raw_url)
    except ValueError:
        return None
    if (
        parts.scheme.lower() != "https"
        or (parts.hostname or "").lower() != "t.me"
        or parts.port is not None
        or parts.username
        or parts.password
        or parts.query
        or parts.fragment
    ):
        return None
    if not _TELEGRAM_CHANNEL_URL_PATH_RE.match(parts.path or ""):
        return None
    return f"https://t.me{parts.path}"


def build_telegram_channel_footer(
    *,
    channel_id: str | None = None,
    channel_url: str | None = None,
) -> str:
    """Return the exact FreePlay Alerts channel footer with a static link when valid."""
    resolved = resolve_telegram_channel_url(channel_id, channel_url)
    if resolved:
        safe_url = escape_telegram_html(resolved)
        return (
            f"For more details, please check the '<a href=\"{safe_url}\">FreePlay Alerts</a>' "
            "channel."
        )
    return "For more details, please check the 'FreePlay Alerts' channel."


def _pack_telegram_blocks(
    header: str,
    blocks: Sequence[str],
    *,
    showing_line: str | None,
    footer_disclaimer_lines: Sequence[str],
    split_budget: int,
    max_parts: int,
) -> list[str] | None:
    """Greedily pack atomic header/game blocks + final footer/disclaimer within budget & max_parts."""
    parts: list[str] = []
    current_segments: list[str] = [header]

    for block in blocks:
        candidate = "\n\n".join([*current_segments, block])
        if telegram_visible_length(candidate) <= split_budget:
            current_segments.append(block)
            continue
        if len(current_segments) == 1 and current_segments[0] == header:
            return None
        if not current_segments or telegram_visible_length(block) > split_budget:
            return None
        parts.append("\n\n".join(current_segments))
        current_segments = [block]

    if current_segments:
        parts.append("\n\n".join(current_segments))

    spillover_lines: list[str] = []
    if showing_line:
        with_showing = f"{parts[-1]}\n\n{showing_line}"
        if telegram_visible_length(with_showing) <= split_budget:
            parts[-1] = with_showing
        else:
            spillover_lines.append(showing_line)

    footer_block = "\n\n".join(
        [*spillover_lines, *(line for line in footer_disclaimer_lines if line)]
    )
    if footer_block:
        combined_last = f"{parts[-1]}\n\n{footer_block}"
        if telegram_visible_length(combined_last) <= split_budget:
            parts[-1] = combined_last
        elif len(parts) < max_parts and telegram_visible_length(footer_block) <= split_budget:
            parts.append(footer_block)
        else:
            return None

    if len(parts) > max_parts:
        return None
    return parts


def _build_telegram_item_blocks(
    selected: Sequence[Game],
    *,
    snippet_cap: int,
    title_cap: int,
    classifications: Mapping[int, OfferClassification] | None = None,
) -> tuple[list[str], bool]:
    """Build atomic Telegram HTML blocks per game without splitting inside tags or entities."""
    blocks: list[str] = []
    has_ai_summary = False
    for idx, game in enumerate(selected, start=1):
        title, summary, _tags, platform, expiry, worth, store_name, is_fb, _disc = (
            _resolve_card_fields(game)
        )
        cls = (
            classifications.get(game.id) if classifications is not None else None
        ) or classify_offer(game)
        if is_fb:
            summary = sanitize_untrusted_field(
                build_list_template_summary(
                    game,
                    category=cls.category,
                    needs_base_game=cls.needs_base_game,
                ),
                max_chars=400,
            )
        if snippet_cap > 0 and summary and not is_fb:
            has_ai_summary = True
        short_title = escape_telegram_html(_truncate_plain(title, title_cap))
        worth_note = f" ({escape_telegram_html(worth)})" if worth else ""
        store_segment = (
            f" — {escape_telegram_html(store_name)}"
            if not _store_equals_platform(store_name, platform)
            else ""
        )
        cat_badge = escape_telegram_html(cls.short_label)
        lines = [
            f"<b>{idx}. {short_title}</b>{store_segment}{worth_note}",
            f"{cat_badge} · Ends: {escape_telegram_html(_truncate_plain(expiry, 50))}",
        ]
        if snippet_cap > 0 and summary:
            lines.append(escape_telegram_html(_truncate_plain(summary, snippet_cap)))
        if is_safe_https_url(game.claim_url):
            safe_claim = escape_telegram_html(game.claim_url.strip())
            lines.append(f'<a href="{safe_claim}">Claim Now</a> | {_telegram_source_line(game)}')
        else:
            lines.append(f"Claim link unavailable | {_telegram_source_line(game)}")
        blocks.append("\n".join(lines))
    return blocks, has_ai_summary


def format_telegram_game_list_parts(
    games: Sequence[Game],
    *,
    total: int | None = None,
    store_slug: str | None = None,
    category: str | None = None,
    classifications: Mapping[int, OfferClassification] | None = None,
    hidden_category_counts: Mapping[str, int] | None = None,
    rank_order: Sequence[str] | str | None = None,
    max_items: int = TELEGRAM_LIST_DEFAULT_MAX_ITEMS,
    split_budget: int = TELEGRAM_LIST_SPLIT_BUDGET,
    max_parts: int = TELEGRAM_LIST_MAX_PARTS,
    channel_id: str | None = None,
    channel_url: str | None = None,
) -> list[str]:
    """Format a Telegram game list as 1..3 HTML messages packed on whole-game boundaries."""
    selected = list(games)[:max_items]
    resolved_total = len(games) if total is None else total
    channel_footer = build_telegram_channel_footer(
        channel_id=channel_id,
        channel_url=channel_url,
    )
    if resolved_total <= 0 or not selected:
        empty_raw = (
            catalog_zero_match_message(store_slug, category=category)
            if (store_slug or category)
            else "No active free PC game giveaways are listed right now. Please check back later."
        )
        empty_msg = escape_telegram_html(empty_raw)
        template_footer = f"<i>{escape_telegram_html(TEMPLATE_DISCLAIMER)}</i>"
        return [f"{empty_msg}\n\n{channel_footer}\n\n{template_footer}"]

    header = f"<b>{escape_telegram_html(catalog_header(resolved_total, store_slug, category=category))}</b>"
    more = telegram_showing_note(resolved_total, len(selected), store_slug, category=category)
    also = (
        format_also_available_note(
            hidden_category_counts,
            store_slug=store_slug,
            rank_order=rank_order,
        )
        if not category
        else None
    )
    showing_parts = [escape_telegram_html(seg) for seg in (more, also) if seg]
    showing_line = "\n".join(showing_parts) if showing_parts else None

    for snippet_cap, title_cap in _TELEGRAM_SUMMARY_LADDER:
        blocks, has_ai_summary = _build_telegram_item_blocks(
            selected,
            snippet_cap=snippet_cap,
            title_cap=title_cap,
            classifications=classifications,
        )
        footer_disclaimer = disclaimer_for(not has_ai_summary)
        footer_lines = [channel_footer, f"<i>{escape_telegram_html(footer_disclaimer)}</i>"]
        packed = _pack_telegram_blocks(
            header,
            blocks,
            showing_line=showing_line,
            footer_disclaimer_lines=footer_lines,
            split_budget=split_budget,
            max_parts=max_parts,
        )
        if packed is not None:
            return packed

    blocks, _has_ai = _build_telegram_item_blocks(
        selected,
        snippet_cap=0,
        title_cap=40,
        classifications=classifications,
    )
    tail_parts = [part for part in (showing_line, channel_footer) if part]
    tail_parts.append(f"<i>{escape_telegram_html(TEMPLATE_DISCLAIMER)}</i>")
    body = f"{header}\n\n" + "\n\n".join(blocks)
    tail_text = "\n\n".join(tail_parts)
    if max_parts >= 2:
        return [
            _truncate_plain(body, split_budget),
            _truncate_plain(tail_text, split_budget),
        ]
    overhead = telegram_visible_length(f"\n\n{tail_text}")
    return [f"{_truncate_plain(body, max(0, split_budget - overhead))}\n\n{tail_text}"]


def format_telegram_latest(
    games: Sequence[Game],
    *,
    total: int | None = None,
    store_slug: str | None = None,
    category: str | None = None,
    classifications: Mapping[int, OfferClassification] | None = None,
    hidden_category_counts: Mapping[str, int] | None = None,
    rank_order: Sequence[str] | str | None = None,
    max_items: int = TELEGRAM_LIST_DEFAULT_MAX_ITEMS,
    channel_id: str | None = None,
    channel_url: str | None = None,
) -> str:
    """Format active giveaways as a single Telegram HTML message (<=4000 visible chars)."""
    return format_telegram_game_list_parts(
        games,
        total=total,
        store_slug=store_slug,
        category=category,
        classifications=classifications,
        hidden_category_counts=hidden_category_counts,
        rank_order=rank_order,
        max_items=max_items,
        split_budget=TELEGRAM_MESSAGE_MAX_VISIBLE,
        max_parts=1,
        channel_id=channel_id,
        channel_url=channel_url,
    )[0]


def _strip_trailing_disclaimer(text: str, disclaimer: str) -> str:
    body = (text or "").rstrip()
    for suffix in (disclaimer, FALLBACK_DISCLAIMER, AI_DISCLAIMER, REFUSAL_DISCLAIMER):
        if suffix and body.endswith(suffix):
            body = body[: -len(suffix)].rstrip()
            break
    return body


def format_telegram_qa_reply(
    answer: str,
    *,
    disclaimer: str,
    allowed_urls: set[str] | None = None,
) -> str:
    """Format a grounded Q&A reply for Telegram HTML without dropping the disclaimer."""
    body = _strip_trailing_disclaimer(answer, disclaimer)
    cleaned_body = sanitize_untrusted_field(
        body,
        allowed_urls=allowed_urls or set(),
        max_chars=TELEGRAM_MESSAGE_MAX_VISIBLE,
    )
    footer = f"<i>{escape_telegram_html(disclaimer)}</i>"
    overhead = telegram_visible_length(f"\n\n{footer}")
    budget = max(0, TELEGRAM_MESSAGE_MAX_VISIBLE - overhead)
    clipped_body = _truncate_plain(cleaned_body, budget)
    return f"{escape_telegram_html(clipped_body)}\n\n{footer}" if clipped_body else footer


def format_discord_embed(
    game: Game,
    *,
    include_claim_field: bool = False,
) -> discord.Embed:
    """Build a Discord Rich Embed adhering to Discord's per-field and 6000-char limits."""
    if not is_safe_https_url(game.claim_url):
        raise ValueError("Game claim_url must be a valid https:// URL.")
    claim_url = game.claim_url.strip()

    title, summary, tags, platform, expiry, worth, store_name, _is_fb, disclaimer = (
        _resolve_card_fields(game)
    )
    safe_title = _truncate_plain(escape_discord_text(title), DISCORD_TITLE_LIMIT)
    embed = discord.Embed(
        title=safe_title,
        url=claim_url,
        color=discord.Color.from_rgb(34, 197, 94),
    )

    if not _store_equals_platform(store_name, platform):
        embed.add_field(
            name="Store",
            value=_truncate_plain(escape_discord_text(store_name), DISCORD_FIELD_VALUE_LIMIT),
            inline=True,
        )
    if worth:
        embed.add_field(
            name="Worth",
            value=_truncate_plain(escape_discord_text(worth), DISCORD_FIELD_VALUE_LIMIT),
            inline=True,
        )
    embed.add_field(
        name="Platform",
        value=_truncate_plain(escape_discord_text(platform), DISCORD_FIELD_VALUE_LIMIT),
        inline=True,
    )
    embed.add_field(
        name="Ends",
        value=_truncate_plain(escape_discord_text(expiry), DISCORD_FIELD_VALUE_LIMIT),
        inline=True,
    )
    if tags:
        embed.add_field(
            name="Genres",
            value=_truncate_plain(
                escape_discord_text(", ".join(tags[:5])),
                DISCORD_FIELD_VALUE_LIMIT,
            ),
            inline=False,
        )

    # Discord embed footers do not render clickable links; put attribution in a field.
    embed.add_field(
        name="Source",
        value=_truncate_plain(_discord_source_value(game), DISCORD_FIELD_VALUE_LIMIT),
        inline=True,
    )
    if include_claim_field:
        embed.add_field(
            name="Claim",
            value=f"[Claim Now]({claim_url})",
            inline=False,
        )

    embed.set_footer(text=_truncate_plain(disclaimer, DISCORD_FOOTER_LIMIT))
    if is_safe_https_url(game.image_url):
        embed.set_image(url=game.image_url.strip())

    remaining = max(0, DISCORD_EMBED_MAX_TOTAL - len(embed))
    desc_budget = min(DISCORD_DESCRIPTION_LIMIT, remaining)
    escaped_summary = escape_discord_text(summary)
    if desc_budget > 0 and escaped_summary:
        embed.description = _truncate_plain(escaped_summary, desc_budget)
    return embed


def _pack_discord_embeds(
    title_text: str,
    item_fields: Sequence[tuple[str, str]],
    *,
    bottom_note: str | None,
    disclaimer: str,
    embed_budget: int,
    embed_limit: int,
) -> list[discord.Embed] | None:
    """Pack whole item fields into 1..embed_limit Rich Embeds within Discord character limits."""
    safe_title = _truncate_plain(escape_discord_text(title_text), DISCORD_TITLE_LIMIT)
    safe_footer = _truncate_plain(disclaimer, DISCORD_FOOTER_LIMIT)

    def _new_embed() -> discord.Embed:
        return discord.Embed(title=safe_title, color=discord.Color.from_rgb(34, 197, 94))

    embeds: list[discord.Embed] = [_new_embed()]
    for field_name, field_value in item_fields:
        clipped_name = _truncate_plain(field_name, DISCORD_TITLE_LIMIT)
        clipped_val = _truncate_plain(field_value, DISCORD_FIELD_VALUE_LIMIT)
        field_cost = len(clipped_name) + len(clipped_val)
        if len(_new_embed()) + field_cost > embed_budget:
            return None
        current = embeds[-1]
        if len(current) + field_cost <= embed_budget and len(current.fields) < 25:
            current.add_field(name=clipped_name, value=clipped_val, inline=False)
            continue
        if len(embeds) >= embed_limit:
            return None
        next_embed = _new_embed()
        next_embed.add_field(name=clipped_name, value=clipped_val, inline=False)
        embeds.append(next_embed)

    last = embeds[-1]
    if bottom_note:
        clipped_note = _truncate_plain(bottom_note, DISCORD_FIELD_VALUE_LIMIT)
        note_cost = 1 + len(clipped_note)
        if len(last) + note_cost + len(safe_footer) > embed_budget or len(last.fields) >= 25:
            if len(embeds) >= embed_limit:
                return None
            last = _new_embed()
            embeds.append(last)
        if len(last) + note_cost + len(safe_footer) > embed_budget:
            return None
        last.add_field(name="\u200b", value=clipped_note, inline=False)

    if len(last) + len(safe_footer) > embed_budget:
        if len(embeds) >= embed_limit:
            return None
        last = _new_embed()
        embeds.append(last)
        if len(last) + len(safe_footer) > embed_budget:
            return None

    last.set_footer(text=safe_footer)
    return embeds


def _format_discord_list_item_value(
    game: Game,
    *,
    snippet_cap: int,
    classification: OfferClassification | None = None,
) -> tuple[str, bool]:
    """Build a compact Discord list item body with ' · ' separators and zero dangling delimiters."""
    _title, summary, _tags, platform, _expiry, worth, store_name, is_fb, _disc = (
        _resolve_card_fields(game)
    )
    cls = classification or classify_offer(game)
    if is_fb:
        summary = sanitize_untrusted_field(
            build_list_template_summary(
                game,
                category=cls.category,
                needs_base_game=cls.needs_base_game,
            ),
            max_chars=400,
        )
    used_ai_summary = bool(snippet_cap > 0 and summary and not is_fb)
    meta_parts: list[str] = [escape_discord_text(cls.short_label)]
    if not _store_equals_platform(store_name, platform):
        meta_parts.append(f"**{escape_discord_text(store_name)}**")
    if worth:
        meta_parts.append(escape_discord_text(worth))
    if game.end_date is not None:
        raw_end = format_end_date(game.end_date)
        if raw_end:
            meta_parts.append(f"Ends {escape_discord_text(_truncate_plain(raw_end, 50))}")
    meta_line = " · ".join(meta_parts)

    snippet = (
        _truncate_plain(escape_discord_text(summary), snippet_cap)
        if snippet_cap > 0 and summary
        else ""
    )
    if is_safe_https_url(game.claim_url):
        claim_line = f"[Claim Now]({game.claim_url.strip()}) · Source: {_discord_source_value(game)}"
    else:
        claim_line = f"Source: {_discord_source_value(game)}"
    return "\n".join(line for line in (meta_line, snippet, claim_line) if line), used_ai_summary


def format_discord_game_list_embeds(
    games: Sequence[Game],
    *,
    total: int | None = None,
    store_slug: str | None = None,
    category: str | None = None,
    classifications: Mapping[int, OfferClassification] | None = None,
    hidden_category_counts: Mapping[str, int] | None = None,
    rank_order: Sequence[str] | str | None = None,
    max_items: int = LATEST_MAX_GAMES,
    embed_budget: int = DISCORD_EMBED_MAX_TOTAL,
    max_embeds: int = DISCORD_LIST_MAX_EMBEDS,
    channel_id: str | int | None = None,
) -> list[discord.Embed]:
    """Build 1 (or up to 2 if still too long) Rich Embeds for Discord game lists."""
    selected = list(games)[:max_items]
    resolved_total = len(games) if total is None else total
    pointer = resolve_discord_channel_pointer(channel_id)
    if resolved_total <= 0 or not selected:
        if category:
            cat_title = CATEGORY_PLURALS.get(category, "Offers").title()
            empty_title = (
                f"{store_display_name(store_slug)} {cat_title}"
                if store_slug
                else f"Active {cat_title}"
            )
        else:
            empty_title = (
                f"{store_display_name(store_slug)} Giveaways"
                if store_slug
                else "Latest Free PC Game Giveaways"
            )
        empty_desc = (
            catalog_zero_match_message(store_slug, category=category)
            if (store_slug or category)
            else "No active free PC game giveaways are listed right now. Check back later."
        )
        full_empty_desc = f"{empty_desc}\n\n{pointer}" if pointer else empty_desc
        empty_embed = discord.Embed(
            title=empty_title,
            description=full_empty_desc,
            color=discord.Color.from_rgb(100, 116, 139),
        )
        empty_embed.set_footer(text=_truncate_plain(TEMPLATE_DISCLAIMER, DISCORD_FOOTER_LIMIT))
        return [empty_embed]

    title_text = catalog_header(resolved_total, store_slug, category=category).rstrip(":")
    showing = list_showing_note(resolved_total, len(selected), store_slug, category=category)
    also = (
        format_also_available_note(
            hidden_category_counts,
            store_slug=store_slug,
            rank_order=rank_order,
        )
        if not category
        else None
    )
    bottom_note = "\n".join(part for part in (showing, also, pointer) if part) or None

    def _build_fields(snippet_cap: int, title_cap: int) -> tuple[list[tuple[str, str]], bool]:
        fields: list[tuple[str, str]] = []
        has_ai_summary = False
        for idx, game in enumerate(selected, start=1):
            if not is_safe_https_url(game.claim_url):
                continue
            title = sanitize_untrusted_field(game.title or "Free PC Game", max_chars=255) or "Free PC Game"
            cls = classifications.get(game.id) if classifications is not None else None
            item_value, item_used_ai = _format_discord_list_item_value(
                game,
                snippet_cap=snippet_cap,
                classification=cls,
            )
            if item_used_ai:
                has_ai_summary = True
            field_name = _truncate_plain(
                f"{idx}. {escape_discord_text(title)}",
                min(title_cap, DISCORD_TITLE_LIMIT),
            )
            fields.append((field_name, _truncate_plain(item_value, 900)))
        return fields, has_ai_summary

    probe_fields, _ = _build_fields(0, 80)
    if not probe_fields:
        empty_desc = (
            catalog_zero_match_message(store_slug, category=category)
            if (store_slug or category)
            else "No active free PC game giveaways are listed right now. Check back later."
        )
        full_empty_desc = f"{empty_desc}\n\n{pointer}" if pointer else empty_desc
        empty_embed = discord.Embed(
            title=catalog_header(0, store_slug, category=category).rstrip(":"),
            description=full_empty_desc,
            color=discord.Color.from_rgb(100, 116, 139),
        )
        empty_embed.set_footer(text=_truncate_plain(TEMPLATE_DISCLAIMER, DISCORD_FOOTER_LIMIT))
        return [empty_embed]

    # Shorten summaries first to keep lists in 1 embed; split up to max_embeds only if still too long.
    for embed_limit in (1, max_embeds):
        for snippet_cap, title_cap in _DISCORD_SUMMARY_LADDER:
            fields, has_ai_summary = _build_fields(snippet_cap, title_cap)
            disclaimer = disclaimer_for(not has_ai_summary)
            packed = _pack_discord_embeds(
                title_text,
                fields,
                bottom_note=bottom_note,
                disclaimer=disclaimer,
                embed_budget=embed_budget,
                embed_limit=embed_limit,
            )
            if packed is not None:
                return packed

    fallback_fields, _ = _build_fields(0, 50)
    packed = _pack_discord_embeds(
        title_text,
        fallback_fields[:max_items],
        bottom_note=bottom_note,
        disclaimer=TEMPLATE_DISCLAIMER,
        embed_budget=DISCORD_EMBED_MAX_TOTAL,
        embed_limit=max_embeds,
    )
    if packed is not None:
        return packed
    fallback_embed = discord.Embed(
        title=_truncate_plain(escape_discord_text(title_text), DISCORD_TITLE_LIMIT),
        description=pointer,
    )
    fallback_embed.set_footer(text=_truncate_plain(TEMPLATE_DISCLAIMER, DISCORD_FOOTER_LIMIT))
    return [fallback_embed]


def format_discord_latest(
    games: Sequence[Game],
    *,
    total: int | None = None,
    store_slug: str | None = None,
    category: str | None = None,
    classifications: Mapping[int, OfferClassification] | None = None,
    hidden_category_counts: Mapping[str, int] | None = None,
    rank_order: Sequence[str] | str | None = None,
    max_items: int = LATEST_MAX_GAMES,
    channel_id: str | int | None = None,
) -> discord.Embed:
    """Build one Discord Rich Embed listing active giveaways (`/latest` and store commands)."""
    return format_discord_game_list_embeds(
        games,
        total=total,
        store_slug=store_slug,
        category=category,
        classifications=classifications,
        hidden_category_counts=hidden_category_counts,
        rank_order=rank_order,
        max_items=max_items,
        max_embeds=1,
        channel_id=channel_id,
    )[0]


def format_discord_qa_reply(
    answer: str,
    *,
    disclaimer: str,
    allowed_urls: set[str] | None = None,
) -> str:
    """Format a grounded Q&A reply for Discord <= 2000 chars while keeping disclaimer intact."""
    body = _strip_trailing_disclaimer(answer, disclaimer)
    cleaned_body = sanitize_untrusted_field(
        body,
        allowed_urls=allowed_urls or set(),
        max_chars=DISCORD_MESSAGE_MAX_CHARS,
    )
    safe_body = _neutralize_discord_channel_mentions(discord.utils.escape_mentions(cleaned_body))
    budget = max(0, DISCORD_MESSAGE_MAX_CHARS - len(disclaimer) - 2)
    clipped_body = _truncate_plain(safe_body, budget)
    return f"{clipped_body}\n\n{disclaimer}" if clipped_body else disclaimer


_GREETING_PHRASES = frozenset(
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
_THANKS_PHRASES = frozenset(
    {
        "thanks",
        "thank you",
        "thx",
        "ty",
        "tysm",
        "thanks a lot",
        "thank you so much",
        "cheers",
        "appreciate it",
    }
)
_VAGUE_CATALOG_PHRASES = frozenset(
    {
        "game",
        "games",
        "new",
        "new game",
        "new games",
        "free",
        "free game",
        "free games",
        "latest",
        "latest game",
        "latest games",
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
        "list",
        "list games",
        "show games",
        "show free games",
    }
)


def _normalize_short_phrase(text: str | None) -> str:
    collapsed = " ".join((text or "").strip().lower().split())
    return collapsed.rstrip("!?.,;: ")


def match_friendly_greeting(text: str | None) -> str | None:
    """Return a friendly /help reply for standalone greetings or thanks, else None."""
    normalized = _normalize_short_phrase(text)
    if normalized in _GREETING_PHRASES:
        return (
            "Hi! I'm the FreePlay bot. Ask me about active free PC game giveaways, "
            "or use /help to view all commands and /latest to see current deals."
        )
    if normalized in _THANKS_PHRASES:
        return match_feedback_phrase(text)
    return None


def match_vague_catalog_query(text: str | None) -> str | None:
    """Return a short /latest hint for vague single-phrase prompts like 'games' or 'new games'."""
    normalized = _normalize_short_phrase(text)
    if normalized in _VAGUE_CATALOG_PHRASES:
        return (
            "Use /latest (or /latest steam) to browse up to 5 active free PC game giveaways "
            "right now, or ask a specific question about a game, store, worth, or end date."
        )
    return None


def format_telegram_catalog_reply(
    games: Sequence[Game],
    total: int,
    *,
    store_slug: str | None,
    category: str | None = None,
    classifications: Mapping[int, OfferClassification] | None = None,
    hidden_category_counts: Mapping[str, int] | None = None,
    rank_order: Sequence[str] | str | None = None,
    max_items: int = TELEGRAM_LIST_DEFAULT_MAX_ITEMS,
    channel_id: str | None = None,
    channel_url: str | None = None,
) -> str:
    """Format a deterministic catalog listing for Telegram HTML without calling Gemini."""
    return format_telegram_latest(
        games,
        total=total,
        store_slug=store_slug,
        category=category,
        classifications=classifications,
        hidden_category_counts=hidden_category_counts,
        rank_order=rank_order,
        max_items=max_items,
        channel_id=channel_id,
        channel_url=channel_url,
    )


def format_discord_catalog_reply(
    games: Sequence[Game],
    total: int,
    *,
    store_slug: str | None,
    category: str | None = None,
    classifications: Mapping[int, OfferClassification] | None = None,
    hidden_category_counts: Mapping[str, int] | None = None,
    rank_order: Sequence[str] | str | None = None,
    channel_id: str | int | None = None,
) -> str:
    """Format a deterministic catalog listing for Discord /ask within 1950 chars."""
    pointer = resolve_discord_channel_pointer(channel_id)
    if total <= 0 or not games:
        empty_text = catalog_zero_match_message(store_slug, category=category)
        desc = f"{empty_text}\n\n{pointer}" if pointer else empty_text
        return f"{desc}\n\n{TEMPLATE_DISCLAIMER}"

    selected = list(games)[:LATEST_MAX_GAMES]
    header = f"**{escape_discord_text(catalog_header(total, store_slug, category=category))}**"
    more = catalog_more_line(total, len(selected), store_slug)
    also = (
        format_also_available_note(
            hidden_category_counts,
            store_slug=store_slug,
            rank_order=rank_order,
        )
        if not category
        else None
    )

    def _build_body(snippet_cap: int) -> tuple[str, bool]:
        blocks: list[str] = []
        has_ai_summary = False
        for idx, game in enumerate(selected, start=1):
            title = (
                sanitize_untrusted_field(game.title or "Free PC Game", max_chars=255)
                or "Free PC Game"
            )
            cls = classifications.get(game.id) if classifications is not None else None
            item_value, item_used_ai = _format_discord_list_item_value(
                game,
                snippet_cap=snippet_cap,
                classification=cls,
            )
            if item_used_ai:
                has_ai_summary = True
            short_title = escape_discord_text(_truncate_plain(title, 80))
            blocks.append(f"**{idx}. {short_title}**\n{item_value}")
        parts = [header, "\n\n".join(blocks)]
        tail_notes = "\n".join(escape_discord_text(seg) for seg in (more, also) if seg)
        if tail_notes:
            parts.append(tail_notes)
        if pointer:
            parts.append(pointer)
        return "\n\n".join(parts), has_ai_summary

    for cap in (100, 40, 0):
        body, has_ai = _build_body(cap)
        disc = disclaimer_for(not has_ai)
        candidate = f"{body}\n\n{disc}"
        if len(candidate) <= DISCORD_MESSAGE_MAX_CHARS:
            return candidate
    budget = max(0, DISCORD_MESSAGE_MAX_CHARS - len(TEMPLATE_DISCLAIMER) - 2)
    plain_body, _ = _build_body(0)
    clipped = _truncate_plain(plain_body, budget)
    return f"{clipped}\n\n{TEMPLATE_DISCLAIMER}" if clipped else TEMPLATE_DISCLAIMER
