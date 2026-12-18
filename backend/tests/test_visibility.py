"""Offline unit and integration tests for past-date suspect hints & VisibilityContext."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app.ai.prompts import build_compact_game_index
from app.broadcast import BroadcastDispatcher
from app.channels import Channel, ChannelHealth, ChannelManager, SendResult
from app.core.config import Settings
from app.core.db import create_session_factory
from app.core.repositories import (
    RECONCILE_SNAPSHOT_EVENT_TYPE,
    BroadcastLogRepository,
    GameRepository,
)
from app.core.visibility import (
    VisibilityContext,
    extract_past_description_deadline,
    filter_public_games,
    is_game_publicly_visible,
    is_suspect_by_description,
)
from app.models import AuditLog, Game, compute_url_hash
from app.models.game import utc_now
from tests.ai_fakes import make_game


class _RecordingChannel(Channel):
    def __init__(self, channel_name: str = "telegram") -> None:
        self._name = channel_name
        self.sent_ids: list[int] = []

    @property
    def name(self) -> str:
        return self._name

    @property
    def enabled(self) -> bool:
        return True

    async def send_alert(self, game: Game) -> SendResult:
        self.sent_ids.append(game.id)
        return SendResult(channel_name=self._name, delivered=True, message_id=f"msg-{game.id}")

    async def healthcheck(self) -> ChannelHealth:
        return ChannelHealth(name=self._name, enabled=True, healthy=True)


def _record_gp_confirmed(db_session: Session, game_ids: list[int]) -> None:
    db_session.add(
        AuditLog(
            event_type=RECONCILE_SNAPSHOT_EVENT_TYPE,
            actor="scheduler",
            message="Recorded GP confirmation snapshot",
            details={
                "source": "gamerpower",
                "active_count": max(1, len(game_ids)),
                "confirmed_game_ids": game_ids,
                "miss_counts": {},
            },
        )
    )
    db_session.flush()


def test_extract_past_description_deadline_catches_dunk_and_ignores_false_positives() -> None:
    """DUNK past deadline cue is detected while prose month words & future/rollover dates pass."""
    now = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
    seen = datetime(2026, 12, 4, 8, 0, tzinfo=UTC)

    # Real live DUNK phrase -> 2026-12-06 23:59:59 UTC < Dec 14
    dunk_dl = extract_past_description_deadline(
        "Claim free DUNK Closed Playtest Steam Key and join the playtest until December 6.",
        now=now,
        reference_time=seen,
    )
    assert dunk_dl == datetime(2026, 12, 6, 23, 59, 59, tzinfo=UTC)

    # ISO, day-first, and slash forms work with explicit deadline cues
    assert extract_past_description_deadline(
        "Offer ends on 6 December 2026.", now=now, reference_time=seen
    ) == datetime(2026, 12, 6, 23, 59, 59, tzinfo=UTC)
    assert extract_past_description_deadline(
        "Promo expires 2026-12-05.", now=now, reference_time=seen
    ) == datetime(2026, 12, 5, 23, 59, 59, tzinfo=UTC)
    assert extract_past_description_deadline(
        "Available until 12/06.", now=now, reference_time=seen
    ) == datetime(2026, 12, 6, 23, 59, 59, tzinfo=UTC)

    # False-positive prose phrases and future dates must return None
    false_positives = [
        "March into battle and conquer five realms.",
        "May contain optional cosmetics and in-app purchases.",
        "Claim your key before the offer ends while supplies last.",
        "Join us every Friday for community streams.",
        "Available until December 31.",
        "From November 26 to January 14, claim bonus rewards.",
        "Playtest open until January 14!",
    ]
    for phrase in false_positives:
        assert (
            extract_past_description_deadline(phrase, now=now, reference_time=seen) is None
        ), f"Unexpected false positive for phrase: {phrase!r}"


def test_is_suspect_by_description_clears_when_end_date_or_api_confirmed(
    db_session: Session,
) -> None:
    """Explicit end_date or API confirmation clears description-hint suspect status."""
    now = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
    seen = datetime(2026, 12, 4, 8, 0, tzinfo=UTC)
    dunk = Game(
        title="DUNK Closed Playtest (Steam) Giveaway",
        normalized_title="dunk closed playtest",
        store="steam",
        source="rss",
        source_id="https://www.gamerpower.com/dunk-closed-playtest",
        claim_url="https://www.gamerpower.com/dunk-closed-playtest",
        claim_url_hash=compute_url_hash("https://www.gamerpower.com/dunk-closed-playtest"),
        description_raw="Claim free DUNK Closed Playtest Steam Key and join the playtest until December 6.",
        end_date=None,
        first_seen=seen,
        updated_at=seen,
        status="active",
    )
    assert is_suspect_by_description(dunk, now=now, api_confirmed=False) is True
    assert is_suspect_by_description(dunk, now=now, api_confirmed=True) is False

    dunk.end_date = datetime(2026, 12, 25, 23, 59, 59, tzinfo=UTC)
    assert is_suspect_by_description(dunk, now=now, api_confirmed=False) is False


def test_visibility_filters_unconfirmed_rss_and_suspect_games_across_all_repositories(
    db_session: Session,
) -> None:
    """VisibilityContext hides unconfirmed RSS and suspect rows across lists, Q&A index, & pending."""
    now = utc_now().replace(microsecond=0)
    past_cue_date = (now - timedelta(days=5)).strftime("%B %d")

    visible_gp = make_game(
        db_session,
        title="Visible API Game",
        normalized_title="visible api game",
        store="steam",
        source="gamerpower",
        source_id="gp-vis",
        claim_url="https://www.gamerpower.com/open/visible-api-game",
        end_date=now + timedelta(days=7),
        first_seen=now - timedelta(hours=3),
    )
    unconfirmed_rss = make_game(
        db_session,
        title="Outage Unconfirmed DLC",
        normalized_title="outage unconfirmed dlc",
        store="epic",
        source="rss",
        source_id="https://www.gamerpower.com/outage-unconfirmed-dlc",
        claim_url="https://www.gamerpower.com/outage-unconfirmed-dlc",
        end_date=None,
        first_seen=now - timedelta(hours=2),
    )
    suspect_gp = make_game(
        db_session,
        title="DUNK Closed Playtest",
        normalized_title="dunk closed playtest",
        store="steam",
        source="gamerpower",
        source_id="gp-dunk",
        claim_url="https://www.gamerpower.com/open/dunk-closed-playtest",
        description_raw=f"Join the playtest until {past_cue_date}.",
        end_date=None,
        first_seen=now - timedelta(days=8),
    )
    expired_row = make_game(
        db_session,
        title="Already Expired Game",
        normalized_title="already expired game",
        store="steam",
        source="gamerpower",
        source_id="gp-exp",
        claim_url="https://www.gamerpower.com/open/already-expired",
        end_date=now - timedelta(days=1),
        first_seen=now - timedelta(days=4),
        status="expired",
    )

    # Before confirmation snapshot: visible_gp shows; unconfirmed_rss & suspect_gp stay hidden!
    ctx = VisibilityContext.load(db_session, now=now)
    assert ctx.exclusion_reason(visible_gp) is None
    assert ctx.exclusion_reason(unconfirmed_rss) == "unconfirmed_rss"
    assert ctx.exclusion_reason(suspect_gp) == "suspect_past_description"
    assert ctx.exclusion_reason(expired_row) == "inactive"

    list_items, total = GameRepository.list_games(db_session, active_only=True, now=now)
    assert [g.id for g in list_items] == [visible_gp.id]
    assert total == 1

    # Store-filtered path respects visibility & pagination total cleanly.
    steam_items, steam_total = GameRepository.list_games(
        db_session, store="steam", active_only=True, now=now
    )
    assert [g.id for g in steam_items] == [visible_gp.id]
    assert steam_total == 1

    # Historical active_only=False still includes all rows.
    all_items, all_total = GameRepository.list_games(db_session, active_only=False, now=now)
    assert all_total == 4
    assert len(all_items) == 4

    # Q&A active catalog index excludes unconfirmed_rss & suspect_gp.
    qa_active = GameRepository.list_all_active(db_session, now=now)
    assert [g.id for g in qa_active] == [visible_gp.id]

    # Pre-broadcast pending query excludes both unconfirmed_rss & suspect_gp.
    pending = BroadcastLogRepository.list_pending_games_for_channels(
        db_session,
        channel_names=["telegram"],
        now=now,
        max_age_hours=None,
        limit=5,
    )
    assert [g.id for g in pending] == [visible_gp.id]

    # Confirming unconfirmed_rss (and suspect_gp) via official API snapshot unhides them!
    _record_gp_confirmed(db_session, [visible_gp.id, unconfirmed_rss.id])
    db_session.commit()

    visible_after = filter_public_games(
        db_session,
        [visible_gp, unconfirmed_rss, suspect_gp],
        now=now,
    )
    assert [g.id for g in visible_after] == [visible_gp.id, unconfirmed_rss.id]
    assert is_game_publicly_visible(db_session, unconfirmed_rss, now=now) is True
    assert is_game_publicly_visible(db_session, None, now=now) is False


async def test_pre_broadcast_guard_blocks_unconfirmed_and_suspect_even_with_explicit_ids(
    test_settings: Settings,
    db_engine: Engine,
    db_session: Session,
) -> None:
    """BroadcastDispatcher never delivers unconfirmed RSS or suspect games even when targeted directly."""
    now = utc_now().replace(microsecond=0)
    past_cue_date = (now - timedelta(days=4)).strftime("%B %d")

    visible_gp = make_game(
        db_session,
        title="Confirmed Giveaway",
        normalized_title="confirmed giveaway",
        store="epic",
        source="gamerpower",
        source_id="gp-ok",
        claim_url="https://www.gamerpower.com/open/confirmed-giveaway",
        end_date=now + timedelta(days=5),
        first_seen=now - timedelta(hours=1),
    )
    unconfirmed_rss = make_game(
        db_session,
        title="Unconfirmed RSS Offer",
        normalized_title="unconfirmed rss offer",
        store="steam",
        source="rss",
        source_id="https://www.gamerpower.com/unconfirmed-rss-offer",
        claim_url="https://www.gamerpower.com/unconfirmed-rss-offer",
        end_date=None,
        first_seen=now - timedelta(hours=2),
    )
    suspect_gp = make_game(
        db_session,
        title="Suspect Description Offer",
        normalized_title="suspect description offer",
        store="steam",
        source="gamerpower",
        source_id="gp-sus",
        claim_url="https://www.gamerpower.com/open/suspect-desc",
        description_raw=f"Ends on {past_cue_date}.",
        end_date=None,
        first_seen=now - timedelta(days=7),
    )

    channel = _RecordingChannel("telegram")
    manager = ChannelManager([channel], test_settings)
    dispatcher = BroadcastDispatcher(
        manager,
        create_session_factory(db_engine),
        test_settings,
        clock=lambda: now,
    )

    # Even manual targeting via explicit game_ids rejects unconfirmed & suspect rows.
    report = await dispatcher.dispatch_pending(
        actor="manual",
        game_ids=[visible_gp.id, unconfirmed_rss.id, suspect_gp.id],
        pacing_seconds=0.0,
    )
    assert channel.sent_ids == [visible_gp.id]
    assert report.sent_count == 1

    # Confirming unconfirmed_rss in a later snapshot makes it eligible for the next sweep.
    _record_gp_confirmed(db_session, [visible_gp.id, unconfirmed_rss.id])
    db_session.commit()

    second_report = await dispatcher.dispatch_pending(actor="scheduler", pacing_seconds=0.0)
    assert second_report.sent_count == 1
    assert channel.sent_ids == [visible_gp.id, unconfirmed_rss.id]


async def test_visibility_excludes_non_games_everywhere_and_hides_past_end_date_at_read_time(
    test_settings: Settings,
    db_engine: Engine,
    db_session: Session,
) -> None:
    """Non-game items & past-end_date active rows never appear in lists, Q&A index, or broadcasts."""
    now = utc_now().replace(microsecond=0)
    valid_game = make_game(
        db_session,
        title="Bunnyhop (Epic Games) Giveaway",
        normalized_title="bunnyhop",
        store="epic",
        source="gamerpower",
        source_id="3886",
        claim_url="https://www.gamerpower.com/open/bunnyhop-epic-games-giveaway",
        end_date=now + timedelta(days=10),
        first_seen=now - timedelta(hours=3),
    )
    chrome_ext = make_game(
        db_session,
        title="Giveaway Alerts Chrome Extension",
        normalized_title="giveaway alerts chrome extension",
        store="pc",
        source="gamerpower",
        source_id="2409",
        claim_url="https://www.gamerpower.com/open/giveaway-alerts-chrome-extension",
        description_raw="GamerPower Giveaway Alerts Chrome Extension keeps you notified.",
        end_date=None,
        first_seen=now - timedelta(hours=1),
    )
    dungeonloot = make_game(
        db_session,
        title="DungeonLoot: Open Beta Has Arrived!",
        normalized_title="dungeonloot open beta has arrived",
        store="epic",
        source="gamerpower",
        source_id="3293",
        claim_url="https://www.gamerpower.com/open/dungeonloot-open-beta-has-arrived",
        description_raw=(
            "The GamerPower team is on a quest to bring more loot to gamers, so we created DungeonLoot."
        ),
        end_date=None,
        first_seen=now - timedelta(hours=1),
    )
    stale_active_end_passed = make_game(
        db_session,
        title="Ended Yesterday Still ActiveStatus (Epic Games) Giveaway",
        normalized_title="ended yesterday",
        store="epic",
        source="gamerpower",
        source_id="3874",
        claim_url="https://www.gamerpower.com/open/ended-yesterday",
        end_date=now - timedelta(hours=1),
        first_seen=now - timedelta(days=5),
        status="active",
    )
    db_session.commit()

    ctx = VisibilityContext.load(db_session, now=now)
    assert ctx.exclusion_reason(valid_game) is None
    assert ctx.exclusion_reason(chrome_ext) == "non_game"
    assert ctx.exclusion_reason(dungeonloot) == "non_game"
    assert ctx.exclusion_reason(stale_active_end_passed) == "expired_end_date"

    list_items, total = GameRepository.list_games(db_session, active_only=True, now=now)
    assert [g.id for g in list_items] == [valid_game.id]
    assert total == 1

    qa_active = GameRepository.list_all_active(db_session, now=now)
    assert [g.id for g in qa_active] == [valid_game.id]
    qa_index_titles = [entry["title"] for entry in build_compact_game_index(qa_active)]
    assert qa_index_titles == [valid_game.title]

    pending = BroadcastLogRepository.list_pending_games_for_channels(
        db_session,
        channel_names=["telegram", "discord"],
        now=now,
        max_age_hours=None,
    )
    assert [g.id for g in pending] == [valid_game.id]

    channel = _RecordingChannel("telegram")
    dispatcher = BroadcastDispatcher(
        ChannelManager([channel], test_settings),
        create_session_factory(db_engine),
        test_settings,
        clock=lambda: now,
    )
    report = await dispatcher.dispatch_pending(
        actor="manual",
        game_ids=[valid_game.id, chrome_ext.id, dungeonloot.id, stale_active_end_passed.id],
        pacing_seconds=0.0,
    )
    assert report.sent_count == 1
    assert channel.sent_ids == [valid_game.id]
