"""Official CheapShark public API source adapter."""

import logging
import math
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

logger = logging.getLogger("freeplay.ingestion.cheapshark")

CHEAPSHARK_ATTRIBUTION = "CheapShark (https://www.cheapshark.com)"
CHEAPSHARK_REDIRECT_BASE = "https://www.cheapshark.com/redirect?dealID="

CHEAPSHARK_STORE_MAP: dict[str, str] = {
    "1": "Steam",
    "2": "GamersGate",
    "3": "GreenManGaming",
    "7": "GOG",
    "8": "EA App",
    "11": "Humble Store",
    "13": "Ubisoft",
    "15": "Fanatical",
    "21": "WinGameStore",
    "23": "GameBillet",
    "25": "Epic Games Store",
    "27": "Gamesplanet",
    "29": "2Game",
    "30": "IndieGala",
    "31": "Blizzard",
    "33": "DLGamer",
    "34": "Noctre",
    "35": "DreamGame",
}


def _parse_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if math.isfinite(parsed) else None


def _as_non_empty_str(value: Any) -> str | None:
    if isinstance(value, str):
        stripped = value.strip()
        return stripped if stripped else None
    return None


class CheapSharkSource(Source):
    """Polls 100%-off PC game deals from the CheapShark public API."""

    def __init__(
        self,
        settings: Settings,
        *,
        base_url: str | None = None,
    ) -> None:
        self._settings = settings
        self._base_url = (base_url or settings.cheapshark_base_url).rstrip("/")
        self._store_map: dict[str, str] = dict(CHEAPSHARK_STORE_MAP)
        self._stores_fetched = False

    @property
    def name(self) -> str:
        return "cheapshark"

    async def fetch(self, client: httpx.AsyncClient | None = None) -> list[RawGameItem]:
        """Fetch free deals from CheapShark /deals?upperPrice=0 and capture snapshot."""
        self.last_active_snapshot = None
        endpoint = f"{self._base_url}/deals"
        params = {"upperPrice": "0", "onSale": "1", "pageSize": "60"}

        async with open_http_client(self._settings, client) as active_client:
            try:
                response = await active_client.get(endpoint, params=params)
            except httpx.TimeoutException as exc:
                raise SourceFetchError(
                    self.name, f"Request timed out: {exc}", retryable=True
                ) from exc
            except httpx.RequestError as exc:
                raise SourceFetchError(
                    self.name, f"Network error: {exc}", retryable=True
                ) from exc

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

            if not isinstance(payload, list):
                raise SourceFetchError(
                    self.name,
                    f"Expected JSON list payload, got {type(payload).__name__}",
                    retryable=False,
                )

            missing_store_ids = {
                str(entry.get("storeID")).strip()
                for entry in payload
                if isinstance(entry, dict)
                and entry.get("storeID") is not None
                and str(entry.get("storeID")).strip()
                and str(entry.get("storeID")).strip() not in self._store_map
            }
            if missing_store_ids and not self._stores_fetched:
                await self._refresh_store_map(active_client)

        items: list[RawGameItem] = []
        active_ids: set[str] = set()
        entries_by_id: dict[str, SnapshotEntry] = {}
        for entry in payload:
            parsed = self._parse_deal(entry)
            if parsed is not None:
                items.append(parsed)
                if parsed.source_id:
                    active_ids.add(parsed.source_id)
                    entries_by_id.setdefault(
                        parsed.source_id,
                        SnapshotEntry(source_id=parsed.source_id, title=parsed.title),
                    )
        self.last_active_snapshot = SourceActiveSnapshot(
            source=self.name,
            active_count=len(items),
            active_ids=active_ids,
            entries_by_id=entries_by_id,
        )
        return items

    async def _refresh_store_map(self, client: httpx.AsyncClient) -> None:
        self._stores_fetched = True
        stores_endpoint = f"{self._base_url}/stores"
        try:
            response = await client.get(stores_endpoint)
            if not (200 <= response.status_code < 300):
                return
            payload = response.json()
        except (httpx.HTTPError, ValueError):
            logger.debug("Optional CheapShark /stores lookup failed; using static store map.")
            return

        if not isinstance(payload, list):
            return

        for store_entry in payload:
            if not isinstance(store_entry, dict):
                continue
            store_id = store_entry.get("storeID")
            store_name = _as_non_empty_str(store_entry.get("storeName"))
            if store_id is not None and store_name:
                self._store_map[str(store_id).strip()] = store_name

    def _parse_deal(self, entry: Any) -> RawGameItem | None:
        if not isinstance(entry, dict):
            return None

        title = _as_non_empty_str(entry.get("title"))
        deal_id = _as_non_empty_str(entry.get("dealID"))
        if not title or not deal_id:
            return None

        sale_price = _parse_float(entry.get("salePrice"))
        if sale_price is None or sale_price > 0.0 or sale_price < 0.0:
            return None

        normal_price = _parse_float(entry.get("normalPrice"))
        worth_raw = f"${normal_price:.2f}" if normal_price is not None and normal_price > 0.0 else None

        store_id = str(entry.get("storeID")).strip() if entry.get("storeID") is not None else ""
        store_name = self._store_map.get(store_id)
        platforms_raw = ["PC", store_name] if store_name else ["PC"]

        description_parts: list[str] = []
        if worth_raw:
            description_parts.append(f"Limited-time 100% discount (regularly {worth_raw}).")
        rating_text = _as_non_empty_str(entry.get("steamRatingText"))
        rating_pct = _as_non_empty_str(entry.get("steamRatingPercent"))
        if rating_text and rating_pct:
            description_parts.append(f"Steam Rating: {rating_text} ({rating_pct}%).")
        elif rating_text:
            description_parts.append(f"Steam Rating: {rating_text}.")
        metacritic = _parse_float(entry.get("metacriticScore"))
        if metacritic is not None and metacritic > 0:
            description_parts.append(f"Metacritic: {int(metacritic)}/100.")

        return RawGameItem(
            source=self.name,
            source_id=deal_id,
            source_attribution=CHEAPSHARK_ATTRIBUTION,
            title=title,
            store_hint=store_name,
            claim_url=f"{CHEAPSHARK_REDIRECT_BASE}{deal_id}",
            image_url=_as_non_empty_str(entry.get("thumb")),
            description_raw=" ".join(description_parts),
            end_date_raw=None,
            worth_raw=worth_raw,
            platforms_raw=platforms_raw,
        )
