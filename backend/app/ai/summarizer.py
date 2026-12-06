"""Gemini-backed game summarizer with strict JSON validation and deterministic fallback."""

import time
from dataclasses import dataclass

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.ai import errors as ai_errors
from app.ai.client import FALLBACK_MODEL_NAME, GeminiClient
from app.ai.disclaimer import inject_disclaimer
from app.ai.errors import AIError
from app.ai.fallback import build_fallback_summary, format_end_date
from app.ai.guardrails import detect_prompt_injection
from app.ai.prompts import (
    SUMMARY_SYSTEM_INSTRUCTION,
    build_game_metadata,
    build_summary_prompt,
)
from app.ai.schemas import GameSummaryOutput, parse_strict_json
from app.ai.telemetry import log_ai_call
from app.core.config import Settings
from app.models.game import Game

TASK_TYPE = "summarize"
_RETRYABLE_JSON_ERRORS = frozenset({ai_errors.INVALID_JSON, ai_errors.SCHEMA_VALIDATION})


@dataclass(frozen=True)
class SummaryResult:
    """Outcome of summarizing one game."""

    summary: str
    genre_tags: list[str]
    platform: str
    expiry: str | None
    is_fallback: bool
    fallback_reason: str | None
    latency_ms: float
    injection_detected: bool

    @property
    def display_text(self) -> str:
        return inject_disclaimer(self.summary, is_fallback=self.is_fallback)


class GameSummarizer:
    """Creates validated summaries; never raises AI errors to callers."""

    def __init__(self, settings: Settings, client: GeminiClient | None = None) -> None:
        self._settings = settings
        self._client = client or GeminiClient(settings)

    def _leaks_secret(self, text: str) -> bool:
        key = (self._settings.gemini_api_key or "").strip()
        return len(key) >= 6 and key in text

    @staticmethod
    def _summary_from_stored(
        game: Game, *, is_fallback: bool, fallback_reason: str | None
    ) -> SummaryResult:
        platforms = [p.strip() for p in (game.platforms or []) if isinstance(p, str) and p.strip()]
        platform = ", ".join(platforms)[:120] if platforms else "PC"
        return SummaryResult(
            summary=game.ai_summary or "",
            genre_tags=list(game.ai_genre_tags or []),
            platform=platform,
            expiry=format_end_date(game.end_date),
            is_fallback=is_fallback,
            fallback_reason=fallback_reason,
            latency_ms=0.0,
            injection_detected=False,
        )

    async def summarize(self, game: Game, *, session: Session | None = None) -> SummaryResult:
        if game.ai_summary and game.ai_summary.strip():
            if not game.ai_is_fallback:
                return self._summary_from_stored(game, is_fallback=False, fallback_reason=None)
            active_cooldown = self._client.cooldown_kind
            if active_cooldown is not None:
                return self._summary_from_stored(
                    game,
                    is_fallback=True,
                    fallback_reason=f"cooldown_active:{active_cooldown}",
                )

        started = time.perf_counter()
        metadata, injection_detected = build_game_metadata(game)
        model_name = self._client.model_name
        reason: str | None = None
        output: GameSummaryOutput | None = None
        base_prompt = build_summary_prompt(metadata)

        for attempt in range(2):
            prompt = (
                base_prompt
                if attempt == 0
                else (
                    f"{base_prompt}\n"
                    "Your previous output was not valid JSON for the required schema. "
                    "Return ONLY a single valid JSON object matching the schema."
                )
            )
            try:
                raw = await self._client.generate_json(
                    system_instruction=SUMMARY_SYSTEM_INSTRUCTION,
                    prompt=prompt,
                    response_schema=GameSummaryOutput,
                    max_output_tokens=400,
                    task_type=TASK_TYPE,
                )
                parsed = parse_strict_json(raw, GameSummaryOutput)
                combined = f"{parsed.summary} {parsed.platform} {parsed.expiry or ''}"
                if detect_prompt_injection(combined) or self._leaks_secret(combined):
                    raise AIError(ai_errors.OUTPUT_GUARDRAIL)
                output = parsed
                reason = None
                break
            except AIError as exc:
                if attempt == 0 and exc.reason in _RETRYABLE_JSON_ERRORS:
                    continue
                reason = exc.log_reason
                if exc.reason == ai_errors.MISSING_API_KEY:
                    model_name = FALLBACK_MODEL_NAME
                break

        if output is None:
            output = build_fallback_summary(game)
        latency_ms = (time.perf_counter() - started) * 1000.0
        is_fallback = reason is not None

        log_ai_call(
            session,
            task_type=TASK_TYPE,
            model_name=model_name,
            latency_ms=latency_ms,
            succeeded=not is_fallback,
            used_fallback=is_fallback,
            fallback_reason=reason,
            game_id=game.id,
        )
        return SummaryResult(
            summary=output.summary,
            genre_tags=list(output.genre_tags),
            platform=output.platform,
            expiry=output.expiry,
            is_fallback=is_fallback,
            fallback_reason=reason,
            latency_ms=latency_ms,
            injection_detected=injection_detected,
        )

    async def enrich_game(self, session: Session, game: Game) -> SummaryResult:
        """Summarize and persist onto the game row (flush only; caller commits)."""
        result = await self.summarize(game, session=session)
        game.ai_summary = result.summary
        game.ai_genre_tags = list(result.genre_tags)
        game.ai_is_fallback = result.is_fallback
        session.flush()
        return result

    async def enrich_pending(self, session: Session, *, limit: int = 20) -> int:
        """Enrich active games lacking a summary, or retry fallbacks when cooldown is inactive."""
        can_retry_fallbacks = self._client.is_configured and not self._client.is_in_cooldown
        condition = (
            or_(Game.ai_summary.is_(None), Game.ai_is_fallback.is_(True))
            if can_retry_fallbacks
            else Game.ai_summary.is_(None)
        )
        stmt = (
            select(Game)
            .where(Game.status == "active", condition)
            .order_by(Game.id.asc())
            .limit(limit)
        )
        games = list(session.scalars(stmt).all())
        for game in games:
            await self.enrich_game(session, game)
        if games:
            session.commit()
        return len(games)
