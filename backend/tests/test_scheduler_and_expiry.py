"""Tests for APScheduler configuration, UTC datetime persistence, and expiry jobs."""

from datetime import UTC, datetime, timedelta, timezone

from fastapi.testclient import TestClient
import httpx
import respx
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.db import create_session_factory
from app.main import create_app
from app.models import AuditLog, Game, compute_url_hash
from app.scheduler import (
    EXPIRY_JOB_ID,
    POLL_JOB_ID,
    create_scheduler,
    run_expiry_job,
    run_ingestion_job,
)


def test_utc_datetime_roundtrip_returns_aware_utc(db_session: Session) -> None:
    """UTCDateTime normalizes arbitrary offsets and returns aware UTC datetimes from SQLite."""
    plus_five = timezone(timedelta(hours=5, minutes=30))
    local_time = datetime(2026, 12, 4, 17, 30, 0, tzinfo=plus_five)
    game = Game(
        title="TZ Test Game",
        normalized_title="tz test game",
        store="steam",
        source="gamerpower",
        source_id="tz-1",
        claim_url="https://store.steampowered.com/app/42",
        claim_url_hash=compute_url_hash("https://store.steampowered.com/app/42"),
        end_date=local_time,
    )
    db_session.add(game)
    db_session.commit()
    db_session.expire_all()

    loaded = db_session.get(Game, game.id)
    assert loaded is not None
    assert loaded.end_date is not None
    assert loaded.end_date.tzinfo == UTC
    assert loaded.end_date == datetime(2026, 12, 4, 12, 0, 0, tzinfo=UTC)


async def test_run_expiry_job_expires_only_due_active_games(
    db_engine: Engine,
) -> None:
    """Expiry job marks only active giveaways with end_date <= now as expired idempotently."""
    session_factory: sessionmaker[Session] = create_session_factory(db_engine)
    now = datetime(2026, 12, 4, 12, 0, 0, tzinfo=UTC)

    with session_factory() as session:
        due_game = Game(
            title="Due Game",
            normalized_title="due game",
            store="epic",
            source="gamerpower",
            source_id="1",
            claim_url="https://example.com/due",
            claim_url_hash=compute_url_hash("https://example.com/due"),
            end_date=now - timedelta(minutes=1),
            status="active",
        )
        future_game = Game(
            title="Future Game",
            normalized_title="future game",
            store="steam",
            source="gamerpower",
            source_id="2",
            claim_url="https://example.com/future",
            claim_url_hash=compute_url_hash("https://example.com/future"),
            end_date=now + timedelta(hours=3),
            status="active",
        )
        open_ended_game = Game(
            title="Open Ended",
            normalized_title="open ended",
            store="gog",
            source="cheapshark",
            source_id="3",
            claim_url="https://example.com/open",
            claim_url_hash=compute_url_hash("https://example.com/open"),
            end_date=None,
            status="active",
        )
        already_expired = Game(
            title="Old Game",
            normalized_title="old game",
            store="steam",
            source="gamerpower",
            source_id="4",
            claim_url="https://example.com/old",
            claim_url_hash=compute_url_hash("https://example.com/old"),
            end_date=now - timedelta(days=2),
            status="expired",
        )
        session.add_all([due_game, future_game, open_ended_game, already_expired])
        session.commit()
        due_id = due_game.id

    first_report = await run_expiry_job(session_factory, now=now)
    assert first_report.expired_count == 1
    assert first_report.expired_game_ids == [due_id]

    second_report = await run_expiry_job(session_factory, now=now)
    assert second_report.expired_count == 0
    assert second_report.expired_game_ids == []

    with session_factory() as session:
        assert session.get(Game, due_id).status == "expired"
        future_row = session.scalars(select(Game).where(Game.normalized_title == "future game")).one()
        open_row = session.scalars(select(Game).where(Game.normalized_title == "open ended")).one()
        assert future_row.status == "active"
        assert open_row.status == "active"

        audits = list(
            session.scalars(
                select(AuditLog).where(AuditLog.event_type == "scheduler.expiry")
            ).all()
        )
        assert len(audits) == 2


async def test_scheduler_factory_and_ingestion_job_runner(
    test_settings: Settings,
    db_engine: Engine,
) -> None:
    """create_scheduler configures both interval jobs and run_ingestion_job executes cleanly."""
    session_factory = create_session_factory(db_engine)
    scheduler = create_scheduler(session_factory, test_settings)

    poll_job = scheduler.get_job(POLL_JOB_ID)
    expiry_job = scheduler.get_job(EXPIRY_JOB_ID)
    assert poll_job is not None
    assert expiry_job is not None
    assert poll_job.trigger.interval == timedelta(minutes=test_settings.poll_interval_minutes)
    assert expiry_job.trigger.interval == timedelta(minutes=test_settings.expiry_interval_minutes)

    with respx.mock() as mock_http:
        mock_http.get("https://www.gamerpower.com/api/giveaways").mock(
            return_value=httpx.Response(
                200,
                json=[
                    {
                        "id": 910,
                        "title": "Job Runner Game",
                        "open_giveaway_url": "https://www.gamerpower.com/open/job-runner",
                        "platforms": "PC, Steam",
                        "type": "Game",
                        "status": "Active",
                    }
                ],
            )
        )
        mock_http.get("https://www.cheapshark.com/api/1.0/deals").mock(
            return_value=httpx.Response(200, json=[])
        )
        mock_http.get("https://www.gamerpower.com/rss/pc").mock(
            return_value=httpx.Response(200, text="<rss><channel></channel></rss>")
        )
        report = await run_ingestion_job(session_factory, test_settings)

    assert report.inserted == 1


def test_app_lifespan_starts_and_stops_scheduler_when_enabled(
    test_settings: Settings,
    db_engine: Engine,
) -> None:
    """FastAPI lifespan boots and cleanly shuts down APScheduler when enabled."""
    app = create_app(
        custom_settings=test_settings,
        db_engine=db_engine,
        start_scheduler=True,
    )
    with TestClient(app) as client:
        assert app.state.scheduler is not None
        assert app.state.scheduler.running is True
        assert client.get("/health").status_code == 200

    assert app.state.scheduler.running is False
