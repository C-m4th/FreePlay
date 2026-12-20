"""Public REST endpoints for querying aggregated free PC game giveaways."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.ranking import RANKABLE_CATEGORIES, classify_offer
from app.core.repositories import GameRepository
from app.core.visibility import VisibilityContext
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
    category: Annotated[
        str | None,
        Query(description="Filter by offer category (e.g. full_game_store, full_game_key, store_content)"),
    ] = None,
    sort: Annotated[
        Literal["best", "newest", "ending"],
        Query(description="Sort mode: best (default rank order), newest, or ending soonest"),
    ] = "best",
    active_only: Annotated[bool, Query(description="Return only active giveaways when true")] = True,
    limit: Annotated[int, Query(ge=1, le=200, description="Maximum items to return")] = 50,
    offset: Annotated[int, Query(ge=0, description="Pagination offset")] = 0,
) -> GameListResponse:
    """Return active or historical giveaways filtered by store/category with exact total count."""
    norm_category: str | None = None
    if category is not None and category.strip():
        norm_category = category.strip().lower()
        if norm_category not in RANKABLE_CATEGORIES:
            allowed = ", ".join(sorted(RANKABLE_CATEGORIES))
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid category '{category}'. Allowed: {allowed}.",
            )

    if active_only:
        page = GameRepository.list_ranked_games(
            db,
            store=store,
            category=norm_category,
            sort=sort,
            limit=limit,
            offset=offset,
        )
        return GameListResponse(
            items=[GameRead.from_ranked(item) for item in page.items],
            total=page.total,
        )

    visibility = VisibilityContext.load(db)
    raw_items, total = GameRepository.list_games(
        db,
        store=store,
        active_only=False,
        limit=200 if norm_category is not None else limit,
        offset=0 if norm_category is not None else offset,
    )
    if norm_category is not None:
        classified = [
            (game, classify_offer(game, api_type=visibility.get_api_type(game)))
            for game in raw_items
        ]
        filtered = [(g, c) for g, c in classified if c.category == norm_category]
        page_slice = filtered[offset : offset + limit]
        return GameListResponse(
            items=[GameRead.from_classification(g, c) for g, c in page_slice],
            total=len(filtered),
        )
    return GameListResponse(
        items=[GameRead.from_game(game, api_type=visibility.get_api_type(game)) for game in raw_items],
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
    api_type = VisibilityContext.load(db).get_api_type(game)
    return GameRead.from_game(game, api_type=api_type)
