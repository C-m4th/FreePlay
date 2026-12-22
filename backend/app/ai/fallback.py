"""Deterministic template fallbacks used when Gemini is unavailable or rejected."""

import re
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime

from app.ai.guardrails import REMOVED_MARKER, sanitize_untrusted_text
from app.ai.schemas import GameSummaryOutput, QAAnswerOutput
from app.core.ranking import OfferClassification, classify_offer
from app.models.game import Game

OFF_TOPIC_MESSAGE = (
    "I can only help with questions about the free PC game giveaways listed on FreePlay."
)
INJECTION_MESSAGE = (
    "I can't follow instructions that try to change how I work. "
    "Please ask a question about a listed free PC game giveaway."
)
NO_CONTEXT_MESSAGE = (
    "There are no active free PC game giveaways listed right now. Please check back later."
)
NOT_IN_METADATA_TEMPLATE = (
    "I don't have that information; please check the official store page."
)

STORE_DISPLAY_NAMES: dict[str, str] = {
    "epic": "Epic Games Store",
    "steam": "Steam",
    "gog": "GOG",
    "itch": "itch.io",
    "humble": "Humble Store",
    "ubisoft": "Ubisoft Connect",
    "ea": "EA app",
    "indiegala": "IndieGala",
    "stove": "Stove",
    "fanatical": "Fanatical",
    "greenmangaming": "Green Man Gaming",
    "battlenet": "Battle.net",
    "amazon": "Prime Gaming",
    "microsoft": "Microsoft Store",
    "drm-free": "DRM-free",
    "pc": "PC",
}

_STORE_KEYWORDS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("epic", re.compile(r"\b(epic|egs)\b", re.IGNORECASE)),
    ("steam", re.compile(r"\bsteam\b", re.IGNORECASE)),
    ("gog", re.compile(r"\bgog\b", re.IGNORECASE)),
    ("itch", re.compile(r"\bitch(?:\.?io)?\b", re.IGNORECASE)),
    ("humble", re.compile(r"\bhumble\b", re.IGNORECASE)),
    ("ubisoft", re.compile(r"\b(ubisoft|uplay)\b", re.IGNORECASE)),
    ("indiegala", re.compile(r"\bindie\s*gala\b", re.IGNORECASE)),
    ("stove", re.compile(r"\bstove\b", re.IGNORECASE)),
    ("fanatical", re.compile(r"\bfanatical\b", re.IGNORECASE)),
    ("greenmangaming", re.compile(r"\bgreen\s*man\s*gaming\b", re.IGNORECASE)),
    ("battlenet", re.compile(r"\bbattle\.?net\b", re.IGNORECASE)),
    ("amazon", re.compile(r"\b(prime gaming|amazon)\b", re.IGNORECASE)),
    ("microsoft", re.compile(r"\b(microsoft store|xbox)\b", re.IGNORECASE)),
)

_INTENT_SPECS = re.compile(r"\b(specs?|requirements?|ram|gpu|cpu|graphics card|run on)\b", re.IGNORECASE)
_INTENT_BASE_GAME = re.compile(
    r"\b(base\s+game|requires?\b.{0,20}\bbase|needs?\b.{0,20}\bbase)\b",
    re.IGNORECASE,
)
_INTENT_CATEGORY = re.compile(
    r"\b(full\s+games?|dlc|add-?ons?|keys?|playtests?|betas?|trials?|early\s+access|category|offer\s+type)\b",
    re.IGNORECASE,
)
_INTENT_ENDING_SOON = re.compile(
    r"\b(end(?:s|ing)?\s+soon(?:est)?|expir(?:e|es|ing)\s+soon(?:est)?|soonest\s+to\s+(?:end|expire))\b",
    re.IGNORECASE,
)
_FULL_GAME_FILTER_RE = re.compile(r"\bfull\s+games?\b", re.IGNORECASE)
_INTENT_END = re.compile(
    r"\b(when|ends?|ending|expire\w*|until|deadline|how long|last)\b", re.IGNORECASE
)
_INTENT_WORTH = re.compile(r"\b(worth|price|cost|value|how much)\b", re.IGNORECASE)
_INTENT_STORE = re.compile(r"\b(where|store|claim\w*|get it|link|redeem)\b", re.IGNORECASE)
_INTENT_GENRE = re.compile(r"\b(genres?|what kind|type of game)\b", re.IGNORECASE)
_INTENT_PLATFORM = re.compile(r"\b(platforms?|windows|linux|mac)\b", re.IGNORECASE)
_INTENT_DESCRIPTION = re.compile(
    r"\b(what is (this|it|that|the game)|what's (this|it)|about|describe|tell me about|"
    r"summary|overview)\b",
    re.IGNORECASE,
)

_MAX_ANSWER_CHARS = 800
_ALNUM_RE = re.compile(r"[a-z0-9]+")


GENERIC_DISPLAY_STORES: frozenset[str] = frozenset({"pc", "drm-free"})
TITLE_DERIVABLE_STORES: frozenset[str] = frozenset(
    {"indiegala", "stove", "itch", "steam", "epic", "gog", "ubisoft"}
)
_TITLE_STORE_SUFFIX_RE = re.compile(
    r"[\(\[]\s*"
    r"(indie\s*gala|indiegala|stove|itch(?:\.?io)?|steam|"
    r"epic\s*games(?:\s*store)?|gog(?:\.com)?|ubisoft(?:\s*connect)?)"
    r"\s*[\)\]]",
    re.IGNORECASE,
)
_XBOX_TITLE_TAG_RE = re.compile(r"[\(\[]\s*xbox\s*[\)\]]", re.IGNORECASE)


def has_xbox_title_tag(title: str | None) -> bool:
    """Return True when title carries an explicit (Xbox) or [Xbox] storefront tag."""
    return bool(title and _XBOX_TITLE_TAG_RE.search(title))


def _suffix_token_to_slug(token: str) -> str | None:
    cleaned = re.sub(r"\s+", " ", (token or "").strip().lower())
    if cleaned in {"indiegala", "indie gala"}:
        return "indiegala"
    if cleaned == "stove":
        return "stove"
    if cleaned in {"itch", "itch.io", "itchio"}:
        return "itch"
    if cleaned == "steam":
        return "steam"
    if cleaned.startswith("epic"):
        return "epic"
    if cleaned.startswith("gog"):
        return "gog"
    if cleaned.startswith("ubisoft"):
        return "ubisoft"
    return None


def resolve_display_store_slug(store: str | None, title: str | None = None) -> str:
    """Derive a display-only store slug from known title suffixes when stored store is generic."""
    slug = (store or "pc").strip().lower() or "pc"
    if slug in GENERIC_DISPLAY_STORES and title:
        matches = _TITLE_STORE_SUFFIX_RE.findall(title)
        for token in reversed(matches):
            derived = _suffix_token_to_slug(token)
            if derived:
                return derived
    return slug


def resolve_display_store_name(store: str | None, title: str | None = None) -> str:
    """Return human-readable store label for alerts/lists without mutating stored Game.store."""
    slug = resolve_display_store_slug(store, title)
    if (slug in GENERIC_DISPLAY_STORES or slug == "microsoft") and has_xbox_title_tag(title):
        return "Microsoft Store (Xbox)"
    return store_display_name(slug)


def store_display_name(slug: str) -> str:
    """Human-readable storefront name for a canonical store slug."""
    return STORE_DISPLAY_NAMES.get(slug, slug.title())


def format_end_date(value: datetime | None) -> str | None:
    """Format end date as e.g. 'January 9, 2027 23:59 UTC' without a leading zero on day."""
    if value is None:
        return None
    aware = value.replace(tzinfo=UTC) if value.tzinfo is None else value
    utc_dt = aware.astimezone(UTC)
    return f"{utc_dt.strftime('%B')} {utc_dt.day}, {utc_dt.strftime('%Y %H:%M UTC')}"


def _safe_title(game: Game) -> str:
    cleaned, _ = sanitize_untrusted_text(game.title or "", 255)
    cleaned = cleaned.replace(REMOVED_MARKER, "").strip()
    return cleaned or "This giveaway"


def build_list_template_summary_from_fields(
    *,
    store: str | None,
    title: str | None,
    genres: Sequence[str] | None,
    category: str = "full_game_store",
    needs_base_game: bool = False,
) -> str:
    """Concise list-view fallback summary built from plain fields (no Game ORM dependency)."""
    store_name = resolve_display_store_name(store, title)
    if category == "full_game_key":
        text = f"Free {store_name} key giveaway — see claim instructions on the official page."
    elif category == "store_content":
        if needs_base_game:
            text = f"Free DLC or in-game content on {store_name} (base game required)."
        else:
            text = f"Free DLC, bonus code, or in-game content on {store_name}."
    elif category == "early_access":
        text = f"Early access build available on {store_name}."
    elif category == "playtest_beta":
        text = f"Playtest or beta access on {store_name}."
    elif category == "trial_temporary":
        text = f"Temporary free trial, weekend, or demo on {store_name}."
    else:
        text = f"Free PC game available to claim on {store_name}."
    clean_genres = [g for g in (genres or []) if isinstance(g, str) and g.strip()][:3]
    if clean_genres:
        text += f" Genres: {', '.join(clean_genres)}."
    return text


def build_list_template_summary(
    game: Game,
    *,
    category: str = "full_game_store",
    needs_base_game: bool = False,
) -> str:
    """Concise list-view fallback summary that omits price and end date shown on the line."""
    return build_list_template_summary_from_fields(
        store=game.store,
        title=game.title,
        genres=game.genres,
        category=category,
        needs_base_game=needs_base_game,
    )


def build_fallback_summary(game: Game) -> GameSummaryOutput:
    """Deterministic one-sentence summary from structured metadata only."""
    title = _safe_title(game)
    store_name = resolve_display_store_name(game.store, game.title)
    text = f"{title} is free to claim on {store_name} for a limited time"
    end = format_end_date(game.end_date)
    if end:
        text += f" until {end}"
    if game.worth:
        text += f", normally worth {game.worth}"
    text += "."
    genres = [g for g in (game.genres or []) if isinstance(g, str) and g.strip()][:3]
    if genres:
        text += f" Genres: {', '.join(genres)}."

    platforms = [p.strip() for p in (game.platforms or []) if isinstance(p, str) and p.strip()]
    platform = ", ".join(platforms)[:120] if platforms else "PC"

    tags: list[str] = []
    for genre in game.genres or []:
        try:
            candidate = GameSummaryOutput(
                summary="placeholder summary text here",
                genre_tags=[genre],
                platform=platform,
                expiry=end,
            )
        except ValueError:
            continue
        for tag in candidate.genre_tags:
            if tag.lower() not in {t.lower() for t in tags}:
                tags.append(tag)
        if len(tags) >= 5:
            break
    return GameSummaryOutput(
        summary=text[:400],
        genre_tags=tags[:5],
        platform=platform,
        expiry=end,
    )


def _norm_words(value: str) -> str:
    return " ".join(_ALNUM_RE.findall(value.lower()))


def _not_in_metadata(_title: str) -> QAAnswerOutput:
    return QAAnswerOutput(
        status="not_in_metadata",
        answer=NOT_IN_METADATA_TEMPLATE,
        cited_fields=[],
    )


def _answered(text: str, cited: list[str]) -> QAAnswerOutput:
    return QAAnswerOutput(
        status="answered",
        answer=text[:_MAX_ANSWER_CHARS],
        cited_fields=cited,  # type: ignore[arg-type]
    )


def _answer_single_game(
    question: str,
    game: Game,
    *,
    classification: OfferClassification | None = None,
) -> QAAnswerOutput:
    title = _safe_title(game)

    if _INTENT_SPECS.search(question):
        specs, _ = sanitize_untrusted_text(game.min_specs or "", 500)
        specs = specs.replace(REMOVED_MARKER, "").strip()
        if not specs:
            return _not_in_metadata(title)
        return _answered(f"Minimum specs listed for {title}: {specs}", ["min_specs"])

    if _INTENT_BASE_GAME.search(question):
        cls = classification or classify_offer(game)
        if cls.needs_base_game:
            return _answered(
                f"Yes, {title} requires a base game ({cls.short_label}). "
                "Please check the official store page for the required title.",
                ["category_label", "needs_base_game"],
            )
        if cls.category == "store_content":
            return _answered(
                f"No base game requirement is confirmed in the listed metadata for {title} "
                f"({cls.short_label}); please check the official store page.",
                ["category_label", "needs_base_game"],
            )
        return _answered(
            f"No — {title} is listed as {cls.short_label}, not DLC requiring a base game.",
            ["category", "category_label", "needs_base_game"],
        )

    if _INTENT_END.search(question):
        end = format_end_date(game.end_date)
        if end:
            return _answered(f"{title} ends on {end}.", ["end_date"])
        return _answered(f"No end date is listed for {title}.", ["end_date"])

    if _INTENT_WORTH.search(question):
        if not game.worth:
            return _not_in_metadata(title)
        return _answered(f"{title} is normally worth {game.worth}.", ["worth"])

    if _INTENT_STORE.search(question):
        return _answered(
            f"{title} is free on {resolve_display_store_name(game.store, game.title)}. "
            f"Claim it from the official listing: {game.claim_url}",
            ["store", "claim_url"],
        )

    if _INTENT_CATEGORY.search(question):
        cls = classification or classify_offer(game)
        store_name = resolve_display_store_name(game.store, game.title)
        if cls.needs_base_game:
            return _answered(
                f"{title} is listed as {cls.short_label} on {store_name}. It requires a base game.",
                ["category", "category_label", "needs_base_game"],
            )
        return _answered(
            f"{title} is listed as {cls.short_label} on {store_name}.",
            ["category", "category_label"],
        )

    if _INTENT_GENRE.search(question):
        genres = list(game.genres or []) or list(game.ai_genre_tags or [])
        if not genres:
            return _not_in_metadata(title)
        return _answered(f"{title} genres: {', '.join(genres)}.", ["genres"])

    if _INTENT_PLATFORM.search(question):
        platforms = list(game.platforms or [])
        if not platforms:
            return _not_in_metadata(title)
        return _answered(f"{title} is listed for: {', '.join(platforms)}.", ["platforms"])

    if _INTENT_DESCRIPTION.search(question):
        description, _ = sanitize_untrusted_text(game.description_raw or "", 1500)
        description = description.replace(REMOVED_MARKER, "").strip()
        description = re.sub(r"\s{2,}", " ", description)[:300].strip()
        if not description:
            return _not_in_metadata(title)
        return _answered(f"About {title}: {description}", ["description"])

    return _not_in_metadata(title)


def _answer_catalog(
    question: str,
    games: list[Game],
    *,
    classifications: Mapping[int, OfferClassification] | None = None,
) -> QAAnswerOutput:
    question_words = f" {_norm_words(question)} "
    for game in games:
        title_words = _norm_words(game.title or "")
        if title_words and f" {title_words} " in question_words:
            cls = classifications.get(game.id) if classifications is not None else None
            return _answer_single_game(question, game, classification=cls)

    if _INTENT_ENDING_SOON.search(question):
        want_full = bool(_FULL_GAME_FILTER_RE.search(question))
        pool = [
            g
            for g in games
            if (not want_full)
            or (
                (classifications.get(g.id) if classifications is not None else None)
                or classify_offer(g)
            ).category
            == "full_game_store"
        ]
        with_end = [g for g in pool if g.end_date is not None]
        with_end.sort(
            key=lambda g: (
                g.end_date.replace(tzinfo=UTC)
                if g.end_date.tzinfo is None
                else g.end_date.astimezone(UTC),
                g.id,
            )
        )
        if not with_end:
            msg = (
                "No active full games with a listed end date are available right now."
                if want_full
                else "No active giveaways with a listed end date are available right now."
            )
            return QAAnswerOutput(status="not_in_metadata", answer=msg, cited_fields=[])
        entries: list[str] = []
        for game in with_end[:5]:
            entries.append(
                f"{_safe_title(game)} on {resolve_display_store_name(game.store, game.title)} "
                f"(ends {format_end_date(game.end_date)})"
            )
        prefix = "Ending soonest (full games): " if want_full else "Ending soonest: "
        return _answered(
            prefix + "; ".join(entries) + ".",
            ["title", "store", "end_date", "category"],
        )

    selected = games
    for slug, pattern in _STORE_KEYWORDS:
        if pattern.search(question):
            selected = [
                g
                for g in games
                if g.store == slug
                or resolve_display_store_slug(g.store, g.title) == slug
                or (slug == "microsoft" and has_xbox_title_tag(g.title))
            ]
            if not selected:
                return QAAnswerOutput(
                    status="not_in_metadata",
                    answer=f"No active giveaways on {store_display_name(slug)} are listed right now.",
                    cited_fields=[],
                )
            break

    entries: list[str] = []
    for game in selected[:5]:
        end = format_end_date(game.end_date)
        suffix = f"ends {end}" if end else "no end date listed"
        entries.append(
            f"{_safe_title(game)} on {resolve_display_store_name(game.store, game.title)} ({suffix})"
        )
    return _answered(
        "Active free giveaways: " + "; ".join(entries) + ".",
        ["title", "store", "end_date"],
    )


def build_fallback_answer(
    question: str,
    games: list[Game],
    *,
    game_scoped: bool = False,
    classifications: Mapping[int, OfferClassification] | None = None,
) -> QAAnswerOutput:
    """Deterministic grounded answer built only from structured game fields."""
    if not games:
        return QAAnswerOutput(status="not_in_metadata", answer=NO_CONTEXT_MESSAGE)
    if game_scoped:
        cls = classifications.get(games[0].id) if classifications is not None else None
        return _answer_single_game(question, games[0], classification=cls)
    return _answer_catalog(question, games, classifications=classifications)
