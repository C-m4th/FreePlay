"""Normalization helpers for giveaway titles, stores, URLs, prices, and dates."""

import hashlib
import html
import logging
import re
import unicodedata
from datetime import UTC, datetime, timedelta, timezone, tzinfo
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from urllib.parse import unquote, urlsplit, urlunsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.ingestion.base import NormalizedGame, RawGameItem

logger = logging.getLogger("freeplay.ingestion.normalizer")

_LEADING_PROMO_RE = re.compile(r"^(?:free|giveaway)\s*:\s*", re.IGNORECASE)

GENERIC_STORES: frozenset[str] = frozenset({"pc", "drm-free"})

_TAG_TERMS = (
    r"epic\s+games\s+store|"
    r"epic\s+games|"
    r"epic|"
    r"egs|"
    r"steam|"
    r"gog\.com|"
    r"gog|"
    r"pc|"
    r"windows|"
    r"itch\.io|"
    r"itchio|"
    r"itch|"
    r"stove|"
    r"ubisoft\s+connect|"
    r"ubisoft|"
    r"uplay|"
    r"ea\s+app|"
    r"ea|"
    r"origin|"
    r"humble\s+bundle|"
    r"humble\s+store|"
    r"humble|"
    r"drm[-\s]*free|"
    r"indiegala|"
    r"prime\s+gaming|"
    r"amazon|"
    r"fanatical|"
    r"battle\.net|"
    r"microsoft\s+store|"
    r"free\s+giveaway|"
    r"free\s+game|"
    r"free\s+key|"
    r"free\s+to\s+keep|"
    r"giveaway"
)

_TRAILING_BRACKETED_TAG_RE = re.compile(
    rf"(?:\s*[-|:]\s*|\s+)[\(\[]\s*(?:{_TAG_TERMS})(?:\s*[,/|]\s*(?:{_TAG_TERMS}))*\s*[\)\]]\s*$",
    re.IGNORECASE,
)

_TRAILING_GIVEAWAY_PHRASE_RE = re.compile(
    r"(?:\s*[-|:]\s*|\s+)(?:free\s+giveaway|free\s+game|free\s+key|free\s+to\s+keep|giveaway)\s*$",
    re.IGNORECASE,
)

_TRAILING_SEPARATOR_STORE_RE = re.compile(
    r"(?:\s*[-|]\s*)(?:epic\s+games\s+store|epic\s+games|epic|egs|steam|gog\.com|gog|"
    r"itch\.io|itch|ubisoft\s+connect|ubisoft|uplay|ea\s+app|humble\s+bundle|"
    r"humble\s+store|humble|drm[-\s]*free|indiegala|prime\s+gaming|fanatical|"
    r"battle\.net|microsoft\s+store)\s*$",
    re.IGNORECASE,
)

_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")

_STORE_PATTERNS: tuple[tuple[str, re.Pattern[str], tuple[str, ...]], ...] = (
    (
        "epic",
        re.compile(r"\b(?:epic\s*games(?:\s*store)?|epic|egs)\b", re.IGNORECASE),
        ("epicgames.com",),
    ),
    (
        "steam",
        re.compile(r"\b(?:steam|steampowered)\b", re.IGNORECASE),
        ("steampowered.com", "steamcommunity.com"),
    ),
    (
        "gog",
        re.compile(r"\b(?:gog(?:\.com)?)\b", re.IGNORECASE),
        ("gog.com",),
    ),
    (
        "itch",
        re.compile(r"\b(?:itch(?:\.?io)?)\b", re.IGNORECASE),
        ("itch.io",),
    ),
    (
        "humble",
        re.compile(r"\b(?:humble(?:\s*(?:bundle|store))?)\b", re.IGNORECASE),
        ("humblebundle.com",),
    ),
    (
        "ubisoft",
        re.compile(r"\b(?:ubisoft(?:\s*connect)?|uplay)\b", re.IGNORECASE),
        ("ubisoft.com", "ubi.com"),
    ),
    (
        "ea",
        re.compile(r"\b(?:ea\s*app|origin|ea)\b", re.IGNORECASE),
        ("ea.com",),
    ),
    (
        "indiegala",
        re.compile(r"\b(?:indiegala|indie\s*gala)\b", re.IGNORECASE),
        ("indiegala.com",),
    ),
    (
        "fanatical",
        re.compile(r"\bfanatical\b", re.IGNORECASE),
        ("fanatical.com",),
    ),
    (
        "greenmangaming",
        re.compile(r"\b(?:green\s*man\s*gaming|greenmangaming|gmg)\b", re.IGNORECASE),
        ("greenmangaming.com",),
    ),
    (
        "battlenet",
        re.compile(r"\b(?:battle\.?net|blizzard)\b", re.IGNORECASE),
        ("battle.net", "blizzard.com"),
    ),
    (
        "amazon",
        re.compile(r"\b(?:prime\s*gaming|amazon(?:\s*games)?)\b", re.IGNORECASE),
        ("gaming.amazon.com", "amazon.com"),
    ),
    (
        "microsoft",
        re.compile(r"\b(?:microsoft\s*store|xbox\s*pc)\b", re.IGNORECASE),
        ("microsoft.com", "xbox.com"),
    ),
    (
        "stove",
        re.compile(r"\bstove\b", re.IGNORECASE),
        ("onstove.com", "store.onstove.com"),
    ),
    (
        "drm-free",
        re.compile(r"\bdrm[-\s]*free\b", re.IGNORECASE),
        (),
    ),
)

_TRACKING_QUERY_NAMES = frozenset({"fbclid", "gclid", "mc_cid", "mc_eid"})
_DATE_ONLY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_END_DATE_SENTINELS = frozenset({"", "n/a", "na", "none", "null", "-", "unlimited"})
_WORTH_SENTINELS = frozenset({"", "n/a", "na", "free", "$0", "$0.00", "0", "0.00"})
_BLOCK_TAGS = frozenset({"br", "p", "div", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6"})
_IGNORED_TAGS = frozenset({"script", "style"})


class _HTMLTextExtractor(HTMLParser):
    """Minimal stdlib HTML-to-text extractor for RSS feed summaries."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._parts: list[str] = []
        self._ignored_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lowered = tag.lower()
        if lowered in _IGNORED_TAGS:
            self._ignored_depth += 1
        elif self._ignored_depth == 0 and lowered in _BLOCK_TAGS:
            self._parts.append(" ")

    def handle_endtag(self, tag: str) -> None:
        lowered = tag.lower()
        if lowered in _IGNORED_TAGS and self._ignored_depth > 0:
            self._ignored_depth -= 1
        elif self._ignored_depth == 0 and lowered in _BLOCK_TAGS:
            self._parts.append(" ")

    def handle_data(self, data: str) -> None:
        if self._ignored_depth == 0 and data:
            self._parts.append(data)

    def get_text(self) -> str:
        return "".join(self._parts)


def strip_html_tags(text: str) -> str:
    """Strip HTML markup and normalize whitespace from RSS description text."""
    if not text:
        return ""
    extractor = _HTMLTextExtractor()
    extractor.feed(text)
    extractor.close()
    unescaped = html.unescape(extractor.get_text())
    return re.sub(r"\s+", " ", unescaped).strip()


def clean_display_title(raw_title: str) -> str:
    """Unescape entities, normalize Unicode, and collapse whitespace for display."""
    normalized = unicodedata.normalize("NFC", html.unescape(raw_title or ""))
    collapsed = re.sub(r"\s+", " ", normalized).strip()
    return collapsed[:255].rstrip()


def normalize_title(raw_title: str) -> str:
    """Produce a canonical title key for cross-source giveaway deduplication."""
    unescaped = html.unescape(raw_title or "")
    # Strip trademark symbols before NFKC so '™' does not expand into 'TM'.
    for symbol in ("™", "®", "©", "℠"):
        unescaped = unescaped.replace(symbol, "")
    text = unicodedata.normalize("NFKC", unescaped)
    text = re.sub(r"\s+", " ", text).strip()

    while True:
        updated = _LEADING_PROMO_RE.sub("", text).strip()
        if updated == text:
            break
        text = updated

    while True:
        updated = _TRAILING_GIVEAWAY_PHRASE_RE.sub("", text).strip()
        updated = _TRAILING_BRACKETED_TAG_RE.sub("", updated).strip()
        updated = _TRAILING_SEPARATOR_STORE_RE.sub("", updated).strip()
        if updated == text:
            break
        text = updated

    text = text.lower().replace("&", " and ")
    text = _NON_ALNUM_RE.sub(" ", text).strip()
    return text[:255].strip()


def _match_store_text(text: str) -> str | None:
    for slug, pattern, _domains in _STORE_PATTERNS:
        if pattern.search(text):
            return slug
    return None


def _match_store_host(claim_url: str) -> str | None:
    if not claim_url:
        return None
    try:
        host = (urlsplit(claim_url).hostname or "").lower()
    except ValueError:
        return None
    if not host:
        return None
    for slug, _pattern, domains in _STORE_PATTERNS:
        for domain in domains:
            if host == domain or host.endswith(f".{domain}"):
                return slug
    return None


def normalize_store(
    store_hint: str | None,
    *,
    title: str = "",
    claim_url: str = "",
    platforms: list[str] | None = None,
) -> str:
    """Resolve a canonical store slug, preferring specific stores over generic hints."""
    generic_fallback: str | None = None

    if store_hint:
        matched = _match_store_text(store_hint)
        if matched:
            if matched not in GENERIC_STORES:
                return matched
            generic_fallback = matched

    if platforms:
        for platform in platforms:
            matched = _match_store_text(platform)
            if matched:
                if matched not in GENERIC_STORES:
                    return matched
                if generic_fallback is None:
                    generic_fallback = matched

    if title:
        matched = _match_store_text(title)
        if matched:
            if matched not in GENERIC_STORES:
                return matched
            if generic_fallback is None:
                generic_fallback = matched

    if claim_url:
        matched = _match_store_host(claim_url)
        if matched:
            if matched not in GENERIC_STORES:
                return matched
            if generic_fallback is None:
                generic_fallback = matched

    return generic_fallback or "pc"


_GAMERPOWER_SENTINEL_SLUGS = frozenset(
    {"", "n-a", "na", "none", "null", "giveaways", "rss", "api"}
)


def _is_gamerpower_host(host: str | None) -> bool:
    if not host:
        return False
    lowered = host.strip().lower().rstrip(".")
    return lowered == "gamerpower.com" or lowered.endswith(".gamerpower.com")


def extract_gamerpower_slug(url: str | None) -> str | None:
    """Return canonical GamerPower giveaway slug (/open/<slug> or /<slug>), excluding sentinels."""
    if not url or not isinstance(url, str):
        return None
    cleaned = url.strip()
    if not cleaned:
        return None
    try:
        parts = urlsplit(cleaned)
    except ValueError:
        return None
    if parts.scheme.lower() not in {"http", "https"} or not _is_gamerpower_host(parts.hostname):
        return None
    path = (parts.path or "").strip("/").lower()
    if path.startswith("open/"):
        path = path[len("open/") :].strip("/")
    if not path or "/" in path or path in _GAMERPOWER_SENTINEL_SLUGS:
        return None
    return path


def is_gamerpower_attributed_metadata(
    *,
    source: str | None,
    source_attribution: str | None,
    claim_url: str | None,
) -> bool:
    """Return True when stored metadata indicates GamerPower API or gamerpower.com RSS origin."""
    if (source or "").strip().lower() == "gamerpower":
        return True
    if extract_gamerpower_slug(claim_url) is not None:
        return True
    if claim_url:
        try:
            if _is_gamerpower_host(urlsplit(claim_url.strip()).hostname):
                return True
        except ValueError:
            pass
    return "gamerpower.com" in (source_attribution or "").lower()


def canonicalize_store_filter(store_query: str) -> str:
    """Normalize a user-supplied store filter query without collapsing unknown names."""
    cleaned = store_query.strip()
    if not cleaned:
        return ""
    matched = _match_store_text(cleaned)
    if matched:
        return matched
    if re.fullmatch(r"(?:pc|windows)", cleaned, re.IGNORECASE):
        return "pc"
    return cleaned.lower()


def normalize_url(url: str) -> str:
    """Validate and canonicalize an HTTP(S) URL while preserving raw query encodings."""
    cleaned = (url or "").strip()
    if not cleaned:
        raise ValueError("URL must not be empty.")

    parsed = urlsplit(cleaned)
    scheme = parsed.scheme.lower()
    if scheme not in {"http", "https"}:
        raise ValueError(f"Unsupported URL scheme: {parsed.scheme!r}")

    hostname = (parsed.hostname or "").lower()
    if not hostname:
        raise ValueError("URL must include a hostname.")

    host_part = f"[{hostname}]" if ":" in hostname else hostname
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("URL contains an invalid port.") from exc

    netloc = f"{host_part}:{port}" if port is not None else host_part

    path = parsed.path
    if path and path != "/":
        path = path.rstrip("/")

    kept_params: list[str] = []
    if parsed.query:
        for pair in parsed.query.split("&"):
            if not pair:
                continue
            key_raw = pair.split("=", 1)[0]
            key_lower = unquote(key_raw).strip().lower()
            if key_lower in _TRACKING_QUERY_NAMES or key_lower.startswith("utm_"):
                continue
            kept_params.append(pair)

    query = "&".join(kept_params)
    return urlunsplit((scheme, netloc, path, query, ""))


def _gamerpower_tz() -> tzinfo:
    """Return America/New_York tzinfo (GamerPower API published_date zone), EST fallback."""
    try:
        return ZoneInfo("America/New_York")
    except ZoneInfoNotFoundError:
        return timezone(timedelta(hours=-5))


def parse_published_date(
    raw_value: str | datetime | None,
    *,
    naive_tz: tzinfo = UTC,
) -> datetime | None:
    """Parse API/RSS published timestamps into timezone-aware UTC datetimes."""
    if raw_value is None:
        return None
    if isinstance(raw_value, datetime):
        if raw_value.tzinfo is None:
            return raw_value.replace(tzinfo=naive_tz).astimezone(UTC)
        return raw_value.astimezone(UTC)

    cleaned = str(raw_value).strip()
    if cleaned.lower() in _END_DATE_SENTINELS:
        return None

    iso_candidate = f"{cleaned[:-1]}+00:00" if cleaned.endswith("Z") else cleaned
    try:
        parsed_iso = datetime.fromisoformat(iso_candidate)
        if parsed_iso.tzinfo is None:
            return parsed_iso.replace(tzinfo=naive_tz).astimezone(UTC)
        return parsed_iso.astimezone(UTC)
    except ValueError:
        pass

    try:
        parsed_rfc = parsedate_to_datetime(cleaned)
        if parsed_rfc.tzinfo is None:
            return parsed_rfc.replace(tzinfo=naive_tz).astimezone(UTC)
        return parsed_rfc.astimezone(UTC)
    except (TypeError, ValueError):
        logger.warning("Unable to parse published_date %r; treating as unknown.", raw_value)
        return None


def parse_gamerpower_published_date(raw_value: str | datetime | None) -> datetime | None:
    """Parse GamerPower API published_date (verified US Eastern naive timestamp) to UTC."""
    return parse_published_date(raw_value, naive_tz=_gamerpower_tz())


def parse_end_date(raw_value: str | datetime | None) -> datetime | None:
    """Parse API/feed expiration timestamps into timezone-aware UTC datetimes."""
    if raw_value is None:
        return None
    if isinstance(raw_value, datetime):
        if raw_value.tzinfo is None:
            return raw_value.replace(tzinfo=UTC)
        return raw_value.astimezone(UTC)

    cleaned = raw_value.strip()
    if cleaned.lower() in _END_DATE_SENTINELS:
        return None

    if _DATE_ONLY_RE.match(cleaned):
        parsed_date = datetime.fromisoformat(f"{cleaned}T23:59:59+00:00")
        return parsed_date.astimezone(UTC)

    iso_candidate = f"{cleaned[:-1]}+00:00" if cleaned.endswith("Z") else cleaned
    try:
        parsed_iso = datetime.fromisoformat(iso_candidate)
        if parsed_iso.tzinfo is None:
            return parsed_iso.replace(tzinfo=UTC)
        return parsed_iso.astimezone(UTC)
    except ValueError:
        pass

    try:
        parsed_rfc = parsedate_to_datetime(cleaned)
        if parsed_rfc.tzinfo is None:
            return parsed_rfc.replace(tzinfo=UTC)
        return parsed_rfc.astimezone(UTC)
    except (TypeError, ValueError):
        logger.warning("Unable to parse end_date %r; treating as unknown.", raw_value)
        return None


def normalize_worth(raw_worth: str | None) -> str | None:
    """Clean original retail worth strings and treat zero/free sentinels as None."""
    if raw_worth is None:
        return None
    cleaned = re.sub(r"\s+", " ", raw_worth).strip()
    if cleaned.lower() in _WORTH_SENTINELS:
        return None
    return cleaned[:32]


def _dedup_string_list(values: list[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        cleaned = re.sub(r"\s+", " ", str(value)).strip()
        if not cleaned:
            continue
        key = cleaned.lower()
        if key not in seen:
            seen.add(key)
            result.append(cleaned)
    return result


def normalize_raw_item(
    raw: RawGameItem,
    *,
    now: datetime | None = None,
) -> NormalizedGame | None:
    """Transform a RawGameItem into a validated NormalizedGame or return None."""
    display_title = clean_display_title(raw.title)
    norm_title = normalize_title(display_title)
    if not display_title or not norm_title:
        return None

    try:
        claim_url = normalize_url(raw.claim_url)
    except ValueError:
        return None

    claim_url_hash = hashlib.sha256(claim_url.encode("utf-8")).hexdigest()

    image_url: str | None = None
    if raw.image_url:
        try:
            image_url = normalize_url(raw.image_url)
        except ValueError:
            image_url = None

    genres = _dedup_string_list(raw.genres_raw)
    platforms = _dedup_string_list(raw.platforms_raw) or ["PC"]
    store = normalize_store(
        raw.store_hint,
        title=display_title,
        claim_url=claim_url,
        platforms=platforms,
    )

    description_raw = strip_html_tags(raw.description_raw)
    end_date = parse_end_date(raw.end_date_raw)
    cutoff = now if now is not None else datetime.now(UTC)
    if cutoff.tzinfo is None:
        cutoff = cutoff.replace(tzinfo=UTC)
    status = "expired" if (end_date is not None and end_date <= cutoff) else "active"

    source_id = (raw.source_id or "").strip()[:128] or claim_url_hash[:32]
    attribution = (raw.source_attribution or "").strip()[:255] or None

    return NormalizedGame(
        title=display_title,
        normalized_title=norm_title,
        store=store,
        source=raw.source.strip()[:64],
        source_id=source_id,
        source_attribution=attribution,
        claim_url=claim_url,
        claim_url_hash=claim_url_hash,
        image_url=image_url,
        description_raw=description_raw,
        end_date=end_date,
        worth=normalize_worth(raw.worth_raw),
        genres=genres,
        platforms=platforms,
        min_specs=raw.min_specs.strip() if raw.min_specs and raw.min_specs.strip() else None,
        status=status,
    )
