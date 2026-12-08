"""Tests for the public GET /api/health endpoint and safe channel status summary."""

from fastapi.testclient import TestClient
from sqlalchemy.engine import Engine

from app.channels import Channel, ChannelHealth, ChannelManager, SendResult
from app.core.config import Settings
from app.core.db import get_db
from app.main import create_app
from app.models.game import Game


def test_health_endpoint_returns_ok_without_secrets(client: TestClient) -> None:
    """GET /health and /api/health report healthy DB and safe channel status without secrets."""
    for path in ("/health", "/api/health"):
        response = client.get(path)
        assert response.status_code == 200

        body = response.json()
        assert body["status"] == "ok"
        assert body["app_name"] == "FreePlay-Test"
        assert body["environment"] == "testing"
        assert body["database_ok"] is True
        assert body["ai_configured"] is False
        assert body["channels"] == {"telegram": "disabled", "discord": "disabled"}
        assert "timestamp" in body
        assert "jwt_secret_key" not in body
        assert "gemini_api_key" not in body


def test_health_endpoint_exposes_only_safe_channel_labels(
    test_settings: Settings,
    db_engine: Engine,
) -> None:
    """Public /health surfaces only ok/degraded/disabled labels and never error text or tokens."""
    secret_token = "123456789:AAHealthLeakCheckSecretToken999"

    class _StubChannel(Channel):
        def __init__(self, channel_name: str, *, fail: bool) -> None:
            self._name = channel_name
            self._fail = fail

        @property
        def name(self) -> str:
            return self._name

        @property
        def enabled(self) -> bool:
            return True

        async def send_alert(self, game: Game) -> SendResult:
            return SendResult(channel_name=self._name)

        async def healthcheck(self) -> ChannelHealth:
            if self._fail:
                raise RuntimeError(f"Gateway outage using {secret_token}")
            return ChannelHealth(
                name=self._name,
                enabled=True,
                status="ok",
                connected=True,
                mode="bot",
            )

    settings = test_settings.model_copy(update={"telegram_bot_token": secret_token})
    manager = ChannelManager(
        [_StubChannel("telegram", fail=False), _StubChannel("discord", fail=True)],
        settings,
    )
    app = create_app(
        custom_settings=settings,
        db_engine=db_engine,
        channel_manager=manager,
    )

    with TestClient(app) as test_client:
        response = test_client.get("/health")
        assert response.status_code == 200
        body = response.json()
        assert body["channels"] == {"telegram": "ok", "discord": "degraded"}
        assert secret_token not in response.text
        assert "Gateway outage" not in response.text


def test_health_endpoint_returns_503_when_database_unavailable(
    test_settings: Settings,
    db_engine: Engine,
) -> None:
    """GET /health returns 503 degraded if database connectivity fails."""

    class _BrokenSession:
        def execute(self, *_args, **_kwargs) -> None:
            raise RuntimeError("Simulated database outage")

        def close(self) -> None:
            return None

    def _broken_get_db():
        yield _BrokenSession()

    app = create_app(custom_settings=test_settings, db_engine=db_engine)
    app.dependency_overrides[get_db] = _broken_get_db

    with TestClient(app) as broken_client:
        response = broken_client.get("/health")
        assert response.status_code == 503
        body = response.json()
        assert body["status"] == "degraded"
        assert body["database_ok"] is False
