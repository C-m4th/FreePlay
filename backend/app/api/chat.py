"""Public grounded chat endpoint (POST /api/chat)."""

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.ai.client import GeminiClient
from app.ai.qa import GameNotFoundError, GroundedQA
from app.core.config import Settings, get_settings
from app.core.db import get_db
from app.schemas.chat import ChatRequest, ChatResponse

logger = logging.getLogger("freeplay.api.chat")
router = APIRouter(prefix="/api", tags=["chat"])


def get_gemini_client(request: Request) -> GeminiClient:
    """Return the app-scoped Gemini client."""
    return request.app.state.gemini_client


def enforce_chat_rate_limit(request: Request) -> None:
    """Reject callers exceeding the per-minute chat quota."""
    key = request.client.host if request.client else "unknown"
    if not request.app.state.chat_rate_limiter.allow(key):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many chat requests. Please wait a minute and try again.",
            headers={"Retry-After": "60"},
        )


@router.post(
    "/chat",
    response_model=ChatResponse,
    dependencies=[Depends(enforce_chat_rate_limit)],
    responses={
        status.HTTP_404_NOT_FOUND: {"description": "Game not found"},
        status.HTTP_429_TOO_MANY_REQUESTS: {"description": "Rate limit exceeded"},
    },
    summary="Ask a grounded question about free PC game giveaways",
)
async def chat(
    payload: ChatRequest,
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
    client: Annotated[GeminiClient, Depends(get_gemini_client)],
) -> ChatResponse:
    """Answer only from stored giveaway metadata; falls back to templates when AI fails."""
    qa = GroundedQA(settings, client)
    try:
        result = await qa.answer(db, question=payload.question, game_id=payload.game_id)
    except GameNotFoundError:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Game not found")

    try:
        db.commit()
    except Exception:
        db.rollback()
        logger.exception("Failed to persist AI call log for chat request.")

    return ChatResponse(
        answer=result.answer,
        status=result.status,
        game_ids=result.game_ids,
        is_fallback=result.is_fallback,
        disclaimer=result.disclaimer,
        claim_urls=result.claim_urls,
    )
