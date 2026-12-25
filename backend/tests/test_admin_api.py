"""Tests for Slice 4 admin login, rate limit, summary, broadcast history, and activity filters."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.repositories import AuditLogRepository, BroadcastLogRepository
from app.core.security import create_access_token
from app.main import create_app
from tests.ai_fakes import make_game
from tests.conftest import TEST_ADMIN_PASSWORD


def test_admin_login_flow_validation_and_rate_limit(
    test_settings: Settings,
    db_engine: Engine,
) -> None:
    """POST /api/admin/login validates Argon2id, returns 503 if unset, and limits to 5/min."""
    unconfigured = test_settings.model_copy(update={"admin_password_hash": ""})
    app_unset = create_app(custom_settings=unconfigured, db_engine=db_engine)
    with TestClient(app_unset) as client:
        resp = client.post(
            "/api/admin/login",
            json={"username": "admin", "password": TEST_ADMIN_PASSWORD},
        )
        assert resp.status_code == 503

    app = create_app(custom_settings=test_settings, db_engine=db_engine)
    with TestClient(app) as client:
        ok = client.post(
            "/api/admin/login",
            json={"username": "admin", "password": TEST_ADMIN_PASSWORD},
        )
        assert ok.status_code == 200
        body = ok.json()
        assert body["token_type"] == "bearer"
        assert body["expires_in_minutes"] == test_settings.jwt_expire_minutes
        assert body["access_token"]

        # 4 more bad attempts hit the 5/min ceiling; the 6th returns 429 + Retry-After.
        for _ in range(4):
            bad = client.post(
                "/api/admin/login",
                json={"username": "admin", "password": "wrong-password"},
            )
            assert bad.status_code == 401
            assert "wrong-password" not in bad.text

        limited = client.post(
            "/api/admin/login",
            json={"username": "admin", "password": TEST_ADMIN_PASSWORD},
        )
        assert limited.status_code == 429
        assert limited.headers["Retry-After"] == "60"


def test_admin_summary_and_broadcasts_auth_privacy_and_filters(
    test_settings: Settings,
    db_engine: Engine,
    db_session: Session,
) -> None:
    """Protected admin routes require JWT, never leak secrets/config, and filter broadcast logs."""
    secret_settings = test_settings.model_copy(
        update={
            "gemini_api_key": "secret-gemini-token-value-123",
            "telegram_bot_token": "999888777:AAAdminSummarySecretToken",
            "discord_webhook_url": "https://discord.com/api/webhooks/12345/secretwebhook",
        }
    )
    now = datetime.now(UTC).replace(microsecond=0)
    g1 = make_game(
        db_session,
        id=601,
        title="Orbit Drift (Steam) Giveaway",
        normalized_title="orbit drift",
        store="steam",
        source_id="gp-601",
        claim_url="https://www.gamerpower.com/open/orbit-drift-601",
        end_date=now + timedelta(days=3),
        first_seen=now - timedelta(hours=1),
    )
    g2 = make_game(
        db_session,
        id=602,
        title="Meadow Keep (Epic Games) Giveaway",
        normalized_title="meadow keep",
        store="epic",
        source_id="gp-602",
        claim_url="https://www.gamerpower.com/open/meadow-keep-602",
        end_date=now + timedelta(days=4),
        first_seen=now - timedelta(hours=2),
    )
    BroadcastLogRepository.record_outcome(
        db_session,
        game_id=g1.id,
        channel_name="telegram",
        status="sent",
        attempts_delta=1,
        now=now - timedelta(minutes=10),
    )
    BroadcastLogRepository.record_outcome(
        db_session,
        game_id=g2.id,
        channel_name="discord",
        status="failed",
        attempts_delta=2,
        error_message="Webhook error https://discord.com/api/webhooks/12345/secretwebhook",
        now=now - timedelta(minutes=5),
    )
    db_session.commit()

    app = create_app(custom_settings=secret_settings, db_engine=db_engine)
    token = create_access_token("admin", secret_settings)
    expired = create_access_token("admin", secret_settings, expires_delta=timedelta(minutes=-5))

    with TestClient(app) as client:
        for path in ("/api/admin/summary", "/api/admin/broadcasts"):
            assert client.get(path).status_code == 401
            assert (
                client.get(path, headers={"Authorization": f"Bearer {expired}"}).status_code == 401
            )

        summary_resp = client.get(
            "/api/admin/summary",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert summary_resp.status_code == 200
        summary = summary_resp.json()
        assert summary["database_ok"] is True
        assert summary["active_games_count"] == 2
        assert "database_url" not in summary
        assert "jwt_secret_key" not in summary
        assert "secret-gemini-token-value-123" not in summary_resp.text
        assert "AAAdminSummarySecretToken" not in summary_resp.text
        assert "secretwebhook" not in summary_resp.text

        all_logs = client.get(
            "/api/admin/broadcasts",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert all_logs.status_code == 200
        body = all_logs.json()
        assert body["total"] == 2
        assert body["items"][0]["game_title"] == g2.title
        assert body["items"][0]["store_display"] == "Epic Games Store"
        assert "secretwebhook" not in all_logs.text

        dc_failed = client.get(
            "/api/admin/broadcasts",
            params={"channel": "discord", "status": "failed"},
            headers={"Authorization": f"Bearer {token}"},
        ).json()
        assert dc_failed["total"] == 1
        assert dc_failed["items"][0]["game_id"] == g2.id


def test_list_admin_activity_excludes_internal_noise(db_session: Session) -> None:
    """AuditLogRepository.list_admin_activity hides reconcile, dedup, cleanup, and skip rows."""
    for ev in (
        "reconcile.source_snapshot",
        "dedup.duplicate_merged",
        "cleanup.non_game_expired",
        "ingest.skipped_unconfirmed_rss",
        "admin.login_success",
        "broadcast.flood_guard_override",
    ):
        AuditLogRepository.record(db_session, event_type=ev, actor="system", message=ev)
    db_session.commit()

    rows = AuditLogRepository.list_admin_activity(db_session, limit=20)
    assert {r.event_type for r in rows} == {
        "admin.login_success",
        "broadcast.flood_guard_override",
    }
