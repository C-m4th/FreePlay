"""Public REST endpoints for querying aggregated free PC game giveaways."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.repositories import GameRepository
from app.schemas.game import GameListResponse, GameRead

router = APIRouter(prefix="/api", tags=["games"])


@router.get(
    "/games",
    response_model=GameListResponse,
    summary="List aggregated free PC game giveaways",
)
def list_games(
    db: Annotated[Session, Depends(get_db)],
    store: Annotated[str | None, Query(description="Filter by storefront (e.g. epic, steam, gog)")] = None,
    active_only: Annotated[bool, Query(description="Return only active giveaways when true")] = True,
    limit: Annotated[int, Query(ge=1, le=200, description="Maximum items to return")] = 50,
    offset: Annotated[int, Query(ge=0, description="Pagination offset")] = 0,
) -> GameListResponse:
    """Return active or historical giveaways filtered by store with exact total count."""
    items, total = GameRepository.list_games(
        db,
        store=store,
        active_only=active_only,
        limit=limit,
        offset=offset,
    )
    return GameListResponse(
        items=[GameRead.model_validate(game) for game in items],
        total=total,
    )


@router.get(
    "/games/{game_id}",
    response_model=GameRead,
    responses={status.HTTP_404_NOT_FOUND: {"description": "Game not found"}},
    summary="Fetch a single game giveaway by ID",
)
def get_game(
    game_id: int,
    db: Annotated[Session, Depends(get_db)],
) -> GameRead:
    """Return full details for a single giveaway record."""
    game = GameRepository.get_by_id(db, game_id)
    if game is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Game not found",
        )
    return GameRead.model_validate(game)
