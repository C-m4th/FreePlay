"""Public REST endpoints for querying aggregated free PC game giveaways."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.ranking import RANKABLE_CATEGORIES, classify_offer
from app.core.repositories import GameRepository
from app.core.visibility import VisibilityContext
from app.schemas.game import GameFacetsResponse, GameListResponse, GameRead

router = APIRouter(prefix="/api", tags=["games"])


def _parse_categories(raw_category: str | None) -> list[str]:
    """Parse and strictly validate single or comma-separated category query tokens."""
    if raw_category is None or not raw_category.strip():
        return []
    tokens: list[str] = []
    for part in raw_category.split(","):
        norm = part.strip().lower()
        if not norm:
            continue
        if norm not in RANKABLE_CATEGORIES:
            allowed = ", ".join(sorted(RANKABLE_CATEGORIES))
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid category '{part.strip()}'. Allowed: {allowed}.",
            )
        if norm not in tokens:
            tokens.append(norm)
    return tokens


@router.get(
    "/games",
    response_model=GameListResponse,
    summary="List aggregated free PC game giveaways",
)
def list_games(
    db: Annotated[Session, Depends(get_db)],
    store: Annotated[
        str | None,
        Query(max_length=64, description="Filter by storefront (e.g. epic, steam, gog, other)"),
    ] = None,
    category: Annotated[
        str | None,
        Query(
            max_length=200,
            description="Filter by one or comma-separated offer categories",
        ),
    ] = None,
    q: Annotated[
        str | None,
        Query(max_length=100, description="Case-insensitive literal search query"),
    ] = None,
    sort: Annotated[
        Literal["best", "newest", "ending"],
        Query(description="Sort mode: best (default rank order), newest, or ending soonest"),
    ] = "best",
    active_only: Annotated[bool, Query(description="Return only active giveaways when true")] = True,
    limit: Annotated[int, Query(ge=1, le=50, description="Maximum items to return (max 50)")] = 50,
    offset: Annotated[int, Query(ge=0, description="Pagination offset")] = 0,
) -> GameListResponse:
    """Return active or historical giveaways filtered by store/category/search with exact total."""
    target_categories = _parse_categories(category)

    if active_only:
        page = GameRepository.list_ranked_games(
            db,
            store=store,
            categories=target_categories or None,
            search=q,
            allow_other_store_bucket=True,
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
        search=q,
        limit=200 if target_categories else limit,
        offset=0 if target_categories else offset,
    )
    if target_categories:
        target_set = set(target_categories)
        classified = [
            (game, classify_offer(game, api_type=visibility.get_api_type(game)))
            for game in raw_items
        ]
        filtered = [(g, c) for g, c in classified if c.category in target_set]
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
    "/games/facets",
    response_model=GameFacetsResponse,
    summary="Fetch category-tab and store-chip counts for the current filters",
)
def get_game_facets(
    db: Annotated[Session, Depends(get_db)],
    store: Annotated[
        str | None,
        Query(max_length=64, description="Filter by storefront (e.g. epic, steam, gog, other)"),
    ] = None,
    category: Annotated[
        str | None,
        Query(
            max_length=200,
            description="Filter by one or comma-separated offer categories",
        ),
    ] = None,
    q: Annotated[
        str | None,
        Query(max_length=100, description="Case-insensitive literal search query"),
    ] = None,
) -> GameFacetsResponse:
    """Return exact facet counts per category tab and store chip using shared visibility rules."""
    target_categories = _parse_categories(category)
    facets = GameRepository.get_game_facets(
        db,
        store=store,
        categories=target_categories or None,
        search=q,
    )
    return GameFacetsResponse(**facets)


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
