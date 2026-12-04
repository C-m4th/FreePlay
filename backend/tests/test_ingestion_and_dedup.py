"""Integration tests for IngestionPipeline deduplication, fault isolation, and idempotency."""

from datetime import UTC, datetime, timedelta

import httpx
import respx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.ingestion.pipeline import IngestionPipeline
from app.models import AuditLog, Game


async def test_cross_source_dedup_prioritizes_gamerpower_and_collapses_variants(
    test_settings: Settings,
    db_session: Session,
) -> None:
    """Matching giveaways across GamerPower, CheapShark, and RSS insert a single rich DB row."""
    gp_payload = [
        {
            "id": 501,
            "title": "Control™",
            "worth": "$29.99",
            "image": "https://www.gamerpower.com/offers/501/control.jpg",
            "description": "Official GamerPower description.",
            "open_giveaway_url": "https://www.gamerpower.com/open/control",
            "platforms": "PC, Epic Games Store",
            "type": "Game",
            "status": "Active",
            "end_date": "2026-12-31 23:59:59",
        }
    ]
    cs_payload = [
        {
            "title": "Control",
            "dealID": "cs-control-1",
            "storeID": "25",
            "salePrice": "0.00",
            "normalPrice": "29.99",
        }
    ]
    rss_xml = """<?xml version="1.0" encoding="UTF-8" ?>
    <rss version="2.0">
      <channel>
        <item>
          <title>Free: Control (Epic Games) Giveaway</title>
          <link>https://www.gamerpower.com/open/control?utm_source=rss</link>
          <guid>rss-501</guid>
          <description>RSS summary</description>
        </item>
      </channel>
    </rss>"""

    pipeline = IngestionPipeline(test_settings)
    with respx.mock(assert_all_called=True) as mock_http:
        mock_http.get("https://www.gamerpower.com/api/giveaways").mock(
            return_value=httpx.Response(200, json=gp_payload)
        )
        mock_http.get("https://www.cheapshark.com/api/1.0/deals").mock(
            return_value=httpx.Response(200, json=cs_payload)
        )
        mock_http.get("https://www.gamerpower.com/rss/pc").mock(
            return_value=httpx.Response(200, text=rss_xml)
        )
        report = await pipeline.run(
            db_session,
            now=datetime(2026, 12, 4, 12, 0, 0, tzinfo=UTC),
        )

    assert report.total_fetched == 3
    assert report.batch_duplicates_skipped == 2
    assert report.inserted == 1
    assert report.failed_sources == []

    games = list(db_session.scalars(select(Game)).all())
    assert len(games) == 1
    game = games[0]
    assert game.source == "gamerpower"
    assert game.store == "epic"
    assert game.normalized_title == "control"
    assert game.worth == "$29.99"
    assert game.image_url == "https://www.gamerpower.com/offers/501/control.jpg"


async def test_url_hash_dedup_collapses_same_canonical_url_across_stores(
    test_settings: Settings,
    db_session: Session,
) -> None:
    """Two items with distinct titles/stores sharing a canonical claim URL insert only 1 row."""
    gp_payload = [
        {
            "id": 601,
            "title": "Mystery Edition",
            "open_giveaway_url": "https://store.steampowered.com/app/99999/?utm_source=gp",
            "platforms": "PC, Steam",
            "type": "Game",
            "status": "Active",
        }
    ]
    rss_xml = """<?xml version="1.0" encoding="UTF-8" ?>
    <rss version="2.0">
      <channel>
        <item>
          <title>Mystery Edition Deluxe (GOG)</title>
          <link>https://store.steampowered.com/app/99999#anchor</link>
          <guid>rss-601</guid>
          <description>Duplicate URL item.</description>
        </item>
      </channel>
    </rss>"""

    pipeline = IngestionPipeline(test_settings)
    with respx.mock() as mock_http:
        mock_http.get("https://www.gamerpower.com/api/giveaways").mock(
            return_value=httpx.Response(200, json=gp_payload)
        )
        mock_http.get("https://www.cheapshark.com/api/1.0/deals").mock(
            return_value=httpx.Response(200, json=[])
        )
        mock_http.get("https://www.gamerpower.com/rss/pc").mock(
            return_value=httpx.Response(200, text=rss_xml)
        )
        report = await pipeline.run(db_session)

    assert report.inserted == 1
    assert report.batch_duplicates_skipped == 1
    assert db_session.query(Game).count() == 1


async def test_pipeline_fault_isolation_and_partial_malformed_data(
    test_settings: Settings,
    db_session: Session,
) -> None:
    """Failures in GamerPower and RSS do not block valid CheapShark deals or audit logging."""
    cs_payload = [
        {
            "title": "Subnautica",
            "dealID": "sub-1",
            "storeID": "1",
            "salePrice": "0.00",
            "normalPrice": "29.99",
        },
        {"title": "Broken Item Missing DealID", "storeID": "1", "salePrice": "0.00"},
    ]

    pipeline = IngestionPipeline(test_settings)
    with respx.mock() as mock_http:
        mock_http.get("https://www.gamerpower.com/api/giveaways").mock(
            side_effect=httpx.ReadTimeout("gp timeout")
        )
        mock_http.get("https://www.cheapshark.com/api/1.0/deals").mock(
            return_value=httpx.Response(200, json=cs_payload)
        )
        mock_http.get("https://www.gamerpower.com/rss/pc").mock(
            return_value=httpx.Response(500, text="RSS down")
        )
        report = await pipeline.run(db_session)

    assert sorted(report.failed_sources) == ["gamerpower", "rss"]
    assert report.inserted == 1
    games = list(db_session.scalars(select(Game)).all())
    assert len(games) == 1
    assert games[0].title == "Subnautica"
    assert games[0].claim_url == "https://www.cheapshark.com/redirect?dealID=sub-1"

    error_audits = list(
        db_session.scalars(
            select(AuditLog).where(AuditLog.event_type == "ingestion.source_error")
        ).all()
    )
    poll_audits = list(
        db_session.scalars(select(AuditLog).where(AuditLog.event_type == "ingestion.poll")).all()
    )
    assert len(error_audits) == 2
    assert len(poll_audits) == 1


async def test_repoll_idempotency_and_incremental_metadata_update(
    test_settings: Settings,
    db_session: Session,
) -> None:
    """Re-polling identical feeds creates zero duplicates and skips redundant updates."""
    gp_payload = [
        {
            "id": 701,
            "title": "Hades Free Weekend",
            "worth": "$24.99",
            "description": "Rogue-like dungeon crawler.",
            "open_giveaway_url": "https://www.gamerpower.com/open/hades",
            "platforms": "PC, Steam",
            "type": "Game",
            "status": "Active",
            "end_date": "N/A",
        }
    ]

    pipeline = IngestionPipeline(test_settings)
    t1 = datetime(2026, 12, 4, 10, 0, 0, tzinfo=UTC)
    t2 = t1 + timedelta(minutes=30)
    t3 = t2 + timedelta(minutes=30)

    with respx.mock() as mock_http:
        mock_http.get("https://www.gamerpower.com/api/giveaways").mock(
            return_value=httpx.Response(200, json=gp_payload)
        )
        mock_http.get("https://www.cheapshark.com/api/1.0/deals").mock(
            return_value=httpx.Response(200, json=[])
        )
        mock_http.get("https://www.gamerpower.com/rss/pc").mock(
            return_value=httpx.Response(200, text="<rss><channel></channel></rss>")
        )
        first = await pipeline.run(db_session, now=t1)
        second = await pipeline.run(db_session, now=t2)

    assert first.inserted == 1
    assert second.inserted == 0
    assert second.updated == 0
    assert second.unchanged_duplicates == 1

    saved = db_session.scalars(select(Game)).one()
    assert saved.first_seen == t1
    assert saved.updated_at == t1

    # Poll 3 adds an end_date on the same giveaway -> updates in place without duplicating
    gp_payload_updated = [
        {
            **gp_payload[0],
            "end_date": "2026-12-20 23:59:59",
        }
    ]
    with respx.mock() as mock_http:
        mock_http.get("https://www.gamerpower.com/api/giveaways").mock(
            return_value=httpx.Response(200, json=gp_payload_updated)
        )
        mock_http.get("https://www.cheapshark.com/api/1.0/deals").mock(
            return_value=httpx.Response(200, json=[])
        )
        mock_http.get("https://www.gamerpower.com/rss/pc").mock(
            return_value=httpx.Response(200, text="<rss><channel></channel></rss>")
        )
        third = await pipeline.run(db_session, now=t3)

    assert third.inserted == 0
    assert third.updated == 1
    assert db_session.query(Game).count() == 1
    db_session.refresh(saved)
    assert saved.end_date == datetime(2026, 12, 20, 23, 59, 59, tzinfo=UTC)
    assert saved.updated_at == t3


async def test_past_end_date_item_persists_as_expired(
    test_settings: Settings,
    db_session: Session,
) -> None:
    """Incoming giveaways whose end_date is already in the past are stored as expired."""
    gp_payload = [
        {
            "id": 801,
            "title": "Already Ended Game",
            "open_giveaway_url": "https://www.gamerpower.com/open/ended-now",
            "platforms": "PC, GOG",
            "type": "Game",
            "status": "Active",
            "end_date": "2026-12-01 00:00:00",
        }
    ]
    pipeline = IngestionPipeline(test_settings)
    with respx.mock() as mock_http:
        mock_http.get("https://www.gamerpower.com/api/giveaways").mock(
            return_value=httpx.Response(200, json=gp_payload)
        )
        mock_http.get("https://www.cheapshark.com/api/1.0/deals").mock(
            return_value=httpx.Response(200, json=[])
        )
        mock_http.get("https://www.gamerpower.com/rss/pc").mock(
            return_value=httpx.Response(200, text="<rss><channel></channel></rss>")
        )
        await pipeline.run(db_session, now=datetime(2026, 12, 4, 12, 0, 0, tzinfo=UTC))

    game = db_session.scalars(select(Game)).one()
    assert game.status == "expired"
