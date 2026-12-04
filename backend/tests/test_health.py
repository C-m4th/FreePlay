"""Tests for the public GET /api/health endpoint."""

from fastapi.testclient import TestClient
from sqlalchemy.engine import Engine

from app.core.config import Settings
from app.core.db import get_db
from app.main import create_app


def test_health_endpoint_returns_ok_without_secrets(client: TestClient) -> None:
    """GET /health and /api/health report healthy DB status without secret leaks."""
    for path in ("/health", "/api/health"):
        response = client.get(path)
        assert response.status_code == 200

        body = response.json()
        assert body["status"] == "ok"
        assert body["app_name"] == "FreePlay-Test"
        assert body["environment"] == "testing"
        assert body["database_ok"] is True
        assert body["ai_configured"] is False
        assert "timestamp" in body
        assert "jwt_secret_key" not in body
        assert "gemini_api_key" not in body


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
