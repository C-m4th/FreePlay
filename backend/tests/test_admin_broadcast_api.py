"""Tests for POST /api/admin/broadcast dry-run preview, flood-guard override, and DEMO 409 gate."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from app.channels import Channel, ChannelHealth, ChannelManager, SendResult
from app.core.config import Settings
from app.core.repositories import AuditLogRepository
from app.core.security import create_access_token
from app.main import create_app
from app.models.audit_log import AuditLog
from app.models.broadcast_log import BroadcastLog
from app.models.game import Game
from tests.ai_fakes import make_game


class _RecordingChannel(Channel):
    def __init__(self, channel_name: str, *, enabled: bool = True) -> None:
        self._name = channel_name
        self._enabled = enabled
        self.sent_ids: list[int] = []

    @property
    def name(self) -> str:
        return self._name

    @property
    def enabled(self) -> bool:
        return self._enabled

    async def send_alert(self, game: Game) -> SendResult:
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


def _seed_pending_games(session: Session, now: datetime, count: int, *, age_hours: int = 1) -> list[Game]:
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


def test_broadcast_auth_validation_and_offline_demo_409(
    test_settings: Settings,
    db_engine: Engine,
    db_session: Session,
) -> None:
    """Offline DEMO_MODE previews unsent rows with live_send_blocked=True and returns 409 on send."""
    now = datetime.now(UTC).replace(microsecond=0)
    _seed_pending_games(db_session, now, 3)

    demo_settings = test_settings.model_copy(
        update={"demo_mode": True, "demo_allow_live_send": False}
    )
    app = create_app(custom_settings=demo_settings, db_engine=db_engine)
    token = create_access_token("admin", demo_settings)
    headers = {"Authorization": f"Bearer {token}"}

    with TestClient(app) as client:
        assert client.post("/api/admin/broadcast", json={"dry_run": True}).status_code == 401
        assert (
            client.post(
                "/api/admin/broadcast",
                json={"dry_run": True, "channel_names": ["whatsapp"]},
                headers=headers,
            ).status_code
            == 400
        )

        preview = client.post(
            "/api/admin/broadcast",
            json={"dry_run": True},
            headers=headers,
        )
        assert preview.status_code == 200
        body = preview.json()
        assert body["dry_run"] is True
        assert body["demo_mode"] is True
        assert body["live_send_blocked"] is True
        assert body["total_games"] == 3
        assert body["limit"] == 3

        blocked_send = client.post(
            "/api/admin/broadcast",
            json={"dry_run": False},
            headers=headers,
        )
        assert blocked_send.status_code == 409

    db_session.expire_all()
    assert list(db_session.scalars(select(BroadcastLog)).all()) == []


def test_broadcast_live_demo_caps_at_three_games_even_with_override(
    test_settings: Settings,
    db_engine: Engine,
    db_session: Session,
) -> None:
    """DEMO_MODE + DEMO_ALLOW_LIVE_SEND=true enforces max 3 games per call."""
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
            json={"dry_run": False, "override_flood_guard": True},
            headers=headers,
        )
        assert resp.status_code == 200
        report = resp.json()["report"]
        assert report["games_considered"] == 3
        assert report["sent_count"] == 3
        assert len(tg.sent_ids) == 3

    db_session.expire_all()
    audit_events = [r.event_type for r in AuditLogRepository.list_recent(db_session, limit=20)]
    assert "broadcast.flood_guard_override" in audit_events


def test_broadcast_dry_run_side_effect_free_override_audit_and_idempotency(
    test_settings: Settings,
    db_engine: Engine,
    db_session: Session,
) -> None:
    """Dry-run writes nothing; flood guard blocks old rows until overridden; repeat sends 0."""
    now = datetime.now(UTC).replace(microsecond=0)
    _seed_pending_games(db_session, now, 2, age_hours=72)

    tg = _RecordingChannel("telegram", enabled=True)
    dc = _RecordingChannel("discord", enabled=True)
    settings = test_settings.model_copy(
        update={
            "broadcast_max_age_hours": 48,
            "broadcast_max_per_sweep": 5,
            "broadcast_send_delay_seconds": 0.0,
        }
    )
    app = create_app(
        custom_settings=settings,
        db_engine=db_engine,
        channel_manager=ChannelManager([tg, dc], settings),
    )
    token = create_access_token("admin", settings)
    headers = {"Authorization": f"Bearer {token}"}

    with TestClient(app) as client:
        # Default dry-run respects 48h flood guard -> 0 games.
        dry_default = client.post(
            "/api/admin/broadcast",
            json={"dry_run": True},
            headers=headers,
        ).json()
        assert dry_default["total_games"] == 0
        assert dry_default["live_send_blocked"] is False

        # Dry-run with override previews both 72h-old games with 0 sends & 0 DB writes.
        dry_override = client.post(
            "/api/admin/broadcast",
            json={"dry_run": True, "override_flood_guard": True},
            headers=headers,
        ).json()
        assert dry_override["total_games"] == 2
        assert dry_override["flood_guard_applied"] is False
        assert tg.sent_ids == [] and dc.sent_ids == []
        assert list(db_session.scalars(select(AuditLog)).all()) == []

        # Live send with override delivers to both channels and records override audit row.
        live = client.post(
            "/api/admin/broadcast",
            json={"dry_run": False, "override_flood_guard": True},
            headers=headers,
        )
        assert live.status_code == 200
        report = live.json()["report"]
        assert report["sent_count"] == 4
        assert len(tg.sent_ids) == 2 and len(dc.sent_ids) == 2

        # Second call sends 0 duplicates (terminal 'sent' preserved).
        repeat = client.post(
            "/api/admin/broadcast",
            json={"dry_run": False, "override_flood_guard": True},
            headers=headers,
        ).json()["report"]
        assert repeat["sent_count"] == 0
        assert len(tg.sent_ids) == 2 and len(dc.sent_ids) == 2

    db_session.expire_all()
    events = {r.event_type for r in db_session.scalars(select(AuditLog)).all()}
    assert "broadcast.flood_guard_override" in events
    assert "admin.broadcast_triggered" in events
