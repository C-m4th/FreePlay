"""Tests for Slice 1 portal API fields, parity, search/filter bounds, security headers, JWT guard, and SPA serving."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app.ai.disclaimer import AI_DISCLAIMER, TEMPLATE_DISCLAIMER
from app.ai.fallback import format_end_date
from app.channels.formatting import format_discord_latest, format_telegram_latest
from app.core.config import DEFAULT_JWT_PLACEHOLDER, Settings
from app.core.display import (
    resolve_discord_invite_url,
    resolve_platform_display,
    sanitize_claim_url,
    sanitize_image_url,
)
from app.core.ranking import classify_offer
from app.core.repositories import AuditLogRepository
from app.main import PORTAL_CSP, create_app
from app.models.game import Game, utc_now
from app.schemas.game import GameRead
from tests.ai_fakes import make_game


def _seed_slice1_fixture_games(session: Session, now: datetime) -> dict[str, Game]:
    """Seed live-shaped giveaways across all stores, categories, and summary modes."""
    games: dict[str, Game] = {}
    games["steam_ai"] = make_game(
        session,
        id=101,
        title="Orbit Drift (Steam) Giveaway",
        normalized_title="orbit drift",
        store="steam",
        source="gamerpower",
        source_id="gp-101",
        claim_url="https://www.gamerpower.com/open/orbit-drift",
        image_url="https://cdn.example.com/orbit.png",
        description_raw="Fast arcade space racer on Steam.",
        worth="$14.99",
        genres=["Action", "Racing"],
        platforms=["PC", "Steam"],
        end_date=now + timedelta(hours=3, minutes=30),
        first_seen=now - timedelta(hours=4),
        ai_summary="Race nimble fighters across orbital rings in solo and local time-trial modes.",
        ai_is_fallback=False,
    )
    games["epic_fb"] = make_game(
        session,
        id=102,
        title="Meadow Keep (Epic Games) Giveaway",
        normalized_title="meadow keep",
        store="epic",
        source="cheapshark",
        source_id="cs-102",
        claim_url="https://www.cheapshark.com/redirect?dealID=meadow%2F1",
        image_url=None,
        description_raw="Build a cozy valley village.",
        worth="$19.99",
        genres=["Strategy", "Indie"],
        platforms=["PC", "Epic Games Store"],
        end_date=now + timedelta(days=6),
        first_seen=now - timedelta(hours=5),
        ai_summary=None,
        ai_is_fallback=True,
    )
    games["gog_ungrounded"] = make_game(
        session,
        id=103,
        title="Vault Runner (GOG) Giveaway",
        normalized_title="vault runner",
        store="gog",
        source="rss",
        source_id="https://www.gamerpower.com/vault-runner",
        source_attribution="GamerPower (https://www.gamerpower.com)",
        claim_url="https://www.gamerpower.com/vault-runner",
        description_raw="Classic dungeon crawler.",
        worth="$9.99",
        genres=["RPG"],
        platforms=["PC", "GOG"],
        end_date=None,
        first_seen=now - timedelta(hours=6),
        ai_summary="Claim this dungeon crawler free until December 6 before it leaves the store.",
        ai_is_fallback=False,
    )
    games["itch_derived"] = make_game(
        session,
        id=104,
        title="Signal Lamp (itchio) Giveaway",
        normalized_title="signal lamp",
        store="pc",
        source="gamerpower",
        source_id="gp-104",
        claim_url="https://www.gamerpower.com/open/signal-lamp",
        worth="$4.99",
        genres=["Adventure"],
        platforms=["PC"],
        end_date=now + timedelta(days=4),
        first_seen=now - timedelta(hours=7),
        ai_summary="Guide lost ships along misty cliffs using light puzzles and Morse cues.",
        ai_is_fallback=False,
    )
    games["indiegala_derived"] = make_game(
        session,
        id=105,
        title="Rusty Harbor (IndieGala) Giveaway",
        normalized_title="rusty harbor",
        store="drm-free",
        source="gamerpower",
        source_id="gp-105",
        claim_url="https://www.gamerpower.com/open/rusty-harbor",
        worth="$5.99",
        genres=["Puzzle"],
        platforms=["PC", "DRM-free"],
        end_date=None,
        first_seen=now - timedelta(hours=8),
        ai_summary=None,
        ai_is_fallback=True,
    )
    games["stove_derived"] = make_game(
        session,
        id=106,
        title="Lantern Tide (Stove) Giveaway",
        normalized_title="lantern tide",
        store="pc",
        source="gamerpower",
        source_id="gp-106",
        claim_url="https://www.gamerpower.com/open/lantern-tide",
        worth="$7.99",
        genres=["Simulation"],
        platforms=["PC", "Stove"],
        end_date=now + timedelta(days=9),
        first_seen=now - timedelta(hours=9),
        ai_summary=None,
        ai_is_fallback=True,
    )
    games["xbox"] = make_game(
        session,
        id=107,
        title="Pixel Rover (Xbox) Giveaway",
        normalized_title="pixel rover",
        store="pc",
        source="gamerpower",
        source_id="gp-107",
        claim_url="https://www.gamerpower.com/open/pixel-rover-xbox",
        worth="$4.49",
        genres=["Action"],
        platforms=["PC", "Xbox Series X|S", "Xbox One"],
        end_date=None,
        first_seen=now - timedelta(hours=10),
        ai_summary="Drive a compact rover across low-gravity craters with snappy retro physics.",
        ai_is_fallback=False,
    )
    games["dlc_needs_base"] = make_game(
        session,
        id=108,
        title="Star Guild: Winter Pack DLC Giveaway",
        normalized_title="star guild winter pack dlc",
        store="steam",
        source="gamerpower",
        source_id="gp-108",
        claim_url="https://www.gamerpower.com/open/star-guild-winter-pack",
        description_raw="Includes cosmetic gear. Requires the base game Star Guild on Steam.",
        worth="$9.99",
        genres=["Action"],
        platforms=["PC", "Steam"],
        end_date=now + timedelta(days=8),
        first_seen=now - timedelta(hours=11),
        ai_summary=None,
        ai_is_fallback=True,
    )
    games["generic_pc"] = make_game(
        session,
        id=109,
        title="100% Free Percent_Wildcard Edition",
        normalized_title="100 free percent wildcard edition",
        store="pc",
        source="gamerpower",
        source_id="gp-109",
        claim_url="https://www.gamerpower.com/open/percent-wildcard",
        description_raw="A quirky test game with literal % and _ characters.",
        worth=None,
        genres=["Indie"],
        platforms=["PC"],
        end_date=None,
        first_seen=now - timedelta(hours=12),
        ai_summary=None,
        ai_is_fallback=True,
    )
    games["key_offer"] = make_game(
        session,
        id=110,
        title="Crimson Beacon Steam Key Giveaway",
        normalized_title="crimson beacon steam key",
        store="steam",
        source="gamerpower",
        source_id="gp-110",
        claim_url="https://www.gamerpower.com/open/crimson-beacon-key",
        description_raw="Redeem your Steam key via Fanatical while supplies last.",
        worth="$11.99",
        genres=["Action"],
        platforms=["PC", "Steam"],
        end_date=now + timedelta(days=3),
        first_seen=now - timedelta(hours=13),
        ai_summary=None,
        ai_is_fallback=True,
    )
    games["early_access"] = make_game(
        session,
        id=111,
        title="Cinder Forge Early Access Giveaway",
        normalized_title="cinder forge early access",
        store="steam",
        source="gamerpower",
        source_id="gp-111",
        claim_url="https://www.gamerpower.com/open/cinder-forge",
        description_raw="Early access crafting sandbox.",
        platforms=["PC", "Steam"],
        end_date=now + timedelta(days=5),
        first_seen=now - timedelta(hours=14),
        ai_summary=None,
        ai_is_fallback=True,
    )
    games["trial"] = make_game(
        session,
        id=112,
        title="Harbor Tactics Free Weekend Giveaway",
        normalized_title="harbor tactics free weekend",
        store="ubisoft",
        source="gamerpower",
        source_id="gp-112",
        claim_url="https://www.gamerpower.com/open/harbor-tactics-weekend",
        description_raw="Play free all weekend on Ubisoft Connect.",
        platforms=["PC", "Ubisoft Connect"],
        end_date=now + timedelta(days=2),
        first_seen=now - timedelta(hours=15),
        ai_summary=None,
        ai_is_fallback=True,
    )
    games["playtest"] = make_game(
        session,
        id=113,
        title="Echo Quarry Playtest (Steam) Giveaway",
        normalized_title="echo quarry playtest",
        store="steam",
        source="gamerpower",
        source_id="gp-113",
        claim_url="https://www.gamerpower.com/open/echo-quarry-playtest",
        description_raw="Join the closed playtest on Steam.",
        platforms=["PC", "Steam"],
        end_date=None,
        first_seen=now - timedelta(hours=16),
        ai_summary=None,
        ai_is_fallback=True,
    )
    AuditLogRepository.record(
        session,
        event_type="reconcile.source_snapshot",
        actor="scheduler",
        message="Confirm RSS GamerPower fixture row",
        details={
            "source": "gamerpower",
            "confirmed_game_ids": [games["gog_ungrounded"].id],
        },
    )
    session.commit()
    return games


def test_gameread_display_fields_and_url_sanitization(
    client: TestClient,
    db_session: Session,
) -> None:
    """GameRead exposes ready-to-render fields, shields ungrounded dates, and sanitizes URLs."""
    now = utc_now().replace(microsecond=0)
    games = _seed_slice1_fixture_games(db_session, now)

    resp = client.get("/api/games", params={"limit": 50})
    assert resp.status_code == 200
    body = resp.json()
    assert set(body.keys()) == {"items", "total"}
    assert body["total"] == len(games)
    by_id = {item["id"]: item for item in body["items"]}

    steam = by_id[games["steam_ai"].id]
    assert steam["store_display"] == "Steam"
    assert steam["platform_display"] == "PC"
    assert steam["end_date_iso"].endswith("Z")
    assert steam["end_date_display"] == format_end_date(games["steam_ai"].end_date)
    assert steam["summary_display"] == games["steam_ai"].ai_summary
    assert steam["summary_is_fallback"] is False
    assert steam["summary_label"] == AI_DISCLAIMER
    assert steam["summary_badge"] == "AI summary"
    assert steam["is_gamerpower_attributed"] is True
    assert steam["source_label"] == "GamerPower"

    epic = by_id[games["epic_fb"].id]
    assert epic["store_display"] == "Epic Games Store"
    assert epic["platform_display"] == "PC"
    assert epic["summary_is_fallback"] is True
    assert epic["summary_label"] == TEMPLATE_DISCLAIMER
    assert epic["summary_badge"] == "Store data"
    assert epic["is_gamerpower_attributed"] is False
    assert epic["source_label"] == "CheapShark"

    # Ungrounded date in stored ai_summary must fall back to store-data template.
    gog = by_id[games["gog_ungrounded"].id]
    assert gog["summary_is_fallback"] is True
    assert gog["summary_badge"] == "Store data"
    assert gog["summary_label"] == TEMPLATE_DISCLAIMER
    assert "December 6" not in gog["summary_display"]
    assert gog["end_date_iso"] is None
    assert gog["end_date_display"] == "Limited time"
    assert gog["is_gamerpower_attributed"] is True
    assert gog["source_label"] == "RSS Feed"

    # Generic PC/DRM-free title derivations and redundant platform suppression.
    assert by_id[games["itch_derived"].id]["store_display"] == "itch.io"
    assert by_id[games["itch_derived"].id]["platform_display"] == "PC"
    assert by_id[games["indiegala_derived"].id]["store_display"] == "IndieGala"
    assert by_id[games["stove_derived"].id]["store_display"] == "Stove"
    assert by_id[games["xbox"].id]["store_display"] == "Microsoft Store (Xbox)"
    assert by_id[games["xbox"].id]["platform_display"] == "PC, Xbox Series X|S, Xbox One"
    assert by_id[games["generic_pc"].id]["store_display"] == "PC"
    assert by_id[games["generic_pc"].id]["platform_display"] is None
    assert by_id[games["dlc_needs_base"].id]["offer_category_label"] == "DLC (needs base game)"
    assert by_id[games["dlc_needs_base"].id]["needs_base_game"] is True
    assert by_id[games["key_offer"].id]["offer_category"] == "full_game_key"
    assert by_id[games["playtest"].id]["offer_category"] == "playtest_beta"

    # Direct URL validator checks for unsafe schemes.
    assert sanitize_claim_url("http://insecure.example/deal") is None
    assert sanitize_claim_url("javascript:alert(1)") is None
    assert sanitize_claim_url("https://user:pass@example.com/deal") is None
    assert sanitize_claim_url("https://www.gamerpower.com/open/ok") == "https://www.gamerpower.com/open/ok"
    assert sanitize_image_url("/demo/banner.svg") == "/demo/banner.svg"
    assert sanitize_image_url("//evil.example/a.png") is None
    assert sanitize_image_url("/../secret.txt") is None
    assert sanitize_image_url("http://insecure.example/img.png") is None
    assert sanitize_image_url("https://cdn.example.com/img.png") == "https://cdn.example.com/img.png"

    unsafe_game = make_game(
        db_session,
        id=199,
        title="Unsafe Link Test",
        normalized_title="unsafe link test",
        store="steam",
        source="rss",
        source_id="rss-199",
        claim_url="http://insecure.example/deal",
        image_url="javascript:alert(1)",
        source_attribution="RSS (other.example)",
        platforms=["PC", "Steam"],
    )
    db_session.commit()
    detail = client.get(f"/api/games/{unsafe_game.id}").json()
    assert detail["claim_url"] is None
    assert detail["image_url"] is None
    assert detail["is_gamerpower_attributed"] is False


def test_api_display_fields_match_telegram_and_discord_list_formatters(
    db_session: Session,
) -> None:
    """Parity test: GameRead fields equal Telegram and Discord list formatter outputs."""
    now = utc_now().replace(microsecond=0)
    games = _seed_slice1_fixture_games(db_session, now)
    sample = [
        games["steam_ai"],
        games["epic_fb"],
        games["gog_ungrounded"],
        games["dlc_needs_base"],
        games["xbox"],
    ]
    classifications = {g.id: classify_offer(g) for g in sample}

    tg_html = format_telegram_latest(sample, total=len(sample), classifications=classifications)
    dc_embed = format_discord_latest(sample, total=len(sample), classifications=classifications)
    dc_by_idx = [field.value or "" for field in dc_embed.fields]

    for idx, game in enumerate(sample):
        api_item = GameRead.from_classification(game, classifications[game.id])
        # Store display parity (hidden only when store equals platform, e.g., generic PC)
        assert api_item.store_display in tg_html
        assert f"**{api_item.store_display}**" in dc_by_idx[idx]
        # Category badge parity
        assert api_item.offer_category_label in tg_html
        assert api_item.offer_category_label in dc_by_idx[idx]
        # Summary text parity (Telegram HTML & Discord Markdown)
        assert api_item.summary_display in tg_html
        assert api_item.summary_display in dc_by_idx[idx]
        # Disclaimer parity: AI vs store-data label matches bot output rule
        assert api_item.summary_label in (AI_DISCLAIMER, TEMPLATE_DISCLAIMER)
        if api_item.summary_is_fallback:
            assert api_item.summary_label == TEMPLATE_DISCLAIMER
        else:
            assert api_item.summary_label == AI_DISCLAIMER

    # Pure store-data list must carry TEMPLATE_DISCLAIMER on both bots and API items.
    fb_only = [games["epic_fb"], games["dlc_needs_base"]]
    fb_cls = {g.id: classify_offer(g) for g in fb_only}
    fb_tg = format_telegram_latest(fb_only, total=2, classifications=fb_cls)
    fb_dc = format_discord_latest(fb_only, total=2, classifications=fb_cls)
    for g in fb_only:
        item = GameRead.from_classification(g, fb_cls[g.id])
        assert item.summary_label in fb_tg
        assert item.summary_label == (fb_dc.footer.text or "")

    # Pure AI list must carry AI_DISCLAIMER on both bots and API items.
    ai_only = [games["steam_ai"], games["xbox"]]
    ai_cls = {g.id: classify_offer(g) for g in ai_only}
    ai_tg = format_telegram_latest(ai_only, total=2, classifications=ai_cls)
    ai_dc = format_discord_latest(ai_only, total=2, classifications=ai_cls)
    for g in ai_only:
        item = GameRead.from_classification(g, ai_cls[g.id])
        assert item.summary_label in ai_tg
        assert item.summary_label == (ai_dc.footer.text or "")


def test_games_api_search_wildcards_multi_category_store_buckets_and_limits(
    client: TestClient,
    db_session: Session,
) -> None:
    """GET /api/games enforces limit<=50, q<=100, literal SQL wildcards, multi-category, and store buckets."""
    now = utc_now().replace(microsecond=0)
    games = _seed_slice1_fixture_games(db_session, now)

    assert client.get("/api/games", params={"limit": 51}).status_code == 422
    assert client.get("/api/games", params={"q": "x" * 101}).status_code == 422
    assert client.get("/api/games", params={"category": "early_access,invalid_cat"}).status_code == 400

    # Multi-category tab (Early access/Trials)
    combo = client.get("/api/games", params={"category": "early_access,trial_temporary"}).json()
    assert combo["total"] == 2
    assert {item["id"] for item in combo["items"]} == {
        games["early_access"].id,
        games["trial"].id,
    }

    # Microsoft Store chip matches (Xbox) PC rows
    ms_resp = client.get("/api/games", params={"store": "microsoft"}).json()
    assert [item["id"] for item in ms_resp["items"]] == [games["xbox"].id]

    # Others chip captures stores outside the 7 primary chips (ubisoft, generic pc)
    other_resp = client.get("/api/games", params={"store": "other"}).json()
    assert {item["id"] for item in other_resp["items"]} == {
        games["trial"].id,
        games["generic_pc"].id,
    }

    # Unknown store slug still returns empty list
    assert client.get("/api/games", params={"store": "unknown-store"}).json() == {
        "items": [],
        "total": 0,
    }

    # Literal % and _ wildcards match only the game containing them (both active_only modes)
    pct_active = client.get("/api/games", params={"q": "100%"}).json()
    assert [item["id"] for item in pct_active["items"]] == [games["generic_pc"].id]
    pct_all = client.get("/api/games", params={"q": "100%", "active_only": "false"}).json()
    assert [item["id"] for item in pct_all["items"]] == [games["generic_pc"].id]
    under_all = client.get("/api/games", params={"q": "Percent_Wild", "active_only": "false"}).json()
    assert [item["id"] for item in under_all["items"]] == [games["generic_pc"].id]
    just_pct = client.get("/api/games", params={"q": "%%%", "active_only": "false"}).json()
    assert just_pct == {"items": [], "total": 0}


def test_platform_display_and_discord_invite_validation() -> None:
    """Platform display strips redundant stores and Discord invites validate strictly."""
    assert resolve_platform_display(["PC", "Steam"], "steam", "Game (Steam)") == "PC"
    assert resolve_platform_display(["PC"], "pc", "Game") is None
    assert resolve_platform_display(["PC", "Epic Games Store"], "epic", "Game") == "PC"
    assert (
        resolve_platform_display(["PC", "Xbox Series X|S"], "pc", "Game (Xbox)")
        == "PC, Xbox Series X|S"
    )
    assert resolve_platform_display([], "steam", "Game") == "PC"
    assert resolve_platform_display([], "pc", "Game") is None

    assert resolve_discord_invite_url("https://discord.gg/FreePlay123") == "https://discord.gg/FreePlay123"
    assert (
        resolve_discord_invite_url("https://discord.com/invite/abc-DEF_9")
        == "https://discord.com/invite/abc-DEF_9"
    )
    for bad in (
        None,
        "",
        "http://discord.gg/FreePlay123",
        "https://discord.gg/FreePlay123?utm=1",
        "https://evil.example/invite/abc",
        "https://discord.com/channels/123/456",
        "https://discord.gg/a",
    ):
        assert resolve_discord_invite_url(bad) is None


def test_portal_config_endpoint_and_security_headers(
    test_settings: Settings,
    db_engine: Engine,
    db_session: Session,
) -> None:
    """GET /api/portal/config returns safe metadata, last_checked_at, and security headers."""
    poll_ts = datetime(2026, 12, 20, 10, 15, 0, tzinfo=UTC)
    AuditLogRepository.record(
        db_session,
        event_type="ingestion.poll",
        actor="scheduler",
        message="Poll completed",
    )
    db_session.flush()
    # Explicitly assign created_at to verify ISO UTC formatting cleanly.
    from sqlalchemy import select

    from app.models.audit_log import AuditLog

    row = db_session.scalars(select(AuditLog)).one()
    row.created_at = poll_ts
    db_session.commit()

    settings = test_settings.model_copy(
        update={
            "discord_invite_url": "https://discord.gg/FreePlayTest",
            "telegram_channel_id": "@FreePlayAlerts",
            "gemini_api_key": "super-secret-gemini-value-999",
            "gemini_model": "gemini-3.5-flash-lite",
        }
    )
    app = create_app(custom_settings=settings, db_engine=db_engine)
    with TestClient(app) as local_client:
        resp = local_client.get("/api/portal/config")
        assert resp.status_code == 200
        body = resp.json()
        assert body["app_name"] == "FreePlay-Test"
        assert body["demo_mode"] is False
        assert body["ai_configured"] is True
        assert body["gamerpower_url"] == "https://www.gamerpower.com"
        assert body["telegram_channel_url"] == "https://t.me/FreePlayAlerts"
        assert body["discord_invite_url"] == "https://discord.gg/FreePlayTest"
        assert body["last_checked_at"] == "2026-12-20T10:15:00Z"
        assert body["last_checked_display"] == "December 20, 2026 10:15 UTC"
        assert [c["id"] for c in body["categories"]] == [
            "all",
            "full_games",
            "keys",
            "dlc",
            "playtests",
            "early_trials",
        ]
        assert [s["slug"] for s in body["stores"]] == [
            "steam",
            "epic",
            "gog",
            "itch",
            "indiegala",
            "stove",
            "microsoft",
            "other",
        ]
        assert "super-secret-gemini-value-999" not in resp.text
        assert settings.jwt_secret_key not in resp.text

        # Verify security headers on API & health endpoints
        for path in ("/api/portal/config", "/api/games", "/health"):
            res = local_client.get(path)
            assert res.headers["x-content-type-options"] == "nosniff"
            assert res.headers["referrer-policy"] == "strict-origin-when-cross-origin"
            assert res.headers["x-frame-options"] == "DENY"
            assert res.headers["content-security-policy"] == PORTAL_CSP

    # Unset/invalid Discord invite returns None so UI hides the link cleanly.
    bad_invite = test_settings.model_copy(update={"discord_invite_url": "http://evil.example/dc"})
    app_no_dc = create_app(custom_settings=bad_invite, db_engine=db_engine)
    with TestClient(app_no_dc) as local_client:
        assert local_client.get("/api/portal/config").json()["discord_invite_url"] is None


def test_startup_jwt_guard_blocks_placeholder_outside_demo_mode(
    test_settings: Settings,
    db_engine: Engine,
) -> None:
    """Server refuses to start with placeholder or empty JWT secret unless DEMO_MODE=true."""
    bad_settings = test_settings.model_copy(
        update={"jwt_secret_key": DEFAULT_JWT_PLACEHOLDER, "demo_mode": False}
    )
    with (
        pytest.raises(RuntimeError, match="JWT_SECRET_KEY"),
        TestClient(create_app(custom_settings=bad_settings, db_engine=db_engine)),
    ):
        pass

    empty_settings = test_settings.model_copy(update={"jwt_secret_key": "   ", "demo_mode": False})
    with (
        pytest.raises(RuntimeError, match="JWT_SECRET_KEY"),
        TestClient(create_app(custom_settings=empty_settings, db_engine=db_engine)),
    ):
        pass

    demo_settings = test_settings.model_copy(
        update={"jwt_secret_key": DEFAULT_JWT_PLACEHOLDER, "demo_mode": True}
    )
    with TestClient(create_app(custom_settings=demo_settings, db_engine=db_engine)) as ok_client:
        assert ok_client.get("/health").status_code == 200


def test_spa_serving_fallback_and_api_404_isolation(
    test_settings: Settings,
    db_engine: Engine,
    tmp_path: Path,
) -> None:
    """Built frontend/dist serves SPA routes while unknown /api/* return JSON 404."""
    dist_dir = tmp_path / "dist"
    assets_dir = dist_dir / "assets"
    assets_dir.mkdir(parents=True)
    (dist_dir / "index.html").write_text("<!doctype html><html><body>FreePlay SPA</body></html>", encoding="utf-8")
    (dist_dir / "favicon.svg").write_text("<svg></svg>", encoding="utf-8")
    (assets_dir / "app.js").write_text("console.log('ok');", encoding="utf-8")
    outside_secret = tmp_path / "secret.txt"
    outside_secret.write_text("do-not-expose", encoding="utf-8")

    app = create_app(
        custom_settings=test_settings,
        db_engine=db_engine,
        frontend_dist_dir=dist_dir,
    )

    @app.get("/api/_post-create-probe")
    def _post_create_probe() -> dict[str, bool]:
        return {"ok": True}

    with TestClient(app) as spa_client:
        post_route = spa_client.get("/api/_post-create-probe")
        assert post_route.status_code == 200
        assert post_route.json() == {"ok": True}

        root = spa_client.get("/", headers={"Accept": "text/html"})
        assert root.status_code == 200
        assert "FreePlay SPA" in root.text
        assert root.headers["content-security-policy"] == PORTAL_CSP

        admin_route = spa_client.get("/admin/login", headers={"Accept": "text/html"})
        assert admin_route.status_code == 200
        assert "FreePlay SPA" in admin_route.text

        # Non-HTML requests or file-extension paths must NOT receive index.html.
        admin_json = spa_client.get("/admin/login", headers={"Accept": "application/json"})
        assert admin_json.status_code == 404
        assert "FreePlay SPA" not in admin_json.text

        devtools_probe = spa_client.get("/.well-known/appspecific/com.chrome.devtools.json")
        assert devtools_probe.status_code == 404
        devtools_html = spa_client.get(
            "/.well-known/appspecific/com.chrome.devtools.json",
            headers={"Accept": "text/html"},
        )
        assert devtools_html.status_code == 404

        missing_asset = spa_client.get("/assets/missing.js")
        assert missing_asset.status_code == 404

        missing_ext = spa_client.get("/missing.json", headers={"Accept": "text/html"})
        assert missing_ext.status_code == 404

        asset = spa_client.get("/assets/app.js")
        assert asset.status_code == 200
        assert "console.log('ok')" in asset.text

        icon = spa_client.get("/favicon.svg")
        assert icon.status_code == 200
        assert "<svg>" in icon.text

        missing_api = spa_client.get("/api/does-not-exist")
        assert missing_api.status_code == 404
        assert missing_api.headers["content-type"].startswith("application/json")
        assert missing_api.json() == {"detail": "Not Found"}

        traversal = spa_client.get("/..%2Fsecret.txt")
        assert "do-not-expose" not in traversal.text


def test_games_facets_counts_match_list_endpoint_and_filters(
    client: TestClient,
    db_session: Session,
) -> None:
    """GET /api/games/facets returns exact tab/store counts matching GET /api/games."""
    now = utc_now().replace(microsecond=0)
    games = _seed_slice1_fixture_games(db_session, now)

    # Add intentional expired & non_game rows that facets must exclude.
    make_game(
        db_session,
        id=201,
        title="Expired Facet Game",
        normalized_title="expired facet game",
        store="steam",
        source="gamerpower",
        source_id="gp-201",
        claim_url="https://www.gamerpower.com/open/expired-facet",
        end_date=now - timedelta(hours=1),
        first_seen=now - timedelta(days=1),
    )
    make_game(
        db_session,
        id=202,
        title="Giveaway Alerts Chrome Extension",
        normalized_title="giveaway alerts chrome extension",
        store="pc",
        source="gamerpower",
        source_id="gp-202",
        claim_url="https://www.gamerpower.com/open/ext-facet",
        first_seen=now,
    )
    db_session.commit()

    all_facets = client.get("/api/games/facets")
    assert all_facets.status_code == 200
    body = all_facets.json()
    assert body["total"] == len(games)
    assert body["categories"]["all"] == len(games)
    assert body["stores"]["all"] == len(games)
    assert body["stores"]["microsoft"] == 1
    assert body["stores"]["other"] == 2
    assert body["categories"]["early_trials"] == 2

    # Validate filtered facets match GET /api/games total cleanly.
    steam_full = client.get(
        "/api/games/facets",
        params={"store": "steam", "category": "full_game_store"},
    ).json()
    steam_full_list = client.get(
        "/api/games",
        params={"store": "steam", "category": "full_game_store"},
    ).json()
    assert steam_full["total"] == steam_full_list["total"]
    assert steam_full["categories"]["keys"] == 1
    assert steam_full["categories"]["dlc"] == 1
    assert steam_full["categories"]["playtests"] == 1

    # Search wildcard escaping and error bounds.
    pct_facets = client.get("/api/games/facets", params={"q": "100%"}).json()
    assert pct_facets["total"] == 1
    assert pct_facets["stores"]["other"] == 1
    assert client.get("/api/games/facets", params={"category": "bad_cat"}).status_code == 400
    assert client.get("/api/games/facets", params={"q": "x" * 101}).status_code == 422
