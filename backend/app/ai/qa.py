"""Grounded Q&A over stored giveaway metadata with guardrails and deterministic fallback."""

import time
from dataclasses import dataclass
from typing import Any, Literal

from sqlalchemy.orm import Session

from app.ai import errors as ai_errors
from app.ai.catalog_intent import (
    CATALOG_LIST_LIMIT,
    build_plain_catalog_reply,
    detect_catalog_intent,
)
from app.ai.client import FALLBACK_MODEL_NAME, GeminiClient
from app.ai.disclaimer import disclaimer_for, inject_disclaimer
from app.ai.errors import AIError
from app.ai.fallback import (
    INJECTION_MESSAGE,
    NO_CONTEXT_MESSAGE,
    OFF_TOPIC_MESSAGE,
    build_fallback_answer,
)
from app.ai.guardrails import (
    MAX_QUESTION_CHARS,
    classify_off_topic,
    detect_prompt_injection,
    filter_urls,
    normalize_text,
)
from app.ai.prompts import QA_SYSTEM_INSTRUCTION, build_game_metadata, build_qa_prompt
from app.ai.schemas import QAAnswerOutput, parse_strict_json
from app.ai.telemetry import log_ai_call
from app.core.config import Settings
from app.core.repositories import GameRepository
from app.models.game import Game

TASK_TYPE = "chat"
GUARDRAIL_MODEL_NAME = "guardrail"

ChatStatus = Literal["answered", "not_in_metadata", "off_topic", "blocked"]


class GameNotFoundError(Exception):
    """Raised when a chat request references an unknown game_id."""


@dataclass(frozen=True)
class ChatResult:
    """Final chat response; `answer` already includes the disclaimer."""

    answer: str
    status: ChatStatus
    is_fallback: bool
    fallback_reason: str | None
    game_ids: list[int]
    disclaimer: str
    latency_ms: float


def _is_empty(value: Any) -> bool:
    return value is None or value == "" or value == [] or value == {}


class GroundedQA:
    """Answers questions strictly from stored metadata; blocks injection and off-topic."""

    CATALOG_LIMIT = 20

    def __init__(self, settings: Settings, client: GeminiClient | None = None) -> None:
        self._settings = settings
        self._client = client or GeminiClient(settings)

    def _leaks_secret(self, text: str) -> bool:
        key = (self._settings.gemini_api_key or "").strip()
        return len(key) >= 6 and key in text

    def _finish(
        self,
        session: Session,
        *,
        started: float,
        text: str,
        status: ChatStatus,
        is_fallback: bool,
        reason: str | None,
        model_name: str,
        succeeded: bool,
        game_ids: list[int],
    ) -> ChatResult:
        latency_ms = (time.perf_counter() - started) * 1000.0
        log_ai_call(
            session,
            task_type=TASK_TYPE,
            model_name=model_name,
            latency_ms=latency_ms,
            succeeded=succeeded,
            used_fallback=is_fallback,
            fallback_reason=reason,
            game_id=game_ids[0] if len(game_ids) == 1 else None,
        )
        is_refusal = status in ("blocked", "off_topic")
        return ChatResult(
            answer=inject_disclaimer(text, is_fallback=is_fallback, is_refusal=is_refusal),
            status=status,
            is_fallback=is_fallback,
            fallback_reason=reason,
            game_ids=game_ids,
            disclaimer=disclaimer_for(is_fallback, is_refusal=is_refusal),
            latency_ms=latency_ms,
        )

    def _validate_model_answer(
        self,
        output: QAAnswerOutput,
        metadata_list: list[dict[str, Any]],
        games: list[Game],
    ) -> QAAnswerOutput:
        """Post-checks on a parsed model answer; raises AIError when unusable."""
        if detect_prompt_injection(output.answer) or self._leaks_secret(output.answer):
            raise AIError(ai_errors.OUTPUT_GUARDRAIL)

        if output.status == "answered":
            if not output.cited_fields:
                raise AIError(ai_errors.UNGROUNDED_ANSWER, "no citations")
            for field in output.cited_fields:
                if all(_is_empty(meta.get(field)) for meta in metadata_list):
                    raise AIError(ai_errors.UNGROUNDED_ANSWER, f"empty field {field}")

        allowed = {game.claim_url for game in games}
        cleaned, _removed = filter_urls(output.answer, allowed_exact=allowed)
        answer = OFF_TOPIC_MESSAGE if output.status == "off_topic" else cleaned
        return QAAnswerOutput(
            status=output.status,
            answer=answer or OFF_TOPIC_MESSAGE,
            cited_fields=list(output.cited_fields),
        )

    async def answer(
        self,
        session: Session,
        *,
        question: str,
        game_id: int | None = None,
    ) -> ChatResult:
        started = time.perf_counter()
        q = normalize_text(question, MAX_QUESTION_CHARS)

        if detect_prompt_injection(q):
            return self._finish(
                session,
                started=started,
                text=INJECTION_MESSAGE,
                status="blocked",
                is_fallback=True,
                reason="blocked:prompt_injection",
                model_name=GUARDRAIL_MODEL_NAME,
                succeeded=False,
                game_ids=[game_id] if game_id is not None else [],
            )

        if (catalog_intent := detect_catalog_intent(q, game_scoped=game_id is not None)) is not None:
            catalog_games, total = GameRepository.list_games(
                session,
                store=catalog_intent.store_slug,
                active_only=True,
                limit=CATALOG_LIST_LIMIT,
            )
            if total == 0:
                text = (
                    NO_CONTEXT_MESSAGE
                    if catalog_intent.store_slug is None
                    else build_plain_catalog_reply([], 0, store_slug=catalog_intent.store_slug)
                )
                return self._finish(
                    session,
                    started=started,
                    text=text,
                    status="not_in_metadata",
                    is_fallback=True,
                    reason="catalog:empty",
                    model_name="catalog-db",
                    succeeded=False,
                    game_ids=[],
                )
            return self._finish(
                session,
                started=started,
                text=build_plain_catalog_reply(
                    catalog_games,
                    total,
                    store_slug=catalog_intent.store_slug,
                ),
                status="answered",
                is_fallback=True,
                reason="catalog:db_filter",
                model_name="catalog-db",
                succeeded=True,
                game_ids=[g.id for g in catalog_games],
            )

        if game_id is not None:
            game = GameRepository.get_by_id(session, game_id)
            if game is None:
                raise GameNotFoundError(f"Game {game_id} not found")
            games = [game]
        else:
            games, _total = GameRepository.list_games(
                session, active_only=True, limit=self.CATALOG_LIMIT
            )
        game_ids = [g.id for g in games]

        if classify_off_topic(q, [g.title for g in games], has_game=game_id is not None):
            return self._finish(
                session,
                started=started,
                text=OFF_TOPIC_MESSAGE,
                status="off_topic",
                is_fallback=True,
                reason="blocked:off_topic",
                model_name=GUARDRAIL_MODEL_NAME,
                succeeded=False,
                game_ids=game_ids,
            )

        if not games:
            return self._finish(
                session,
                started=started,
                text=NO_CONTEXT_MESSAGE,
                status="not_in_metadata",
                is_fallback=True,
                reason="no_context",
                model_name=GUARDRAIL_MODEL_NAME,
                succeeded=False,
                game_ids=[],
            )

        scoped = game_id is not None
        if not self._client.is_configured:
            fallback = build_fallback_answer(q, games, game_scoped=scoped)
            return self._finish(
                session,
                started=started,
                text=fallback.answer,
                status=fallback.status,
                is_fallback=True,
                reason=ai_errors.MISSING_API_KEY,
                model_name=FALLBACK_MODEL_NAME,
                succeeded=False,
                game_ids=game_ids,
            )

        metadata_list = [build_game_metadata(g)[0] for g in games]
        model_name = self._client.model_name
        try:
            raw = await self._client.generate_json(
                system_instruction=QA_SYSTEM_INSTRUCTION,
                prompt=build_qa_prompt(q, metadata_list),
                response_schema=QAAnswerOutput,
                max_output_tokens=512,
                task_type=TASK_TYPE,
            )
            parsed = parse_strict_json(raw, QAAnswerOutput)
            output = self._validate_model_answer(parsed, metadata_list, games)
        except AIError as exc:
            fallback = build_fallback_answer(q, games, game_scoped=scoped)
            return self._finish(
                session,
                started=started,
                text=fallback.answer,
                status=fallback.status,
                is_fallback=True,
                reason=exc.log_reason,
                model_name=model_name,
                succeeded=False,
                game_ids=game_ids,
            )

        return self._finish(
            session,
            started=started,
            text=output.answer,
            status=output.status,
            is_fallback=False,
            reason=None,
            model_name=model_name,
            succeeded=True,
            game_ids=game_ids,
        )
