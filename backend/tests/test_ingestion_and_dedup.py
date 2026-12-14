"""Integration tests for IngestionPipeline deduplication, fault isolation, and idempotency."""

from datetime import UTC, datetime, timedelta

import httpx
import respx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.repositories import (
    MERGED_DUPLICATE_EVENT_TYPE,
    MERGED_DUPLICATE_REASON,
    GameRepository,
)
from app.ingestion.base import NormalizedGame
from app.ingestion.dedup import deduplicate_batch
from app.ingestion.pipeline import IngestionPipeline
from app.models import AuditLog, BroadcastLog, Game, compute_url_hash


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


async def test_cross_source_gamerpower_api_and_rss_merge_conservatively_across_orderings(
    test_settings: Settings,
    db_session: Session,
) -> None:
    """Real-shaped API + RSS duplicates merge cleanly regardless of arrival order & preserve broadcasts."""
    t_initial = datetime(2026, 12, 4, 7, 25, tzinfo=UTC)
    t_second = datetime(2026, 12, 12, 6, 7, tzinfo=UTC)
    t_repoll = datetime(2026, 12, 12, 6, 37, tzinfo=UTC)

    # First run: RSS-only arrives first (PC hint, no worth, no end_date, /<slug> URL).
    rss_xml = """<?xml version="1.0" encoding="UTF-8" ?>
    <rss version="2.0">
      <channel>
        <item>
          <title>Will Glow the Wisp (itchio) Giveaway</title>
          <link>https://www.gamerpower.com/will-glow-the-wisp-itchio</link>
          <guid>http://www.gamerpower.com/will-glow-the-wisp-itchio</guid>
          <description>RSS short blurb.</description>
        </item>
        <item>
          <title>Die Young (IndieGala) Giveaway</title>
          <link>https://www.gamerpower.com/die-young</link>
          <guid>http://www.gamerpower.com/die-young</guid>
          <description>Die Young RSS blurb.</description>
        </item>
      </channel>
    </rss>"""

    pipeline = IngestionPipeline(test_settings)
    with respx.mock() as mock_http:
        mock_http.get("https://www.gamerpower.com/api/giveaways").mock(
            return_value=httpx.Response(200, json=[])
        )
        mock_http.get("https://www.cheapshark.com/api/1.0/deals").mock(
            return_value=httpx.Response(200, json=[])
        )
        mock_http.get("https://www.gamerpower.com/rss/pc").mock(
            return_value=httpx.Response(200, text=rss_xml)
        )
        first = await pipeline.run(db_session, now=t_initial)

    assert first.inserted == 2
    games = list(db_session.scalars(select(Game).order_by(Game.id.asc())).all())
    for g in games:
        db_session.add(BroadcastLog(game_id=g.id, channel_name="telegram", status="sent", attempts=1))
    db_session.commit()

    # Second run: GamerPower API arrives with rich fields (worth, platforms, end_date, /open/<slug>).
    gp_payload = [
        {
            "id": 1482,
            "title": "Will Glow the Wisp (itchio) Giveaway",
            "worth": "$2.99",
            "image": "https://www.gamerpower.com/offers/1/1482.jpg",
            "description": "Full GamerPower API description for Will Glow.",
            "open_giveaway_url": "https://www.gamerpower.com/open/will-glow-the-wisp-itchio",
            "platforms": "PC, Itch.io, DRM-Free",
            "type": "Game",
            "status": "Active",
            "end_date": "2027-01-05 23:59:59",
        },
        {
            "id": 1294,
            "title": "Die Young (IndieGala) Giveaway",
            "worth": "$19.99",
            "image": "https://www.gamerpower.com/offers/1/1294.jpg",
            "description": "Full GamerPower API description for Die Young.",
            "open_giveaway_url": "https://www.gamerpower.com/open/die-young",
            "platforms": "PC, DRM-Free",
            "type": "Game",
            "status": "Active",
            "end_date": "N/A",
        },
    ]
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
        second = await pipeline.run(db_session, now=t_second)

    assert second.inserted == 0
    assert second.updated == 2
    assert second.batch_duplicates_skipped == 2

    reloaded = list(db_session.scalars(select(Game).order_by(Game.id.asc())).all())
    assert len(reloaded) == 2
    wisp, die_young = reloaded[0], reloaded[1]
    assert wisp.source == "gamerpower"
    assert wisp.store == "itch"
    assert wisp.worth == "$2.99"
    assert wisp.end_date == datetime(2027, 1, 5, 23, 59, 59, tzinfo=UTC)
    assert wisp.first_seen == t_initial
    assert die_young.source == "gamerpower"
    assert die_young.store == "indiegala"
    assert die_young.worth == "$19.99"
    assert die_young.first_seen == t_initial
    assert db_session.query(BroadcastLog).filter_by(status="sent").count() == 2

    # Third run: idempotent re-poll with both API + RSS causes zero inserts and zero updates.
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
        third = await pipeline.run(db_session, now=t_repoll)

    assert third.inserted == 0
    assert third.updated == 0
    assert third.unchanged_duplicates == 2
    assert db_session.query(Game).count() == 2


async def test_conservative_dedup_prevents_false_positives_and_never_reactivates_merged_dups(
    test_settings: Settings,
    db_session: Session,
) -> None:
    """Sequels, DLCs, distinct titles, cross-store distinct sources, and sentinel slugs stay separate; merged dups stay expired."""
    gp_payload = [
        {
            "id": 1001,
            "title": "Portal (Steam) Giveaway",
            "open_giveaway_url": "https://www.gamerpower.com/open/n-a",
            "platforms": "PC, Steam",
            "type": "Game",
            "status": "Active",
        },
        {
            "id": 1002,
            "title": "Portal 2 (Steam) Giveaway",
            "open_giveaway_url": "https://www.gamerpower.com/open/n-a",
            "platforms": "PC, Steam",
            "type": "Game",
            "status": "Active",
        },
    ]
    # Note: both GP items share /open/n-a sentinel, wait — claim_url_hash is unique on the Game table,
    # so test distinct non-sentinel URLs vs sentinel check separately below; let's use unique dealIDs for Dying Light & Warships.
    gp_payload[0]["open_giveaway_url"] = "https://www.gamerpower.com/open/portal-1"
    gp_payload[1]["open_giveaway_url"] = "https://www.gamerpower.com/open/portal-2"
    cs_payload = [
        {
            "title": "Dying Light: The Beast - Action Hero Essentials",
            "dealID": "dl-beast",
            "storeID": "25",
            "salePrice": "0.00",
            "normalPrice": "9.99",
        },
        {
            # Same normalized title ("control"), different specific store (steam vs epic below) from non-GP sources
            "title": "Control",
            "dealID": "cs-control-steam",
            "storeID": "1",
            "salePrice": "0.00",
            "normalPrice": "29.99",
        },
    ]
    rss_xml = """<?xml version="1.0" encoding="UTF-8" ?>
    <rss version="2.0">
      <channel>
        <item>
          <title>Dying Light - Hellraid (Epic Games) Giveaway</title>
          <link>https://www.gamerpower.com/dying-light-hellraid-epic-games-giveaway</link>
          <guid>dl-hellraid</guid>
          <description>Hellraid standalone.</description>
        </item>
        <item>
          <title>World of Warships: Holiday Pack Giveaway</title>
          <link>https://www.gamerpower.com/world-of-warships-holiday-pack</link>
          <guid>wow-pack</guid>
          <description>Warships pack.</description>
        </item>
        <item>
          <title>World of Tanks Holiday Ops Bonus Code Giveaway</title>
          <link>https://www.gamerpower.com/world-of-tanks-holiday-ops</link>
          <guid>wot-pack</guid>
          <description>Tanks code.</description>
        </item>
        <item>
          <title>Control (Epic Games) Giveaway</title>
          <link>https://store.epicgames.com/en-US/p/control</link>
          <guid>rss-control-epic</guid>
          <description>Epic release.</description>
        </item>
      </channel>
    </rss>"""

    pipeline = IngestionPipeline(test_settings)
    with respx.mock() as mock_http:
        mock_http.get("https://www.gamerpower.com/api/giveaways").mock(
            return_value=httpx.Response(200, json=gp_payload)
        )
        mock_http.get("https://www.cheapshark.com/api/1.0/deals").mock(
            return_value=httpx.Response(200, json=cs_payload)
        )
        mock_http.get("https://www.gamerpower.com/rss/pc").mock(
            return_value=httpx.Response(200, text="<rss><channel></channel></rss>")
        )
        report_api = await pipeline.run(db_session, now=datetime(2026, 12, 12, 10, 0, tzinfo=UTC))

    assert report_api.inserted == 4
    assert report_api.batch_duplicates_skipped == 0

    with respx.mock() as mock_http:
        mock_http.get("https://www.gamerpower.com/api/giveaways").mock(
            return_value=httpx.Response(200, json=[])
        )
        mock_http.get("https://www.cheapshark.com/api/1.0/deals").mock(
            return_value=httpx.Response(200, json=[])
        )
        mock_http.get("https://www.gamerpower.com/rss/pc").mock(
            return_value=httpx.Response(200, text=rss_xml)
        )
        report_rss = await pipeline.run(db_session, now=datetime(2026, 12, 12, 10, 30, tzinfo=UTC))

    # All 8 distinct titles/stores remain separate rows (no over-merging).
    assert report_rss.inserted == 4
    assert report_rss.batch_duplicates_skipped == 0
    assert db_session.query(Game).count() == 8

    # Active-first lookup + merged duplicate protection:
    # Seed an active canonical row + an expired repaired duplicate for the same game.
    canon = Game(
        title="Die Young (IndieGala) Giveaway",
        normalized_title="die young",
        store="drm-free",
        source="gamerpower",
        source_id="1294",
        source_attribution="GamerPower (https://www.gamerpower.com)",
        claim_url="https://www.gamerpower.com/open/die-young",
        claim_url_hash=compute_url_hash("https://www.gamerpower.com/open/die-young"),
        worth="$19.99",
        platforms=["PC", "DRM-Free"],
        status="active",
    )
    dup = Game(
        title="Die Young (IndieGala) Giveaway",
        normalized_title="die young",
        store="indiegala",
        source="rss",
        source_id="http://www.gamerpower.com/die-young",
        source_attribution="GamerPower (https://www.gamerpower.com)",
        claim_url="https://www.gamerpower.com/die-young",
        claim_url_hash=compute_url_hash("https://www.gamerpower.com/die-young"),
        platforms=["PC"],
        status="expired",
    )
    db_session.add_all([canon, dup])
    db_session.flush()
    db_session.add(
        AuditLog(
            event_type=MERGED_DUPLICATE_EVENT_TYPE,
            actor="scripts/dedup_existing.py",
            message="Merged Die Young RSS duplicate into canonical API row",
            details={
                "duplicate_id": dup.id,
                "merged_into": canon.id,
                "reason": MERGED_DUPLICATE_REASON,
            },
        )
    )
    db_session.commit()

    # Exact RSS url hash matches expired `dup.claim_url_hash`, yet find_by_dedup_keys chooses active `canon`!
    matched = GameRepository.find_by_dedup_keys(
        db_session,
        store="indiegala",
        normalized_title="die young",
        claim_url_hash=dup.claim_url_hash,
        claim_url=dup.claim_url,
        source="rss",
        source_attribution=dup.source_attribution,
    )
    assert matched is not None
    assert matched.id == canon.id
    assert GameRepository.is_merged_duplicate(db_session, dup.id) is True

    # Sentinel slug /open/n-a never merges two differently titled games by slug alone.
    sentinel_a = NormalizedGame(
        title="Game Alpha",
        normalized_title="game alpha",
        store="itch",
        source="gamerpower",
        source_id="1",
        claim_url="https://www.gamerpower.com/open/n-a",
        claim_url_hash=compute_url_hash("https://www.gamerpower.com/open/n-a#1"),
    )
    sentinel_b = NormalizedGame(
        title="Game Beta",
        normalized_title="game beta",
        store="itch",
        source="gamerpower",
        source_id="2",
        claim_url="https://www.gamerpower.com/open/n-a",
        claim_url_hash=compute_url_hash("https://www.gamerpower.com/open/n-a#2"),
    )
    deduped_sentinel, skipped_sentinel = deduplicate_batch([sentinel_a, sentinel_b])
    assert len(deduped_sentinel) == 2
    assert skipped_sentinel == 0

    # Even if only `dup` were queried directly, _merge_existing_game refuses to reactivate a merged duplicate.
    reactivate_attempt = NormalizedGame(
        title="Die Young (IndieGala) Giveaway",
        normalized_title="die young",
        store="indiegala",
        source="rss",
        source_id="rss-dy",
        source_attribution="GamerPower (https://www.gamerpower.com)",
        claim_url=dup.claim_url,
        claim_url_hash=dup.claim_url_hash,
        end_date=datetime(2027, 1, 10, 0, 0, tzinfo=UTC),
        status="active",
    )
    assert (
        GameRepository._merge_existing_game(
            db_session,
            dup,
            reactivate_attempt,
            cutoff=datetime(2026, 12, 12, 10, 0, tzinfo=UTC),
        )
        is False
    )
    assert dup.status == "expired"
