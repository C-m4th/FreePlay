"""Gemini-backed game summarizer with strict JSON validation and deterministic fallback."""

import asyncio
import logging
import time
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, sessionmaker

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
from app.core.logging import sanitize_error_message
from app.models.game import Game

logger = logging.getLogger("freeplay.ai.summarizer")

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

    async def enrich_game_ids(
        self,
        session_factory: sessionmaker[Session],
        game_ids: Sequence[int],
        *,
        timeout_seconds: float | None = None,
    ) -> tuple[int, str | None]:
        """Enrich only the specified active games within a bounded timeout.

        Already-enriched non-fallback games are skipped (0 Gemini calls). Active
        429 cooldown or missing configuration returns immediately without waiting.
        """
        ordered_ids = list(dict.fromkeys(int(gid) for gid in game_ids))
        if not ordered_ids or not self._client.is_configured or self._client.is_in_cooldown:
            return 0, None

        with session_factory() as session:
            rows = list(
                session.scalars(
                    select(Game).where(Game.id.in_(ordered_ids), Game.status == "active")
                ).all()
            )
            by_id = {row.id: row for row in rows}

        target_ids = [
            gid
            for gid in ordered_ids
            if (game := by_id.get(gid)) is not None
            and not (game.ai_summary and game.ai_summary.strip() and not game.ai_is_fallback)
        ]
        if not target_ids:
            return 0, None

        loop = asyncio.get_running_loop()
        deadline = (
            loop.time() + float(timeout_seconds) if timeout_seconds is not None else None
        )
        enriched = 0
        last_error: str | None = None

        for gid in target_ids:
            if self._client.is_in_cooldown:
                last_error = f"cooldown_active:{self._client.cooldown_kind}"
                break
            remaining: float | None = None
            if deadline is not None:
                remaining = deadline - loop.time()
                if remaining <= 0:
                    last_error = "enrichment_timeout"
                    break

            with session_factory() as session:
                try:
                    game = session.get(Game, gid)
                    if game is None or game.status != "active":
                        continue
                    coro = self.enrich_game(session, game)
                    result = (
                        await asyncio.wait_for(coro, timeout=remaining)
                        if remaining is not None
                        else await coro
                    )
                    session.commit()
                except TimeoutError:
                    session.rollback()
                    last_error = "enrichment_timeout"
                    logger.warning(
                        "Pre-broadcast AI enrichment timed out for game %d; using template.",
                        gid,
                    )
                    break
                except Exception as exc:  # noqa: BLE001 - broadcast never blocks on AI faults
                    session.rollback()
                    last_error = sanitize_error_message(exc, self._settings)
                    logger.warning(
                        "Pre-broadcast AI enrichment failed for game %d (%s); using template.",
                        gid,
                        last_error,
                    )
                    break

                if not result.is_fallback:
                    enriched += 1
                elif result.fallback_reason and last_error is None:
                    last_error = result.fallback_reason

        return enriched, last_error
