"""Tests for giveaway title, store, URL, worth, and date normalization."""

from datetime import UTC, datetime, timedelta

import pytest

from app.ingestion.base import RawGameItem
from app.ingestion.normalizer import (
    canonicalize_store_filter,
    extract_gamerpower_slug,
    normalize_raw_item,
    normalize_store,
    normalize_title,
    normalize_url,
    normalize_worth,
    parse_end_date,
    parse_gamerpower_published_date,
    parse_published_date,
    strip_html_tags,
)


def test_normalize_title_aligns_cross_source_variants() -> None:
    """Titles from GamerPower, CheapShark, and RSS collapse to the same dedup key."""
    assert normalize_title("Control™") == "control"
    assert normalize_title("Control (Epic Games) Giveaway") == "control"
    assert normalize_title("Free: Control - Epic Games Store [PC]") == "control"
    assert normalize_title("Control - Free Giveaway") == "control"

    assert (
        normalize_title("Dungeons &amp; Dragons: Dark Alliance (Steam) Giveaway")
        == normalize_title("Dungeons and Dragons: Dark Alliance")
    )


def test_normalize_store_and_filter_aliases_respect_boundaries() -> None:
    """Store canonicalization resolves aliases safely without false substring matches."""
    assert normalize_store("Epic Games Store") == "epic"
    assert normalize_store("Steam") == "steam"
    assert normalize_store("GOG.com") == "gog"
    # Word-boundary guard: 'Steam' must not match 'ea'
    assert normalize_store("Steam", title="SteamWorld Dig") == "steam"
    assert normalize_store(None, claim_url="https://store.steampowered.com/app/10/") == "steam"
    assert normalize_store(None, title="Mystery Indie Game", claim_url="https://example.org/x") == "pc"

    assert canonicalize_store_filter("Epic Games Store") == "epic"
    assert canonicalize_store_filter("epic-games-store") == "epic"
    assert canonicalize_store_filter("EGS") == "epic"
    assert canonicalize_store_filter("PC") == "pc"
    assert canonicalize_store_filter("nonexistent-store") == "nonexistent-store"


def test_normalize_url_strips_tracking_and_preserves_deal_id_encoding() -> None:
    """URL normalizer drops tracking params without double-encoding CheapShark dealIDs."""
    cleaned = normalize_url(
        "HTTPS://www.CheapShark.com/redirect?dealID=abc%2Fdef%2B123&utm_source=newsletter&fbclid=xyz#top"
    )
    assert cleaned == "https://www.cheapshark.com/redirect?dealID=abc%2Fdef%2B123"

    trimmed = normalize_url("https://store.steampowered.com/app/12345/?gclid=999")
    assert trimmed == "https://store.steampowered.com/app/12345"

    root_preserved = normalize_url("https://example.com/")
    assert root_preserved == "https://example.com/"

    for bad_url in ("", "ftp://example.com/file", "javascript:alert(1)", "not-a-url"):
        with pytest.raises(ValueError):
            normalize_url(bad_url)


def test_parse_end_date_and_normalize_worth() -> None:
    """Expiration timestamps parse to UTC and sentinel values return None."""
    gp_date = parse_end_date("2026-12-31 23:59:59")
    assert gp_date == datetime(2026, 12, 31, 23, 59, 59, tzinfo=UTC)

    iso_z = parse_end_date("2026-12-31T16:00:00Z")
    assert iso_z == datetime(2026, 12, 31, 16, 0, 0, tzinfo=UTC)

    date_only = parse_end_date("2026-12-31")
    assert date_only == datetime(2026, 12, 31, 23, 59, 59, tzinfo=UTC)

    rfc_date = parse_end_date("Thu, 31 Dec 2026 16:00:00 GMT")
    assert rfc_date == datetime(2026, 12, 31, 16, 0, 0, tzinfo=UTC)

    assert parse_end_date("N/A") is None
    assert parse_end_date(None) is None
    assert parse_end_date("soon") is None

    assert normalize_worth("$19.99") == "$19.99"
    assert normalize_worth("N/A") is None
    assert normalize_worth("Free") is None
    assert normalize_worth("$0.00") is None


def test_normalize_raw_item_strips_html_and_computes_status() -> None:
    """RawGameItem normalizes HTML descriptions, URL hash, and past-due status."""
    now = datetime(2026, 12, 4, 12, 0, 0, tzinfo=UTC)
    assert strip_html_tags("<p>Hello &amp; <b>Welcome</b></p><br>Claim now!") == (
        "Hello & Welcome Claim now!"
    )

    past_item = RawGameItem(
        source="gamerpower",
        source_id="99",
        source_attribution="GamerPower (https://www.gamerpower.com)",
        title="Ended Game (Steam)",
        store_hint="PC, Steam",
        claim_url="https://www.gamerpower.com/open/ended-game?utm_medium=rss",
        image_url="invalid-image-url",
        description_raw="<p>Great <em>RPG</em>!</p>",
        end_date_raw=now - timedelta(minutes=5),
        worth_raw="$14.99",
        platforms_raw=["PC", "Steam", "pc"],
    )
    normalized = normalize_raw_item(past_item, now=now)
    assert normalized is not None
    assert normalized.normalized_title == "ended game"
    assert normalized.store == "steam"
    assert normalized.claim_url == "https://www.gamerpower.com/open/ended-game"
    assert len(normalized.claim_url_hash) == 64
    assert normalized.image_url is None
    assert normalized.description_raw == "Great RPG!"
    assert normalized.platforms == ["PC", "Steam"]
    assert normalized.status == "expired"


def test_normalize_title_store_and_gamerpower_slug_for_cross_source_dedup() -> None:
    """Strips (itchio)/(Stove) tags, prefers specific stores over generic hints, and extracts slugs."""
    assert normalize_title("Will Glow the Wisp (itchio) Giveaway") == "will glow the wisp"
    assert normalize_title("TTPK (Stove) Giveaway") == "ttpk"
    assert normalize_title("Die Young (IndieGala) Giveaway") == "die young"
    # Sequels, subtitles, and packs stay distinct.
    assert normalize_title("Dying Light - Hellraid (Epic Games) Giveaway") == "dying light hellraid"
    assert (
        normalize_title("Dying Light: The Beast - Action Hero Essentials")
        == "dying light the beast action hero essentials"
    )
    assert normalize_title("Portal 2") != normalize_title("Portal")

    # Specific store in title overrides generic "PC, DRM-Free" / "PC" hints.
    assert (
        normalize_store(
            "PC, DRM-Free",
            title="Die Young (IndieGala) Giveaway",
            platforms=["PC", "DRM-Free"],
        )
        == "indiegala"
    )
    assert (
        normalize_store(
            "PC",
            title="Will Glow the Wisp (itchio) Giveaway",
            platforms=["PC"],
        )
        == "itch"
    )
    assert normalize_store("PC", title="TTPK (Stove) Giveaway", platforms=["PC"]) == "stove"
    assert canonicalize_store_filter("itchio") == "itch"
    assert canonicalize_store_filter("stove") == "stove"

    # GamerPower slug normalizes /open/<slug> and /<slug>, rejecting sentinels and external domains.
    assert (
        extract_gamerpower_slug("https://www.gamerpower.com/open/will-glow-the-wisp-itchio")
        == "will-glow-the-wisp-itchio"
    )
    assert (
        extract_gamerpower_slug("https://www.gamerpower.com/will-glow-the-wisp-itchio")
        == "will-glow-the-wisp-itchio"
    )
    assert extract_gamerpower_slug("https://www.gamerpower.com/open/n-a") is None
    assert extract_gamerpower_slug("https://store.steampowered.com/app/12345") is None


def test_parse_published_date_normalizes_gamerpower_eastern_to_utc() -> None:
    """GamerPower API naive Eastern timestamps match RSS UTC pubDate (8/8 live-verified pairs)."""
    api_est = parse_gamerpower_published_date("2026-12-19 18:55:28")
    rss_utc = parse_published_date("Sat, 19 Dec 26 23:55:28 +0000")
    assert api_est == datetime(2026, 12, 19, 23, 55, 28, tzinfo=UTC)
    assert api_est == rss_utc

    api_est_2 = parse_gamerpower_published_date("2026-12-19 11:06:03")
    rss_utc_2 = parse_published_date("Sat, 19 Dec 26 16:06:03 +0000")
    assert api_est_2 == rss_utc_2

    # Daylight Saving Time (America/New_York EDT is UTC-4)
    api_edt = parse_gamerpower_published_date("2026-07-04 12:00:00")
    assert api_edt == datetime(2026, 7, 4, 16, 0, 0, tzinfo=UTC)

    assert parse_gamerpower_published_date("N/A") is None
    assert parse_published_date(None) is None
    assert parse_published_date("not-a-timestamp") is None
