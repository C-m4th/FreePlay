"""Tests for Slice 4 admin login, rate limit, summary, broadcast history, and activity filters."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.repositories import (
    AICallLogRepository,
    AuditLogRepository,
    BroadcastLogRepository,
)
from app.core.security import create_access_token
from app.main import create_app
from app.models.audit_log import AuditLog
from tests.ai_fakes import make_game
from tests.conftest import TEST_ADMIN_PASSWORD

ALLOWED_SUMMARY_KEYS = frozenset(
    {
        "demo_mode",
        "demo_allow_live_send",
        "database_ok",
        "ai_configured",
        "scheduler_enabled",
        "active_games_count",
        "pending_broadcast_count",
        "enabled_channels",
        "last_checked_at",
        "last_checked_display",
        "last_ingestion_at",
        "last_ingestion_display",
        "last_enrichment_at",
        "last_enrichment_display",
        "last_broadcast_at",
        "last_broadcast_display",
        "broadcast_totals",
    }
)


def test_admin_login_flow_validation_and_rate_limit(
    test_settings: Settings,
    db_engine: Engine,
    db_session: Session,
) -> None:
    """POST /api/admin/login hides username vs password errors, audits safely, and rate-limits."""
    unconfigured = test_settings.model_copy(update={"admin_password_hash": ""})
    app_unset = create_app(custom_settings=unconfigured, db_engine=db_engine)
    with TestClient(app_unset) as client:
        resp = client.post(
            "/api/admin/login",
            json={"username": "admin", "password": TEST_ADMIN_PASSWORD},
        )
        assert resp.status_code == 503

    limited_settings = test_settings.model_copy(update={"admin_login_rate_limit_per_minute": 3})
    app = create_app(custom_settings=limited_settings, db_engine=db_engine)
    with TestClient(app) as client:
        ok = client.post(
            "/api/admin/login",
            json={"username": "admin", "password": TEST_ADMIN_PASSWORD},
        )
        assert ok.status_code == 200
        body = ok.json()
        assert body["token_type"] == "bearer"
        assert body["expires_in_minutes"] == limited_settings.jwt_expire_minutes
        assert body["access_token"]

        wrong_user = client.post(
            "/api/admin/login",
            json={"username": "wronguser999", "password": TEST_ADMIN_PASSWORD},
        )
        wrong_pass = client.post(
            "/api/admin/login",
            json={"username": "admin", "password": "wrong-password-secret"},
        )
        assert wrong_user.status_code == 401
        assert wrong_pass.status_code == 401
        assert wrong_user.json()["detail"] == wrong_pass.json()["detail"] == (
            "Invalid username or password."
        )

        # 4th request exceeds ADMIN_LOGIN_RATE_LIMIT_PER_MINUTE=3 -> 429 + Retry-After.
        limited = client.post(
            "/api/admin/login",
            json={"username": "admin", "password": TEST_ADMIN_PASSWORD},
        )
        assert limited.status_code == 429
        assert limited.headers["Retry-After"] == "60"

    db_session.expire_all()
    audits = AuditLogRepository.list_recent(db_session, limit=20)
    event_types = [row.event_type for row in audits]
    assert "admin.login_success" in event_types
    assert event_types.count("admin.login_failed") == 2
    for row in audits:
        assert "wrong-password-secret" not in row.message
        assert "wronguser999" not in row.message
        assert TEST_ADMIN_PASSWORD not in row.message


def test_admin_summary_and_broadcasts_auth_privacy_and_pagination(
    test_settings: Settings,
    db_engine: Engine,
    db_session: Session,
) -> None:
    """Protected routes require JWT, never leak secrets/config/IDs, and paginate broadcasts."""
    planted_secrets = {
        "gemini_api_key": "secret-gemini-token-value-123",
        "gemini_model": "gemini-test-model-999",
        "telegram_bot_token": "999888777:AAAdminSummarySecretToken",
        "telegram_channel_id": "-1009988776655",
        "telegram_admin_chat_id": "776655443322",
        "discord_bot_token": "MTIzNDU2Nzg5.FakeDiscord.SummarySecretToken",
        "discord_channel_id": "4455667788990011",
        "discord_guild_id": "1122334455667788",
        "discord_webhook_url": "https://discord.com/api/webhooks/12345/secretwebhook",
        "jwt_secret_key": "super-planted-jwt-signing-secret-hex-999",
        "admin_username": "secretadminuser",
    }
    secret_settings = test_settings.model_copy(update=planted_secrets)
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
    g3 = make_game(
        db_session,
        id=603,
        title="Harbor Light (GOG) Giveaway",
        normalized_title="harbor light",
        store="gog",
        source_id="gp-603",
        claim_url="https://www.gamerpower.com/open/harbor-light-603",
        end_date=now + timedelta(days=5),
        first_seen=now - timedelta(hours=3),
    )
    db_session.add(
        AuditLog(
            event_type="ingestion.poll",
            actor="scheduler",
            message="poll ok",
            created_at=now - timedelta(minutes=15),
        )
    )
    AICallLogRepository.record(
        db_session,
        task_type="summarize",
        model_name="fallback-template",
        latency_ms=1.2,
        succeeded=True,
        used_fallback=True,
        game_id=g1.id,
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
    BroadcastLogRepository.record_outcome(
        db_session,
        game_id=g3.id,
        channel_name="telegram",
        status="abandoned",
        attempts_delta=5,
        error_message="Permanent error",
        now=now - timedelta(minutes=2),
    )
    db_session.commit()

    app = create_app(custom_settings=secret_settings, db_engine=db_engine)
    token = create_access_token("secretadminuser", secret_settings)
    expired = create_access_token(
        "secretadminuser", secret_settings, expires_delta=timedelta(minutes=-5)
    )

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
        assert set(summary.keys()) == ALLOWED_SUMMARY_KEYS
        assert summary["database_ok"] is True
        assert summary["ai_configured"] is True
        assert summary["scheduler_enabled"] is False
        assert summary["demo_mode"] is False
        assert summary["active_games_count"] == 3
        assert summary["last_ingestion_at"] is not None
        assert summary["last_enrichment_at"] is not None
        assert summary["last_broadcast_at"] is not None
        assert summary["broadcast_totals"] == {"sent": 1, "failed": 1, "abandoned": 1}

        for val in planted_secrets.values():
            assert val not in summary_resp.text
        assert secret_settings.admin_password_hash not in summary_resp.text
        assert secret_settings.database_url not in summary_resp.text
        assert "secretwebhook" not in summary_resp.text

        # Max page size 50 enforced.
        too_many = client.get(
            "/api/admin/broadcasts",
            params={"limit": 51},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert too_many.status_code == 422

        page1 = client.get(
            "/api/admin/broadcasts",
            params={"limit": 2, "offset": 0},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert page1.status_code == 200
        b1 = page1.json()
        assert b1["total"] == 3
        assert b1["limit"] == 2
        assert b1["offset"] == 0
        assert len(b1["items"]) == 2
        assert b1["items"][0]["game_title"] == g3.title
        assert b1["items"][0]["sent_at_display"].endswith("UTC")
        assert b1["items"][1]["game_title"] == g2.title
        assert b1["items"][1]["store_display"] == "Epic Games Store"
        assert "secretwebhook" not in page1.text

        page2 = client.get(
            "/api/admin/broadcasts",
            params={"limit": 2, "offset": 2},
            headers={"Authorization": f"Bearer {token}"},
        ).json()
        assert page2["total"] == 3
        assert len(page2["items"]) == 1
        assert page2["items"][0]["game_title"] == g1.title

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
        "admin.override_flood_guard",
    ):
        AuditLogRepository.record(db_session, event_type=ev, actor="system", message=ev)
    db_session.commit()

    rows = AuditLogRepository.list_admin_activity(db_session, limit=20)
    assert {r.event_type for r in rows} == {
        "admin.login_success",
        "admin.override_flood_guard",
    }
