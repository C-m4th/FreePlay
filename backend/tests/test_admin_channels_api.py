"""Tests for JWT-protected GET /api/admin/channels/health endpoint."""

from datetime import timedelta

from fastapi.testclient import TestClient
from sqlalchemy import Engine

from app.channels import Channel, ChannelHealth, ChannelManager, SendResult
from app.core.config import Settings
from app.core.logging import REDACTED_PLACEHOLDER
from app.core.security import create_access_token
from app.main import create_app
from app.models.game import Game


def test_admin_channels_health_requires_valid_jwt(
    client: TestClient,
    test_settings: Settings,
) -> None:
    """Unauthenticated, malformed, or expired Bearer tokens return HTTP 401."""
    assert client.get("/api/admin/channels/health").status_code == 401
    assert (
        client.get(
            "/api/admin/channels/health",
            headers={"Authorization": "Bearer not-a-valid-jwt"},
        ).status_code
        == 401
    )

    expired_token = create_access_token(
        "admin",
        test_settings,
        expires_delta=timedelta(minutes=-5),
    )
    assert (
        client.get(
            "/api/admin/channels/health",
            headers={"Authorization": f"Bearer {expired_token}"},
        ).status_code
        == 401
    )


def test_admin_channels_health_returns_sanitized_details_with_valid_jwt(
    test_settings: Settings,
    db_engine: Engine,
) -> None:
    """Authenticated admin gets detailed ChannelHealth snapshots with secrets redacted."""
    tg_token = "123456789:AAAdminHealthSecretTokenXYZ123"
    settings = test_settings.model_copy(update={"telegram_bot_token": tg_token})

    class _HealthyTG(Channel):
        @property
        def name(self) -> str:
            return "telegram"

        @property
        def enabled(self) -> bool:
            return True

        async def send_alert(self, game: Game) -> SendResult:
            return SendResult(channel_name=self.name)

        async def healthcheck(self) -> ChannelHealth:
            return ChannelHealth(
                name="telegram",
                enabled=True,
                status="ok",
                connected=True,
                mode="bot",
                consecutive_failures=0,
            )

    class _DegradedDC(Channel):
        @property
        def name(self) -> str:
            return "discord"

        @property
        def enabled(self) -> bool:
            return True

        async def send_alert(self, game: Game) -> SendResult:
            return SendResult(channel_name=self.name)

        async def healthcheck(self) -> ChannelHealth:
            raise RuntimeError(f"Discord probe failed with https://api.telegram.org/bot{tg_token}")

    manager = ChannelManager([_HealthyTG(), _DegradedDC()], settings)
    app = create_app(
        custom_settings=settings,
        db_engine=db_engine,
        channel_manager=manager,
    )
    token = create_access_token("admin", settings)

    with TestClient(app) as test_client:
        response = test_client.get(
            "/api/admin/channels/health",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert response.status_code == 200
        body = response.json()
        assert "checked_at" in body
        assert len(body["channels"]) == 2
        by_name = {item["name"]: item for item in body["channels"]}
        assert by_name["telegram"]["status"] == "ok"
        assert by_name["telegram"]["connected"] is True
        assert by_name["discord"]["status"] == "degraded"
        assert by_name["discord"]["connected"] is False
        assert REDACTED_PLACEHOLDER in (by_name["discord"]["last_error"] or "")
        assert tg_token not in response.text
