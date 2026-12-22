"""Tests for DEMO_MODE and DEMO_ALLOW_LIVE_SEND safety guards."""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.broadcast.dispatcher import _UNSET, BroadcastSweepReport
from app.broadcast.service import (
    DEMO_MAX_LIVE_SEND_PER_CALL,
    DemoBroadcastBlockedError,
    broadcast_now,
    resolve_demo_broadcast_limit,
)
from app.core.config import Settings
from app.main import create_app
from app.scheduler.jobs import run_enrichment_job, run_ingestion_job


def test_demo_mode_forces_scheduler_and_default_channels_off(
    test_settings: Settings,
    db_engine: Engine,
) -> None:
    """DEMO_MODE=true disables scheduler even when explicitly requested, and gates channels."""
    fake_manager = MagicMock()
    fake_manager.enabled_channels = []
    fake_manager.public_health_summary = AsyncMock(return_value={})
    fake_manager.start_all = AsyncMock()
    fake_manager.stop_all = AsyncMock()
    fake_manager.get.return_value = None

    demo_offline = test_settings.model_copy(
        update={
            "app_env": "development",
            "demo_mode": True,
            "demo_allow_live_send": False,
            "enable_scheduler": True,
        }
    )
    app_off = create_app(
        custom_settings=demo_offline,
        db_engine=db_engine,
        start_scheduler=True,
        channel_manager=fake_manager,
    )
    with TestClient(app_off) as client:
        assert client.get("/health").status_code == 200
        assert app_off.state.scheduler is None
    fake_manager.start_all.assert_not_awaited()

    demo_live = demo_offline.model_copy(update={"demo_allow_live_send": True})
    app_live = create_app(
        custom_settings=demo_live,
        db_engine=db_engine,
        start_scheduler=True,
        channel_manager=fake_manager,
    )
    with TestClient(app_live) as client:
        assert client.get("/health").status_code == 200
        assert app_live.state.scheduler is None
    fake_manager.start_all.assert_awaited_once()
    fake_manager.stop_all.assert_awaited_once()


def test_resolve_demo_broadcast_limit_and_blocked_error(test_settings: Settings) -> None:
    """Demo broadcast limits block sends by default and cap allowed sends at 3 per call."""
    assert resolve_demo_broadcast_limit(test_settings, 10) == 10
    assert resolve_demo_broadcast_limit(test_settings, None) is None
    assert resolve_demo_broadcast_limit(test_settings, _UNSET) is _UNSET

    demo_blocked = test_settings.model_copy(
        update={"demo_mode": True, "demo_allow_live_send": False}
    )
    with pytest.raises(DemoBroadcastBlockedError):
        resolve_demo_broadcast_limit(demo_blocked, 2)

    demo_allowed = test_settings.model_copy(
        update={"demo_mode": True, "demo_allow_live_send": True}
    )
    assert resolve_demo_broadcast_limit(demo_allowed, _UNSET) == DEMO_MAX_LIVE_SEND_PER_CALL
    assert resolve_demo_broadcast_limit(demo_allowed, None) == DEMO_MAX_LIVE_SEND_PER_CALL
    assert resolve_demo_broadcast_limit(demo_allowed, 10) == DEMO_MAX_LIVE_SEND_PER_CALL
    assert resolve_demo_broadcast_limit(demo_allowed, 2) == 2


@pytest.mark.asyncio
async def test_broadcast_now_enforces_demo_gate_and_cap(test_settings: Settings) -> None:
    """broadcast_now blocks sends in offline DEMO_MODE and caps live-demo sends at 3."""
    now = datetime.now(UTC)
    fake_dispatcher = MagicMock()
    fake_dispatcher.dispatch_pending = AsyncMock(
        return_value=BroadcastSweepReport(started_at=now, finished_at=now, actor="admin")
    )

    blocked_settings = test_settings.model_copy(
        update={"demo_mode": True, "demo_allow_live_send": False}
    )
    fake_dispatcher._settings = blocked_settings
    with pytest.raises(DemoBroadcastBlockedError):
        await broadcast_now(fake_dispatcher, game_ids=[1, 2])
    fake_dispatcher.dispatch_pending.assert_not_awaited()

    allowed_settings = test_settings.model_copy(
        update={"demo_mode": True, "demo_allow_live_send": True}
    )
    fake_dispatcher._settings = allowed_settings
    await broadcast_now(fake_dispatcher, game_ids=[1, 2, 3, 4], limit=5)
    kwargs = fake_dispatcher.dispatch_pending.await_args.kwargs
    assert kwargs["limit"] == DEMO_MAX_LIVE_SEND_PER_CALL


@pytest.mark.asyncio
async def test_enrichment_job_skips_in_demo_mode(
    test_settings: Settings,
    db_engine: Engine,
    db_session: Session,
) -> None:
    """DEMO_MODE=true skips run_enrichment_job even if Gemini key and model are configured."""
    _ = db_session
    factory = sessionmaker(bind=db_engine, autoflush=False, autocommit=False, expire_on_commit=False)
    demo_settings = test_settings.model_copy(
        update={
            "demo_mode": True,
            "gemini_api_key": "fake-key-for-skip-check",
            "gemini_model": "gemini-test-model",
        }
    )
    report = await run_enrichment_job(factory, demo_settings)
    assert report.skipped_reason == "demo_mode"
    assert report.candidates == 0


@pytest.mark.asyncio
async def test_ingestion_job_skips_in_demo_mode(
    test_settings: Settings,
    db_engine: Engine,
    db_session: Session,
) -> None:
    """DEMO_MODE=true skips run_ingestion_job without invoking IngestionPipeline."""
    _ = db_session
    factory = sessionmaker(bind=db_engine, autoflush=False, autocommit=False, expire_on_commit=False)
    demo_settings = test_settings.model_copy(update={"demo_mode": True})
    report = await run_ingestion_job(factory, demo_settings)
    assert report.total_fetched == 0
    assert report.inserted == 0
    assert report.sources == []
