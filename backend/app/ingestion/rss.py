"""Official RSS/Atom giveaway feed source adapter."""

import logging
import re
from collections.abc import Sequence
from datetime import datetime
from typing import Any
from urllib.parse import urlsplit

import feedparser
import httpx

from app.core.config import Settings
from app.ingestion.base import RawGameItem, Source, SourceFetchError, open_http_client
from app.ingestion.normalizer import (
    extract_gamerpower_slug,
    normalize_url,
    parse_published_date,
    strip_html_tags,
)

logger = logging.getLogger("freeplay.ingestion.rss")

_EXCLUDED_TAG_TERMS = frozenset({"dlc", "loot", "in-game loot", "beta"})
_EXCLUDED_TITLE_RE = re.compile(
    r"\b(?:dlc|in-game\s+loot|loot\s+pack|beta\s+key|closed\s+beta)\b",
    re.IGNORECASE,
)


def _derive_rss_attribution(feed_url: str) -> str:
    host = (urlsplit(feed_url).hostname or "").lower()
    if host == "gamerpower.com" or host.endswith(".gamerpower.com"):
        return "GamerPower (https://www.gamerpower.com)"
    return f"RSS ({host})" if host else "RSS Feed"


def _extract_entry_image(entry: Any) -> str | None:
    for key in ("media_content", "media_thumbnail"):
        media_items = entry.get(key)
        if isinstance(media_items, list):
            for media in media_items:
                if isinstance(media, dict):
                    url = media.get("url")
                    if isinstance(url, str) and url.strip():
                        return url.strip()

    enclosures = entry.get("enclosures")
    if isinstance(enclosures, list):
        for enclosure in enclosures:
            if not isinstance(enclosure, dict):
                continue
            mime = str(enclosure.get("type") or "").lower()
            href = enclosure.get("href") or enclosure.get("url")
            if mime.startswith("image/") and isinstance(href, str) and href.strip():
                return href.strip()

    return None


def _extract_entry_tags(entry: Any) -> list[str]:
    tags: list[str] = []
    raw_tags = entry.get("tags")
    if isinstance(raw_tags, list):
        for tag in raw_tags:
            if isinstance(tag, dict):
                term = tag.get("term") or tag.get("label")
                if isinstance(term, str) and term.strip():
                    tags.append(term.strip())
    category = entry.get("category")
    if isinstance(category, str) and category.strip():
        tags.append(category.strip())
    return tags


class RSSSource(Source):
    """Polls configurable official RSS/Atom giveaway feeds via feedparser."""

    def __init__(
        self,
        settings: Settings,
        *,
        feed_urls: Sequence[str] | None = None,
    ) -> None:
        self._settings = settings
        self._feed_urls = (
            [url.strip() for url in feed_urls if url.strip()]
            if feed_urls is not None
            else settings.rss_feeds_list
        )
        self.last_published_by_slug: dict[str, datetime] = {}

    @property
    def name(self) -> str:
        return "rss"

    async def fetch(self, client: httpx.AsyncClient | None = None) -> list[RawGameItem]:
        """Fetch and parse all configured official RSS/Atom feeds."""
        self.last_published_by_slug = {}
        if not self._feed_urls:
            return []

        collected: list[RawGameItem] = []
        errors: list[str] = []
        succeeded_feeds = 0

        async with open_http_client(self._settings, client) as active_client:
            for feed_url in self._feed_urls:
                try:
                    feed_items = await self._fetch_single_feed(active_client, feed_url)
                    collected.extend(feed_items)
                    succeeded_feeds += 1
                except SourceFetchError as exc:
                    errors.append(f"{feed_url}: {exc.reason}")
                    logger.warning("RSS feed %s failed: %s", feed_url, exc.reason)

        if succeeded_feeds == 0 and errors:
            raise SourceFetchError(self.name, "; ".join(errors), retryable=True)

        return collected

    async def _fetch_single_feed(
        self,
        client: httpx.AsyncClient,
        feed_url: str,
    ) -> list[RawGameItem]:
        try:
            response = await client.get(feed_url)
        except httpx.TimeoutException as exc:
            raise SourceFetchError(self.name, f"Request timed out: {exc}", retryable=True) from exc
        except httpx.RequestError as exc:
            raise SourceFetchError(self.name, f"Network error: {exc}", retryable=True) from exc

        if not (200 <= response.status_code < 300):
            retryable = response.status_code >= 500 or response.status_code == 429
            raise SourceFetchError(
                self.name,
                f"HTTP {response.status_code}",
                retryable=retryable,
            )

        parsed = feedparser.parse(response.text)
        entries = list(getattr(parsed, "entries", []) or [])
        if getattr(parsed, "bozo", False) and not entries:
            bozo_exc = getattr(parsed, "bozo_exception", "Malformed XML")
            raise SourceFetchError(self.name, f"Malformed feed XML: {bozo_exc}", retryable=False)

        attribution = _derive_rss_attribution(feed_url)
        items: list[RawGameItem] = []
        for entry in entries:
            item = self._parse_entry(entry, attribution=attribution)
            if item is not None:
                items.append(item)
        return items

    def _parse_entry(self, entry: Any, *, attribution: str) -> RawGameItem | None:
        raw_title = entry.get("title")
        raw_link = entry.get("link")
        if not isinstance(raw_title, str) or not raw_title.strip():
            return None
        if not isinstance(raw_link, str) or not raw_link.strip():
            return None

        title = raw_title.strip()
        link = raw_link.strip()
        tags = _extract_entry_tags(entry)
        if any(tag.lower() in _EXCLUDED_TAG_TERMS for tag in tags):
            return None
        if _EXCLUDED_TITLE_RE.search(title):
            return None

        raw_summary = entry.get("summary") or entry.get("description") or ""
        description_raw = strip_html_tags(str(raw_summary)) if raw_summary else ""

        raw_id = entry.get("id") or entry.get("guid") or link
        source_id = str(raw_id).strip() if raw_id else link

        store_hint = ", ".join(tags) if tags else None
        raw_pub = entry.get("published") or entry.get("updated")
        published_dt = parse_published_date(raw_pub) if isinstance(raw_pub, str) else None
        if published_dt is not None:
            key = extract_gamerpower_slug(link)
            if key is None:
                try:
                    key = normalize_url(link)
                except ValueError:
                    key = None
            if key:
                self.last_published_by_slug[key] = published_dt

        return RawGameItem(
            source=self.name,
            source_id=source_id,
            source_attribution=attribution,
            title=title,
            store_hint=store_hint,
            claim_url=link,
            image_url=_extract_entry_image(entry),
            description_raw=description_raw,
            end_date_raw=None,
            platforms_raw=["PC"],
            published_date=published_dt,
        )
