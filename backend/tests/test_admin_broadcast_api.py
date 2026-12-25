"""Tests for Slice 5 read-only preview, confirm gate, override audit, DEMO caps, and concurrent 409."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from app.broadcast import preview_broadcast
from app.channels import (
    Channel,
    ChannelHealth,
    ChannelManager,
    ChannelPermanentError,
    SendResult,
)
from app.core.config import Settings
from app.core.repositories import AuditLogRepository, BroadcastLogRepository
from app.core.security import create_access_token
from app.main import create_app
from app.models.audit_log import AuditLog
from app.models.broadcast_log import BroadcastLog
from app.models.game import Game
from tests.ai_fakes import make_game


class _RecordingChannel(Channel):
    def __init__(
        self,
        channel_name: str,
        *,
        enabled: bool = True,
        fail_message: str | None = None,
    ) -> None:
        self._name = channel_name
        self._enabled = enabled
        self._fail_message = fail_message
        self.sent_ids: list[int] = []

    @property
    def name(self) -> str:
        return self._name

    @property
    def enabled(self) -> bool:
        return self._enabled

    async def send_alert(self, game: Game) -> SendResult:
        if self._fail_message is not None:
            raise ChannelPermanentError(self._name, self._fail_message)
        self.sent_ids.append(game.id)
        return SendResult(channel_name=self._name, external_message_id=f"msg-{game.id}")

    async def healthcheck(self) -> ChannelHealth:
        return ChannelHealth(
            name=self._name,
            enabled=self._enabled,
            status="ok" if self._enabled else "disabled",
            connected=self._enabled,
            mode="bot" if self._enabled else "disabled",
        )


class _BlockingChannel(_RecordingChannel):
    def __init__(self, channel_name: str) -> None:
        super().__init__(channel_name, enabled=True)
        self.started = asyncio.Event()
        self.release = asyncio.Event()

    async def send_alert(self, game: Game) -> SendResult:
        self.started.set()
        await self.release.wait()
        return await super().send_alert(game)


def _seed_pending_games(
    session: Session,
    now: datetime,
    count: int,
    *,
    age_hours: int = 1,
) -> list[Game]:
    games: list[Game] = []
    for idx in range(count):
        g = make_game(
            session,
            id=700 + idx,
            title=f"Broadcast Game {idx} (Steam) Giveaway",
            normalized_title=f"broadcast game {idx}",
            store="steam",
            source_id=f"gp-70{idx}",
            claim_url=f"https://www.gamerpower.com/open/broadcast-game-{idx}",
            end_date=now + timedelta(days=5),
            first_seen=now - timedelta(hours=age_hours, minutes=idx),
        )
        games.append(g)
    session.commit()
    return games


def test_broadcast_auth_confirm_validation_and_demo_gates(
    test_settings: Settings,
    db_engine: Engine,
    db_session: Session,
) -> None:
    """Defaults to dry_run=true, requires confirm=true, blocks DEMO without live flag/channels."""
    now = datetime.now(UTC).replace(microsecond=0)
    _seed_pending_games(db_session, now, 3)

    demo_settings = test_settings.model_copy(
        update={"demo_mode": True, "demo_allow_live_send": False}
    )
    app = create_app(custom_settings=demo_settings, db_engine=db_engine)
    token = create_access_token("admin", demo_settings)
    headers = {"Authorization": f"Bearer {token}"}

    with TestClient(app) as client:
        assert client.post("/api/admin/broadcast", json={}).status_code == 401
        assert (
            client.post(
                "/api/admin/broadcast",
                json={"channel_names": ["whatsapp"]},
                headers=headers,
            ).status_code
            == 400
        )
        assert (
            client.post(
                "/api/admin/broadcast",
                json={"dry_run": True, "limit": 5},
                headers=headers,
            ).status_code
            == 400
        )
        assert (
            client.post(
                "/api/admin/broadcast",
                json={"dry_run": True, "override_flood_guard": True, "limit": 26},
                headers=headers,
            ).status_code
            == 422
        )

        # Empty body defaults safely to dry_run=true.
        preview = client.post("/api/admin/broadcast", json={}, headers=headers)
        assert preview.status_code == 200
        body = preview.json()
        assert body["dry_run"] is True
        assert body["demo_mode"] is True
        assert body["live_send_blocked"] is True
        assert body["total_games"] == 3
        assert body["limit"] == 3
        assert len(body["games_by_channel"]["telegram"]) == 3

        # dry_run=false without confirm=true -> 400.
        assert (
            client.post(
                "/api/admin/broadcast",
                json={"dry_run": False},
                headers=headers,
            ).status_code
            == 400
        )

        # confirm=true still blocked (409) in DEMO_MODE when DEMO_ALLOW_LIVE_SEND=false.
        blocked_send = client.post(
            "/api/admin/broadcast",
            json={"dry_run": False, "confirm": True},
            headers=headers,
        )
        assert blocked_send.status_code == 409

    # DEMO_ALLOW_LIVE_SEND=true with NO enabled channels still returns 409.
    demo_no_channels = test_settings.model_copy(
        update={"demo_mode": True, "demo_allow_live_send": True}
    )
    app_no_ch = create_app(custom_settings=demo_no_channels, db_engine=db_engine)
    with TestClient(app_no_ch) as client:
        resp = client.post(
            "/api/admin/broadcast",
            json={"dry_run": False, "confirm": True},
            headers={"Authorization": f"Bearer {create_access_token('admin', demo_no_channels)}"},
        )
        assert resp.status_code == 409

    db_session.expire_all()
    assert list(db_session.scalars(select(BroadcastLog)).all()) == []
    assert list(db_session.scalars(select(AuditLog)).all()) == []


def test_broadcast_live_demo_caps_at_three_games_even_with_override(
    test_settings: Settings,
    db_engine: Engine,
    db_session: Session,
) -> None:
    """DEMO_MODE + DEMO_ALLOW_LIVE_SEND=true + enabled channel caps at 3 games per call."""
    now = datetime.now(UTC).replace(microsecond=0)
    _seed_pending_games(db_session, now, 5)

    tg = _RecordingChannel("telegram", enabled=True)
    demo_live = test_settings.model_copy(
        update={
            "demo_mode": True,
            "demo_allow_live_send": True,
            "broadcast_send_delay_seconds": 0.0,
        }
    )
    app = create_app(
        custom_settings=demo_live,
        db_engine=db_engine,
        channel_manager=ChannelManager([tg], demo_live),
    )
    token = create_access_token("admin", demo_live)
    headers = {"Authorization": f"Bearer {token}"}

    with TestClient(app) as client:
        resp = client.post(
            "/api/admin/broadcast",
            json={
                "dry_run": False,
                "confirm": True,
                "override_flood_guard": True,
                "limit": 25,
            },
            headers=headers,
        )
        assert resp.status_code == 200
        body = resp.json()
        report = body["report"]
        assert report["actor"] == "admin:admin"
        assert report["games_considered"] == 3
        assert report["sent_count"] == 3
        assert len(tg.sent_ids) == 3
        assert body["channel_summaries"] == [
            {
                "channel_name": "telegram",
                "sent": 3,
                "failed": 0,
                "abandoned": 0,
                "deferred": 0,
                "skipped": 0,
            }
        ]

    db_session.expire_all()
    audits = AuditLogRepository.list_recent(db_session, limit=20)
    assert any(
        r.event_type == "admin.override_flood_guard" and r.actor == "admin:admin" for r in audits
    )


def test_preview_broadcast_is_read_only_with_abandoned_and_zero_gemini(
    test_settings: Settings,
    db_engine: Engine,
    db_session: Session,
) -> None:
    """preview_broadcast reads retry_abandoned candidates without writing or calling Gemini."""
    now = datetime.now(UTC).replace(microsecond=0)
    games = _seed_pending_games(db_session, now, 1, age_hours=2)
    BroadcastLogRepository.record_outcome(
        db_session,
        game_id=games[0].id,
        channel_name="telegram",
        status="abandoned",
        attempts_delta=5,
        error_message="Permanent error",
        now=now - timedelta(minutes=30),
    )
    db_session.commit()

    tg = _RecordingChannel("telegram", enabled=True)
    app = create_app(
        custom_settings=test_settings,
        db_engine=db_engine,
        channel_manager=ChannelManager([tg], test_settings),
    )

    class _ExplodingGemini:
        def __getattr__(self, name: str):
            raise AssertionError(f"Gemini must never be called during preview ({name})")

    app.state.dispatcher._gemini_client = _ExplodingGemini()

    result_default = preview_broadcast(
        app.state.dispatcher,
        session=db_session,
        settings=test_settings,
    )
    assert result_default.total_games == 0
    assert result_default.abandoned_retry_count == 0

    result_retry = preview_broadcast(
        app.state.dispatcher,
        session=db_session,
        retry_abandoned=True,
        settings=test_settings,
    )
    assert result_retry.total_games == 1
    assert result_retry.abandoned_retry_count == 1
    assert result_retry.games_by_channel == {"telegram": [games[0].id]}
    assert tg.sent_ids == []

    db_session.expire_all()
    row = BroadcastLogRepository.get_for_game_channel(
        db_session, game_id=games[0].id, channel_name="telegram"
    )
    assert row is not None and row.status == "abandoned"
    assert list(db_session.scalars(select(AuditLog)).all()) == []


def test_broadcast_override_cap_25_error_sanitization_and_idempotency(
    test_settings: Settings,
    db_engine: Engine,
    db_session: Session,
) -> None:
    """Normal override caps at 25, sanitizes errors, audits actor, and preserves terminal 'sent'."""
    now = datetime.now(UTC).replace(microsecond=0)
    _seed_pending_games(db_session, now, 28, age_hours=72)

    tg_token = "111222333:AAOverrideSecretTokenXYZ"
    settings = test_settings.model_copy(
        update={
            "telegram_bot_token": tg_token,
            "broadcast_max_age_hours": 48,
            "broadcast_max_per_sweep": 5,
            "broadcast_send_delay_seconds": 0.0,
        }
    )
    tg = _RecordingChannel("telegram", enabled=True)
    dc = _RecordingChannel(
        "discord",
        enabled=True,
        fail_message=f"Failed contacting https://api.telegram.org/bot{tg_token}/send",
    )
    app = create_app(
        custom_settings=settings,
        db_engine=db_engine,
        channel_manager=ChannelManager([tg, dc], settings),
    )
    token = create_access_token("admin", settings)
    headers = {"Authorization": f"Bearer {token}"}

    with TestClient(app) as client:
        dry_default = client.post("/api/admin/broadcast", json={}, headers=headers).json()
        assert dry_default["total_games"] == 0

        dry_override = client.post(
            "/api/admin/broadcast",
            json={"dry_run": True, "override_flood_guard": True},
            headers=headers,
        ).json()
        assert dry_override["total_games"] == 25
        assert dry_override["limit"] == 25
        assert list(db_session.scalars(select(AuditLog)).all()) == []
        db_session.rollback()

        live = client.post(
            "/api/admin/broadcast",
            json={"dry_run": False, "confirm": True, "override_flood_guard": True},
            headers=headers,
        )
        assert live.status_code == 200
        assert tg_token not in live.text
        body = live.json()
        assert body["report"]["games_considered"] == 25
        assert body["report"]["actor"] == "admin:admin"
        assert len(tg.sent_ids) == 25
        by_ch = {item["channel_name"]: item for item in body["channel_summaries"]}
        assert by_ch["telegram"]["sent"] == 25
        assert by_ch["discord"]["failed"] == 25

    db_session.expire_all()
    events = {(r.event_type, r.actor) for r in db_session.scalars(select(AuditLog)).all()}
    assert ("admin.override_flood_guard", "admin:admin") in events
    assert ("admin.broadcast_triggered", "admin:admin") in events


@pytest.mark.asyncio
async def test_concurrent_manual_broadcast_returns_409(
    test_settings: Settings,
    db_engine: Engine,
    db_session: Session,
) -> None:
    """A second live POST /api/admin/broadcast while the first holds the lock returns 409."""
    now = datetime.now(UTC).replace(microsecond=0)
    _seed_pending_games(db_session, now, 1)

    blocking = _BlockingChannel("telegram")
    settings = test_settings.model_copy(update={"broadcast_send_delay_seconds": 0.0})
    app = create_app(
        custom_settings=settings,
        db_engine=db_engine,
        channel_manager=ChannelManager([blocking], settings),
    )
    token = create_access_token("admin", settings)
    headers = {"Authorization": f"Bearer {token}"}

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        first_task = asyncio.create_task(
            client.post(
                "/api/admin/broadcast",
                json={"dry_run": False, "confirm": True},
                headers=headers,
            )
        )
        await asyncio.wait_for(blocking.started.wait(), timeout=5.0)

        second_resp = await client.post(
            "/api/admin/broadcast",
            json={"dry_run": False, "confirm": True},
            headers=headers,
        )
        assert second_resp.status_code == 409
        assert "already in progress" in second_resp.json()["detail"].lower()

        blocking.release.set()
        first_resp = await first_task
        assert first_resp.status_code == 200
        assert first_resp.json()["report"]["sent_count"] == 1
