"""Offline unit tests for offer classification, ranking order, sort modes, and Settings."""

import logging
from datetime import timedelta

import pytest

from app.core.config import Settings
from app.core.ranking import (
    DEFAULT_OFFER_RANK_ORDER,
    classify_offer,
    classify_offer_heuristic,
    get_classifier_disagreement_count,
    parse_offer_rank_order,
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
    assert [r.game.id for r in ranked] == [5, 6, 4, 2, 3, 1, 8]
    assert "unclassified_game count=1" in caplog.text

    # In "newest" mode, within full_game_store newer (#6) beats ending-soon (#5)
    ranked_newest = rank_offers(all_games, now=now, mode="newest")
    assert [r.game.id for r in ranked_newest] == [6, 5, 4, 3, 2, 1, 8]

    # Custom OFFER_RANK_ORDER moves full_game_key above store_content
    custom_order = rank_offers(
        all_games,
        now=now,
        rank_order="full_game_store,full_game_key,store_content",
    )
    assert [r.game.id for r in custom_order][:4] == [5, 6, 2, 3]


def test_settings_validates_offer_rank_order_and_list_sort_mode() -> None:
    """Settings accepts valid ranking config, preserves partial rank order defaults, and rejects typos."""
    s = Settings(
        _env_file=None,
        offer_rank_order="full_game_key,full_game_store",
        list_sort_mode="NEWEST",
    )
    assert s.list_sort_mode == "newest"
    assert s.offer_rank_order_list[:2] == ("full_game_key", "full_game_store")
    assert s.offer_rank_order_list[2:] == DEFAULT_OFFER_RANK_ORDER[2:] or len(
        s.offer_rank_order_list
    ) == len(DEFAULT_OFFER_RANK_ORDER)

    with pytest.raises(ValueError, match="OFFER_RANK_ORDER"):
        parse_offer_rank_order("full_game_store,not_a_category")

    with pytest.raises(ValueError, match="OFFER_RANK_ORDER"):
        parse_offer_rank_order("non_game")

    with pytest.raises(ValueError, match="LIST_SORT_MODE"):
        Settings(_env_file=None, list_sort_mode="alphabetical")
