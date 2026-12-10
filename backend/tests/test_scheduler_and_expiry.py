"""Tests for APScheduler configuration, UTC datetime persistence, and expiry jobs."""

from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import httpx
import respx
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session, sessionmaker

from app.ai.client import GeminiClient
from app.broadcast import AdminAlertService, BroadcastDispatcher
from app.channels import Channel, ChannelHealth, ChannelManager, SendResult
from app.core.config import Settings
from app.core.db import create_session_factory
from app.main import create_app
from app.models import AuditLog, BroadcastLog, Game, compute_url_hash
from app.scheduler import (
    BROADCAST_JOB_ID,
    EXPIRY_JOB_ID,
    POLL_JOB_ID,
    create_scheduler,
    run_broadcast_job,
    run_expiry_job,
    run_ingestion_job,
)
from tests.ai_fakes import VALID_SUMMARY_JSON, FakeSDK, make_game, respond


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
    broadcast_job = scheduler.get_job(BROADCAST_JOB_ID)
    assert poll_job is not None
    assert expiry_job is not None
    assert broadcast_job is not None
    assert poll_job.trigger.interval == timedelta(minutes=test_settings.poll_interval_minutes)
    assert expiry_job.trigger.interval == timedelta(minutes=test_settings.expiry_interval_minutes)
    assert broadcast_job.trigger.interval == timedelta(
        minutes=test_settings.broadcast_interval_minutes
    )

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


class _LifecycleSpyChannel(Channel):
    def __init__(
        self,
        channel_name: str,
        events: list[str],
        *,
        is_enabled: bool = True,
        fail_start: Exception | None = None,
    ) -> None:
        self._name = channel_name
        self._events = events
        self._enabled = is_enabled
        self._fail_start = fail_start
        self.sent_games: list[Game] = []

    @property
    def name(self) -> str:
        return self._name

    @property
    def enabled(self) -> bool:
        return self._enabled

    async def start(self) -> None:
        if self._fail_start is not None:
            raise self._fail_start
        self._events.append(f"start:{self._name}")

    async def stop(self) -> None:
        self._events.append(f"stop:{self._name}")

    async def send_alert(self, game: Game) -> SendResult:
        self.sent_games.append(game)
        return SendResult(channel_name=self._name, external_message_id=str(game.id))

    async def healthcheck(self) -> ChannelHealth:
        return ChannelHealth(
            name=self._name,
            enabled=self._enabled,
            status="ok" if self._enabled else "disabled",
            connected=self._enabled,
            mode="bot" if self._enabled else "disabled",
        )


async def test_run_broadcast_job_enriches_and_never_blocks_on_ai_failure(
    test_settings: Settings,
    ai_settings: Settings,
    db_engine: Engine,
    monkeypatch: Any,
) -> None:
    """run_broadcast_job enriches pending games before sending and falls back if AI raises."""
    session_factory = create_session_factory(db_engine)
    now = datetime.now(UTC)
    with session_factory() as session:
        g1 = make_game(
            session,
            title="AI Enriched Before Broadcast",
            normalized_title="ai enriched before broadcast",
            claim_url="https://www.gamerpower.com/open/ai-enriched",
            ai_summary=None,
            first_seen=now - timedelta(minutes=10),
            end_date=now + timedelta(days=5),
        )
        g2 = make_game(
            session,
            title="AI Error Still Broadcasts",
            normalized_title="ai error still broadcasts",
            claim_url="https://www.gamerpower.com/open/ai-error-fallback",
            ai_summary=None,
            first_seen=now - timedelta(minutes=5),
            end_date=now + timedelta(days=5),
        )
        g1_id, g2_id = g1.id, g2.id

    events: list[str] = []
    tg = _LifecycleSpyChannel("telegram", events)
    settings_enabled = ai_settings.model_copy(
        update={"enable_telegram": True, "broadcast_send_delay_seconds": 0.0}
    )
    dispatcher = BroadcastDispatcher(
        ChannelManager([tg], settings_enabled),
        session_factory,
        settings_enabled,
    )

    # 1. AI succeeds on pending games -> summaries persisted and alerts sent.
    gemini = GeminiClient(settings_enabled, sdk_client=FakeSDK(respond(VALID_SUMMARY_JSON)))
    report1 = await run_broadcast_job(
        session_factory,
        settings_enabled,
        dispatcher=dispatcher,
        gemini_client=gemini,
    )
    assert report1.enriched_count == 2
    assert report1.enrichment_error is None
    assert report1.sweep.sent_count == 2
    assert [g.id for g in tg.sent_games] == [g1_id, g2_id]
    assert all(g.ai_summary and not g.ai_is_fallback for g in tg.sent_games)

    # 2. If enrich_pending raises unexpectedly, broadcasting still proceeds with template fallback.
    with session_factory() as session:
        g3 = make_game(
            session,
            title="Template Fallback Alert",
            normalized_title="template fallback alert",
            claim_url="https://www.gamerpower.com/open/template-fb",
            ai_summary=None,
            first_seen=now - timedelta(minutes=1),
            end_date=now + timedelta(days=5),
        )
        g3_id = g3.id

    async def _boom(*_args: Any, **_kwargs: Any) -> tuple[int, str | None]:
        raise RuntimeError("Simulated summarizer crash")

    monkeypatch.setattr("app.broadcast.dispatcher.GameSummarizer.enrich_game_ids", _boom)
    report2 = await run_broadcast_job(
        session_factory,
        settings_enabled,
        dispatcher=dispatcher,
        gemini_client=gemini,
    )
    assert report2.enriched_count == 0
    assert report2.enrichment_error is not None
    assert report2.sweep.sent_count == 1
    assert tg.sent_games[-1].id == g3_id

    with session_factory() as session:
        sent_rows = list(session.scalars(select(BroadcastLog)).all())
        assert len(sent_rows) == 3
        assert all(row.status == "sent" for row in sent_rows)


async def test_ingestion_job_hooks_admin_alerts_and_triggers_broadcast_on_insert(
    test_settings: Settings,
    db_engine: Engine,
) -> None:
    """Ingestion failures alert after threshold, recover on success, and inserts trigger broadcast."""
    session_factory = create_session_factory(db_engine)
    settings = test_settings.model_copy(
        update={
            "enable_telegram": True,
            "telegram_admin_chat_id": "999888",
            "admin_alert_failure_threshold": 2,
            "admin_alert_cooldown_seconds": 900.0,
            "broadcast_send_delay_seconds": 0.0,
        }
    )

    class _FakeAdminTG:
        def __init__(self) -> None:
            self.alerts: list[str] = []

        async def send_admin_text(self, text: str) -> str:
            self.alerts.append(text)
            return f"alert-{len(self.alerts)}"

    fake_admin_tg = _FakeAdminTG()
    admin_alerts = AdminAlertService(
        settings,
        telegram_channel=fake_admin_tg,
        session_factory=session_factory,
    )
    events: list[str] = []
    dc = _LifecycleSpyChannel("discord", events)
    dc_settings = settings.model_copy(update={"enable_discord": True})
    dispatcher = BroadcastDispatcher(
        ChannelManager([dc], dc_settings),
        session_factory,
        dc_settings,
    )

    # First 2 polls fail on gamerpower -> threshold=2 triggers 1 admin alert.
    for _ in range(2):
        with respx.mock() as mock_http:
            mock_http.get("https://www.gamerpower.com/api/giveaways").mock(
                return_value=httpx.Response(503, text="Down")
            )
            mock_http.get("https://www.cheapshark.com/api/1.0/deals").mock(
                return_value=httpx.Response(200, json=[])
            )
            mock_http.get("https://www.gamerpower.com/rss/pc").mock(
                return_value=httpx.Response(200, text="<rss><channel></channel></rss>")
            )
            await run_ingestion_job(
                session_factory,
                settings,
                admin_alerts=admin_alerts,
                dispatcher=dispatcher,
            )

    assert len(fake_admin_tg.alerts) == 1
    assert "ingestion:gamerpower" in fake_admin_tg.alerts[0]
    assert len(dc.sent_games) == 0

    # Recovery poll inserts 1 game -> resets failure counter AND triggers broadcast immediately.
    with respx.mock() as mock_http:
        mock_http.get("https://www.gamerpower.com/api/giveaways").mock(
            return_value=httpx.Response(
                200,
                json=[
                    {
                        "id": 999,
                        "title": "Triggered Broadcast Game",
                        "open_giveaway_url": "https://www.gamerpower.com/open/triggered",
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
        rep = await run_ingestion_job(
            session_factory,
            settings,
            admin_alerts=admin_alerts,
            dispatcher=dispatcher,
        )

    assert rep.inserted == 1
    assert admin_alerts.get_failure_count("ingestion:gamerpower") == 0
    assert len(dc.sent_games) == 1
    assert dc.sent_games[0].title == "Triggered Broadcast Game"


def test_lifespan_channels_default_off_in_testing_and_exact_shutdown_order(
    test_settings: Settings,
    db_engine: Engine,
    monkeypatch: Any,
) -> None:
    """Testing defaults start_channels=False; enabled lifespan stops scheduler->telegram->discord->db."""
    # 1. Default in app_env='testing': channels do NOT start or stop.
    events_default: list[str] = []
    enabled_settings = test_settings.model_copy(
        update={"enable_telegram": True, "enable_discord": True}
    )
    tg_def = _LifecycleSpyChannel("telegram", events_default)
    dc_def = _LifecycleSpyChannel("discord", events_default)
    app_default = create_app(
        custom_settings=enabled_settings,
        db_engine=db_engine,
        channel_manager=ChannelManager([tg_def, dc_def], enabled_settings),
    )
    with TestClient(app_default):
        assert events_default == []
    assert events_default == []

    # 2. Explicit start_channels=True + start_scheduler=True: failing start isolated, exact stop order.
    events: list[str] = []
    tg_ok = _LifecycleSpyChannel("telegram", events)
    dc_ok = _LifecycleSpyChannel("discord", events)
    broken_extra = _LifecycleSpyChannel(
        "broken_extra",
        events,
        fail_start=RuntimeError("Startup boom"),
    )
    app = create_app(
        custom_settings=enabled_settings,
        db_engine=db_engine,
        start_scheduler=True,
        start_channels=True,
        channel_manager=ChannelManager([dc_ok, tg_ok, broken_extra], enabled_settings),
    )

    orig_dispose = db_engine.dispose

    def spy_dispose() -> None:
        events.append("dispose:db")
        orig_dispose()

    monkeypatch.setattr(db_engine, "dispose", spy_dispose)

    with TestClient(app):
        assert events == ["start:discord", "start:telegram"]
        orig_shutdown = app.state.scheduler.shutdown

        def spy_shutdown(*, wait: bool = True) -> None:
            events.append("stop:scheduler")
            orig_shutdown(wait=wait)

        monkeypatch.setattr(app.state.scheduler, "shutdown", spy_shutdown)

    # Regardless of registration order (dc_ok, tg_ok), shutdown order is scheduler->telegram->discord->db.
    assert events == [
        "start:discord",
        "start:telegram",
        "stop:scheduler",
        "stop:telegram",
        "stop:discord",
        "stop:broken_extra",
        "dispose:db",
    ]
