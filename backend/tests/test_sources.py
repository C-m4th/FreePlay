"""Mocked-HTTP unit tests for GamerPower, CheapShark, and RSS source adapters."""

import httpx
import pytest
import respx

from app.core.config import Settings
from app.ingestion.base import SourceFetchError
from app.ingestion.cheapshark import CHEAPSHARK_ATTRIBUTION, CheapSharkSource
from app.ingestion.gamerpower import GAMERPOWER_ATTRIBUTION, GamerPowerSource
from app.ingestion.rss import RSSSource


async def test_gamerpower_source_parses_valid_and_skips_malformed_or_non_games(
    test_settings: Settings,
) -> None:
    """GamerPowerSource parses active PC games and ignores DLC/loot or malformed entries."""
    source = GamerPowerSource(test_settings)
    payload = [
        {
            "id": 1001,
            "title": "Control Ultimate Edition",
            "worth": "$39.99",
            "thumbnail": "https://www.gamerpower.com/offers/1001/thumb.jpg",
            "image": "https://www.gamerpower.com/offers/1001/image.jpg",
            "description": "Supernatural third-person action game.",
            "instructions": "Click Get Game on Epic Games Store.",
            "open_giveaway_url": "https://www.gamerpower.com/open/control",
            "platforms": "PC, Epic Games Store",
            "type": "Game",
            "status": "Active",
            "end_date": "2026-12-31 23:59:59",
        },
        {
            "id": 1002,
            "title": "Weapon Skin Pack DLC",
            "open_giveaway_url": "https://www.gamerpower.com/open/skin-pack",
            "platforms": "PC, Steam",
            "type": "DLC",
            "status": "Active",
        },
        {
            "id": 1003,
            "title": "Expired Giveaway",
            "open_giveaway_url": "https://www.gamerpower.com/open/expired",
            "platforms": "PC",
            "type": "Game",
            "status": "Expired",
        },
        "not-a-dict",
        {"id": 1004, "title": "Missing URL Game", "type": "Game", "status": "Active"},
    ]

    with respx.mock(assert_all_called=True) as mock_http:
        mock_http.get("https://www.gamerpower.com/api/giveaways").mock(
            return_value=httpx.Response(200, json=payload)
        )
        items = await source.fetch()

    assert len(items) == 1
    item = items[0]
    assert item.source == "gamerpower"
    assert item.source_id == "1001"
    assert item.source_attribution == GAMERPOWER_ATTRIBUTION
    assert item.title == "Control Ultimate Edition"
    assert "Instructions: Click Get Game on Epic Games Store." in item.description_raw
    assert item.platforms_raw == ["PC", "Epic Games Store"]


async def test_gamerpower_source_handles_201_and_failures(test_settings: Settings) -> None:
    """GamerPowerSource handles HTTP 201 empty responses and raises SourceFetchError on errors."""
    source = GamerPowerSource(test_settings)

    with respx.mock() as mock_http:
        mock_http.get("https://www.gamerpower.com/api/giveaways").mock(
            return_value=httpx.Response(201, json={"status": 0, "status_message": "No active giveaways"})
        )
        assert await source.fetch() == []

    with respx.mock() as mock_http:
        mock_http.get("https://www.gamerpower.com/api/giveaways").mock(
            return_value=httpx.Response(200, content=b"{invalid-json")
        )
        with pytest.raises(SourceFetchError, match="Malformed JSON"):
            await source.fetch()

    with respx.mock() as mock_http:
        mock_http.get("https://www.gamerpower.com/api/giveaways").mock(
            side_effect=httpx.ReadTimeout("timed out")
        )
        with pytest.raises(SourceFetchError, match="timed out"):
            await source.fetch()

    with respx.mock() as mock_http:
        mock_http.get("https://www.gamerpower.com/api/giveaways").mock(
            return_value=httpx.Response(503, text="Service Unavailable")
        )
        with pytest.raises(SourceFetchError, match="HTTP 503"):
            await source.fetch()


async def test_cheapshark_source_parses_deals_redirect_and_lazy_stores(
    test_settings: Settings,
) -> None:
    """CheapSharkSource builds redirect links, resolves unknown storeIDs, and skips non-free."""
    source = CheapSharkSource(test_settings)
    deals_payload = [
        {
            "title": "Celeste",
            "dealID": "abc%2F123",
            "storeID": "25",
            "salePrice": "0.00",
            "normalPrice": "19.99",
            "steamRatingText": "Overwhelmingly Positive",
            "steamRatingPercent": "97",
            "metacriticScore": "94",
            "thumb": "https://cdn.example.com/celeste.jpg",
        },
        {
            "title": "Unknown Store Freebie",
            "dealID": "xyz999",
            "storeID": "99",
            "salePrice": "0.00",
            "normalPrice": "9.99",
        },
        {
            "title": "Paid Discount Game",
            "dealID": "paid1",
            "storeID": "1",
            "salePrice": "4.99",
            "normalPrice": "19.99",
        },
        {
            "title": "Malformed Price Game",
            "dealID": "badprice",
            "storeID": "1",
            "salePrice": "not-a-number",
        },
        "bad-entry",
    ]
    stores_payload = [
        {"storeID": "99", "storeName": "GOG", "isActive": 1},
    ]

    with respx.mock(assert_all_called=True) as mock_http:
        mock_http.get("https://www.cheapshark.com/api/1.0/deals").mock(
            return_value=httpx.Response(200, json=deals_payload)
        )
        mock_http.get("https://www.cheapshark.com/api/1.0/stores").mock(
            return_value=httpx.Response(200, json=stores_payload)
        )
        items = await source.fetch()

    assert len(items) == 2
    assert items[0].claim_url == "https://www.cheapshark.com/redirect?dealID=abc%2F123"
    assert items[0].source_attribution == CHEAPSHARK_ATTRIBUTION
    assert items[0].store_hint == "Epic Games Store"
    assert items[0].worth_raw == "$19.99"
    assert "Metacritic: 94/100." in items[0].description_raw

    assert items[1].store_hint == "GOG"
    assert items[1].claim_url == "https://www.cheapshark.com/redirect?dealID=xyz999"


async def test_cheapshark_source_handles_errors_and_store_lookup_failure(
    test_settings: Settings,
) -> None:
    """CheapSharkSource still returns deals if /stores fails and errors cleanly on timeout/JSON."""
    source = CheapSharkSource(test_settings)
    with respx.mock() as mock_http:
        mock_http.get("https://www.cheapshark.com/api/1.0/deals").mock(
            return_value=httpx.Response(
                200,
                json=[{"title": "Indie Gem", "dealID": "d1", "storeID": "88", "salePrice": "0.00"}],
            )
        )
        mock_http.get("https://www.cheapshark.com/api/1.0/stores").mock(
            return_value=httpx.Response(500, text="Error")
        )
        items = await source.fetch()
    assert len(items) == 1
    assert items[0].store_hint is None

    with respx.mock() as mock_http:
        mock_http.get("https://www.cheapshark.com/api/1.0/deals").mock(
            side_effect=httpx.ConnectTimeout("connect timed out")
        )
        with pytest.raises(SourceFetchError, match="timed out"):
            await source.fetch()

    with respx.mock() as mock_http:
        mock_http.get("https://www.cheapshark.com/api/1.0/deals").mock(
            return_value=httpx.Response(200, content=b"not-json")
        )
        with pytest.raises(SourceFetchError, match="Malformed JSON"):
            await source.fetch()


async def test_rss_source_parses_xml_and_isolates_malformed_or_failed_feeds(
    test_settings: Settings,
) -> None:
    """RSSSource parses valid RSS XML, isolates partial failures, and raises if all fail."""
    valid_rss = """<?xml version="1.0" encoding="UTF-8" ?>
    <rss version="2.0" xmlns:media="http://search.yahoo.com/mrss/">
      <channel>
        <title>GamerPower PC Giveaways</title>
        <item>
          <title>Limbo (Epic Games) Giveaway</title>
          <link>https://www.gamerpower.com/open/limbo</link>
          <guid>gp-limbo-1</guid>
          <pubDate>Thu, 03 Dec 2026 10:00:00 GMT</pubDate>
          <description><![CDATA[<p>Puzzle platformer <strong>free to keep</strong>.</p>]]></description>
          <media:content url="https://www.gamerpower.com/offers/limbo.jpg" medium="image" />
        </item>
        <item>
          <title>Fortnite Starter Loot Pack</title>
          <link>https://www.gamerpower.com/open/loot-pack</link>
          <guid>gp-loot-1</guid>
          <category>In-Game Loot</category>
          <description>Cosmetic pack.</description>
        </item>
      </channel>
    </rss>"""

    multi_source = RSSSource(
        test_settings,
        feed_urls=[
            "https://www.gamerpower.com/rss/pc",
            "https://feeds.example.org/broken.xml",
        ],
    )
    with respx.mock(assert_all_called=True) as mock_http:
        mock_http.get("https://www.gamerpower.com/rss/pc").mock(
            return_value=httpx.Response(200, text=valid_rss)
        )
        mock_http.get("https://feeds.example.org/broken.xml").mock(
            return_value=httpx.Response(500, text="Server Error")
        )
        items = await multi_source.fetch()

    assert len(items) == 1
    assert items[0].source == "rss"
    assert items[0].source_attribution == "GamerPower (https://www.gamerpower.com)"
    assert items[0].image_url == "https://www.gamerpower.com/offers/limbo.jpg"
    assert items[0].description_raw == "Puzzle platformer free to keep."
    assert items[0].end_date_raw is None

    single_source = RSSSource(test_settings, feed_urls=["https://www.gamerpower.com/rss/pc"])
    with respx.mock() as mock_http:
        mock_http.get("https://www.gamerpower.com/rss/pc").mock(
            return_value=httpx.Response(200, text="<rss><broken><unclosed>")
        )
        with pytest.raises(SourceFetchError, match="Malformed feed XML"):
            await single_source.fetch()

    with respx.mock() as mock_http:
        mock_http.get("https://www.gamerpower.com/rss/pc").mock(
            side_effect=httpx.ReadTimeout("rss timeout")
        )
        with pytest.raises(SourceFetchError, match="timed out"):
            await single_source.fetch()


async def test_gamerpower_source_skips_other_type_at_ingestion_yet_captures_snapshot_type(
    test_settings: Settings,
) -> None:
    """GamerPowerSource excludes type='Other' from parsed items while preserving snapshot item_type."""
    source = GamerPowerSource(test_settings)
    payload = [
        {
            "id": 3886,
            "title": "Bunnyhop (Epic Games) Giveaway",
            "open_giveaway_url": "https://www.gamerpower.com/open/bunnyhop-epic-games-giveaway",
            "platforms": "PC, Epic Games Store",
            "type": "Game",
            "status": "Active",
        },
        {
            "id": 2409,
            "title": "Giveaway Alerts Chrome Extension",
            "open_giveaway_url": "https://www.gamerpower.com/open/giveaway-alerts-chrome-extension",
            "platforms": "PC",
            "type": "Other",
            "status": "Active",
        },
    ]

    with respx.mock(assert_all_called=True) as mock_http:
        mock_http.get("https://www.gamerpower.com/api/giveaways").mock(
            return_value=httpx.Response(200, json=payload)
        )
        items = await source.fetch()

    assert [item.title for item in items] == ["Bunnyhop (Epic Games) Giveaway"]
    assert source.last_active_snapshot is not None
    assert source.last_active_snapshot.entries_by_id["2409"].item_type == "Other"
    assert source.last_active_snapshot.entries_by_id["3886"].item_type == "Game"
