"""Official GamerPower public API source adapter."""

import logging
from typing import Any

import httpx

from app.core.config import Settings
from app.ingestion.base import RawGameItem, Source, SourceFetchError, open_http_client

logger = logging.getLogger("freeplay.ingestion.gamerpower")

GAMERPOWER_ATTRIBUTION = "GamerPower (https://www.gamerpower.com)"
_EXCLUDED_TYPES = frozenset({"dlc", "loot", "in-game loot", "beta"})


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
        """Fetch active PC game giveaways from GamerPower /giveaways."""
        endpoint = f"{self._base_url}/giveaways"
        params = {"platform": "pc", "type": "game"}

        try:
            async with open_http_client(self._settings, client) as active_client:
                response = await active_client.get(endpoint, params=params)
        except httpx.TimeoutException as exc:
            raise SourceFetchError(self.name, f"Request timed out: {exc}", retryable=True) from exc
        except httpx.RequestError as exc:
            raise SourceFetchError(self.name, f"Network error: {exc}", retryable=True) from exc

        if response.status_code == 201:
            logger.info("GamerPower returned 201 (no active PC game giveaways).")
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
            return []

        if not isinstance(payload, list):
            raise SourceFetchError(
                self.name,
                f"Expected JSON list payload, got {type(payload).__name__}",
                retryable=False,
            )

        items: list[RawGameItem] = []
        for entry in payload:
            parsed = self._parse_entry(entry)
            if parsed is not None:
                items.append(parsed)
        return items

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
        )
