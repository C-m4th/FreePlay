"""Offline tests for standalone run_enrichment_job (independent of broadcast channels)."""

from __future__ import annotations

import asyncio
import logging
from datetime import timedelta
from types import SimpleNamespace

import pytest
from google.genai import errors as genai_errors
from sqlalchemy import Engine

from app.ai.client import GeminiClient
from app.ai.errors import AIError
from app.ai.schemas import GameSummaryOutput
from app.core.config import Settings
from app.core.db import create_session_factory
from app.models.game import Game, utc_now
from app.scheduler import ENRICH_JOB_ID, create_scheduler, run_enrichment_job
from tests.ai_fakes import (
    FakeSDK,
    make_game,
    make_valid_summary_json,
    raise_,
    respond,
    sequence,
)


def _sleep_then(delay: float, text: str):
    async def _action(*_args, **_kwargs):
        await asyncio.sleep(delay)
        return SimpleNamespace(text=text)

    return _action


async def test_enrichment_job_enriches_newest_visible_batch_without_channels(
    ai_settings: Settings,
    db_engine: Engine,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Enriches newest-listed visible active rows even when Telegram & Discord are disabled."""
    settings = ai_settings.model_copy(
        update={
            "enable_telegram": False,
            "enable_discord": False,
            "enrich_job_batch": 2,
            "gemini_timeout_seconds": 2.0,
            "broadcast_enrich_timeout_seconds": 2.0,
        }
    )
    factory = create_session_factory(db_engine)
    now = utc_now().replace(microsecond=0)

    with factory() as session:
        oldest = make_game(
            session,
            id=1,
            title="Oldest Unenriched",
            normalized_title="oldest unenriched",
            store="steam",
            source="gamerpower",
            source_id="1",
            claim_url="https://www.gamerpower.com/open/oldest",
            first_seen=now - timedelta(days=5),
            ai_summary=None,
            ai_is_fallback=True,
        )
        middle_fb = make_game(
            session,
            id=2,
            title="Middle Fallback",
            normalized_title="middle fallback",
            store="epic",
            source="gamerpower",
            source_id="2",
            claim_url="https://www.gamerpower.com/open/middle",
            first_seen=now - timedelta(hours=3),
            ai_summary="Fallback template summary text.",
            ai_is_fallback=True,
        )
        newest_missing = make_game(
            session,
            id=3,
            title="Newest Missing",
            normalized_title="newest missing",
            store="gog",
            source="gamerpower",
            source_id="3",
            claim_url="https://www.gamerpower.com/open/newest",
            first_seen=now - timedelta(hours=1),
            ai_summary=None,
            ai_is_fallback=True,
        )
        make_game(
            session,
            id=4,
            title="Already Enriched",
            normalized_title="already enriched",
            store="steam",
            source="gamerpower",
            source_id="4",
            claim_url="https://www.gamerpower.com/open/enriched",
            first_seen=now,
            ai_summary="Already has a valid non-fallback Gemini summary for testing.",
            ai_is_fallback=False,
        )
        make_game(
            session,
            id=5,
            title="Expired Offer",
            normalized_title="expired offer",
            store="steam",
            source="gamerpower",
            source_id="5",
            claim_url="https://www.gamerpower.com/open/expired",
            first_seen=now,
            end_date=now - timedelta(minutes=5),
            ai_summary=None,
            ai_is_fallback=True,
        )
        make_game(
            session,
            id=6,
            title="Giveaway Alerts Chrome Extension",
            normalized_title="giveaway alerts chrome extension",
            store="pc",
            source="gamerpower",
            source_id="6",
            claim_url="https://www.gamerpower.com/open/ext",
            first_seen=now,
            ai_summary=None,
            ai_is_fallback=True,
        )
        make_game(
            session,
            id=7,
            title="Unconfirmed RSS Offer",
            normalized_title="unconfirmed rss offer",
            store="steam",
            source="rss",
            source_id="https://www.gamerpower.com/unconfirmed",
            claim_url="https://www.gamerpower.com/unconfirmed",
            first_seen=now,
            ai_summary=None,
            ai_is_fallback=True,
        )
        session.commit()

    sdk = FakeSDK(
        sequence(
            respond(make_valid_summary_json()),
            respond(make_valid_summary_json()),
        )
    )
    client = GeminiClient(settings, sdk_client=sdk)

    with caplog.at_level(logging.INFO, logger="freeplay.scheduler.jobs"):
        report = await run_enrichment_job(
            factory,
            settings,
            gemini_client=client,
            now=now,
            actor="test",
        )

    assert report.skipped_reason is None
    assert report.candidates == 2
    assert report.enriched == 2
    assert report.fallback == 0
    assert len(sdk.calls) == 2

    info_lines = [
        r.message
        for r in caplog.records
        if r.levelno == logging.INFO and r.name == "freeplay.scheduler.jobs"
    ]
    assert len(info_lines) == 1
    assert "candidates=2" in info_lines[0] and "enriched=2" in info_lines[0]

    with factory() as session:
        assert session.get(Game, newest_missing.id).ai_is_fallback is False
        assert session.get(Game, middle_fb.id).ai_is_fallback is False
        assert session.get(Game, oldest.id).ai_summary is None


async def test_enrichment_job_skips_missing_key_demo_mode_and_cooldown(
    test_settings: Settings,
    ai_settings: Settings,
    db_engine: Engine,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Skips cleanly with 0 SDK calls when unconfigured, in DEMO_MODE, or on 429 cooldown."""
    factory = create_session_factory(db_engine)
    now = utc_now().replace(microsecond=0)
    with factory() as session:
        make_game(
            session,
            id=10,
            title="Pending Game",
            normalized_title="pending game",
            store="steam",
            source="gamerpower",
            source_id="10",
            claim_url="https://www.gamerpower.com/open/pending",
            first_seen=now,
            ai_summary=None,
            ai_is_fallback=True,
        )
        session.commit()

    # 1. Missing API key
    with caplog.at_level(logging.INFO, logger="freeplay.scheduler.jobs"):
        caplog.clear()
        r_missing = await run_enrichment_job(
            factory,
            test_settings,
            gemini_client=GeminiClient(test_settings),
            now=now,
        )
    assert r_missing.skipped_reason == "missing_api_key"
    assert len([r for r in caplog.records if r.levelno == logging.INFO]) == 1

    # 2. DEMO_MODE=true
    demo_settings = ai_settings.model_copy(update={"demo_mode": True})
    sdk_demo = FakeSDK(respond(make_valid_summary_json()))
    r_demo = await run_enrichment_job(
        factory,
        demo_settings,
        gemini_client=GeminiClient(demo_settings, sdk_client=sdk_demo),
        now=now,
    )
    assert r_demo.skipped_reason == "demo_mode"
    assert len(sdk_demo.calls) == 0

    # 3. Active 429 cooldown
    quota_exc = genai_errors.ClientError(
        429, {"error": {"code": 429, "status": "RESOURCE_EXHAUSTED", "message": "RPM limit"}}
    )
    cd_settings = ai_settings.model_copy(update={"gemini_cooldown_seconds": 60.0})
    cd_client = GeminiClient(cd_settings, sdk_client=FakeSDK(raise_(quota_exc)))
    with pytest.raises(AIError):
        await cd_client.generate_json(
            system_instruction="sys",
            prompt="p",
            response_schema=GameSummaryOutput,
            max_output_tokens=64,
            task_type="summarize",
        )
    r_cd = await run_enrichment_job(factory, cd_settings, gemini_client=cd_client, now=now)
    assert r_cd.skipped_reason and r_cd.skipped_reason.startswith("cooldown_active:")


async def test_enrichment_job_continues_past_single_timeout_and_scheduler_registers_job(
    ai_settings: Settings,
    db_engine: Engine,
) -> None:
    """Single-game timeout falls back without blocking the next game; job registers on scheduler."""
    settings = ai_settings.model_copy(
        update={
            "enrich_job_batch": 2,
            "enrich_job_interval_minutes": 10,
            "gemini_timeout_seconds": 2.0,
            "broadcast_enrich_timeout_seconds": 0.08,
        }
    )
    factory = create_session_factory(db_engine)
    now = utc_now().replace(microsecond=0)
    with factory() as session:
        make_game(
            session,
            id=21,
            title="Slow Game",
            normalized_title="slow game",
            store="steam",
            source="gamerpower",
            source_id="21",
            claim_url="https://www.gamerpower.com/open/slow",
            first_seen=now,
            ai_summary=None,
            ai_is_fallback=True,
        )
        make_game(
            session,
            id=22,
            title="Fast Game",
            normalized_title="fast game",
            store="epic",
            source="gamerpower",
            source_id="22",
            claim_url="https://www.gamerpower.com/open/fast",
            first_seen=now - timedelta(minutes=5),
            ai_summary=None,
            ai_is_fallback=True,
        )
        session.commit()

    sdk = FakeSDK(
        sequence(
            _sleep_then(1.0, make_valid_summary_json()),
            respond(make_valid_summary_json()),
        )
    )
    report = await run_enrichment_job(
        factory,
        settings,
        gemini_client=GeminiClient(settings, sdk_client=sdk),
        now=now,
    )
    assert report.candidates == 2
    assert report.enriched == 1
    assert report.fallback == 1

    scheduler = create_scheduler(factory, settings)
    job = scheduler.get_job(ENRICH_JOB_ID)
    assert job is not None
    assert job.trigger.interval == timedelta(minutes=10)
