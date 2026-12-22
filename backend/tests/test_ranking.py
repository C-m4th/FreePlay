"""Offline unit tests for offer classification, ranking order, sort modes, and Settings."""

import logging
from datetime import timedelta

import pytest

from app.core.config import Settings
from app.core.ranking import (
    DEFAULT_LIST_SORT_MODE,
    DEFAULT_LIST_STORE_TIEBREAK,
    DEFAULT_OFFER_RANK_ORDER,
    classify_offer,
    classify_offer_heuristic,
    get_classifier_disagreement_count,
    parse_offer_rank_order,
    parse_store_tiebreak,
    rank_offers,
    reset_classifier_disagreement_count,
)
from app.models.game import Game, utc_now


def _game(
    *,
    gid: int = 1,
    title: str,
    store: str = "pc",
    source: str = "gamerpower",
    description_raw: str = "",
    worth: str | None = None,
    end_date=None,
    first_seen=None,
) -> Game:
    now = first_seen or utc_now().replace(microsecond=0)
    return Game(
        id=gid,
        title=title,
        normalized_title=title.lower(),
        store=store,
        source=source,
        source_id=f"src-{gid}",
        claim_url=f"https://www.gamerpower.com/open/item-{gid}",
        claim_url_hash=f"{gid:064d}",
        description_raw=description_raw,
        worth=worth,
        genres=[],
        platforms=["PC"],
        end_date=end_date,
        first_seen=now,
        updated_at=now,
        status="active",
    )


def test_heuristic_classifies_real_titles_accurately() -> None:
    """Real titles from live DB classify into the exact 7 categories plus non_game."""
    cases = [
        (_game(gid=1, title="Bunnyhop (Epic Games) Giveaway", store="epic", worth="$4.99"), "full_game_store", False),
        (_game(gid=2, title="Die Young (IndieGala) Giveaway", store="drm-free", worth="$19.99"), "full_game_store", False),
        (_game(gid=3, title="Will Glow the Wisp (itchio) Giveaway", store="itch", worth="$2.99"), "full_game_store", False),
        (_game(gid=4, title="GigaBash (Stove) Giveaway", store="pc", worth="$24.99"), "full_game_store", False),
        (
            _game(
                gid=5,
                title="Dying Light - Hellraid (Epic Games) Giveaway",
                store="epic",
                description_raw="Claim Dying Light - Hellraid (DLC). Please note the base game is required.",
            ),
            "store_content",
            True,
        ),
        (
            _game(
                gid=6,
                title="Edge of Memories - Legacy Costume Pack Steam Giveaway",
                store="steam",
                description_raw="Claim Legacy Costume Pack (DLC). Please note the base game is required to enjoy this DLC content.",
            ),
            "store_content",
            True,
        ),
        (
            _game(
                gid=7,
                title="World of Tanks Holiday Ops Bonus Code Giveaway",
                store="pc",
                description_raw="Claim your free World of Tanks Holiday Ops Bonus Code and unlock a tank!",
            ),
            "store_content",
            False,
        ),
        (
            _game(
                gid=8,
                title="Letter Quest: Grimm's Journey Remastered Steam Key Giveaway",
                store="steam",
                description_raw="Grab free Steam keys for Letter Quest via Fanatical!",
                worth="$6.99",
            ),
            "full_game_key",
            False,
        ),
        (
            _game(
                gid=9,
                title="Dwarven Realms (Steam) Key Giveaway",
                store="steam",
                description_raw="Claim free Steam keys for Dwarven Realms! Requires 10 ARP.",
                worth="$9.99",
            ),
            "full_game_key",
            False,
        ),
        (
            _game(
                gid=10,
                title="Zero King (Beta) Steam Key Giveaway",
                store="steam",
                description_raw="Claim your free Zero King Beta Steam Key and join the beta test today!",
            ),
            "playtest_beta",
            False,
        ),
        (
            _game(
                gid=11,
                title="Chop Shop Playtest (Steam) Key Giveaway",
                store="steam",
                description_raw="Claim your free Chop Shop Playtest Steam Key and join the playtest!",
            ),
            "playtest_beta",
            False,
        ),
        (
            _game(
                gid=12,
                title="Scallywags Playtest Steam Key Giveaway",
                store="steam",
                description_raw="Claim your free Scallywags Playtest Steam Key and join the early access!",
            ),
            "playtest_beta",
            False,
        ),
        (_game(gid=13, title="Starfield Free Weekend (Steam)", store="steam"), "trial_temporary", False),
        (_game(gid=14, title="Skyline Free Play Days Giveaway", store="epic"), "trial_temporary", False),
        (_game(gid=15, title="Alpha Forge Demo (Steam) Giveaway", store="steam"), "trial_temporary", False),
        (_game(gid=16, title="Nova Frontier Early Access (Steam)", store="steam"), "early_access", False),
        (
            _game(
                gid=17,
                title="Giveaway Alerts Chrome Extension",
                store="pc",
                description_raw="With the GamerPower Giveaway Alerts Chrome Extension installed...",
            ),
            "non_game",
            False,
        ),
        (
            _game(
                gid=18,
                title="DungeonLoot: Open Beta Has Arrived!",
                store="epic",
                description_raw="The GamerPower team is on a quest to bring more loot to gamers, so we created DungeonLoot.",
            ),
            "non_game",
            False,
        ),
        (
            _game(gid=19, title="Mystery Bundle Surprise", store="unknownstore", source="rss"),
            "unclassified_game",
            False,
        ),
    ]

    for game, expected_cat, expected_base in cases:
        res = classify_offer_heuristic(game)
        assert res.category == expected_cat, f"{game.title}: got {res.category}, expected {expected_cat}"
        assert res.needs_base_game is expected_base, f"{game.title}: needs_base_game mismatch"

    # Real phrasing checks from live GamerPower entries
    witcher_goodies = _game(
        gid=20,
        title="The Witcher 3 Digital Goodies Collection Giveaway",
        store="gog",
        description_raw="Claim free in-game goodies including wallpapers and soundtracks.",
    )
    res_goodies = classify_offer_heuristic(witcher_goodies)
    assert res_goodies.category == "store_content"

    train_sim_dlc = _game(
        gid=21,
        title="Train Simulator Classic Route Add-On DLC Giveaway",
        store="steam",
        description_raw="Claim this standalone pack — the base game is not required to play.",
    )
    res_not_req = classify_offer_heuristic(train_sim_dlc)
    assert res_not_req.category == "store_content"
    assert res_not_req.needs_base_game is False

    base_req_dlc = _game(
        gid=22,
        title="3on3 FreeStyle Memory Pack DLC Giveaway",
        store="steam",
        description_raw="Please note the base game is required to enjoy this DLC content.",
    )
    res_req = classify_offer_heuristic(base_req_dlc)
    assert res_req.short_label == "DLC (needs base game)"


def test_api_type_is_primary_and_logs_disagreements(caplog: pytest.LogCaptureFixture) -> None:
    """API type takes precedence over heuristic (except non_game safety) and tracks disagreements."""
    reset_classifier_disagreement_count()

    # Plain-looking title tagged as DLC by GamerPower API -> store_content, logs disagreement!
    plain_dlc = _game(gid=101, title="Summer Gift Bundle (Steam) Giveaway", store="steam")
    with caplog.at_level(logging.INFO, logger="freeplay.core.ranking"):
        res = classify_offer(plain_dlc, api_type="DLC")
    assert res.category == "store_content"
    assert res.signal_source == "api_type"
    assert res.api_type == "DLC"
    assert res.disagreed is True
    assert get_classifier_disagreement_count() == 1
    assert "classifier_disagreement" in caplog.text

    # Repeated classification of the same game_id logs INFO once; repeats stay DEBUG only
    with caplog.at_level(logging.DEBUG, logger="freeplay.core.ranking"):
        caplog.clear()
        classify_offer(plain_dlc, api_type="DLC")
        classify_offer(plain_dlc, api_type="DLC")
    info_msgs = [rec for rec in caplog.records if rec.levelno == logging.INFO and "classifier_disagreement" in rec.message]
    debug_msgs = [rec for rec in caplog.records if rec.levelno == logging.DEBUG and "classifier_disagreement" in rec.message]
    assert len(info_msgs) == 0
    assert len(debug_msgs) == 2
    assert get_classifier_disagreement_count() == 1

    # GamerPower self-promo marked Beta/Game by API still resolves as excluded non_game
    dungeonloot = _game(
        gid=102,
        title="DungeonLoot: Open Beta Has Arrived!",
        store="epic",
        description_raw="The GamerPower team is on a quest, so we created DungeonLoot.",
    )
    res_promo = classify_offer(dungeonloot, api_type="Beta")
    assert res_promo.category == "non_game"
    assert res_promo.disagreed is True
    assert get_classifier_disagreement_count() == 2

    # API type "Other" always resolves as non_game
    other_item = _game(gid=103, title="Special Utility Tool", store="pc")
    res_other = classify_offer(other_item, api_type="Other")
    assert res_other.category == "non_game"

    # API type "Game" allows trial/key refinements without counting disagreement
    key_game = _game(gid=104, title="Letter Quest Steam Key Giveaway", store="steam")
    res_key = classify_offer(key_game, api_type="Game")
    assert res_key.category == "full_game_key"
    assert res_key.disagreed is False


def test_rank_offers_orders_by_category_ending_soon_boost_and_modes(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Rank ordering places full games above keys/DLC/playtests with 48h ending-soon boost."""
    now = utc_now().replace(microsecond=0)
    playtest_newest = _game(
        gid=1, title="Zero King (Beta) Steam Key Giveaway", store="steam", first_seen=now - timedelta(hours=1)
    )
    key_ending_soon = _game(
        gid=2,
        title="Letter Quest Steam Key Giveaway",
        store="steam",
        first_seen=now - timedelta(hours=10),
        end_date=now + timedelta(hours=12),
    )
    key_no_end = _game(
        gid=3, title="Dwarven Realms (Steam) Key Giveaway", store="steam", first_seen=now - timedelta(hours=2)
    )
    dlc_item = _game(
        gid=4, title="Costume Pack DLC Giveaway", store="steam", first_seen=now - timedelta(hours=3)
    )
    store_older_ending_soon = _game(
        gid=5,
        title="Older Ending Soon (Steam) Giveaway",
        store="steam",
        first_seen=now - timedelta(days=3),
        end_date=now + timedelta(hours=6),
    )
    store_newer = _game(
        gid=6, title="Newer Full Game (Steam) Giveaway", store="steam", first_seen=now - timedelta(hours=4)
    )
    non_game = _game(
        gid=7,
        title="Giveaway Alerts Chrome Extension",
        store="pc",
        first_seen=now,
        description_raw="GamerPower Giveaway Alerts Chrome Extension",
    )
    unknown = _game(gid=8, title="Opaque Offer", store="custom", source="rss", first_seen=now)

    all_games = [
        playtest_newest,
        key_no_end,
        dlc_item,
        store_older_ending_soon,
        store_newer,
        key_ending_soon,
        non_game,
        unknown,
    ]

    with caplog.at_level(logging.INFO, logger="freeplay.core.ranking"):
        ranked = rank_offers(all_games, now=now, mode="ending_soon_then_newest")
    assert [r.game.id for r in ranked] == [5, 6, 2, 3, 4, 1, 8]
    assert "unclassified_game count=1" in caplog.text

    # In "newest" mode, within full_game_store newer (#6) beats ending-soon (#5)
    ranked_newest = rank_offers(all_games, now=now, mode="newest")
    assert [r.game.id for r in ranked_newest] == [6, 5, 3, 2, 4, 1, 8]

    # Previous OFFER_RANK_ORDER (store_content before full_game_key) reproduces the old ordering
    old_order = (
        "full_game_store,store_content,full_game_key,"
        "early_access,playtest_beta,trial_temporary,unclassified_game"
    )
    custom_order = rank_offers(
        all_games,
        now=now,
        mode="ending_soon_then_newest",
        rank_order=old_order,
    )
    assert [r.game.id for r in custom_order][:5] == [5, 6, 4, 2, 3]


def test_settings_validates_offer_rank_order_and_list_settings() -> None:
    """Settings defaults match v3 order and strictly reject invalid ranking configuration."""
    defaults = Settings(_env_file=None)
    assert defaults.offer_rank_order_list == DEFAULT_OFFER_RANK_ORDER
    assert defaults.offer_rank_order_list.index("full_game_key") < (
        defaults.offer_rank_order_list.index("store_content")
    )
    assert defaults.list_sort_mode == DEFAULT_LIST_SORT_MODE
    assert defaults.list_store_tiebreak_list == DEFAULT_LIST_STORE_TIEBREAK
    assert defaults.list_order_within_rank == "time"

    reordered = (
        "full_game_store,store_content,full_game_key,"
        "early_access,playtest_beta,trial_temporary,unclassified_game"
    )
    s = Settings(
        _env_file=None,
        offer_rank_order=reordered,
        list_sort_mode="ENDING_SOON_THEN_NEWEST",
        list_store_tiebreak="GOG, Steam, steam",
        list_order_within_rank="STORE_THEN_TIME",
    )
    assert s.list_sort_mode == "ending_soon_then_newest"
    assert s.list_order_within_rank == "store_then_time"
    assert s.list_store_tiebreak_list == ("gog", "steam", "other")
    assert s.offer_rank_order_list == tuple(reordered.split(","))

    # Empty, partial (missing), duplicate, unknown, and non_game must all fail strictly
    with pytest.raises(ValueError, match="OFFER_RANK_ORDER"):
        parse_offer_rank_order("")

    with pytest.raises(ValueError, match="missing"):
        parse_offer_rank_order("full_game_key,full_game_store")

    with pytest.raises(ValueError, match="Duplicate"):
        parse_offer_rank_order(
            "full_game_store,full_game_store,full_game_key,store_content,"
            "early_access,playtest_beta,trial_temporary,unclassified_game"
        )

    with pytest.raises(ValueError, match="OFFER_RANK_ORDER"):
        parse_offer_rank_order("full_game_store,not_a_category")

    with pytest.raises(ValueError, match="OFFER_RANK_ORDER"):
        parse_offer_rank_order("non_game")

    with pytest.raises(ValueError, match="OFFER_RANK_ORDER"):
        Settings(_env_file=None, offer_rank_order="full_game_store,full_game_key")

    with pytest.raises(ValueError, match="LIST_SORT_MODE"):
        Settings(_env_file=None, list_sort_mode="alphabetical")

    with pytest.raises(ValueError, match="LIST_STORE_TIEBREAK"):
        parse_store_tiebreak("   ")

    with pytest.raises(ValueError, match="LIST_ORDER_WITHIN_RANK"):
        Settings(_env_file=None, list_order_within_rank="random")


def test_rank_offers_orders_by_listed_time_store_tiebreak_and_within_rank_mode() -> None:
    """Identical first_seen backlog sorts by UTC listed_time; equal times use LIST_STORE_TIEBREAK."""
    shared_first_seen = utc_now().replace(microsecond=0)
    older_pub = shared_first_seen - timedelta(days=5)
    newer_pub = shared_first_seen - timedelta(days=1)

    gog_newest = _game(gid=1, title="GOG Newest (GOG) Giveaway", store="gog", first_seen=shared_first_seen)
    epic_tied = _game(gid=2, title="Epic Tied (Epic Games) Giveaway", store="epic", first_seen=shared_first_seen)
    steam_tied = _game(gid=3, title="Steam Tied (Steam) Giveaway", store="steam", first_seen=shared_first_seen)
    steam_oldest = _game(gid=4, title="Steam Oldest (Steam) Giveaway", store="steam", first_seen=shared_first_seen)

    # Equivalent timestamps from GamerPower EST API and UTC RSS compare equal!
    listed_times = {
        1: newer_pub,
        2: older_pub + timedelta(days=1),
        3: older_pub + timedelta(days=1),
        4: older_pub,
    }
    listed_sources = {1: "api_published", 2: "api_published", 3: "rss_pubdate", 4: "api_published"}

    ranked_time = rank_offers(
        [steam_oldest, epic_tied, gog_newest, steam_tied],
        now=shared_first_seen,
        mode="newest",
        order_within_rank="time",
        store_tiebreak="steam,epic,gog,other",
        listed_times=listed_times,
        listed_time_sources=listed_sources,
    )
    # Newest first (gog #1), then tie broken steam (#3) before epic (#2), then oldest (#4)
    assert [r.game.id for r in ranked_time] == [1, 3, 2, 4]
    assert ranked_time[0].listed_time == newer_pub
    assert ranked_time[0].listed_time_source == "api_published"
    assert ranked_time[1].listed_time_source == "rss_pubdate"

    # store_then_time groups Steam (#3 then #4) -> Epic (#2) -> GOG (#1)
    ranked_store = rank_offers(
        [steam_oldest, epic_tied, gog_newest, steam_tied],
        now=shared_first_seen,
        mode="newest",
        order_within_rank="store_then_time",
        store_tiebreak="steam,epic,gog,other",
        listed_times=listed_times,
        listed_time_sources=listed_sources,
    )
    assert [r.game.id for r in ranked_store] == [3, 4, 2, 1]


def test_addon_pack_heuristics_and_false_positives() -> None:
    """Extended add-on title heuristics catch packs/cosmetics without catching Backpack Hero."""
    addon_titles = [
        ("Train Sim World 7: Metrolink Holiday Train Pack", "epic", "cheapshark"),
        ("Railways - Winter Route Pack (Steam) Giveaway", "steam", "gamerpower"),
        ("Hero Quest: Starter Pack", "epic", "cheapshark"),
        ("Galaxy Racer Season Pass", "steam", "gamerpower"),
        ("City Builder Expansion", "gog", "gamerpower"),
        ("Echo Valley Original Soundtrack", "steam", "gamerpower"),
        ("Neon Striker Add-on", "epic", "cheapshark"),
        ("Arena Fighter Winter Skin", "steam", "gamerpower"),
        ("Pilot Holiday Outfit", "epic", "cheapshark"),
        ("Starlight Cosmetic Bundle", "steam", "gamerpower"),
    ]
    for idx, (title, store, source) in enumerate(addon_titles, start=300):
        res = classify_offer_heuristic(_game(gid=idx, title=title, store=store, source=source))
        assert res.category == "store_content", f"Expected store_content for {title!r}, got {res.category}"

    false_positives = [
        ("Backpack Hero", "steam", "gamerpower"),
        ("Jetpack Joyride (Epic Games) Giveaway", "epic", "gamerpower"),
        ("Pack Rat", "gog", "gamerpower"),
        ("Wolf Pack (Steam) Giveaway", "steam", "gamerpower"),
    ]
    for idx, (title, store, source) in enumerate(false_positives, start=400):
        res = classify_offer_heuristic(_game(gid=idx, title=title, store=store, source=source))
        assert res.category == "full_game_store", f"Expected full_game_store for {title!r}, got {res.category}"


def test_sibling_api_type_inheritance_across_stores(db_engine, test_settings) -> None:
    """Active CheapShark/unconfirmed sibling inherits API type from active GamerPower sibling."""
    from fastapi.testclient import TestClient

    from app.core.db import create_session_factory
    from app.core.repositories import AuditLogRepository
    from app.main import create_app
    from tests.ai_fakes import make_game

    factory = create_session_factory(db_engine)
    now = utc_now().replace(microsecond=0)

    # Neutral title with NO add-on keywords so only sibling API-type inheritance can classify it DLC.
    with factory() as session:
        steam_gp = make_game(
            session,
            id=501,
            title="Harbor Horizon Winter Extras (Steam) Giveaway",
            normalized_title="harbor horizon winter extras",
            store="steam",
            source="gamerpower",
            source_id="gp-501",
            claim_url="https://www.gamerpower.com/open/harbor-horizon-winter-extras",
            first_seen=now - timedelta(hours=3),
        )
        epic_cs = make_game(
            session,
            id=502,
            title="Harbor Horizon Winter Extras",
            normalized_title="harbor horizon winter extras",
            store="epic",
            source="cheapshark",
            source_id="cs-502",
            claim_url="https://www.cheapshark.com/redirect?dealID=hhwe%2F1",
            worth="$5.99",
            first_seen=now - timedelta(hours=1),
        )
        AuditLogRepository.record(
            session,
            event_type="reconcile.source_snapshot",
            actor="scheduler",
            message="Snapshot with Steam DLC API type",
            details={
                "source": "gamerpower",
                "active_count": 1,
                "confirmed_game_ids": [steam_gp.id],
                "entry_types_by_id": {"gp-501": "DLC"},
            },
        )
        session.commit()

        # Pure rank_offers inheritance works even without VisibilityContext.
        ranked = rank_offers([epic_cs, steam_gp], now=now, api_types={"gp-501": "DLC", 501: "DLC"})
        by_id = {item.game.id: item for item in ranked}
        assert by_id[502].classification.category == "store_content"
        assert by_id[502].classification.signal_source == "api_type"
        assert by_id[502].classification.api_type == "DLC"

    # Full API test: single-store filter (?store=epic) ALSO inherits Steam sibling's DLC API type!
    app = create_app(custom_settings=test_settings, db_engine=db_engine)
    with TestClient(app) as client:
        all_resp = client.get("/api/games").json()
        all_by_id = {item["id"]: item for item in all_resp["items"]}
        assert all_by_id[502]["offer_category"] == "store_content"

        epic_resp = client.get("/api/games", params={"store": "epic"}).json()
        assert epic_resp["total"] == 1
        assert epic_resp["items"][0]["id"] == 502
        assert epic_resp["items"][0]["offer_category"] == "store_content"
        assert epic_resp["items"][0]["offer_category_label"] == "DLC"
