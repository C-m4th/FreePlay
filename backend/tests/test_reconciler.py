"""Offline unit and integration tests for complete-list reconciliation and safeguards."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import respx
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from app.broadcast import AdminAlertService
from app.core.config import Settings
from app.core.db import create_session_factory
from app.core.repositories import (
    EXPIRED_MISSING_EVENT_TYPE,
    INGEST_SKIPPED_UNCONFIRMED_RSS_EVENT_TYPE,
    MERGED_DUPLICATE_EVENT_TYPE,
    MERGED_DUPLICATE_REASON,
    RECONCILE_ABORTED_EVENT_TYPE,
    RECONCILE_SKIPPED_EVENT_TYPE,
    RECONCILE_SNAPSHOT_EVENT_TYPE,
    AuditLogRepository,
)
from app.core.visibility import VisibilityContext
from app.ingestion.base import SnapshotEntry, SourceActiveSnapshot
from app.ingestion.gamerpower import GamerPowerSource
from app.ingestion.pipeline import IngestionPipeline
from app.ingestion.reconciler import (
    load_confirmed_game_ids,
    load_latest_source_state,
    reconcile_snapshots,
)
from app.models import AuditLog, Game, compute_url_hash
from app.models.game import utc_now
from app.scheduler import run_expiry_job, run_ingestion_job
from tests.ai_fakes import make_game


def _gp_snapshot(
    items: list[tuple[str, str, str, datetime | None]],
) -> SourceActiveSnapshot:
    entries_by_id: dict[str, SnapshotEntry] = {}
    entries_by_slug: dict[str, SnapshotEntry] = {}
    active_ids: set[str] = set()
    active_slugs: set[str] = set()
    for sid, slug, item_type, end_dt in items:
        entry = SnapshotEntry(
            source_id=sid,
            slug=slug,
            item_type=item_type,
            end_date=end_dt,
            title=slug.replace("-", " ").title(),
        )
        active_ids.add(sid)
        active_slugs.add(slug)
        entries_by_id[sid] = entry
        entries_by_slug[slug] = entry
    return SourceActiveSnapshot(
        source="gamerpower",
        active_count=len(items),
        active_ids=active_ids,
        active_slugs=active_slugs,
        entries_by_id=entries_by_id,
        entries_by_slug=entries_by_slug,
    )


def _cs_snapshot(deal_ids: list[str]) -> SourceActiveSnapshot:
    entries_by_id = {
        did: SnapshotEntry(source_id=did, title=f"Deal {did}") for did in deal_ids
    }
    return SourceActiveSnapshot(
        source="cheapshark",
        active_count=len(deal_ids),
        active_ids=set(deal_ids),
        entries_by_id=entries_by_id,
    )


async def test_gamerpower_fetches_all_pc_types_for_snapshot_while_ingesting_games_only(
    test_settings: Settings,
) -> None:
    """GamerPowerSource polls ?platform=pc to snapshot Game/DLC/Beta/Loot but ingests Games only."""
    source = GamerPowerSource(test_settings)
    payload = [
        {
            "id": 3874,
            "title": "Zi (Epic Games) Giveaway",
            "open_giveaway_url": "https://www.gamerpower.com/open/zi-epic-games-giveaway",
            "gamerpower_url": "https://www.gamerpower.com/zi-epic-games-giveaway",
            "platforms": "PC, Epic Games Store",
            "type": "Game",
            "status": "Active",
            "end_date": "2027-01-10 23:59:00",
        },
        {
            "id": 4001,
            "title": "World of Tanks Holiday Ops Bonus Code Giveaway",
            "open_giveaway_url": "https://www.gamerpower.com/open/world-of-tanks-holiday-ops",
            "gamerpower_url": "https://www.gamerpower.com/world-of-tanks-holiday-ops-bonus-code-giveaway",
            "platforms": "PC",
            "type": "DLC",
            "status": "Active",
            "end_date": "2027-01-11 23:59:00",
        },
        {
            "id": 4002,
            "title": "Closed Beta Key",
            "open_giveaway_url": "https://www.gamerpower.com/open/beta-key-test",
            "platforms": "PC, Steam",
            "type": "Beta",
            "status": "Active",
            "end_date": "N/A",
        },
        {
            "id": 4003,
            "title": "Starter Loot Pack",
            "open_giveaway_url": "https://www.gamerpower.com/open/loot-pack-test",
            "platforms": "PC",
            "type": "Loot",
            "status": "Active",
        },
        {
            "id": 4004,
            "title": "Expired Item In List",
            "open_giveaway_url": "https://www.gamerpower.com/open/already-done",
            "platforms": "PC",
            "type": "Game",
            "status": "Expired",
        },
    ]

    with respx.mock(assert_all_called=True) as mock_http:
        route = mock_http.get("https://www.gamerpower.com/api/giveaways").mock(
            return_value=httpx.Response(200, json=payload)
        )
        items = await source.fetch()

    assert dict(route.calls[0].request.url.params) == {"platform": "pc"}
    assert [i.source_id for i in items] == ["3874"]

    snap = source.last_active_snapshot
    assert snap is not None
    assert snap.active_count == 4
    assert snap.active_ids == {"3874", "4001", "4002", "4003"}
    assert "world-of-tanks-holiday-ops-bonus-code-giveaway" in snap.active_slugs
    assert "beta-key-test" in snap.active_slugs
    assert "already-done" not in snap.active_slugs
    assert snap.entries_by_id["4001"].end_date == datetime(2027, 1, 11, 23, 59, 0, tzinfo=UTC)
    assert snap.entries_by_id["4002"].end_date is None


async def test_reconcile_enriches_end_dates_on_rss_dlc_rows_and_respects_existing_end_dates(
    test_settings: Settings,
    db_engine: Engine,
) -> None:
    """Matched RSS DLC rows fill NULL end_date from snapshot (never overwrite existing/N/A) and expire on time."""
    factory = create_session_factory(db_engine)
    now = utc_now().replace(microsecond=0)
    existing_end = (now + timedelta(days=20)).replace(hour=23, minute=59, second=0)

    dlc_specs = [
        (20, "World of Warships: Holiday Pack Giveaway", "world-of-warships-holiday-pack-giveaway", now + timedelta(days=10)),
        (21, "3on3 FreeStyle: 10th Anniversary Memory Pack Steam Giveaway", "3on3-freestyle-10th-anniversary-memory-pack-steam-giveaway", now + timedelta(days=12)),
        (22, "Edge of Memories - Legacy Costume Pack Steam Giveaway", "edge-of-memories-legacy-costume-pack-steam-giveaway", now + timedelta(minutes=30)),
        (24, "The Sims 4: Free Maker Packs", "the-sims-4-free-maker-packs", now + timedelta(days=5)),
        (35, "World of Tanks Holiday Ops Bonus Code Giveaway", "world-of-tanks-holiday-ops-bonus-code-giveaway", now + timedelta(days=15)),
    ]

    with factory() as session:
        for gid, title, slug, _end in dlc_specs:
            make_game(
                session,
                id=gid,
                title=title,
                normalized_title=slug.replace("-", " "),
                store="pc",
                source="rss",
                source_id=f"http://www.gamerpower.com/{slug}",
                source_attribution="GamerPower (https://www.gamerpower.com)",
                claim_url=f"https://www.gamerpower.com/{slug}",
                end_date=None,
            )
        # Game with existing end_date must NOT be overwritten; N/A end_date must stay None.
        make_game(
            session,
            id=28,
            title="Skull and Bones Deluxe Edition",
            normalized_title="skull and bones deluxe edition",
            store="epic",
            source="gamerpower",
            source_id="3879",
            claim_url="https://www.gamerpower.com/open/skull-and-bones-deluxe-edition",
            end_date=existing_end,
        )
        make_game(
            session,
            id=15,
            title="Dwarven Realms",
            normalized_title="dwarven realms",
            store="steam",
            source="gamerpower",
            source_id="3716",
            claim_url="https://www.gamerpower.com/open/dwarven-realms",
            end_date=None,
        )

        snap = _gp_snapshot(
            [
                *[
                    (str(4100 + idx), slug, "DLC", end_dt.replace(microsecond=0))
                    for idx, (_gid, _title, slug, end_dt) in enumerate(dlc_specs)
                ],
                ("3879", "skull-and-bones-deluxe-edition", "Game", existing_end + timedelta(days=5)),
                ("3716", "dwarven-realms", "Game", None),
            ]
        )
        rep = reconcile_snapshots(session, {"gamerpower": snap}, test_settings, now=now)
        session.commit()

    assert rep.expired_ids == []
    assert {e.game_id for e in rep.enriched_end_dates} == {20, 21, 22, 24, 35}

    with factory() as session:
        for gid, _title, _slug, expected_end in dlc_specs:
            row = session.get(Game, gid)
            assert row is not None and row.status == "active"
            assert row.end_date == expected_end.replace(microsecond=0)
        assert session.get(Game, 28).end_date == existing_end
        assert session.get(Game, 15).end_date is None

    # Existing expiry job now expires row 22 once clock moves past its enriched end_date!
    expiry_rep = await run_expiry_job(factory, now=now + timedelta(hours=1))
    assert expiry_rep.expired_game_ids == [22]


def test_two_miss_scheduler_rule_resets_on_reappearance_and_expires_after_two_misses(
    test_settings: Settings,
    db_session: Session,
) -> None:
    """Missing rows require 2 consecutive misses to expire; returning on poll 2 resets counter."""
    now = utc_now().replace(microsecond=0)
    gp_stays = make_game(
        db_session,
        title="Stays Active",
        normalized_title="stays active",
        source="gamerpower",
        source_id="gp-stay",
        claim_url="https://www.gamerpower.com/open/stays-active",
        end_date=None,
    )
    gp_blip = make_game(
        db_session,
        title="Temporary Blip",
        normalized_title="temporary blip",
        source="gamerpower",
        source_id="gp-blip",
        claim_url="https://www.gamerpower.com/open/temporary-blip",
        end_date=None,
    )
    rss_dead = make_game(
        db_session,
        title="Dying Light - Hellraid",
        normalized_title="dying light hellraid",
        store="epic",
        source="rss",
        source_id="http://www.gamerpower.com/dying-light-hellraid",
        claim_url="https://www.gamerpower.com/dying-light-hellraid",
        end_date=None,
    )
    cs_dead = make_game(
        db_session,
        title="Dying Light Beast CS",
        normalized_title="dying light beast cs",
        store="epic",
        source="cheapshark",
        source_id="cs-beast",
        source_attribution="CheapShark (https://www.cheapshark.com)",
        claim_url="https://www.cheapshark.com/redirect?dealID=cs-beast",
        end_date=None,
    )
    cs_alive = make_game(
        db_session,
        title="Alive CS Deal",
        normalized_title="alive cs deal",
        store="epic",
        source="cheapshark",
        source_id="cs-alive",
        source_attribution="CheapShark (https://www.cheapshark.com)",
        claim_url="https://www.cheapshark.com/redirect?dealID=cs-alive",
        end_date=None,
    )

    # Poll 1: gp_blip, rss_dead, cs_dead absent -> miss_count=1, ALL remain active!
    r1 = reconcile_snapshots(
        db_session,
        {
            "gamerpower": _gp_snapshot([("gp-stay", "stays-active", "Game", None)]),
            "cheapshark": _cs_snapshot(["cs-alive"]),
        },
        test_settings,
        now=now,
    )
    db_session.commit()
    assert r1.expired_ids == []
    assert r1.pending_miss_counts[gp_blip.id] == 1
    assert r1.pending_miss_counts[rss_dead.id] == 1
    assert r1.pending_miss_counts[cs_dead.id] == 1

    # Poll 2: gp_blip comes back (resets to 0), while rss_dead + cs_dead miss a 2nd time -> expire!
    r2 = reconcile_snapshots(
        db_session,
        {
            "gamerpower": _gp_snapshot(
                [
                    ("gp-stay", "stays-active", "Game", None),
                    ("gp-blip", "temporary-blip", "Game", None),
                ]
            ),
            "cheapshark": _cs_snapshot(["cs-alive"]),
        },
        test_settings,
        now=now + timedelta(minutes=30),
    )
    db_session.commit()
    assert set(r2.expired_ids) == {rss_dead.id, cs_dead.id}
    assert db_session.get(Game, gp_stays.id).status == "active"
    assert db_session.get(Game, gp_blip.id).status == "active"
    assert db_session.get(Game, cs_alive.id).status == "active"
    assert db_session.get(Game, rss_dead.id).status == "expired"
    assert db_session.get(Game, cs_dead.id).status == "expired"

    gp_state = load_latest_source_state(db_session, "gamerpower")
    assert gp_state is not None and gp_blip.id not in gp_state.miss_counts

    audits = AuditLogRepository.list_operational(db_session, event_type=EXPIRED_MISSING_EVENT_TYPE)
    assert len(audits) == 2
    assert all(AuditLogRepository.is_reconcile_event(a.event_type) is False for a in audits)


async def test_outage_empty_and_anomalous_drop_expire_nothing(
    test_settings: Settings,
    db_session: Session,
) -> None:
    """API failure, HTTP 201 empty list, or <50% sudden drop never expire active giveaways."""
    now = utc_now().replace(microsecond=0)
    games = [
        make_game(
            db_session,
            title=f"Baseline Game {i}",
            normalized_title=f"baseline game {i}",
            source="gamerpower",
            source_id=f"gp-{i}",
            claim_url=f"https://www.gamerpower.com/open/baseline-{i}",
            end_date=None,
        )
        for i in range(1, 11)
    ]

    # Establish prior snapshot with active_count=10.
    reconcile_snapshots(
        db_session,
        {"gamerpower": _gp_snapshot([(f"gp-{i}", f"baseline-{i}", "Game", None) for i in range(1, 11)])},
        test_settings,
        now=now,
    )
    db_session.commit()

    # 1. Empty snapshot (201) -> skipped, 0 expired.
    rep_empty = reconcile_snapshots(
        db_session,
        {"gamerpower": SourceActiveSnapshot(source="gamerpower", active_count=0)},
        test_settings,
        now=now + timedelta(minutes=30),
        miss_threshold=1,
    )
    assert rep_empty.skipped_sources == {"gamerpower": "empty_snapshot"}
    assert rep_empty.expired_ids == []

    # 2. Implausibly small list (2 < 10 * 0.5) -> skipped as anomalous drop.
    rep_drop = reconcile_snapshots(
        db_session,
        {"gamerpower": _gp_snapshot([("gp-1", "baseline-1", "Game", None), ("gp-2", "baseline-2", "Game", None)])},
        test_settings,
        now=now + timedelta(minutes=60),
        miss_threshold=1,
    )
    assert "anomalous_drop" in rep_drop.skipped_sources["gamerpower"]
    assert rep_drop.expired_ids == []

    # 3. Full ingestion poll where GamerPower returns 503 outage -> existing games stay active!
    pipeline = IngestionPipeline(test_settings)
    with respx.mock() as mock_http:
        mock_http.get("https://www.gamerpower.com/api/giveaways").mock(
            return_value=httpx.Response(503, text="Upstream outage")
        )
        mock_http.get("https://www.cheapshark.com/api/1.0/deals").mock(
            return_value=httpx.Response(200, json=[])
        )
        mock_http.get("https://www.gamerpower.com/rss/pc").mock(
            return_value=httpx.Response(200, text="<rss><channel></channel></rss>")
        )
        ing_rep = await pipeline.run(db_session, now=now + timedelta(minutes=90))

    assert "gamerpower" in ing_rep.failed_sources
    assert ing_rep.expired_missing == 0
    assert all(db_session.get(Game, g.id).status == "active" for g in games)
    skipped_audits = list(
        db_session.scalars(
            select(AuditLog).where(AuditLog.event_type == RECONCILE_SKIPPED_EVENT_TYPE)
        ).all()
    )
    assert len(skipped_audits) >= 2


async def test_circuit_breaker_requires_both_30_percent_and_abs_floor_and_alerts_admin(
    test_settings: Settings,
    db_engine: Engine,
) -> None:
    """Circuit-breaker aborts & alerts ONLY when expiries exceed BOTH >30% AND >RECONCILE_MAX_EXPIRE_ABS."""
    factory = create_session_factory(db_engine)
    now = utc_now().replace(microsecond=0)

    # Case A: 6 of 15 (40% > 30%, 6 <= 10) -> does NOT abort!
    with factory() as session:
        for i in range(1, 16):
            make_game(
                session,
                title=f"Small Pool {i}",
                normalized_title=f"small pool {i}",
                source="gamerpower",
                source_id=f"sp-{i}",
                claim_url=f"https://www.gamerpower.com/open/sp-{i}",
                end_date=None,
            )
        snap_9 = _gp_snapshot([(f"sp-{i}", f"sp-{i}", "Game", None) for i in range(1, 10)])
        rep_small = reconcile_snapshots(
            session,
            {"gamerpower": snap_9},
            test_settings,
            now=now,
            miss_threshold=1,
        )
        session.commit()
        assert rep_small.aborted_by_circuit_breaker is False
        assert len(rep_small.expired_ids) == 6

    # Case B: 12 of 30 active rows (40% > 30% AND 12 > 10) during run_ingestion_job -> ABORTS + admin alert!
    settings_cb = test_settings.model_copy(
        update={
            "enable_telegram": True,
            "telegram_admin_chat_id": "999000",
            "admin_alert_cooldown_seconds": 900.0,
            "reconcile_miss_threshold": 1,
            "reconcile_min_ratio": 0.1,
            "reconcile_max_expire_ratio": 0.30,
            "reconcile_max_expire_abs": 10,
        }
    )

    class _FakeTG:
        def __init__(self) -> None:
            self.messages: list[str] = []

        async def send_admin_text(self, text: str) -> str:
            self.messages.append(text)
            return f"msg-{len(self.messages)}"

    clock_sec = [1000.0]
    fake_tg = _FakeTG()
    alerts = AdminAlertService(
        settings_cb,
        telegram_channel=fake_tg,
        session_factory=factory,
        monotonic_clock=lambda: clock_sec[0],
    )

    with factory() as session:
        # Remove previous small pool so total active = 30 cleanly.
        for g in session.scalars(select(Game)).all():
            session.delete(g)
        session.commit()
        for i in range(1, 31):
            make_game(
                session,
                title=f"Large Pool {i}",
                normalized_title=f"large pool {i}",
                source="gamerpower",
                source_id=f"lp-{i}",
                claim_url=f"https://www.gamerpower.com/open/lp-{i}",
                end_date=None,
            )

    gp_payload_18 = [
        {
            "id": f"lp-{i}",
            "title": f"Large Pool {i}",
            "open_giveaway_url": f"https://www.gamerpower.com/open/lp-{i}",
            "platforms": "PC",
            "type": "Game",
            "status": "Active",
        }
        for i in range(1, 19)
    ]
    with respx.mock() as mock_http:
        mock_http.get("https://www.gamerpower.com/api/giveaways").mock(
            return_value=httpx.Response(200, json=gp_payload_18)
        )
        mock_http.get("https://www.cheapshark.com/api/1.0/deals").mock(
            return_value=httpx.Response(200, json=[])
        )
        mock_http.get("https://www.gamerpower.com/rss/pc").mock(
            return_value=httpx.Response(200, text="<rss><channel></channel></rss>")
        )
        rep_job_1 = await run_ingestion_job(factory, settings_cb, admin_alerts=alerts)
        clock_sec[0] += 60.0
        rep_job_2 = await run_ingestion_job(factory, settings_cb, admin_alerts=alerts)

    assert rep_job_1.reconcile_aborted is True
    assert rep_job_2.reconcile_aborted is True
    assert rep_job_1.expired_missing == 0
    assert len(fake_tg.messages) == 1  # Cooldown suppresses second alert within 900s!
    assert "reconcile:circuit_breaker" in fake_tg.messages[0]

    with factory() as session:
        assert session.query(Game).filter_by(status="active").count() == 30
        abort_audits = list(
            session.scalars(
                select(AuditLog).where(AuditLog.event_type == RECONCILE_ABORTED_EVENT_TYPE)
            ).all()
        )
        assert len(abort_audits) == 2


def test_merged_duplicates_excluded_and_operational_audit_helper_filters_reconcile_rows(
    test_settings: Settings,
    db_session: Session,
) -> None:
    """Merged duplicates stay excluded; AuditLogRepository.list_operational excludes reconcile.* rows."""
    now = utc_now().replace(microsecond=0)
    canon = make_game(
        db_session,
        id=1,
        title="Die Young",
        normalized_title="die young",
        source="gamerpower",
        source_id="1294",
        claim_url="https://www.gamerpower.com/open/die-young",
        end_date=None,
    )
    merged_dup = Game(
        id=19,
        title="Die Young RSS Dup",
        normalized_title="die young",
        store="indiegala",
        source="rss",
        source_id="http://www.gamerpower.com/die-young",
        claim_url="https://www.gamerpower.com/die-young",
        claim_url_hash=compute_url_hash("https://www.gamerpower.com/die-young"),
        status="active",  # Even if queried directly, AuditLog excludes id=19 from evaluation.
    )
    db_session.add(merged_dup)
    db_session.flush()
    db_session.add(
        AuditLog(
            event_type=MERGED_DUPLICATE_EVENT_TYPE,
            actor="scripts/dedup_existing.py",
            message="Merged dup",
            details={"duplicate_id": 19, "merged_into": canon.id, "reason": MERGED_DUPLICATE_REASON},
        )
    )
    db_session.commit()

    rep = reconcile_snapshots(
        db_session,
        {"gamerpower": _gp_snapshot([("9999", "other-active", "Game", None)])},
        test_settings,
        now=now,
        miss_threshold=1,
    )
    db_session.commit()

    assert rep.merged_duplicates_excluded == [19]
    assert rep.total_active_evaluated == 1
    assert rep.expired_ids == [canon.id]
    assert 19 not in rep.expired_ids

    all_audits = AuditLogRepository.list_recent(db_session, limit=50)
    op_audits = AuditLogRepository.list_operational(db_session, limit=50)
    assert any(a.event_type == RECONCILE_SNAPSHOT_EVENT_TYPE for a in all_audits)
    assert all(not a.event_type.startswith("reconcile.") for a in op_audits)
    assert any(a.event_type == EXPIRED_MISSING_EVENT_TYPE for a in op_audits)


def test_env_example_matches_all_settings_fields() -> None:
    """Every Settings field (including Step 8h reconcile settings) exists in backend/.env.example."""
    env_example = Path(__file__).resolve().parent.parent / ".env.example"
    lines = env_example.read_text(encoding="utf-8").splitlines()
    keys = {
        line.split("=", 1)[0].strip()
        for line in lines
        if line.strip() and not line.strip().startswith("#") and "=" in line
    }
    expected = {name.upper() for name in Settings.model_fields}
    assert expected == keys


async def test_rss_item_absent_from_valid_snapshot_is_not_inserted_and_logs_audit(
    test_settings: Settings,
    db_session: Session,
) -> None:
    """When a valid GP snapshot exists, unconfirmed RSS entries are skipped and audit-logged."""
    now = utc_now().replace(microsecond=0)
    future_end = (now + timedelta(days=7)).strftime("%Y-%m-%d 23:59:59")
    gp_payload = [
        {
            "id": 9101,
            "title": "Active Steam Offer (Steam) Giveaway",
            "open_giveaway_url": "https://www.gamerpower.com/open/active-steam-offer",
            "platforms": "PC, Steam",
            "type": "Game",
            "status": "Active",
            "end_date": future_end,
        }
    ]
    rss_xml = """<?xml version="1.0" encoding="UTF-8" ?>
    <rss version="2.0">
      <channel>
        <item>
          <title>Dying Light - Hellraid (Epic Games) Giveaway</title>
          <link>https://www.gamerpower.com/dying-light-hellraid</link>
          <guid>https://www.gamerpower.com/dying-light-hellraid</guid>
          <description>Expired item still lingering in RSS.</description>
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
        report = await pipeline.run(db_session, now=now)

    assert report.inserted == 1
    assert report.skipped_unconfirmed_rss == 1
    assert [g.title for g in db_session.scalars(select(Game)).all()] == [
        "Active Steam Offer (Steam) Giveaway"
    ]
    skip_audits = list(
        db_session.scalars(
            select(AuditLog).where(AuditLog.event_type == INGEST_SKIPPED_UNCONFIRMED_RSS_EVENT_TYPE)
        ).all()
    )
    assert len(skip_audits) == 1
    assert skip_audits[0].details["slug"] == "dying-light-hellraid"
    assert skip_audits[0].details["reason"] == "not_in_valid_api_snapshot"


async def test_rss_inserted_unconfirmed_during_api_outage_then_confirmed_on_recovery(
    test_settings: Settings,
    db_session: Session,
) -> None:
    """Outage RSS items insert unconfirmed, then confirm + enrich on API recovery with 0 dups."""
    t1 = utc_now().replace(microsecond=0)
    t2 = t1 + timedelta(minutes=30)
    dlc_end_dt = t1 + timedelta(days=10)
    dlc_end_str = dlc_end_dt.strftime("%Y-%m-%d 23:59:59")
    rss_xml = """<?xml version="1.0" encoding="UTF-8" ?>
    <rss version="2.0">
      <channel>
        <item>
          <title>World of Tanks — Holiday Pack Giveaway</title>
          <link>https://www.gamerpower.com/world-of-tanks-holiday-pack</link>
          <guid>https://www.gamerpower.com/world-of-tanks-holiday-pack</guid>
          <description>In-game pack via RSS.</description>
        </item>
      </channel>
    </rss>"""

    pipeline = IngestionPipeline(test_settings)
    with respx.mock() as mock_http:
        mock_http.get("https://www.gamerpower.com/api/giveaways").mock(
            return_value=httpx.Response(500, text="GP outage")
        )
        mock_http.get("https://www.cheapshark.com/api/1.0/deals").mock(
            return_value=httpx.Response(200, json=[])
        )
        mock_http.get("https://www.gamerpower.com/rss/pc").mock(
            return_value=httpx.Response(200, text=rss_xml)
        )
        outage_report = await pipeline.run(db_session, now=t1)

    assert outage_report.inserted == 1
    assert outage_report.skipped_unconfirmed_rss == 0
    wot = db_session.scalars(select(Game)).one()
    assert wot.source == "rss"
    assert wot.end_date is None
    assert wot.id not in load_confirmed_game_ids(db_session)

    gp_recovery_payload = [
        {
            "id": 9201,
            "title": "World of Tanks Holiday Pack",
            "open_giveaway_url": "https://www.gamerpower.com/open/world-of-tanks-holiday-pack",
            "platforms": "PC, Wargaming",
            "type": "DLC",
            "status": "Active",
            "end_date": dlc_end_str,
        }
    ]
    with respx.mock() as mock_http:
        mock_http.get("https://www.gamerpower.com/api/giveaways").mock(
            return_value=httpx.Response(200, json=gp_recovery_payload)
        )
        mock_http.get("https://www.cheapshark.com/api/1.0/deals").mock(
            return_value=httpx.Response(200, json=[])
        )
        mock_http.get("https://www.gamerpower.com/rss/pc").mock(
            return_value=httpx.Response(200, text=rss_xml)
        )
        recovery_report = await pipeline.run(db_session, now=t2)

    assert recovery_report.inserted == 0
    assert recovery_report.skipped_unconfirmed_rss == 0
    assert recovery_report.end_dates_enriched == 1
    assert db_session.query(Game).count() == 1
    db_session.refresh(wot)
    assert wot.id in load_confirmed_game_ids(db_session)
    assert wot.end_date == datetime.strptime(dlc_end_str, "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC)


async def test_rss_slug_match_confirms_and_enriches_five_dlc_rows(
    test_settings: Settings,
    db_session: Session,
) -> None:
    """Five live-shaped DLC RSS rows match by slug in ?platform=pc, confirm, and fill end_date."""
    now = utc_now().replace(microsecond=0)
    dlc_specs = [
        ("world-of-tanks-pack", "World of Tanks Pack (PC) Giveaway", 5),
        ("world-of-warships-pack", "World of Warships Pack (Steam) Giveaway", 8),
        ("star-trek-online-bundle", "Star Trek Online Bundle (Arc) Giveaway", 11),
        ("neverwinter-starter-pack", "Neverwinter Starter Pack (Epic Games) Giveaway", 14),
        ("the-sims-4-celebration-bundle", "The Sims 4 Celebration Bundle (EA App) Giveaway", 17),
    ]
    for idx, (slug, title, _days) in enumerate(dlc_specs, start=20):
        db_session.add(
            Game(
                id=idx,
                title=title,
                normalized_title=title.lower(),
                store="pc",
                source="rss",
                source_id=f"https://www.gamerpower.com/{slug}",
                source_attribution="GamerPower (https://www.gamerpower.com)",
                claim_url=f"https://www.gamerpower.com/{slug}",
                claim_url_hash=compute_url_hash(f"https://www.gamerpower.com/{slug}"),
                end_date=None,
                first_seen=now - timedelta(days=3),
                updated_at=now - timedelta(days=3),
                status="active",
            )
        )
    db_session.commit()

    rss_items = "\n".join(
        f"""<item>
          <title>{title}</title>
          <link>https://www.gamerpower.com/{slug}</link>
          <guid>https://www.gamerpower.com/{slug}</guid>
          <description>Limited-time in-game DLC offer.</description>
        </item>"""
        for slug, title, _days in dlc_specs
    )
    rss_xml = f'<?xml version="1.0" encoding="UTF-8" ?><rss version="2.0"><channel>{rss_items}</channel></rss>'
    gp_payload = [
        {
            "id": 9300 + offset,
            "title": title,
            "open_giveaway_url": f"https://www.gamerpower.com/open/{slug}",
            "platforms": "PC",
            "type": "DLC",
            "status": "Active",
            "end_date": (now + timedelta(days=days)).strftime("%Y-%m-%d 23:59:59"),
        }
        for offset, (slug, title, days) in enumerate(dlc_specs)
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
            return_value=httpx.Response(200, text=rss_xml)
        )
        report = await pipeline.run(db_session, now=now)

    assert report.inserted == 0
    assert report.skipped_unconfirmed_rss == 0
    assert report.end_dates_enriched == 5
    confirmed = load_confirmed_game_ids(db_session)
    assert {20, 21, 22, 23, 24}.issubset(confirmed)
    for row in db_session.scalars(select(Game).order_by(Game.id.asc())).all():
        assert row.status == "active"
        assert row.end_date is not None


async def test_expired_row_reappearing_in_rss_never_reactivates_or_creates_new_row(
    test_settings: Settings,
    db_session: Session,
) -> None:
    """An already-expired DB giveaway re-appearing in RSS neither reactivates nor duplicates."""
    now = utc_now().replace(microsecond=0)
    future_end = (now + timedelta(days=5)).strftime("%Y-%m-%d 23:59:59")
    expired_row = make_game(
        db_session,
        id=34,
        title="Dying Light - Hellraid (Epic Games) Giveaway",
        normalized_title="dying light hellraid",
        store="epic",
        source="rss",
        source_id="https://www.gamerpower.com/dying-light-hellraid",
        claim_url="https://www.gamerpower.com/dying-light-hellraid",
        end_date=None,
        status="expired",
    )
    rss_xml = """<?xml version="1.0" encoding="UTF-8" ?>
    <rss version="2.0">
      <channel>
        <item>
          <title>Dying Light - Hellraid (Epic Games) Giveaway</title>
          <link>https://www.gamerpower.com/dying-light-hellraid</link>
          <guid>https://www.gamerpower.com/dying-light-hellraid</guid>
          <description>Zombie raid pack.</description>
        </item>
      </channel>
    </rss>"""
    gp_payload = [
        {
            "id": 9401,
            "title": "Unrelated Active Game (Steam) Giveaway",
            "open_giveaway_url": "https://www.gamerpower.com/open/unrelated-active",
            "platforms": "PC, Steam",
            "type": "Game",
            "status": "Active",
            "end_date": future_end,
        }
    ]

    pipeline = IngestionPipeline(test_settings)
    # Case A: valid GP snapshot excludes Hellraid -> skipped, logged, never reactivated.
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
        rep_valid = await pipeline.run(db_session, now=now)

    assert rep_valid.skipped_unconfirmed_rss == 1
    assert db_session.query(Game).count() == 2
    db_session.refresh(expired_row)
    assert expired_row.status == "expired"

    # Case B: GP outage -> _merge_existing_game refuses RSS reactivation or duplication.
    with respx.mock() as mock_http:
        mock_http.get("https://www.gamerpower.com/api/giveaways").mock(
            return_value=httpx.Response(503, text="GP temporary unavailable")
        )
        mock_http.get("https://www.cheapshark.com/api/1.0/deals").mock(
            return_value=httpx.Response(200, json=[])
        )
        mock_http.get("https://www.gamerpower.com/rss/pc").mock(
            return_value=httpx.Response(200, text=rss_xml)
        )
        rep_outage = await pipeline.run(db_session, now=now + timedelta(minutes=30))

    assert rep_outage.inserted == 0
    assert db_session.query(Game).count() == 2
    db_session.refresh(expired_row)
    assert expired_row.status == "expired"


def test_reconcile_snapshot_persists_compact_entry_types_by_id_and_slug(
    test_settings: Settings,
    db_session: Session,
) -> None:
    """reconcile.source_snapshot stores compact item_type maps and load_latest_source_state reads them."""
    now = utc_now().replace(microsecond=0)
    make_game(
        db_session,
        id=71,
        title="Typed Game",
        normalized_title="typed game",
        store="epic",
        source="gamerpower",
        source_id="3886",
        claim_url="https://www.gamerpower.com/open/bunnyhop-epic-games-giveaway",
    )
    snap = _gp_snapshot(
        [
            ("3886", "bunnyhop-epic-games-giveaway", "Game", None),
            ("2409", "giveaway-alerts-chrome-extension", "Other", None),
            ("3802", "scallywags-playtest-steam-key-giveaway", "Early Access", None),
        ]
    )
    reconcile_snapshots(db_session, {"gamerpower": snap}, test_settings, now=now)
    db_session.commit()

    state = load_latest_source_state(db_session, "gamerpower")
    assert state is not None
    assert state.entry_types_by_id["3886"] == "Game"
    assert state.entry_types_by_id["2409"] == "Other"
    assert state.entry_types_by_slug["scallywags-playtest-steam-key-giveaway"] == "Early Access"

    # New snapshots store slug_to_id + entry_types_by_id instead of duplicating entry_types_by_slug.
    raw_row = db_session.scalars(
        select(AuditLog)
        .where(AuditLog.event_type == RECONCILE_SNAPSHOT_EVENT_TYPE)
        .order_by(AuditLog.id.desc())
    ).first()
    assert raw_row is not None and isinstance(raw_row.details, dict)
    assert "entry_types_by_slug" not in raw_row.details
    assert raw_row.details["slug_to_id"]["scallywags-playtest-steam-key-giveaway"] == "3802"


def test_snapshot_and_rss_published_dates_feed_visibility_listed_time(
    test_settings: Settings,
    db_session: Session,
) -> None:
    """VisibilityContext resolves UTC listed_time from API snapshot, RSS audit row, or first_seen."""
    now = utc_now().replace(microsecond=0)
    api_pub = now - timedelta(days=2)
    rss_pub = now - timedelta(days=1)

    g_api = make_game(
        db_session,
        id=81,
        title="API Game",
        normalized_title="api game",
        store="steam",
        source="gamerpower",
        source_id="5001",
        claim_url="https://www.gamerpower.com/open/api-game",
        first_seen=now,
    )
    g_rss = make_game(
        db_session,
        id=82,
        title="RSS Game",
        normalized_title="rss game",
        store="pc",
        source="rss",
        source_id="https://www.gamerpower.com/rss-game",
        claim_url="https://www.gamerpower.com/rss-game",
        source_attribution="GamerPower (https://www.gamerpower.com)",
        first_seen=now,
    )
    g_cs = make_game(
        db_session,
        id=83,
        title="CheapShark Game",
        normalized_title="cheapshark game",
        store="epic",
        source="cheapshark",
        source_id="cs-83",
        claim_url="https://www.cheapshark.com/redirect?dealID=83",
        first_seen=now - timedelta(days=4),
    )

    entry = SnapshotEntry(
        source_id="5001",
        slug="api-game",
        item_type="Game",
        published_date=api_pub,
        title="API Game",
    )
    snap = SourceActiveSnapshot(
        source="gamerpower",
        active_count=1,
        active_ids={"5001"},
        active_slugs={"api-game"},
        entries_by_id={"5001": entry},
        entries_by_slug={"api-game": entry},
    )
    reconcile_snapshots(db_session, {"gamerpower": snap}, test_settings, now=now)
    AuditLogRepository.record(
        db_session,
        event_type="reconcile.rss_published",
        actor="scheduler",
        message="Recorded RSS published timestamps",
        details={"published_by_slug": {"rss-game": rss_pub.isoformat()}},
    )
    db_session.commit()

    ctx = VisibilityContext.load(db_session, now=now)
    assert ctx.get_listed_time(g_api) == (api_pub, "api_published")
    assert ctx.get_api_type(g_api) == "Game"
    assert ctx.get_listed_time(g_rss) == (rss_pub, "rss_pubdate")
    assert ctx.get_listed_time(g_cs) == (g_cs.first_seen.replace(tzinfo=UTC), "first_seen")
