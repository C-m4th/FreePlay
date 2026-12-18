"""API tests for GET /api/games and GET /api/games/{id}."""

from datetime import datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app.core.db import create_session_factory
from app.models import Game, compute_url_hash
from app.models.game import utc_now
from app.scheduler import run_expiry_job


def _seed_game(
    db_session: Session,
    *,
    title: str,
    normalized_title: str,
    store: str,
    source: str,
    source_id: str,
    claim_url: str,
    source_attribution: str,
    status: str = "active",
    end_date: datetime | None = None,
    first_seen: datetime | None = None,
) -> Game:
    now = first_seen or utc_now().replace(microsecond=0)
    game = Game(
        title=title,
        normalized_title=normalized_title,
        store=store,
        source=source,
        source_id=source_id,
        source_attribution=source_attribution,
        claim_url=claim_url,
        claim_url_hash=compute_url_hash(claim_url),
        description_raw=f"Description for {title}",
        worth="$19.99",
        genres=["Action"],
        platforms=["PC", store.upper()],
        end_date=end_date,
        first_seen=now,
        updated_at=now,
        status=status,
    )
    db_session.add(game)
    db_session.commit()
    db_session.refresh(game)
    return game


def test_get_games_empty_db(client: TestClient) -> None:
    """GET /api/games returns empty items and total=0 when no games exist."""
    response = client.get("/api/games")
    assert response.status_code == 200
    assert response.json() == {"items": [], "total": 0}


def test_get_games_filters_active_only_and_store_aliases(
    client: TestClient,
    db_session: Session,
) -> None:
    """GET /api/games supports active_only filtering, canonical store aliases, and pagination."""
    base_time = utc_now().replace(microsecond=0) - timedelta(hours=4)
    epic_active = _seed_game(
        db_session,
        title="Control",
        normalized_title="control",
        store="epic",
        source="gamerpower",
        source_id="gp-1",
        claim_url="https://www.gamerpower.com/open/control",
        source_attribution="GamerPower (https://www.gamerpower.com)",
        status="active",
        first_seen=base_time + timedelta(minutes=1),
    )
    steam_active = _seed_game(
        db_session,
        title="Half-Life 2",
        normalized_title="half life 2",
        store="steam",
        source="cheapshark",
        source_id="cs-1",
        claim_url="https://www.cheapshark.com/redirect?dealID=hl2%2Ffree",
        source_attribution="CheapShark (https://www.cheapshark.com)",
        status="active",
        first_seen=base_time + timedelta(minutes=2),
    )
    _seed_game(
        db_session,
        title="Old Epic Giveaway",
        normalized_title="old epic giveaway",
        store="epic",
        source="gamerpower",
        source_id="gp-old",
        claim_url="https://www.gamerpower.com/open/old-epic",
        source_attribution="GamerPower (https://www.gamerpower.com)",
        status="expired",
        first_seen=base_time,
    )

    # Default active_only=true returns only the 2 active giveaways
    resp_active = client.get("/api/games")
    assert resp_active.status_code == 200
    body_active = resp_active.json()
    assert body_active["total"] == 2
    assert [item["id"] for item in body_active["items"]] == [steam_active.id, epic_active.id]
    assert body_active["items"][0]["claim_url"] == "https://www.cheapshark.com/redirect?dealID=hl2%2Ffree"
    assert body_active["items"][0]["source_attribution"] == "CheapShark (https://www.cheapshark.com)"

    # active_only=false exposes expired records too
    resp_all = client.get("/api/games", params={"active_only": "false"})
    assert resp_all.status_code == 200
    assert resp_all.json()["total"] == 3

    # Store filter supports canonical slug and human aliases
    for alias in ("epic", "Epic Games Store", "EGS"):
        resp_epic = client.get("/api/games", params={"store": alias})
        assert resp_epic.status_code == 200
        data = resp_epic.json()
        assert data["total"] == 1
        assert data["items"][0]["id"] == epic_active.id

    # Combined store + active_only=false includes both active and expired epic games
    resp_epic_all = client.get(
        "/api/games", params={"store": "epic", "active_only": "false"}
    )
    assert resp_epic_all.status_code == 200
    assert resp_epic_all.json()["total"] == 2

    # Unknown store returns empty list rather than falling back to 'pc'
    resp_unknown = client.get("/api/games", params={"store": "unknown-store"})
    assert resp_unknown.status_code == 200
    assert resp_unknown.json() == {"items": [], "total": 0}

    # Pagination preserves exact total count
    resp_page = client.get("/api/games", params={"limit": 1, "offset": 1})
    assert resp_page.status_code == 200
    page_body = resp_page.json()
    assert page_body["total"] == 2
    assert len(page_body["items"]) == 1
    assert page_body["items"][0]["id"] == epic_active.id


async def test_expiry_job_hides_expired_games_from_default_api_and_detail_route(
    client: TestClient,
    db_engine: Engine,
    db_session: Session,
) -> None:
    """Running run_expiry_job removes past-due giveaways from default GET /api/games."""
    now = utc_now().replace(microsecond=0)
    expiring = _seed_game(
        db_session,
        title="Ending Soon",
        normalized_title="ending soon",
        store="gog",
        source="gamerpower",
        source_id="gp-exp",
        claim_url="https://www.gamerpower.com/open/ending-soon",
        source_attribution="GamerPower (https://www.gamerpower.com)",
        status="active",
        end_date=now - timedelta(minutes=2),
        first_seen=now - timedelta(hours=1),
    )

    # Read-time VisibilityContext hides past-end_date rows even before run_expiry_job runs,
    # while active_only=false still reflects status='active' until expiry commits.
    assert client.get("/api/games").json() == {"items": [], "total": 0}
    assert client.get("/api/games", params={"active_only": "false"}).json()["items"][0]["status"] == "active"

    await run_expiry_job(create_session_factory(db_engine), now=now)

    assert client.get("/api/games").json() == {"items": [], "total": 0}
    assert client.get("/api/games", params={"active_only": "false"}).json()["total"] == 1

    detail = client.get(f"/api/games/{expiring.id}")
    assert detail.status_code == 200
    assert detail.json()["status"] == "expired"

    missing = client.get("/api/games/999999")
    assert missing.status_code == 404
