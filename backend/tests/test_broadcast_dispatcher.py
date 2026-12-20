"""Offline unit tests for BroadcastDispatcher, broadcast_now(), backoff, flood guards, and idempotency."""

import asyncio
from collections import deque
from datetime import UTC, datetime, timedelta
from typing import Any

from google.genai import errors as genai_errors
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session, sessionmaker

from app.ai.client import GeminiClient
from app.broadcast import BroadcastDispatcher, broadcast_now
from app.channels import (
    Channel,
    ChannelHealth,
    ChannelManager,
    ChannelPermanentError,
    ChannelRateLimitError,
    ChannelTransientError,
    SendResult,
)
from app.core.config import Settings
from app.core.db import create_session_factory
from app.core.logging import REDACTED_PLACEHOLDER
from app.core.repositories import BroadcastLogRepository
from app.models import AuditLog, BroadcastLog, Game, compute_url_hash
from tests.ai_fakes import VALID_SUMMARY_JSON, FakeSDK, hang, raise_, respond


class _ScriptedChannel(Channel):
    def __init__(
        self,
        channel_name: str,
        *,
        is_enabled: bool = True,
        behaviors: list[Any] | None = None,
        delay_seconds: float = 0.0,
    ) -> None:
        self._name = channel_name
        self._enabled = is_enabled
        self._behaviors: deque[Any] = deque(behaviors or [])
        self._delay_seconds = delay_seconds
        self.sent_game_ids: list[int] = []
        self.calls = 0

    @property
    def name(self) -> str:
        return self._name

    @property
    def enabled(self) -> bool:
        return self._enabled

    async def send_alert(self, game: Game) -> SendResult:
        self.calls += 1
        if self._delay_seconds > 0:
            await asyncio.sleep(self._delay_seconds)
        if self._behaviors:
            action = self._behaviors.popleft()
            if isinstance(action, Exception):
                raise action
        self.sent_game_ids.append(game.id)
        return SendResult(
            channel_name=self._name,
            external_message_id=f"{self._name}-{game.id}-{self.calls}",
            mode="bot",
        )

    async def healthcheck(self) -> ChannelHealth:
        return ChannelHealth(
            name=self._name,
            enabled=self._enabled,
            status="ok" if self._enabled else "disabled",
            connected=self._enabled,
            mode="bot" if self._enabled else "disabled",
        )


def _insert_game(
    session_factory: sessionmaker[Session],
    *,
    title: str,
    first_seen: datetime,
    end_date: datetime | None = None,
    status: str = "active",
    store: str = "epic",
) -> int:
    url = f"https://www.gamerpower.com/open/{title.lower().replace(' ', '-')}"
    with session_factory() as session:
        game = Game(
            title=title,
            normalized_title=title.lower(),
            store=store,
            source="gamerpower",
            source_id=title.lower().replace(" ", "-"),
            source_attribution="GamerPower (https://www.gamerpower.com)",
            claim_url=url,
            claim_url_hash=compute_url_hash(url),
            description_raw="Sample giveaway description.",
            first_seen=first_seen,
            updated_at=first_seen,
            end_date=end_date,
            status=status,
        )
        session.add(game)
        session.commit()
        return game.id


async def test_channel_fault_isolation_and_restart_idempotency(
    test_settings: Settings,
    db_engine: Engine,
) -> None:
    """One failing channel never blocks another, and restarts never duplicate 'sent' rows."""
    now = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
    settings = test_settings.model_copy(
        update={
            "broadcast_max_retries": 2,
            "broadcast_max_total_attempts": 5,
            "broadcast_send_delay_seconds": 0.0,
        }
    )
    session_factory = create_session_factory(db_engine)
    game_id = _insert_game(
        session_factory,
        title="Isolated Space Game",
        first_seen=now - timedelta(hours=1),
        end_date=now + timedelta(days=2),
    )

    sleeps: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    tg_fail = _ScriptedChannel(
        "telegram",
        behaviors=[
            ChannelTransientError("telegram", "Network blip 1"),
            ChannelTransientError("telegram", "Network blip 2"),
        ],
    )
    dc_ok = _ScriptedChannel("discord")
    disabled_extra = _ScriptedChannel("whatsapp", is_enabled=False)

    manager1 = ChannelManager([tg_fail, dc_ok, disabled_extra], settings)
    dispatcher1 = BroadcastDispatcher(
        manager1,
        session_factory,
        settings,
        sleep=fake_sleep,
        rng=lambda: 0.5,
        clock=lambda: now,
    )
    report1 = await dispatcher1.dispatch_pending()
    assert report1.enabled_channels == ["telegram", "discord"]
    assert report1.sent_count == 1
    assert report1.failed_count == 1
    assert dc_ok.sent_game_ids == [game_id]
    assert tg_fail.sent_game_ids == []
    assert disabled_extra.calls == 0

    with session_factory() as session:
        tg_row = BroadcastLogRepository.get_for_game_channel(
            session, game_id=game_id, channel_name="telegram"
        )
        dc_row = BroadcastLogRepository.get_for_game_channel(
            session, game_id=game_id, channel_name="discord"
        )
        assert tg_row is not None and tg_row.status == "failed" and tg_row.attempts == 2
        assert dc_row is not None and dc_row.status == "sent" and dc_row.attempts == 1
        audits = list(session.scalars(select(AuditLog)).all())
        assert len(audits) == 3  # 2 telegram failed attempts + 1 discord sent

    # Simulate process restart with fresh channel instances + fresh BroadcastDispatcher.
    tg_recover = _ScriptedChannel("telegram")
    dc_restart = _ScriptedChannel("discord")
    manager2 = ChannelManager([tg_recover, dc_restart], settings)
    dispatcher2 = BroadcastDispatcher(
        manager2,
        session_factory,
        settings,
        sleep=fake_sleep,
        rng=lambda: 0.5,
        clock=lambda: now + timedelta(minutes=5),
    )
    report2 = await dispatcher2.dispatch_pending()
    assert report2.sent_count == 1
    assert report2.skipped_count == 1
    assert tg_recover.sent_game_ids == [game_id]
    assert dc_restart.calls == 0  # 'sent' is never re-sent across restarts

    # Third run does nothing at all.
    report3 = await dispatcher2.dispatch_pending()
    assert report3.games_considered == 0
    assert dc_restart.calls == 0


async def test_retry_after_honored_and_capped_deferral_does_not_count_attempts(
    test_settings: Settings,
    db_engine: Engine,
) -> None:
    """Short Retry-After sleeps and retries; >cap deferral skips sleep and adds 0 attempts."""
    now = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
    settings = test_settings.model_copy(
        update={
            "broadcast_max_retries": 3,
            "broadcast_max_total_attempts": 5,
            "broadcast_retry_max_seconds": 15.0,
            "broadcast_send_delay_seconds": 0.0,
        }
    )
    session_factory = create_session_factory(db_engine)
    g_short = _insert_game(
        session_factory,
        title="Short Retry Game",
        first_seen=now - timedelta(hours=2),
    )
    g_defer = _insert_game(
        session_factory,
        title="Deferred Game",
        first_seen=now - timedelta(hours=1),
    )

    sleeps: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    # 1. Short retry_after (<=15s) sleeps exact retry_after and succeeds on 2nd attempt.
    tg_short = _ScriptedChannel(
        "telegram",
        behaviors=[ChannelRateLimitError("telegram", "Flood wait", retry_after=9.0)],
    )
    dispatcher = BroadcastDispatcher(
        ChannelManager([tg_short], settings),
        session_factory,
        settings,
        sleep=fake_sleep,
        clock=lambda: now,
    )
    res_short = await broadcast_now(dispatcher, game_ids=[g_short])
    assert res_short.sent_count == 1
    assert sleeps == [9.0]

    # 2. Long retry_after (>15s) defers immediately with 0 sleep and 0 counted attempts.
    sleeps.clear()
    tg_defer = _ScriptedChannel(
        "telegram",
        behaviors=[
            ChannelRateLimitError("telegram", "Wait 120s", retry_after=120.0),
            ChannelRateLimitError("telegram", "Wait 180s", retry_after=180.0),
        ],
    )
    defer_dispatcher = BroadcastDispatcher(
        ChannelManager([tg_defer], settings),
        session_factory,
        settings,
        sleep=fake_sleep,
        clock=lambda: now,
    )
    r1 = await broadcast_now(defer_dispatcher, game_ids=[g_defer])
    r2 = await broadcast_now(defer_dispatcher, game_ids=[g_defer])
    assert r1.deferred_count == 1
    assert r2.deferred_count == 1
    assert sleeps == []

    with session_factory() as session:
        row = BroadcastLogRepository.get_for_game_channel(
            session, game_id=g_defer, channel_name="telegram"
        )
        assert row is not None
        assert row.status == "failed"
        assert row.attempts == 0
        defer_audits = list(
            session.scalars(
                select(AuditLog).where(AuditLog.event_type == "broadcast.deferred")
            ).all()
        )
        assert len(defer_audits) == 2
        assert all(a.details and a.details["counted_attempt"] is False for a in defer_audits)

    # Even with 4 prior real attempts, a deferral must NOT push attempts to 5 or abandon!
    with session_factory() as session:
        BroadcastLogRepository.record_outcome(
            session,
            game_id=g_defer,
            channel_name="telegram",
            status="failed",
            attempts_delta=4,
            error_message="4 real attempts",
            now=now,
        )
        session.commit()

    tg_defer._behaviors.append(ChannelRateLimitError("telegram", "Wait 90s", retry_after=90.0))
    r3 = await broadcast_now(defer_dispatcher, game_ids=[g_defer])
    assert r3.deferred_count == 1
    assert r3.abandoned_count == 0
    with session_factory() as session:
        row = BroadcastLogRepository.get_for_game_channel(
            session, game_id=g_defer, channel_name="telegram"
        )
        assert row is not None
        assert row.status == "failed"
        assert row.attempts == 4


async def test_backoff_jitter_permanent_abandonment_and_retry_abandoned(
    test_settings: Settings,
    db_engine: Engine,
) -> None:
    """Verify bounded exponential backoff, permanent 1/sweep abandonment, and retry_abandoned."""
    now = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
    settings = test_settings.model_copy(
        update={
            "broadcast_max_retries": 3,
            "broadcast_max_total_attempts": 5,
            "broadcast_retry_base_seconds": 2.0,
            "broadcast_retry_max_seconds": 10.0,
            "broadcast_send_delay_seconds": 0.0,
        }
    )
    session_factory = create_session_factory(db_engine)
    game_id = _insert_game(
        session_factory,
        title="Backoff And Abandon Game",
        first_seen=now - timedelta(hours=1),
    )

    sleeps: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    # 3 transient errors -> backoff delays with rng=1.0 -> jitter=1.0 -> [2.0, 4.0]
    tg_trans = _ScriptedChannel(
        "telegram",
        behaviors=[
            ChannelTransientError("telegram", "err 1"),
            ChannelTransientError("telegram", "err 2"),
            ChannelTransientError("telegram", "err 3"),
        ],
    )
    dc_perm = _ScriptedChannel(
        "discord",
        behaviors=[ChannelPermanentError("discord", "Missing Permissions")] * 6,
    )
    dispatcher = BroadcastDispatcher(
        ChannelManager([tg_trans, dc_perm], settings),
        session_factory,
        settings,
        sleep=fake_sleep,
        rng=lambda: 1.0,
        clock=lambda: now,
    )

    # Sweep 1: telegram gets 3 attempts (sleeps 2.0, 4.0); discord permanent stops after 1 attempt!
    rep1 = await dispatcher.dispatch_pending()
    assert rep1.failed_count == 2
    assert sleeps == [2.0, 4.0]
    assert tg_trans.calls == 3
    assert dc_perm.calls == 1

    # Sweep 2: telegram succeeds on 4th lifetime attempt; discord gets 2nd permanent failure.
    rep2 = await dispatcher.dispatch_pending()
    assert any(o.channel_name == "telegram" and o.status == "sent" for o in rep2.outcomes)
    assert dc_perm.calls == 2

    # Sweeps 3, 4, 5: telegram skipped as sent; discord reaches 5 total attempts -> abandoned.
    for _ in range(3):
        rep_next = await dispatcher.dispatch_pending()
    assert dc_perm.calls == 5
    assert rep_next.abandoned_count == 1

    with session_factory() as session:
        dc_row = BroadcastLogRepository.get_for_game_channel(
            session, game_id=game_id, channel_name="discord"
        )
        tg_row = BroadcastLogRepository.get_for_game_channel(
            session, game_id=game_id, channel_name="telegram"
        )
        assert dc_row is not None and dc_row.status == "abandoned" and dc_row.attempts == 5
        assert tg_row is not None and tg_row.status == "sent" and tg_row.attempts == 4

    # Normal broadcast_now (retry_abandoned=False) leaves abandoned row alone.
    dc_recovered = _ScriptedChannel("discord")
    tg_spy = _ScriptedChannel("telegram")
    dispatcher_rec = BroadcastDispatcher(
        ChannelManager([tg_spy, dc_recovered], settings),
        session_factory,
        settings,
        sleep=fake_sleep,
        clock=lambda: now + timedelta(minutes=10),
    )
    no_retry_rep = await broadcast_now(dispatcher_rec, game_ids=[game_id], actor="admin_ui")
    assert no_retry_rep.games_considered == 0
    assert dc_recovered.calls == 0
    assert tg_spy.calls == 0

    # With retry_abandoned=True: discord resets & sends, audit row created, telegram 'sent' NEVER re-sent!
    retry_rep = await broadcast_now(
        dispatcher_rec,
        game_ids=[game_id],
        retry_abandoned=True,
        actor="admin:alice",
    )
    assert retry_rep.retried_abandoned_count == 1
    assert retry_rep.sent_count == 1
    assert retry_rep.skipped_count == 1
    assert dc_recovered.sent_game_ids == [game_id]
    assert tg_spy.calls == 0

    with session_factory() as session:
        dc_row_after = BroadcastLogRepository.get_for_game_channel(
            session, game_id=game_id, channel_name="discord"
        )
        assert dc_row_after is not None
        assert dc_row_after.status == "sent"
        assert dc_row_after.attempts == 1
        retry_audit = session.scalars(
            select(AuditLog).where(AuditLog.event_type == "broadcast.retry_abandoned")
        ).one()
        assert retry_audit.actor == "admin:alice"
        assert retry_audit.details is not None
        assert retry_audit.details["reset_count"] == 1


async def test_expired_skipped_flood_guard_cap_pacing_and_lock(
    test_settings: Settings,
    db_engine: Engine,
) -> None:
    """Expired/inactive games are skipped, scheduled cap/age/pacing apply, and lock serializes."""
    now = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
    settings = test_settings.model_copy(
        update={
            "broadcast_max_age_hours": 48,
            "broadcast_max_per_sweep": 2,
            "broadcast_send_delay_seconds": 3.0,
        }
    )
    session_factory = create_session_factory(db_engine)

    old_id = _insert_game(
        session_factory,
        title="Old Backlog Game",
        first_seen=now - timedelta(hours=72),
    )
    expired_date_id = _insert_game(
        session_factory,
        title="Expired End Date",
        first_seen=now - timedelta(hours=2),
        end_date=now - timedelta(minutes=1),
    )
    inactive_id = _insert_game(
        session_factory,
        title="Inactive Status",
        first_seen=now - timedelta(hours=2),
        status="expired",
    )
    g1 = _insert_game(
        session_factory,
        title="Fresh First",
        first_seen=now - timedelta(hours=5),
    )
    g2 = _insert_game(
        session_factory,
        title="Fresh Second",
        first_seen=now - timedelta(hours=4),
    )
    g3 = _insert_game(
        session_factory,
        title="Fresh Third",
        first_seen=now - timedelta(hours=3),
    )

    sleeps: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    tg = _ScriptedChannel("telegram")
    dispatcher = BroadcastDispatcher(
        ChannelManager([tg], settings),
        session_factory,
        settings,
        sleep=fake_sleep,
        clock=lambda: now,
    )

    # Scheduled sweep: skips old/expired/inactive, caps to 2 oldest-first, sleeps 3s once between g1 & g2.
    rep = await dispatcher.dispatch_pending()
    assert rep.sent_count == 2
    assert tg.sent_game_ids == [g1, g2]
    assert sleeps == [3.0]

    # Explicit broadcast_now targeting expired/inactive games still refuses to send them.
    exp_rep = await broadcast_now(
        dispatcher,
        game_ids=[expired_date_id, inactive_id],
        pacing_seconds=0.0,
    )
    assert exp_rep.sent_count == 0
    assert tg.sent_game_ids == [g1, g2]

    # broadcast_now can override max_age_hours=None and limit=None to flush old + g3.
    sleeps.clear()
    override_rep = await broadcast_now(
        dispatcher,
        max_age_hours=None,
        limit=None,
        pacing_seconds=1.5,
    )
    assert override_rep.sent_count == 2
    assert tg.sent_game_ids == [g1, g2, old_id, g3]
    assert sleeps == [1.5]

    # Concurrency guard: overlapping broadcast_now calls serialize via asyncio.Lock with 0 duplicates.
    g4 = _insert_game(
        session_factory,
        title="Concurrent Lock Game",
        first_seen=now - timedelta(minutes=10),
    )
    tg_slow = _ScriptedChannel("telegram", delay_seconds=0.02)
    concurrent_dispatcher = BroadcastDispatcher(
        ChannelManager([tg_slow], settings),
        session_factory,
        settings,
        sleep=fake_sleep,
        clock=lambda: now,
    )
    res_a, res_b = await asyncio.gather(
        broadcast_now(concurrent_dispatcher, game_ids=[g4], pacing_seconds=0.0),
        broadcast_now(concurrent_dispatcher, game_ids=[g4], pacing_seconds=0.0),
    )
    assert res_a.sent_count + res_b.sent_count == 1
    assert tg_slow.calls == 1


async def test_dispatcher_redacts_secrets_in_broadcast_and_audit_logs(
    test_settings: Settings,
    db_engine: Engine,
) -> None:
    """Tokens and webhook URLs are scrubbed before persisting BroadcastLog and AuditLog."""
    tg_token = "123456789:AAFakeBroadcastSecretToken999"
    wh_url = "https://discord.com/api/webhooks/111222/SecretWebhookPartXYZ"
    settings = test_settings.model_copy(
        update={
            "telegram_bot_token": tg_token,
            "discord_webhook_url": wh_url,
            "broadcast_max_retries": 1,
            "broadcast_send_delay_seconds": 0.0,
        }
    )
    session_factory = create_session_factory(db_engine)
    now = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
    game_id = _insert_game(
        session_factory,
        title="Secret Leak Test",
        first_seen=now - timedelta(minutes=30),
    )

    tg = _ScriptedChannel(
        "telegram",
        behaviors=[RuntimeError(f"POST https://api.telegram.org/bot{tg_token}/sendMessage failed")],
    )
    dc = _ScriptedChannel(
        "discord",
        behaviors=[RuntimeError(f"Webhook failure at {wh_url}")],
    )
    dispatcher = BroadcastDispatcher(
        ChannelManager([tg, dc], settings),
        session_factory,
        settings,
        clock=lambda: now,
    )
    rep = await dispatcher.dispatch_pending()
    assert rep.failed_count == 2

    with session_factory() as session:
        logs = list(session.scalars(select(BroadcastLog)).all())
        assert len(logs) == 2
        for row in logs:
            assert row.error_message is not None
            assert tg_token not in row.error_message
            assert "SecretWebhookPartXYZ" not in row.error_message
            assert REDACTED_PLACEHOLDER in row.error_message

        audits = list(session.scalars(select(AuditLog)).all())
        assert len(audits) == 2
        for audit in audits:
            assert tg_token not in str(audit.details)
            assert "SecretWebhookPartXYZ" not in str(audit.details)
            assert REDACTED_PLACEHOLDER in str(audit.details)
            assert audit.details is not None
            assert audit.details["game_id"] == game_id


class _CapturingChannel(Channel):
    def __init__(self, channel_name: str = "telegram") -> None:
        self._name = channel_name
        self.sent_games: list[Game] = []

    @property
    def name(self) -> str:
        return self._name

    @property
    def enabled(self) -> bool:
        return True

    async def send_alert(self, game: Game) -> SendResult:
        self.sent_games.append(game)
        return SendResult(channel_name=self._name, external_message_id=f"msg-{game.id}")

    async def healthcheck(self) -> ChannelHealth:
        return ChannelHealth(
            name=self._name,
            enabled=True,
            status="ok",
            connected=True,
            mode="bot",
        )


async def test_pre_send_enrichment_targets_sweep_games_only_and_skips_enriched(
    ai_settings: Settings,
    db_engine: Engine,
) -> None:
    """Enrichment runs only on target sweep games lacking non-fallback AI summaries."""
    now = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
    settings = ai_settings.model_copy(
        update={
            "enable_telegram": True,
            "broadcast_max_age_hours": 48,
            "broadcast_max_per_sweep": 5,
            "broadcast_send_delay_seconds": 0.0,
            "broadcast_enrich_timeout_seconds": 5.0,
        }
    )
    session_factory = create_session_factory(db_engine)

    # Backlog game outside 48h window without summary must NOT steal enrichment budget.
    backlog_id = _insert_game(
        session_factory,
        title="Old Backlog Unenriched",
        first_seen=now - timedelta(hours=96),
    )
    # Target 1: fresh game lacking summary -> should be enriched before send.
    fresh_pending_id = _insert_game(
        session_factory,
        title="Fresh Pending Game",
        first_seen=now - timedelta(hours=2),
    )
    # Target 2: fresh game ALREADY enriched -> 0 Gemini calls.
    fresh_done_id = _insert_game(
        session_factory,
        title="Fresh Already Enriched",
        first_seen=now - timedelta(hours=1),
    )
    with session_factory() as session:
        done_row = session.get(Game, fresh_done_id)
        assert done_row is not None
        done_row.ai_summary = "Pre-existing AI summary for this fresh giveaway."
        done_row.ai_is_fallback = False
        session.commit()

    sdk = FakeSDK(respond(VALID_SUMMARY_JSON))
    gemini = GeminiClient(settings, sdk_client=sdk)
    tg = _CapturingChannel("telegram")
    dispatcher = BroadcastDispatcher(
        ChannelManager([tg], settings),
        session_factory,
        settings,
        gemini_client=gemini,
        clock=lambda: now,
    )

    rep = await dispatcher.dispatch_pending()
    assert rep.games_considered == 2
    assert rep.enriched_count == 1
    assert rep.sent_count == 2
    assert len(sdk.calls) == 1  # Only fresh_pending_id called Gemini!

    sent_by_id = {g.id: g for g in tg.sent_games}
    assert sent_by_id[fresh_pending_id].ai_summary is not None
    assert sent_by_id[fresh_pending_id].ai_is_fallback is False
    assert (
        sent_by_id[fresh_done_id].ai_summary
        == "Pre-existing AI summary for this fresh giveaway."
    )

    with session_factory() as session:
        backlog = session.get(Game, backlog_id)
        assert backlog is not None
        assert backlog.ai_summary is None


async def test_pre_send_enrichment_timeout_failure_and_cooldown_fallback(
    ai_settings: Settings,
    db_engine: Engine,
) -> None:
    """Enrichment timeout, error, and active cooldown skip waiting and fall back cleanly."""
    now = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
    settings = ai_settings.model_copy(
        update={
            "enable_telegram": True,
            "gemini_timeout_seconds": 5.0,
            "broadcast_enrich_timeout_seconds": 0.05,
            "broadcast_send_delay_seconds": 0.0,
        }
    )
    session_factory = create_session_factory(db_engine)
    g_timeout = _insert_game(
        session_factory,
        title="Timeout Enrichment Game",
        first_seen=now - timedelta(hours=3),
    )
    g_cooldown = _insert_game(
        session_factory,
        title="Cooldown Skipped Game",
        first_seen=now - timedelta(hours=2),
    )

    # 1. Timeout on enrichment -> falls back to template and still broadcasts.
    tg = _CapturingChannel("telegram")
    timeout_dispatcher = BroadcastDispatcher(
        ChannelManager([tg], settings),
        session_factory,
        settings,
        gemini_client=GeminiClient(settings, sdk_client=FakeSDK(hang())),
        clock=lambda: now,
    )
    rep_timeout = await broadcast_now(timeout_dispatcher, game_ids=[g_timeout])
    assert rep_timeout.sent_count == 1
    assert rep_timeout.enriched_count == 0
    assert rep_timeout.enrichment_error == "enrichment_timeout"
    assert tg.sent_games[-1].id == g_timeout

    # 2. Active 429 cooldown skips enrichment immediately (0 SDK calls, 0 wait).
    err_429 = genai_errors.ClientError(
        429,
        {"error": {"code": 429, "status": "RESOURCE_EXHAUSTED", "message": "RPM exceeded"}},
    )
    cd_sdk = FakeSDK(raise_(err_429))
    cd_client = GeminiClient(settings, sdk_client=cd_sdk, clock=lambda: 1000.0)
    # Trigger cooldown once directly.
    await broadcast_now(
        BroadcastDispatcher(
            ChannelManager([_CapturingChannel("telegram")], settings),
            session_factory,
            settings,
            gemini_client=cd_client,
            clock=lambda: now,
        ),
        game_ids=[
            _insert_game(
                session_factory,
                title="Trigger Cooldown Game",
                first_seen=now - timedelta(hours=4),
            )
        ],
    )
    calls_before = len(cd_sdk.calls)
    assert cd_client.is_in_cooldown is True

    rep_cd = await broadcast_now(
        BroadcastDispatcher(
            ChannelManager([tg], settings),
            session_factory,
            settings,
            gemini_client=cd_client,
            clock=lambda: now,
        ),
        game_ids=[g_cooldown],
    )
    assert rep_cd.sent_count == 1
    assert rep_cd.enriched_count == 0
    assert len(cd_sdk.calls) == calls_before  # 0 extra Gemini calls during cooldown!


async def test_pre_send_enrichment_timeout_applies_per_game_not_per_sweep(
    ai_settings: Settings,
    db_engine: Engine,
) -> None:
    """5-game sweep enriches all 5/5 even when cumulative time exceeds single-game timeout."""
    now = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
    settings = ai_settings.model_copy(
        update={
            "enable_telegram": True,
            "gemini_timeout_seconds": 5.0,
            "broadcast_enrich_timeout_seconds": 0.12,
            "broadcast_max_per_sweep": 5,
            "broadcast_send_delay_seconds": 0.0,
        }
    )
    session_factory = create_session_factory(db_engine)
    game_ids = [
        _insert_game(
            session_factory,
            title=f"Sweep Per-Game {idx}",
            first_seen=now - timedelta(hours=6 - idx),
        )
        for idx in range(1, 6)
    ]

    async def _slow_ok(*_args, **_kwargs):
        await asyncio.sleep(0.05)
        return respond(VALID_SUMMARY_JSON)(*_args, **_kwargs)

    # Cumulative ~0.25s exceeds broadcast_enrich_timeout_seconds=0.12s, yet each call finishes <0.12s.
    sdk = FakeSDK(_slow_ok)
    tg = _CapturingChannel("telegram")
    dispatcher = BroadcastDispatcher(
        ChannelManager([tg], settings),
        session_factory,
        settings,
        gemini_client=GeminiClient(settings, sdk_client=sdk),
        clock=lambda: now,
    )

    rep = await dispatcher.dispatch_pending()
    assert rep.games_considered == 5
    assert rep.enriched_count == 5
    assert rep.sent_count == 5
    assert rep.enrichment_error is None
    assert len(sdk.calls) == 5
    assert [g.id for g in tg.sent_games] == game_ids
    assert all(g.ai_is_fallback is False and g.ai_summary for g in tg.sent_games)

    # Middle game hanging times out cleanly while the 1st and 3rd still get AI summaries.
    hang_ids = [
        _insert_game(
            session_factory,
            title=f"Partial Hang {idx}",
            first_seen=now - timedelta(minutes=30 - idx * 5),
        )
        for idx in range(1, 4)
    ]
    call_num = 0

    async def _hang_second(*args, **kwargs):
        nonlocal call_num
        call_num += 1
        if call_num == 2:
            await asyncio.sleep(1.0)
        return respond(VALID_SUMMARY_JSON)(*args, **kwargs)

    tg2 = _CapturingChannel("telegram")
    partial_disp = BroadcastDispatcher(
        ChannelManager([tg2], settings),
        session_factory,
        settings,
        gemini_client=GeminiClient(settings, sdk_client=FakeSDK(_hang_second)),
        clock=lambda: now,
    )
    rep_partial = await broadcast_now(partial_disp, game_ids=hang_ids)
    assert rep_partial.enriched_count == 2
    assert rep_partial.sent_count == 3
    assert rep_partial.enrichment_error == "enrichment_timeout"
    by_id = {g.id: g for g in tg2.sent_games}
    assert by_id[hang_ids[0]].ai_is_fallback is False and by_id[hang_ids[0]].ai_summary is not None
    assert by_id[hang_ids[1]].ai_summary is None  # Timed out -> rolled back -> template rendered
    assert by_id[hang_ids[2]].ai_is_fallback is False and by_id[hang_ids[2]].ai_summary is not None

    # RPM limit & summary reserve still apply per sweep: 2 enriched, 3rd falls back cleanly.
    rpm_settings = settings.model_copy(
        update={
            "broadcast_enrich_timeout_seconds": 5.0,
            "gemini_max_rpm": 2,
            "gemini_summary_reserved_rpm": 2,
        }
    )
    rpm_ids = [
        _insert_game(
            session_factory,
            title=f"RPM Limited {idx}",
            first_seen=now - timedelta(minutes=10 - idx),
        )
        for idx in range(1, 4)
    ]
    rpm_sdk = FakeSDK(respond(VALID_SUMMARY_JSON))
    tg3 = _CapturingChannel("telegram")
    rpm_disp = BroadcastDispatcher(
        ChannelManager([tg3], rpm_settings),
        session_factory,
        rpm_settings,
        gemini_client=GeminiClient(rpm_settings, sdk_client=rpm_sdk),
        clock=lambda: now,
    )
    rep_rpm = await broadcast_now(rpm_disp, game_ids=rpm_ids)
    assert rep_rpm.enriched_count == 2
    assert rep_rpm.sent_count == 3
    assert len(rpm_sdk.calls) == 2
    assert rep_rpm.enrichment_error is not None and "client_rpm_limit" in rep_rpm.enrichment_error
    assert [g.ai_is_fallback for g in tg3.sent_games] == [False, False, True]
