"""Official GamerPower public API source adapter."""

import logging
from typing import Any

import httpx

from app.core.config import Settings
from app.ingestion.base import (
    RawGameItem,
    SnapshotEntry,
    Source,
    SourceActiveSnapshot,
    SourceFetchError,
    open_http_client,
)
from app.ingestion.normalizer import (
    extract_gamerpower_slug,
    parse_end_date,
    parse_gamerpower_published_date,
)

logger = logging.getLogger("freeplay.ingestion.gamerpower")

GAMERPOWER_ATTRIBUTION = "GamerPower (https://www.gamerpower.com)"
_EXCLUDED_TYPES = frozenset({"dlc", "loot", "in-game loot", "beta", "other"})


def _as_non_empty_str(value: Any) -> str | None:
    if isinstance(value, str):
        stripped = value.strip()
        return stripped if stripped else None
    return None


def _split_platforms(raw_platforms: Any) -> list[str]:
    if isinstance(raw_platforms, str):
        return [part.strip() for part in raw_platforms.split(",") if part.strip()]
    if isinstance(raw_platforms, list):
        return [str(part).strip() for part in raw_platforms if str(part).strip()]
    return []


class GamerPowerSource(Source):
    """Polls official PC game giveaways from the GamerPower public API."""

    def __init__(
        self,
        settings: Settings,
        *,
        base_url: str | None = None,
    ) -> None:
        self._settings = settings
        self._base_url = (base_url or settings.gamerpower_base_url).rstrip("/")

    @property
    def name(self) -> str:
        return "gamerpower"

    async def fetch(self, client: httpx.AsyncClient | None = None) -> list[RawGameItem]:
        """Fetch active PC giveaways from GamerPower /giveaways?platform=pc and capture snapshot."""
        self.last_active_snapshot = None
        endpoint = f"{self._base_url}/giveaways"
        params = {"platform": "pc"}

        try:
            async with open_http_client(self._settings, client) as active_client:
                response = await active_client.get(endpoint, params=params)
        except httpx.TimeoutException as exc:
            raise SourceFetchError(self.name, f"Request timed out: {exc}", retryable=True) from exc
        except httpx.RequestError as exc:
            raise SourceFetchError(self.name, f"Network error: {exc}", retryable=True) from exc

        if response.status_code == 201:
            logger.info("GamerPower returned 201 (no active PC giveaways).")
            self.last_active_snapshot = SourceActiveSnapshot(source=self.name, active_count=0)
            return []

        if not (200 <= response.status_code < 300):
            retryable = response.status_code >= 500 or response.status_code == 429
            raise SourceFetchError(
                self.name,
                f"HTTP {response.status_code} from {endpoint}",
                retryable=retryable,
            )

        try:
            payload = response.json()
        except ValueError as exc:
            raise SourceFetchError(
                self.name,
                f"Malformed JSON payload: {exc}",
                retryable=False,
            ) from exc

        if isinstance(payload, dict) and payload.get("status") == 0:
            self.last_active_snapshot = SourceActiveSnapshot(source=self.name, active_count=0)
            return []

        if not isinstance(payload, list):
            raise SourceFetchError(
                self.name,
                f"Expected JSON list payload, got {type(payload).__name__}",
                retryable=False,
            )

        snapshot = self._build_snapshot(payload)
        self.last_active_snapshot = snapshot

        items: list[RawGameItem] = []
        for entry in payload:
            parsed = self._parse_entry(entry)
            if parsed is not None:
                items.append(parsed)
        return items

    def _build_snapshot(self, payload: list[Any]) -> SourceActiveSnapshot:
        """Capture every active PC entry (Game, DLC, Early Access, Beta, Loot, Other)."""
        active_ids: set[str] = set()
        active_slugs: set[str] = set()
        entries_by_id: dict[str, SnapshotEntry] = {}
        entries_by_slug: dict[str, SnapshotEntry] = {}
        active_count = 0

        for entry in payload:
            if not isinstance(entry, dict):
                continue
            status_raw = _as_non_empty_str(entry.get("status"))
            if status_raw and status_raw.lower() != "active":
                continue

            title = _as_non_empty_str(entry.get("title"))
            raw_id = entry.get("id")
            source_id = str(raw_id).strip() if raw_id is not None and str(raw_id).strip() else ""
            slugs = []
            for key in ("open_giveaway_url", "gamerpower_url"):
                slug = extract_gamerpower_slug(_as_non_empty_str(entry.get(key)))
                if slug and slug not in slugs:
                    slugs.append(slug)

            if not source_id and not slugs:
                continue

            active_count += 1
            end_raw = entry.get("end_date")
            if end_raw is None:
                end_raw = entry.get("expiration_date")
            snapshot_entry = SnapshotEntry(
                source_id=source_id,
                slug=slugs[0] if slugs else None,
                item_type=_as_non_empty_str(entry.get("type")),
                end_date=parse_end_date(end_raw),
                published_date=parse_gamerpower_published_date(entry.get("published_date")),
                title=title,
            )
            if source_id:
                active_ids.add(source_id)
                entries_by_id.setdefault(source_id, snapshot_entry)
            for slug in slugs:
                active_slugs.add(slug)
                entries_by_slug.setdefault(slug, snapshot_entry)

        return SourceActiveSnapshot(
            source=self.name,
            active_count=active_count,
            active_ids=active_ids,
            active_slugs=active_slugs,
            entries_by_id=entries_by_id,
            entries_by_slug=entries_by_slug,
        )

    def _parse_entry(self, entry: Any) -> RawGameItem | None:
        if not isinstance(entry, dict):
            return None

        title = _as_non_empty_str(entry.get("title"))
        claim_url = _as_non_empty_str(entry.get("open_giveaway_url")) or _as_non_empty_str(
            entry.get("gamerpower_url")
        )
        if not title or not claim_url:
            return None

        status_raw = _as_non_empty_str(entry.get("status"))
        if status_raw and status_raw.lower() != "active":
            return None

        item_type = _as_non_empty_str(entry.get("type"))
        if item_type and item_type.lower() in _EXCLUDED_TYPES:
            return None

        description = _as_non_empty_str(entry.get("description")) or ""
        instructions = _as_non_empty_str(entry.get("instructions"))
        if description and instructions:
            description_raw = f"{description}\n\nInstructions: {instructions}"
        else:
            description_raw = description or (instructions or "")

        platforms_raw = _split_platforms(entry.get("platforms"))
        store_hint = _as_non_empty_str(entry.get("platforms")) or (
            ", ".join(platforms_raw) if platforms_raw else None
        )
        image_url = _as_non_empty_str(entry.get("image")) or _as_non_empty_str(
            entry.get("thumbnail")
        )

        raw_id = entry.get("id")
        source_id = str(raw_id).strip() if raw_id is not None and str(raw_id).strip() else ""

        end_date_raw = entry.get("end_date")
        if end_date_raw is None:
            end_date_raw = entry.get("expiration_date")

        return RawGameItem(
            source=self.name,
            source_id=source_id,
            source_attribution=GAMERPOWER_ATTRIBUTION,
            title=title,
            store_hint=store_hint,
            claim_url=claim_url,
            image_url=image_url,
            description_raw=description_raw,
            end_date_raw=end_date_raw,
            worth_raw=_as_non_empty_str(entry.get("worth")),
            platforms_raw=platforms_raw or ["PC"],
            status_raw=status_raw,
            item_type=item_type,
            published_date=parse_gamerpower_published_date(entry.get("published_date")),
        )
