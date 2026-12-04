"""Tests for SQLAlchemy 2.x models, deduplication constraints, and cascades."""

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import AICallLog, AuditLog, BroadcastLog, Game, Subscriber, compute_url_hash


def _build_game(
    title: str = "Control",
    normalized_title: str = "control",
    store: str = "epic",
    claim_url: str = "https://store.epicgames.com/en-US/p/control",
) -> Game:
    return Game(
        title=title,
        normalized_title=normalized_title,
        store=store,
        source="gamerpower",
        source_id="gp-101",
        source_attribution="GamerPower (https://www.gamerpower.com)",
        claim_url=claim_url,
        claim_url_hash=compute_url_hash(claim_url),
        description_raw="Supernatural third-person action-adventure.",
        worth="$29.99",
        genres=["Action", "Adventure"],
        platforms=["PC", "Epic Games Store"],
        ai_genre_tags=["Action"],
    )


def test_create_game_persists_defaults_and_json_fields(db_session: Session) -> None:
    """Game model stores JSON lists, SHA-256 hash, and active status defaults."""
    game = _build_game()
    db_session.add(game)
    db_session.commit()
    db_session.refresh(game)

    assert game.id is not None
    assert game.status == "active"
    assert game.ai_is_fallback is False
    assert game.genres == ["Action", "Adventure"]
    assert len(game.claim_url_hash) == 64


def test_game_dedup_rejects_duplicate_store_and_normalized_title(db_session: Session) -> None:
    """Database enforces uniqueness on (store, normalized_title)."""
    db_session.add(_build_game(claim_url="https://store.epicgames.com/p/control-1"))
    db_session.commit()

    duplicate = _build_game(claim_url="https://store.epicgames.com/p/control-2")
    db_session.add(duplicate)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


def test_game_dedup_rejects_duplicate_claim_url_hash(db_session: Session) -> None:
    """Database enforces uniqueness on SHA-256 claim_url_hash across sources."""
    shared_url = "https://store.steampowered.com/app/12345/sample/"
    db_session.add(_build_game(title="Game A", normalized_title="game a", store="steam", claim_url=shared_url))
    db_session.commit()

    duplicate_url = _build_game(title="Game A Deluxe", normalized_title="game a deluxe", store="gog", claim_url=shared_url)
    db_session.add(duplicate_url)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


def test_subscriber_unique_and_immediate_deletion(db_session: Session) -> None:
    """Subscriber enforces unique (platform, chat_id) and deletes immediately."""
    sub = Subscriber(platform="telegram", chat_id="123456789", preferences={"stores": ["steam"]})
    db_session.add(sub)
    db_session.commit()

    dup_sub = Subscriber(platform="telegram", chat_id="123456789", preferences={})
    db_session.add(dup_sub)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    db_session.delete(sub)
    db_session.commit()
    assert db_session.query(Subscriber).count() == 0


def test_broadcast_log_uniqueness_and_cascade_delete(db_session: Session) -> None:
    """BroadcastLog prevents duplicate channel sends and cascades on Game delete."""
    game = _build_game()
    db_session.add(game)
    db_session.commit()

    log1 = BroadcastLog(game_id=game.id, channel_name="telegram", status="sent")
    db_session.add(log1)
    db_session.commit()

    dup_log = BroadcastLog(game_id=game.id, channel_name="telegram", status="sent")
    db_session.add(dup_log)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    db_session.delete(game)
    db_session.commit()
    assert db_session.query(BroadcastLog).count() == 0


def test_ai_call_log_and_audit_log_telemetry(db_session: Session) -> None:
    """AICallLog preserves telemetry with game_id=NULL if the Game row is deleted."""
    game = _build_game()
    db_session.add(game)
    db_session.commit()

    ai_log = AICallLog(
        game_id=game.id,
        task_type="summarize",
        model_name="gemini-2.5-flash",
        latency_ms=412.5,
        succeeded=True,
        used_fallback=False,
    )
    audit = AuditLog(
        event_type="ingestion.poll",
        actor="scheduler",
        message="Polled GamerPower cleanly",
        details={"fetched": 1},
    )
    db_session.add_all([ai_log, audit])
    db_session.commit()

    db_session.delete(game)
    db_session.commit()
    db_session.refresh(ai_log)

    assert ai_log.game_id is None
    assert db_session.query(AuditLog).count() == 1
