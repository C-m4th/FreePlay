"""End-to-end Step 8h tests across reconciliation, API, Telegram, Discord, Q&A, and broadcast."""

from datetime import timedelta
from types import SimpleNamespace
from typing import Any

import httpx
import respx
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from app.ai.client import GeminiClient
from app.ai.prompts import build_compact_game_index
from app.ai.qa import GroundedQA
from app.broadcast import AdminAlertService, BroadcastDispatcher
from app.channels import (
    Channel,
    ChannelHealth,
    ChannelManager,
    DiscordChannel,
    SendResult,
    TelegramChannel,
)
from app.core.config import Settings
from app.core.db import create_session_factory
from app.core.rate_limit import SlidingWindowRateLimiter
from app.core.repositories import (
    EXPIRED_MISSING_EVENT_TYPE,
    INGEST_SKIPPED_UNCONFIRMED_RSS_EVENT_TYPE,
    MERGED_DUPLICATE_EVENT_TYPE,
    MERGED_DUPLICATE_REASON,
    RECONCILE_ABORTED_EVENT_TYPE,
    RECONCILE_SKIPPED_EVENT_TYPE,
    GameRepository,
)
from app.ingestion.pipeline import IngestionPipeline
from app.models import AuditLog, Game, compute_url_hash
from app.models.game import utc_now
from app.scheduler import run_ingestion_job
from tests.ai_fakes import FakeSDK, make_game, respond


class _TgMessageStub:
    def __init__(self, text: str = "") -> None:
        self.text = text
        self.replies: list[dict[str, Any]] = []

    async def reply_text(self, text: str, **kwargs: Any) -> None:
        self.replies.append({"text": text, **kwargs})


def _tg_update(text: str = "", *, chat_id: int = 810001) -> Any:
    return SimpleNamespace(
        effective_message=_TgMessageStub(text=text),
        effective_chat=SimpleNamespace(id=chat_id, type="private"),
    )


class _DcInteractionStub:
    def __init__(self, *, user_id: int = 820001) -> None:
        self.user = SimpleNamespace(id=user_id, name="Tester", display_name="Tester")
        self.guild_id = 777001
        self.channel_id = 666001
        self.direct_messages: list[dict[str, Any]] = []
        self.followup_messages: list[dict[str, Any]] = []
        outer = self

        class _Response:
            async def defer(self, **_kwargs: Any) -> None:
                return None

            async def send_message(self, content: str, **kwargs: Any) -> None:
                outer.direct_messages.append({"content": content, **kwargs})

        class _Followup:
            async def send(self, **kwargs: Any) -> None:
                outer.followup_messages.append(kwargs)

        self.response = _Response()
        self.followup = _Followup()


class _RecordingChannel(Channel):
    def __init__(self, name: str = "telegram") -> None:
        self._name = name
        self.sent_ids: list[int] = []

    @property
    def name(self) -> str:
        return self._name

    @property
    def enabled(self) -> bool:
        return True

    async def send_alert(self, game: Game) -> SendResult:
        self.sent_ids.append(game.id)
        return SendResult(channel_name=self._name, delivered=True, message_id=f"sent-{game.id}")

    async def healthcheck(self) -> ChannelHealth:
        return ChannelHealth(name=self._name, enabled=True, healthy=True)


class _CapturingAdminTelegram:
    def __init__(self) -> None:
        self.messages: list[str] = []

    @property
    def name(self) -> str:
        return "telegram"

    @property
    def enabled(self) -> bool:
        return True

    async def send_admin_text(self, text: str) -> str | None:
        self.messages.append(text)
        return "admin-msg-1"


async def test_step8h_e2e_surfaces_exclude_expired_suspect_and_unconfirmed_rows(
    client: TestClient,
    ai_settings: Settings,
    db_engine: Engine,
    db_session: Session,
) -> None:
    """After reconciliation, API, Telegram, Discord, Q&A index, & broadcast exclude stale/unconfirmed/suspect."""
    t0 = utc_now().replace(microsecond=0)
    t1 = t0 + timedelta(minutes=30)
    past_cue = (t0 - timedelta(days=5)).strftime("%B %d")
    gp_end = (t0 + timedelta(days=10)).strftime("%Y-%m-%d 23:59:59")
    dlc_end = (t0 + timedelta(days=12)).strftime("%Y-%m-%d 23:59:59")

    # Confirmed Steam & Epic games, active Loot item, and DLC RSS row matched in GP snapshot
    steam_ok = make_game(
        db_session,
        title="Half-Life Confirmed (Steam) Giveaway",
        normalized_title="half life confirmed",
        store="steam",
        source="gamerpower",
        source_id="5001",
        claim_url="https://www.gamerpower.com/open/half-life-confirmed",
        worth="$9.99",
        end_date=t0 + timedelta(days=10),
        first_seen=t0 - timedelta(hours=4),
        ai_summary="Confirmed active Steam giveaway.",
        ai_is_fallback=False,
    )
    epic_ok = make_game(
        db_session,
        title="Celeste Confirmed (Epic Games) Giveaway",
        normalized_title="celeste confirmed",
        store="epic",
        source="gamerpower",
        source_id="5002",
        claim_url="https://www.gamerpower.com/open/celeste-confirmed",
        worth="$19.99",
        end_date=t0 + timedelta(days=10),
        first_seen=t0 - timedelta(hours=3),
        ai_summary="Confirmed active Epic giveaway.",
        ai_is_fallback=False,
    )
    wot_dlc = Game(
        title="World of Tanks Holiday DLC",
        normalized_title="world of tanks holiday dlc",
        store="pc",
        source="rss",
        source_id="https://www.gamerpower.com/world-of-tanks-holiday-dlc",
        source_attribution="GamerPower (https://www.gamerpower.com)",
        claim_url="https://www.gamerpower.com/world-of-tanks-holiday-dlc",
        claim_url_hash=compute_url_hash("https://www.gamerpower.com/world-of-tanks-holiday-dlc"),
        end_date=None,
        first_seen=t0 - timedelta(hours=2),
        updated_at=t0 - timedelta(hours=2),
        status="active",
    )
    # Stale rows (will disappear from snapshots -> expired after 2 polls)
    hellraid_stale = make_game(
        db_session,
        title="Dying Light - Hellraid (Epic Games) Giveaway",
        normalized_title="dying light hellraid",
        store="epic",
        source="rss",
        source_id="https://www.gamerpower.com/dying-light-hellraid",
        source_attribution="GamerPower (https://www.gamerpower.com)",
        claim_url="https://www.gamerpower.com/dying-light-hellraid",
        end_date=None,
        first_seen=t0 - timedelta(days=3),
    )
    beast_stale = make_game(
        db_session,
        title="Dying Light: The Beast - Action Hero Essentials",
        normalized_title="dying light the beast action hero essentials",
        store="epic",
        source="cheapshark",
        source_id="cs-beast-stale",
        source_attribution="CheapShark (https://www.cheapshark.com)",
        claim_url="https://www.cheapshark.com/redirect?dealID=cs-beast-stale",
        end_date=None,
        first_seen=t0 - timedelta(days=2),
    )
    # Suspect DUNK-like row (end_date=None + past cue; absent 1 poll -> still active until 2nd miss,
    # yet immediately excluded from public surfaces & broadcast via suspect_past_description)
    dunk_suspect = make_game(
        db_session,
        title="DUNK Playtest (Steam) Giveaway",
        normalized_title="dunk playtest",
        store="steam",
        source="gamerpower",
        source_id="5999",
        claim_url="https://www.gamerpower.com/open/dunk-playtest",
        description_raw=f"Join the closed playtest until {past_cue}.",
        end_date=None,
        first_seen=t0 - timedelta(days=9),
    )
    # Merged duplicate row (must stay untouched by reconciler and invisible everywhere)
    merged_dup = make_game(
        db_session,
        title="Celeste Confirmed RSS Dup",
        normalized_title="celeste confirmed",
        store="pc",
        source="rss",
        source_id="https://www.gamerpower.com/celeste-confirmed",
        source_attribution="GamerPower (https://www.gamerpower.com)",
        claim_url="https://www.gamerpower.com/celeste-confirmed",
        end_date=None,
        first_seen=t0 - timedelta(hours=5),
        status="expired",
    )
    apex_loot = Game(
        title="Apex Loot Drop (PC) Giveaway",
        normalized_title="apex loot drop",
        store="pc",
        source="rss",
        source_id="https://www.gamerpower.com/apex-loot-drop",
        source_attribution="GamerPower (https://www.gamerpower.com)",
        claim_url="https://www.gamerpower.com/apex-loot-drop",
        claim_url_hash=compute_url_hash("https://www.gamerpower.com/apex-loot-drop"),
        end_date=None,
        first_seen=t0 - timedelta(hours=2),
        updated_at=t0 - timedelta(hours=2),
        status="active",
    )
    beta_key = Game(
        title="Rogue Beta Access (PC) Giveaway",
        normalized_title="rogue beta access",
        store="pc",
        source="rss",
        source_id="https://www.gamerpower.com/rogue-beta-access",
        source_attribution="GamerPower (https://www.gamerpower.com)",
        claim_url="https://www.gamerpower.com/rogue-beta-access",
        claim_url_hash=compute_url_hash("https://www.gamerpower.com/rogue-beta-access"),
        end_date=None,
        first_seen=t0 - timedelta(hours=2),
        updated_at=t0 - timedelta(hours=2),
        status="active",
    )
    db_session.add_all([wot_dlc, apex_loot, beta_key])
    db_session.flush()
    db_session.add(
        AuditLog(
            event_type=MERGED_DUPLICATE_EVENT_TYPE,
            actor="scripts/dedup_existing.py",
            message="Merged duplicate",
            details={
                "duplicate_id": merged_dup.id,
                "merged_into": epic_ok.id,
                "reason": MERGED_DUPLICATE_REASON,
            },
        )
    )
    db_session.commit()

    # Keep DUNK at 1 miss by excluding it on poll 2? Wait: if DUNK starts missing on Poll 1,
    # after Poll 2 it expires; keep CS active item distinct so CS snapshot stays valid/non-empty.
    gp_poll = [
        {
            "id": 5001,
            "title": steam_ok.title,
            "worth": "$9.99",
            "open_giveaway_url": steam_ok.claim_url,
            "platforms": "PC, Steam",
            "type": "Game",
            "status": "Active",
            "end_date": gp_end,
        },
        {
            "id": 5002,
            "title": epic_ok.title,
            "worth": "$19.99",
            "open_giveaway_url": epic_ok.claim_url,
            "platforms": "PC, Epic Games Store",
            "type": "Game",
            "status": "Active",
            "end_date": gp_end,
        },
        {
            "id": 5003,
            "title": wot_dlc.title,
            "worth": "N/A",
            "open_giveaway_url": "https://www.gamerpower.com/open/world-of-tanks-holiday-dlc",
            "platforms": "PC",
            "type": "DLC",
            "status": "Active",
            "end_date": dlc_end,
        },
        {
            "id": 5004,
            "title": "Apex Loot Drop (PC) Giveaway",
            "worth": "N/A",
            "open_giveaway_url": "https://www.gamerpower.com/open/apex-loot-drop",
            "platforms": "PC",
            "type": "Loot",
            "status": "Active",
            "end_date": gp_end,
        },
        {
            "id": 5005,
            "title": "Rogue Beta Access (PC) Giveaway",
            "worth": "N/A",
            "open_giveaway_url": "https://www.gamerpower.com/open/rogue-beta-access",
            "platforms": "PC",
            "type": "Beta",
            "status": "Active",
            "end_date": gp_end,
        },
    ]
    cs_poll = [
        {
            "title": "Portal 2 CheapShark (Steam)",
            "dealID": "cs-portal2",
            "storeID": "1",
            "salePrice": "0.00",
            "normalPrice": "19.99",
        }
    ]
    rss_xml = """<?xml version="1.0" encoding="UTF-8" ?>
    <rss version="2.0">
      <channel>
        <item>
          <title>Dying Light - Hellraid (Epic Games) Giveaway</title>
          <link>https://www.gamerpower.com/dying-light-hellraid</link>
          <guid>https://www.gamerpower.com/dying-light-hellraid</guid>
          <description>Expired item still in RSS.</description>
        </item>
      </channel>
    </rss>"""

    pipeline = IngestionPipeline(ai_settings)
    with respx.mock() as mock_http:
        # Run 1 includes DUNK so Poll 2 gives DUNK its 1st miss (testing suspect exclusion BEFORE expiry).
        mock_http.get("https://www.gamerpower.com/api/giveaways").mock(
            side_effect=[
                httpx.Response(
                    200,
                    json=[
                        *gp_poll,
                        {
                            "id": 5999,
                            "title": dunk_suspect.title,
                            "open_giveaway_url": dunk_suspect.claim_url,
                            "platforms": "PC, Steam",
                            "type": "Game",
                            "status": "Active",
                            "end_date": "N/A",
                        },
                    ],
                ),
                httpx.Response(200, json=gp_poll),
            ]
        )
        mock_http.get("https://www.cheapshark.com/api/1.0/deals").mock(
            return_value=httpx.Response(200, json=cs_poll)
        )
        mock_http.get("https://www.gamerpower.com/rss/pc").mock(
            return_value=httpx.Response(200, text=rss_xml)
        )
        # Poll 1: hellraid, beast_stale, and unconfirmed_rss get 1st miss; DUNK present.
        await pipeline.run(db_session, now=t0)
        # Poll 2: DUNK drops -> 1st miss (active but suspect!); hellraid & beast_stale hit 2nd miss -> expired!
        poll2 = await pipeline.run(db_session, now=t1)

    assert poll2.expired_missing == 2
    assert poll2.end_dates_enriched == 0  # wot_dlc already enriched on Poll 1

    # Seed an outage-inserted unconfirmed RSS row after reconciliation so it remains active-status
    # yet unconfirmed (hidden from /api/games, Telegram, Discord, Q&A index, and broadcasts).
    unconfirmed_rss = make_game(
        db_session,
        title="Unconfirmed Outage Offer (Epic Games) Giveaway",
        normalized_title="unconfirmed outage offer",
        store="epic",
        source="rss",
        source_id="https://www.gamerpower.com/unconfirmed-outage-offer",
        source_attribution="GamerPower (https://www.gamerpower.com)",
        claim_url="https://www.gamerpower.com/unconfirmed-outage-offer",
        end_date=None,
        first_seen=t1 - timedelta(minutes=10),
    )
    db_session.refresh(hellraid_stale)
    db_session.refresh(beast_stale)
    db_session.refresh(dunk_suspect)
    db_session.refresh(wot_dlc)
    db_session.refresh(merged_dup)
    assert hellraid_stale.status == "expired"
    assert beast_stale.status == "expired"
    assert dunk_suspect.status == "active"  # Only 1 miss, yet hidden by suspect description rule!
    assert wot_dlc.status == "active" and wot_dlc.end_date is not None
    assert merged_dup.status == "expired"

    expected_titles = {
        steam_ok.title,
        epic_ok.title,
        wot_dlc.title,
        apex_loot.title,
        beta_key.title,
        "Portal 2 CheapShark (Steam)",
    }
    forbidden_titles = {
        hellraid_stale.title,
        beast_stale.title,
        dunk_suspect.title,
        unconfirmed_rss.title,
        merged_dup.title,
    }

    # 1. GET /api/games, ?store=epic, ?store=steam
    api_all = client.get("/api/games").json()
    api_titles = {item["title"] for item in api_all["items"]}
    assert api_all["total"] == 6
    assert api_titles == expected_titles
    assert api_titles.isdisjoint(forbidden_titles)

    api_epic = client.get("/api/games", params={"store": "epic"}).json()
    assert [item["title"] for item in api_epic["items"]] == [epic_ok.title]

    api_steam = client.get("/api/games", params={"store": "steam"}).json()
    assert {item["title"] for item in api_steam["items"]} == {
        steam_ok.title,
        "Portal 2 CheapShark (Steam)",
    }

    # 2. Telegram /latest, /steam, /epicgames
    factory = create_session_factory(db_engine)
    sdk = FakeSDK(
        respond('{"status":"answered","answer":"Celeste Confirmed is active on Epic.","cited_fields":["title","store"]}')
    )
    gem = GeminiClient(ai_settings, sdk_client=sdk)
    tg_settings = ai_settings.model_copy(
        update={
            "enable_telegram": True,
            "telegram_bot_token": "123456:FAKE_TELEGRAM_TOKEN_FOR_E2E",
            "telegram_channel_id": "@FreePlayAlerts",
        }
    )
    tg = TelegramChannel(
        tg_settings,
        session_factory=factory,
        gemini_client=gem,
        rate_limiter=SlidingWindowRateLimiter(max_requests=50, window_seconds=60.0),
    )
    ctx = SimpleNamespace(args=[])
    for handler in (tg.handle_latest, tg.handle_steam, tg.handle_epicgames):
        upd = _tg_update()
        await handler(upd, ctx)
        text = "\n".join(r["text"] for r in upd.effective_message.replies)
        for bad in forbidden_titles:
            assert bad not in text
    upd_epic = _tg_update()
    await tg.handle_epicgames(upd_epic, ctx)
    assert epic_ok.title in upd_epic.effective_message.replies[0]["text"]

    # 3. Discord /latest, /steam, /epicgames, /ask "free epic"
    dc_settings = ai_settings.model_copy(
        update={
            "enable_discord": True,
            "discord_bot_token": "MTIzNDU2Nzg5.FakeDiscord.TokenSecretE2E",
            "discord_channel_id": "987654321098765432",
        }
    )
    dc = DiscordChannel(
        dc_settings,
        session_factory=factory,
        gemini_client=gem,
        rate_limiter=SlidingWindowRateLimiter(max_requests=50, window_seconds=60.0),
    )
    ix_latest, ix_steam, ix_epic, ix_ask_epic = (
        _DcInteractionStub(),
        _DcInteractionStub(),
        _DcInteractionStub(),
        _DcInteractionStub(),
    )
    await dc.handle_latest(ix_latest)
    await dc.handle_steam(ix_steam)
    await dc.handle_epicgames(ix_epic)
    await dc.handle_ask(ix_ask_epic, "free epic")

    for ix in (ix_latest, ix_steam, ix_epic, ix_ask_epic):
        embed_text = str(ix.followup_messages[0]["embed"].to_dict())
        for bad in forbidden_titles:
            assert bad not in embed_text
    assert epic_ok.title in str(ix_epic.followup_messages[0]["embed"].to_dict())
    assert (
        ix_epic.followup_messages[0]["embed"].to_dict()
        == ix_ask_epic.followup_messages[0]["embed"].to_dict()
    )

    # 4. Q&A <active_catalog_index> & GroundedQA prompt verification
    qa_active = GameRepository.list_all_active(db_session, now=t1)
    assert {g.title for g in qa_active} == expected_titles
    compact_index = build_compact_game_index(qa_active)
    assert {entry["title"] for entry in compact_index} == expected_titles

    qa = GroundedQA(ai_settings, client=gem)
    qa_res = await qa.answer(db_session, question="Tell me more about Celeste Confirmed worth")
    assert qa_res.status == "answered"
    last_prompt = str(sdk.calls[-1]["contents"])
    assert epic_ok.title in last_prompt
    for bad in forbidden_titles:
        assert bad not in last_prompt

    # 5. BroadcastDispatcher delivers ONLY confirmed eligible active offers
    rec_channel = _RecordingChannel("telegram")
    dispatcher = BroadcastDispatcher(
        ChannelManager([rec_channel], ai_settings),
        factory,
        ai_settings,
        clock=lambda: t1,
    )
    sweep = await dispatcher.dispatch_pending(actor="scheduler", max_age_hours=None, limit=10, pacing_seconds=0.0)
    assert sweep.sent_count == 6
    sent_titles = {
        db_session.get(Game, gid).title for gid in rec_channel.sent_ids if db_session.get(Game, gid)
    }
    assert sent_titles == expected_titles
    assert sent_titles.isdisjoint(forbidden_titles)


async def test_step8h_e2e_safety_guards_outage_empty_abort_and_idempotency(
    client: TestClient,
    test_settings: Settings,
    db_engine: Engine,
    db_session: Session,
) -> None:
    """Outage recovery, empty 201, 30%+10 abort, admin alert, & expired-RSS idempotency work E2E."""
    base_time = utc_now().replace(microsecond=0)
    gp_end = (base_time + timedelta(days=6)).strftime("%Y-%m-%d 23:59:59")
    factory = create_session_factory(db_engine)

    # Seed 30 active GP games so dropping >10 (>30%) exercises circuit breaker & admin alert.
    for idx in range(1, 31):
        make_game(
            db_session,
            id=idx,
            title=f"Guard Game {idx}",
            normalized_title=f"guard game {idx}",
            store="steam",
            source="gamerpower",
            source_id=str(8000 + idx),
            claim_url=f"https://www.gamerpower.com/open/guard-game-{idx}",
            first_seen=base_time - timedelta(days=2),
        )
    # Seed already-expired Hellraid row to prove it never reactivates on any poll.
    expired_hellraid = make_game(
        db_session,
        id=99,
        title="Dying Light - Hellraid (Epic Games) Giveaway",
        normalized_title="dying light hellraid",
        store="epic",
        source="rss",
        source_id="https://www.gamerpower.com/dying-light-hellraid",
        source_attribution="GamerPower (https://www.gamerpower.com)",
        claim_url="https://www.gamerpower.com/dying-light-hellraid",
        end_date=None,
        first_seen=base_time - timedelta(days=5),
        status="expired",
    )
    db_session.commit()

    # Poll 1: Valid GP snapshot with all 30 active games.
    full_gp_payload = [
        {
            "id": 8000 + idx,
            "title": f"Guard Game {idx}",
            "open_giveaway_url": f"https://www.gamerpower.com/open/guard-game-{idx}",
            "platforms": "PC, Steam",
            "type": "Game",
            "status": "Active",
            "end_date": gp_end,
        }
        for idx in range(1, 31)
    ]
    outage_rss = """<?xml version="1.0" encoding="UTF-8" ?>
    <rss version="2.0">
      <channel>
        <item>
          <title>Dying Light - Hellraid (Epic Games) Giveaway</title>
          <link>https://www.gamerpower.com/dying-light-hellraid</link>
          <guid>https://www.gamerpower.com/dying-light-hellraid</guid>
          <description>Expired Hellraid item still in RSS.</description>
        </item>
        <item>
          <title>New Outage RSS Bonus (Steam) Giveaway</title>
          <link>https://www.gamerpower.com/new-outage-rss-bonus</link>
          <guid>https://www.gamerpower.com/new-outage-rss-bonus</guid>
          <description>Fresh item spotted only in RSS during outage.</description>
        </item>
      </channel>
    </rss>"""

    pipeline = IngestionPipeline(test_settings)
    with respx.mock() as mock_http:
        mock_http.get("https://www.gamerpower.com/api/giveaways").mock(
            return_value=httpx.Response(200, json=full_gp_payload)
        )
        mock_http.get("https://www.cheapshark.com/api/1.0/deals").mock(
            return_value=httpx.Response(200, json=[])
        )
        mock_http.get("https://www.gamerpower.com/rss/pc").mock(
            return_value=httpx.Response(200, text="<rss><channel></channel></rss>")
        )
        await pipeline.run(db_session, now=base_time)

    # Poll 2: GP outage (HTTP 500) + RSS carries expired Hellraid + new outage RSS offer.
    # Nothing expires; Hellraid does NOT reactivate; new RSS inserts as unconfirmed & hidden.
    with respx.mock() as mock_http:
        mock_http.get("https://www.gamerpower.com/api/giveaways").mock(
            return_value=httpx.Response(500, text="Upstream GP 500")
        )
        mock_http.get("https://www.cheapshark.com/api/1.0/deals").mock(
            return_value=httpx.Response(200, json=[])
        )
        mock_http.get("https://www.gamerpower.com/rss/pc").mock(
            return_value=httpx.Response(200, text=outage_rss)
        )
        outage_report = await pipeline.run(db_session, now=base_time + timedelta(minutes=30))

    assert outage_report.expired_missing == 0
    assert outage_report.inserted == 1  # New Outage RSS Bonus only; Hellraid stays expired!
    db_session.refresh(expired_hellraid)
    assert expired_hellraid.status == "expired"
    api_during_outage = client.get("/api/games").json()
    assert api_during_outage["total"] == 30
    assert all(item["title"] != "New Outage RSS Bonus (Steam) Giveaway" for item in api_during_outage["items"])
    assert all(item.title != "New Outage RSS Bonus (Steam) Giveaway" for item in GameRepository.list_all_active(db_session))

    # Poll 3: GP returns HTTP 201 empty list -> skipped safely, 0 expired.
    with respx.mock() as mock_http:
        mock_http.get("https://www.gamerpower.com/api/giveaways").mock(
            return_value=httpx.Response(201, json={"status": 0, "status_message": "No active giveaways"})
        )
        mock_http.get("https://www.cheapshark.com/api/1.0/deals").mock(
            return_value=httpx.Response(200, json=[])
        )
        mock_http.get("https://www.gamerpower.com/rss/pc").mock(
            return_value=httpx.Response(200, text="<rss><channel></channel></rss>")
        )
        empty_report = await pipeline.run(db_session, now=base_time + timedelta(hours=1))

    assert empty_report.expired_missing == 0
    skipped_audits = list(
        db_session.scalars(
            select(AuditLog).where(AuditLog.event_type == RECONCILE_SKIPPED_EVENT_TYPE)
        ).all()
    )
    assert any(
        isinstance(a.details, dict)
        and a.details.get("source") == "gamerpower"
        and a.details.get("reason") == "empty_snapshot"
        for a in skipped_audits
    )

    # Poll 4: Recovery GP snapshot confirms the outage RSS offer (as active DLC) + all 30 games.
    recovery_payload = [
        *full_gp_payload,
        {
            "id": 8999,
            "title": "New Outage RSS Bonus (Steam) Giveaway",
            "open_giveaway_url": "https://www.gamerpower.com/open/new-outage-rss-bonus",
            "platforms": "PC, Steam",
            "type": "DLC",
            "status": "Active",
            "end_date": gp_end,
        },
    ]
    with respx.mock() as mock_http:
        mock_http.get("https://www.gamerpower.com/api/giveaways").mock(
            return_value=httpx.Response(200, json=recovery_payload)
        )
        mock_http.get("https://www.cheapshark.com/api/1.0/deals").mock(
            return_value=httpx.Response(200, json=[])
        )
        mock_http.get("https://www.gamerpower.com/rss/pc").mock(
            return_value=httpx.Response(200, text=outage_rss)
        )
        recovery_report = await pipeline.run(db_session, now=base_time + timedelta(hours=1, minutes=30))

    assert recovery_report.skipped_unconfirmed_rss == 1  # Hellraid logged & skipped!
    assert recovery_report.end_dates_enriched == 1
    assert client.get("/api/games").json()["total"] == 31
    assert any(
        a.event_type == INGEST_SKIPPED_UNCONFIRMED_RSS_EVENT_TYPE
        for a in db_session.scalars(select(AuditLog)).all()
    )

    # Poll 5: Idempotent re-run produces 0 inserts and 0 expiries.
    with respx.mock() as mock_http:
        mock_http.get("https://www.gamerpower.com/api/giveaways").mock(
            return_value=httpx.Response(200, json=recovery_payload)
        )
        mock_http.get("https://www.cheapshark.com/api/1.0/deals").mock(
            return_value=httpx.Response(200, json=[])
        )
        mock_http.get("https://www.gamerpower.com/rss/pc").mock(
            return_value=httpx.Response(200, text="<rss><channel></channel></rss>")
        )
        idem_report = await pipeline.run(db_session, now=base_time + timedelta(hours=2))
    assert idem_report.inserted == 0
    assert idem_report.expired_missing == 0

    # Poll 6-7: Circuit breaker (>30% AND >10 -> 13/31 dropped out of 18 remaining) aborts + alerts admin!
    fake_admin_tg = _CapturingAdminTelegram()
    alerts = AdminAlertService(
        test_settings.model_copy(
            update={"enable_telegram": True, "telegram_admin_chat_id": "999999"}
        ),
        telegram_channel=fake_admin_tg,
        monotonic_clock=lambda: 100.0,
    )
    shrunk_payload = full_gp_payload[:18]  # 18 >= 31 * 0.40 (passes min_ratio) while dropping 13 (>30% AND >10)
    with respx.mock() as mock_http:
        mock_http.get("https://www.gamerpower.com/api/giveaways").mock(
            return_value=httpx.Response(200, json=shrunk_payload)
        )
        mock_http.get("https://www.cheapshark.com/api/1.0/deals").mock(
            return_value=httpx.Response(200, json=[])
        )
        mock_http.get("https://www.gamerpower.com/rss/pc").mock(
            return_value=httpx.Response(200, text="<rss><channel></channel></rss>")
        )
        await run_ingestion_job(factory, test_settings, admin_alerts=alerts)
        cb_report = await run_ingestion_job(factory, test_settings, admin_alerts=alerts)

    assert cb_report.reconcile_aborted is True
    assert cb_report.expired_missing == 0
    assert len(fake_admin_tg.messages) == 1
    assert "reconcile:circuit_breaker" in fake_admin_tg.messages[0]
    with factory() as session:
        assert session.query(Game).filter_by(status="active").count() == 31
        assert session.query(AuditLog).filter_by(event_type=RECONCILE_ABORTED_EVENT_TYPE).count() == 1
        assert session.query(AuditLog).filter_by(event_type=EXPIRED_MISSING_EVENT_TYPE).count() == 0
