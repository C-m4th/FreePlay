"""Step 8i v3 live-shaped ranking, parity, API, Q&A, alert isolation, and 30-entry agreement tests."""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app.ai.client import GeminiClient
from app.ai.prompts import build_compact_game_index
from app.ai.qa import GroundedQA
from app.channels.discord_channel import DiscordChannel
from app.channels.formatting import format_discord_latest, format_telegram_latest
from app.channels.telegram_channel import TelegramChannel
from app.core.config import Settings
from app.core.db import create_session_factory
from app.core.ranking import (
    DEFAULT_OFFER_RANK_ORDER,
    classify_offer,
    parse_offer_rank_order,
    rank_offers,
    reset_classifier_disagreement_count,
)
from app.core.rate_limit import SlidingWindowRateLimiter
from app.core.repositories import (
    AuditLogRepository,
    BroadcastLogRepository,
    GameRepository,
)
from app.main import create_app
from app.models.game import Game, utc_now
from tests.ai_fakes import FakeSDK, make_game, respond

FIXTURE_30_PATH = Path(__file__).parent / "fixtures" / "gamerpower_scrubbed_30.json"


class _TgMessageStub:
    def __init__(self, text: str = "") -> None:
        self.text = text
        self.replies: list[dict] = []

    async def reply_text(self, text: str, **kwargs) -> None:
        self.replies.append({"text": text, **kwargs})


def _tg_update(text: str = "") -> SimpleNamespace:
    msg = _TgMessageStub(text)
    return SimpleNamespace(
        effective_message=msg,
        effective_chat=SimpleNamespace(id=10101, type="private"),
    )


class _DiscordInteractionStub:
    def __init__(self) -> None:
        self.events: list[str] = []
        self.followup_messages: list[dict] = []
        self.user = SimpleNamespace(id=20202)
        self.response = SimpleNamespace(
            defer=AsyncMock(side_effect=lambda **_kw: self.events.append("defer"))
        )
        self.followup = SimpleNamespace(
            send=AsyncMock(side_effect=lambda **kw: self.followup_messages.append(kw))
        )


def _seed_live_shaped_catalog(session: Session, now) -> dict[str, int]:
    """Seed live-shaped rows (future relative end_dates so date-freeze checks stay green)."""
    shared_first_seen = now - timedelta(days=3)
    ids: dict[str, int] = {}

    # 5 full games directly from stores (Epic x3, itch.io x1, IndieGala x1) with identical first_seen
    specs = [
        ("bunnyhop", "Bunnyhop (Epic Games) Giveaway", "epic", "3886", now - timedelta(hours=10), now + timedelta(days=12)),
        ("pinlody", "PInlody Midnight Gold (Epic Games) Giveaway", "epic", "3877", now - timedelta(hours=20), now + timedelta(days=15)),
        ("wondering", "Wondering Heart (Epic Games) Giveaway", "epic", "3876", now - timedelta(hours=30), now + timedelta(days=15)),
        ("wisp", "Will Glow the Wisp (itchio) Giveaway", "pc", "1482", now - timedelta(hours=15), now + timedelta(days=16)),
        ("dieyoung", "Die Young (IndieGala) Giveaway", "drm-free", "3334", now - timedelta(hours=25), None),
        # 2 full-game keys (Steam)
        ("letterquest", "Letter Quest: Grimm's Journey Remastered Steam Key Giveaway", "steam", "3850", now - timedelta(hours=40), now + timedelta(days=5)),
        ("dwarven", "Dwarven Realms (Steam) Key Giveaway", "steam", "3851", now - timedelta(hours=4), None),
        # 2 DLC/store content
        ("memorypack", "3on3 FreeStyle: 10th Anniversary Memory Pack Steam Giveaway", "steam", "3868", now - timedelta(hours=2), now + timedelta(days=10)),
        ("wot", "World of Tanks Holiday Ops Bonus Code Giveaway", "pc", "3875", now - timedelta(hours=3), now + timedelta(days=20)),
        # 3 playtests/betas (Steam)
        ("zeroking", "Zero King (Beta) Steam Key Giveaway", "steam", "3895", now - timedelta(hours=1), None),
        ("chopshop", "Chop Shop Playtest (Steam) Key Giveaway", "steam", "3897", now - timedelta(hours=5), None),
        ("scallywags", "Scallywags Playtest Steam Key Giveaway", "steam", "3802", now - timedelta(hours=12), None),
        # 1 non_game (should always stay excluded everywhere)
        ("chrome_ext", "Giveaway Alerts Chrome Extension", "pc", "2409", now, None),
    ]

    api_types: dict[str, str] = {}
    api_pubs: dict[str, str] = {}
    slug_to_id: dict[str, str] = {}
    confirmed: list[int] = []

    for idx, (key, title, store, sid, pub_dt, end_dt) in enumerate(specs, start=1):
        desc = ""
        if key == "memorypack":
            desc = "Please note the base game 3on3 FreeStyle is required to enjoy this DLC content."
        elif key == "letterquest":
            desc = "Claim free Steam keys for Letter Quest via Fanatical!"
        elif key == "wot":
            desc = "Claim your free World of Tanks Holiday Ops Bonus Code!"
        elif key == "chrome_ext":
            desc = "With the GamerPower Giveaway Alerts Chrome Extension installed."
        row = make_game(
            session,
            id=idx,
            title=title,
            normalized_title=title.lower(),
            store=store,
            source="gamerpower",
            source_id=sid,
            claim_url=f"https://www.gamerpower.com/open/{key}-giveaway",
            description_raw=desc,
            worth="$9.99" if key in {"bunnyhop", "dwarven"} else None,
            end_date=end_dt,
            first_seen=shared_first_seen,
            ai_summary=None,
            ai_is_fallback=True,
        )
        ids[key] = row.id
        confirmed.append(row.id)
        slug_to_id[f"{key}-giveaway"] = sid
        api_pubs[sid] = pub_dt.isoformat()
        if key in {"memorypack", "wot"}:
            api_types[sid] = "DLC"
        elif key in {"zeroking", "chopshop", "scallywags"}:
            api_types[sid] = "Early Access"
        elif key == "chrome_ext":
            api_types[sid] = "Other"
        else:
            api_types[sid] = "Game"

    AuditLogRepository.record(
        session,
        event_type="reconcile.source_snapshot",
        actor="test",
        message="snapshot",
        details={
            "source": "gamerpower",
            "active_count": len(specs),
            "confirmed_game_ids": confirmed,
            "entry_types_by_id": api_types,
            "entry_published_by_id": api_pubs,
            "slug_to_id": slug_to_id,
        },
    )
    session.commit()
    return ids


async def test_v3_latest_steam_swap_epic_gog_and_non_decreasing_categories(
    test_settings: Settings,
    db_engine: Engine,
) -> None:
    """Verifies /latest top-5, swapped /steam order, Letter Quest > WoT, /epicgames, and /gog."""
    factory = create_session_factory(db_engine)
    now = utc_now().replace(microsecond=0)
    with factory() as session:
        ids = _seed_live_shaped_catalog(session, now)
        order_map = {cat: idx for idx, cat in enumerate(parse_offer_rank_order(test_settings.offer_rank_order))}

        # /latest (all stores): full_game_store fills top 5 ordered by published_date DESC (no playtest/DLC/non_game)
        all_page = GameRepository.list_ranked_games(
            session, store=None, sort="best", limit=50, now=now, settings=test_settings
        )
        assert ids["chrome_ext"] not in [r.game.id for r in all_page.items]
        rank_positions = [order_map[r.classification.category] for r in all_page.items]
        assert rank_positions == sorted(rank_positions)

        # Within each category, listed_time is non-increasing
        by_cat: dict[str, list] = {}
        for item in all_page.items:
            by_cat.setdefault(item.classification.category, []).append(item.listed_time)
        for times in by_cat.values():
            assert times == sorted(times, reverse=True)

        # Identical first_seen backlog orders strictly by API published_date DESC
        assert [r.game.id for r in all_page.items[:5]] == [
            ids["bunnyhop"],
            ids["wisp"],
            ids["pinlody"],
            ids["dieyoung"],
            ids["wondering"],
        ]
        # Keys rank above store_content: Letter Quest > World of Tanks Holiday Ops
        all_ids = [r.game.id for r in all_page.items]
        assert all_ids.index(ids["letterquest"]) < all_ids.index(ids["wot"])

        # Old OFFER_RANK_ORDER (store_content before full_game_key) reproduces the old behavior
        old_order = (
            "full_game_store,store_content,full_game_key,"
            "early_access,playtest_beta,trial_temporary,unclassified_game"
        )
        old_settings = test_settings.model_copy(update={"offer_rank_order": old_order})
        old_page = GameRepository.list_ranked_games(
            session, store=None, sort="best", limit=50, now=now, settings=old_settings
        )
        old_ids = [r.game.id for r in old_page.items]
        assert old_ids.index(ids["wot"]) < old_ids.index(ids["letterquest"])

        # Swapped /steam order: keys (Dwarven Realms, Letter Quest) -> DLC (3on3) -> playtests newest first
        steam_page = GameRepository.list_ranked_games(
            session, store="steam", sort="best", limit=50, now=now, settings=test_settings
        )
        assert [r.game.id for r in steam_page.items] == [
            ids["dwarven"],
            ids["letterquest"],
            ids["memorypack"],
            ids["zeroking"],
            ids["chopshop"],
            ids["scallywags"],
        ]
        assert steam_page.items[2].classification.short_label == "DLC (needs base game)"

        # Epic returns the 3 Epic full games
        epic_page = GameRepository.list_ranked_games(
            session, store="epic", sort="best", limit=50, now=now, settings=test_settings
        )
        assert [r.game.id for r in epic_page.items] == [
            ids["bunnyhop"],
            ids["pinlody"],
            ids["wondering"],
        ]

        # LIST_ORDER_WITHIN_RANK="store_then_time" groups steam -> epic -> other inside full_game_store
        store_mode_settings = test_settings.model_copy(
            update={"list_order_within_rank": "store_then_time"}
        )
        store_mode_page = GameRepository.list_ranked_games(
            session, store=None, sort="best", limit=5, now=now, settings=store_mode_settings
        )
        assert [r.game.id for r in store_mode_page.items] == [
            ids["bunnyhop"],
            ids["pinlody"],
            ids["wondering"],
            ids["wisp"],
            ids["dieyoung"],
        ]

        # LIST_SORT_MODE="ending_soon_then_newest" boosts offers ending within 48h inside their rank
        soon_settings = test_settings.model_copy(
            update={"list_sort_mode": "ending_soon_then_newest"}
        )
        soon_game = GameRepository.get_by_id(session, ids["wondering"])
        orig_end = soon_game.end_date
        soon_game.end_date = now + timedelta(hours=12)
        session.flush()
        soon_page = GameRepository.list_ranked_games(
            session, store="epic", sort="best", limit=5, now=now, settings=soon_settings
        )
        assert soon_page.items[0].game.id == ids["wondering"]
        soon_game.end_date = orig_end
        session.flush()

    # Telegram / Discord caps, /gog empty message, and "Also available" hint
    tg_settings = test_settings.model_copy(
        update={"telegram_channel_id": "@FreePlayAlerts", "telegram_list_max_items": 6}
    )
    dc_settings = test_settings.model_copy(
        update={"discord_channel_id": "123456789012345678", "discord_list_max_items": 5}
    )
    tg = TelegramChannel(tg_settings, session_factory=factory)
    dc = DiscordChannel(
        dc_settings,
        session_factory=factory,
        rate_limiter=SlidingWindowRateLimiter(max_requests=50, window_seconds=60.0),
    )

    # /gog empty message
    up_gog = _tg_update()
    await tg.handle_gog(up_gog, SimpleNamespace(args=[]))
    assert "no active GOG giveaways" in up_gog.effective_message.replies[0]["text"]

    # Parity: /latest steam == /steam == typed "free steam" on both platforms
    up_st = _tg_update()
    up_ls = _tg_update()
    up_dm = _tg_update("free steam")
    await tg.handle_steam(up_st, SimpleNamespace(args=[]))
    await tg.handle_latest(up_ls, SimpleNamespace(args=["steam"]))
    await tg.handle_dm_question(up_dm, SimpleNamespace(args=[]))
    assert (
        up_st.effective_message.replies[0]["text"]
        == up_ls.effective_message.replies[0]["text"]
        == up_dm.effective_message.replies[0]["text"]
    )
    assert "DLC (needs base game)" in up_st.effective_message.replies[0]["text"]

    ix_st, ix_ls, ix_ask = _DiscordInteractionStub(), _DiscordInteractionStub(), _DiscordInteractionStub()
    await dc.handle_steam(ix_st)
    await dc.handle_latest(ix_ls, store="steam")
    await dc.handle_ask(ix_ask, "free steam")
    assert (
        ix_st.followup_messages[0]["embed"].to_dict()
        == ix_ls.followup_messages[0]["embed"].to_dict()
        == ix_ask.followup_messages[0]["embed"].to_dict()
    )
    steam_embed = ix_st.followup_messages[0]["embed"]
    assert len([f for f in steam_embed.fields if f.name != "\u200b"]) == 5
    assert "Also available: 1 playtest/beta (try /latest steam playtests)." in (
        steam_embed.fields[-1].value or ""
    )

    # Category words route deterministically (0 Gemini calls)
    for query, expected_title in (
        ("show playtests", "Zero King"),
        ("dlc", "3on3 FreeStyle"),
        ("keys", "Dwarven Realms"),
    ):
        ix_cat = _DiscordInteractionStub()
        await dc.handle_ask(ix_cat, query)
        assert expected_title in str(ix_cat.followup_messages[0]["embed"].to_dict())

    up_cat = _tg_update()
    await tg.handle_latest(up_cat, SimpleNamespace(args=["steam", "keys"]))
    cat_txt = up_cat.effective_message.replies[0]["text"]
    assert "Dwarven Realms" in cat_txt and "Letter Quest" in cat_txt
    assert "3on3 FreeStyle" not in cat_txt


async def test_api_sort_category_qa_index_template_summary_and_alerts_non_game_only(
    test_settings: Settings,
    db_engine: Engine,
) -> None:
    """Tests GET /api/games sort/category, Q&A index order, concise list template, and alert order."""
    factory = create_session_factory(db_engine)
    now = utc_now().replace(microsecond=0)
    with factory() as session:
        ids = _seed_live_shaped_catalog(session, now)
        # Missing-snapshot fallback test on a clean ranking call
        games = [GameRepository.get_by_id(session, ids["dwarven"]), GameRepository.get_by_id(session, ids["wot"])]
        fb_ranked = rank_offers(games, now=now, api_types=None, listed_times=None)
        assert fb_ranked[0].game.id == ids["dwarven"]
        assert fb_ranked[0].listed_time_source == "first_seen"

        # Concise list template omits retail worth & end_date already rendered on the line
        dwarven_game = GameRepository.get_by_id(session, ids["dwarven"])
        tg_list = format_telegram_latest([dwarven_game])
        dc_list = format_discord_latest([dwarven_game])
        assert tg_list.count("$9.99") == 1
        assert dc_list.fields[0].value.count("$9.99") == 1

        # Q&A index carries category & category_label ordered best-first
        ranked_page = GameRepository.list_ranked_games(session, limit=50, now=now, settings=test_settings)
        q_index = build_compact_game_index(
            [r.game for r in ranked_page.items],
            classifications={r.game.id: r.classification for r in ranked_page.items},
        )
        assert q_index[0]["title"] == "Bunnyhop (Epic Games) Giveaway"
        assert q_index[0]["category"] == "full_game_store"
        assert any(e.get("needs_base_game") is True for e in q_index)

        # Broadcast alerts: oldest-first order untouched, ONLY non_game excluded
        pending = BroadcastLogRepository.list_pending_games_for_channels(
            session,
            channel_names=["telegram"],
            now=now,
            max_age_hours=240,
            limit=20,
        )
        pending_ids = [g.id for g in pending]
        assert ids["chrome_ext"] not in pending_ids
        assert len(pending_ids) == 12

        # GroundedQA category word runs 0 Gemini calls
        sdk = FakeSDK(respond('{"status":"off_topic","answer":"bad","cited_fields":[]}'))
        qa = GroundedQA(test_settings, GeminiClient(test_settings, sdk_client=sdk))
        qa_res = await qa.answer(session, question="show playtests")
        assert qa_res.status == "answered"
        assert "Zero King" in qa_res.answer
        assert sdk.calls == []

    # FastAPI GET /api/games sort=best vs sort=newest vs category=...
    app = create_app(test_settings)
    app.state.session_factory = factory
    from app.core.db import get_db

    def _override_db():
        with factory() as s:
            yield s

    app.dependency_overrides[get_db] = _override_db
    with TestClient(app) as client:
        best = client.get("/api/games?sort=best&limit=5").json()
        assert best["total"] == 12
        assert best["items"][0]["id"] == ids["bunnyhop"]
        assert best["items"][0]["offer_category"] == "full_game_store"
        assert best["items"][0]["offer_category_label"] == "Full game"

        newest = client.get("/api/games?sort=newest&limit=5").json()
        # Chronological newest across all categories starts with Zero King (published -1h), not Bunnyhop (-10h)
        assert newest["items"][0]["id"] == ids["zeroking"]

        ending = client.get("/api/games?sort=ending&limit=5").json()
        # Soonest-ending offer surfaces first (letterquest +5d < memorypack +10d < bunnyhop +12d)
        assert [item["id"] for item in ending["items"][:3]] == [
            ids["letterquest"],
            ids["memorypack"],
            ids["bunnyhop"],
        ]

        dlc_only = client.get("/api/games?category=store_content").json()
        assert dlc_only["total"] == 2
        assert all(item["offer_category"] == "store_content" for item in dlc_only["items"])
        assert any(item["needs_base_game"] is True for item in dlc_only["items"])

        bad = client.get("/api/games?category=not_real")
        assert bad.status_code == 400


def test_30_entry_scrubbed_gamerpower_heuristic_vs_api_agreement() -> None:
    """Measures heuristic-vs-API agreement rate across 30 real scrubbed GamerPower entries."""
    reset_classifier_disagreement_count()
    entries = json.loads(FIXTURE_30_PATH.read_text(encoding="utf-8"))
    assert len(entries) == 30

    agreed = 0
    disagreements: list[tuple[int, str, str, str, str]] = []
    for entry in entries:
        game = Game(
            id=entry["id"],
            title=entry["title"],
            normalized_title=entry["title"].lower(),
            store="pc",
            source="gamerpower",
            source_id=str(entry["id"]),
            claim_url=entry["open_giveaway_url"],
            claim_url_hash=f"{entry['id']:064d}",
            description_raw=entry["description"],
            worth=None if entry["worth"] == "N/A" else entry["worth"],
            genres=[],
            platforms=[p.strip() for p in entry["platforms"].split(",") if p.strip()],
            first_seen=utc_now(),
            updated_at=utc_now(),
            status="active",
        )
        res = classify_offer(game, api_type=entry["type"])
        if res.disagreed:
            disagreements.append(
                (entry["id"], entry["title"], entry["type"], res.heuristic_category or "", res.category)
            )
        else:
            agreed += 1

        if entry["id"] == 2409:
            assert res.category == "non_game"
        if entry["id"] == 3891:
            assert res.category == "store_content"
            assert res.needs_base_game is False
        if entry["id"] == 3868:
            assert res.category == "store_content"
            assert res.needs_base_game is True

    agreement_rate = agreed / len(entries)
    assert agreement_rate >= 0.75, (
        f"Heuristic-vs-API agreement dropped to {agreement_rate:.1%} ({agreed}/30): {disagreements}"
    )
    assert DEFAULT_OFFER_RANK_ORDER[0] == "full_game_store"
