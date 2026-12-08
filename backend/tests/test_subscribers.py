"""Tests for privacy-preserving SubscriberRepository and BroadcastLogRepository."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.orm import Session

from app.core.repositories import BroadcastLogRepository, SubscriberRepository
from app.models import Game, Subscriber, compute_url_hash


def _make_game(
    session: Session,
    *,
    title: str,
    store: str = "epic",
    first_seen: datetime,
    end_date: datetime | None = None,
    status: str = "active",
) -> Game:
    url = f"https://example.com/giveaways/{title.lower().replace(' ', '-')}"
    game = Game(
        title=title,
        normalized_title=title.lower(),
        store=store,
        source="gamerpower",
        source_id=title.lower().replace(" ", "-"),
        source_attribution="GamerPower (https://www.gamerpower.com)",
        claim_url=url,
        claim_url_hash=compute_url_hash(url),
        description_raw="Sample giveaway",
        first_seen=first_seen,
        updated_at=first_seen,
        end_date=end_date,
        status=status,
    )
    session.add(game)
    session.flush()
    return game


def test_subscriber_subscribe_is_idempotent_and_strips_pii(db_session: Session) -> None:
    """SubscriberRepository stores only platform IDs/preferences and strips PII keys."""
    sub1, created1 = SubscriberRepository.subscribe(
        db_session,
        platform="Telegram",
        chat_id=" 987654321 ",
        preferences={
            "stores": ["Epic Games Store", "steam", "epic"],
            "email": "student@example.com",
            "phone": "+94771234567",
            "username": "secret_user",
        },
    )
    db_session.commit()

    assert created1 is True
    assert sub1.platform == "telegram"
    assert sub1.chat_id == "987654321"
    assert sub1.preferences == {"stores": ["epic", "steam"]}
    assert "email" not in sub1.preferences
    assert "phone" not in sub1.preferences
    assert "username" not in sub1.preferences

    # Re-subscribing updates preferences without duplicating the row.
    sub2, created2 = SubscriberRepository.subscribe(
        db_session,
        platform="telegram",
        chat_id="987654321",
        preferences={"stores": ["gog"]},
    )
    db_session.commit()
    assert created2 is False
    assert sub2.id == sub1.id
    assert sub2.preferences == {"stores": ["gog"]}
    assert SubscriberRepository.count(db_session, "telegram") == 1

    # Discord subscriber stores IDs only (user/channel/guild).
    dc_sub, dc_created = SubscriberRepository.subscribe(
        db_session,
        platform="discord",
        chat_id="111222333444",
        preferences={"guild_id": "555666777", "channel_id": "888999000", "username": "nope"},
    )
    db_session.commit()
    assert dc_created is True
    assert dc_sub.preferences == {"guild_id": "555666777", "channel_id": "888999000"}
    assert len(SubscriberRepository.list_by_platform(db_session, "discord")) == 1
    assert SubscriberRepository.count(db_session) == 2

    # Unsubscribe hard-deletes immediately.
    removed = SubscriberRepository.unsubscribe(db_session, platform="telegram", chat_id="987654321")
    db_session.commit()
    assert removed is True
    assert db_session.query(Subscriber).filter_by(platform="telegram").count() == 0
    assert SubscriberRepository.unsubscribe(db_session, platform="telegram", chat_id="987654321") is False

    with pytest.raises(ValueError, match="non-empty"):
        SubscriberRepository.subscribe(db_session, platform="telegram", chat_id="   ")


def test_broadcast_log_record_outcome_preserves_sent_state(db_session: Session) -> None:
    """A 'sent' BroadcastLog row can never be downgraded by later failure updates."""
    now = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
    game = _make_game(db_session, title="Sent Lock Game", first_seen=now)
    db_session.commit()

    failed_row = BroadcastLogRepository.record_outcome(
        db_session,
        game_id=game.id,
        channel_name="telegram",
        status="failed",
        attempts_delta=2,
        error_message="Transient timeout",
        now=now,
    )
    db_session.commit()
    assert failed_row.status == "failed"
    assert failed_row.attempts == 2
    assert BroadcastLogRepository.is_sent(db_session, game_id=game.id, channel_name="telegram") is False

    sent_row = BroadcastLogRepository.record_outcome(
        db_session,
        game_id=game.id,
        channel_name="telegram",
        status="sent",
        attempts_delta=1,
        error_message=None,
        now=now + timedelta(minutes=1),
    )
    db_session.commit()
    assert sent_row.status == "sent"
    assert sent_row.attempts == 3
    assert sent_row.error_message is None
    assert BroadcastLogRepository.is_sent(db_session, game_id=game.id, channel_name="telegram") is True

    # Attempting to overwrite 'sent' with 'failed' or 'abandoned' must be a no-op.
    preserved = BroadcastLogRepository.record_outcome(
        db_session,
        game_id=game.id,
        channel_name="telegram",
        status="abandoned",
        attempts_delta=1,
        error_message="Should not overwrite",
        now=now + timedelta(minutes=2),
    )
    db_session.commit()
    assert preserved.status == "sent"
    assert preserved.attempts == 3
    assert preserved.error_message is None


def test_pending_games_query_enforces_expiry_age_window_cap_ordering_and_partial_retry(
    db_session: Session,
) -> None:
    """Pending query filters expired/old games, orders oldest-first, caps per sweep, and keeps partial retries."""
    now = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)

    # Excluded: too old (>48h) unless max_age_hours=None
    too_old = _make_game(
        db_session,
        title="Too Old Game",
        first_seen=now - timedelta(hours=72),
        end_date=now + timedelta(days=2),
    )
    # Excluded: status == expired
    expired_status = _make_game(
        db_session,
        title="Expired Status Game",
        first_seen=now - timedelta(hours=4),
        end_date=now + timedelta(days=2),
        status="expired",
    )
    # Excluded: active status but end_date already passed
    expired_date = _make_game(
        db_session,
        title="Expired Date Game",
        first_seen=now - timedelta(hours=3),
        end_date=now - timedelta(minutes=5),
        status="active",
    )
    # Eligible games (oldest -> newest)
    g1 = _make_game(
        db_session,
        title="Eligible One",
        first_seen=now - timedelta(hours=10),
        end_date=now + timedelta(days=1),
    )
    g2 = _make_game(
        db_session,
        title="Eligible Two",
        first_seen=now - timedelta(hours=8),
        end_date=None,
    )
    g3 = _make_game(
        db_session,
        title="Eligible Three",
        first_seen=now - timedelta(hours=6),
        end_date=now + timedelta(days=3),
    )
    # Excluded: already terminal on all enabled channels (sent + abandoned)
    done_game = _make_game(
        db_session,
        title="Done Game",
        first_seen=now - timedelta(hours=5),
        end_date=now + timedelta(days=3),
    )
    db_session.commit()

    BroadcastLogRepository.record_outcome(
        db_session, game_id=done_game.id, channel_name="telegram", status="sent", now=now
    )
    BroadcastLogRepository.record_outcome(
        db_session, game_id=done_game.id, channel_name="discord", status="abandoned", now=now
    )
    # Partial failure: g1 sent on telegram, failed on discord -> must still be pending!
    BroadcastLogRepository.record_outcome(
        db_session, game_id=g1.id, channel_name="telegram", status="sent", now=now
    )
    BroadcastLogRepository.record_outcome(
        db_session, game_id=g1.id, channel_name="discord", status="failed", now=now
    )
    db_session.commit()

    pending = BroadcastLogRepository.list_pending_games_for_channels(
        db_session,
        channel_names=["telegram", "discord"],
        now=now,
        max_age_hours=48,
        limit=2,
    )
    assert [g.id for g in pending] == [g1.id, g2.id]

    pending_all = BroadcastLogRepository.list_pending_games_for_channels(
        db_session,
        channel_names=["telegram", "discord"],
        now=now,
        max_age_hours=48,
        limit=None,
    )
    assert [g.id for g in pending_all] == [g1.id, g2.id, g3.id]
    assert expired_status.id not in [g.id for g in pending_all]
    assert expired_date.id not in [g.id for g in pending_all]

    # Manual override (max_age_hours=None) includes too_old first.
    manual = BroadcastLogRepository.list_pending_games_for_channels(
        db_session,
        channel_names=["telegram", "discord"],
        now=now,
        max_age_hours=None,
        limit=None,
    )
    assert manual[0].id == too_old.id
