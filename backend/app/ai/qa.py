"""Grounded Q&A over stored giveaway metadata with guardrails and deterministic fallback."""

import re
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from sqlalchemy.orm import Session

from app.ai import errors as ai_errors
from app.ai.catalog_intent import (
    _STORE_PATTERNS,
    CATALOG_LIST_LIMIT,
    build_plain_catalog_reply,
    detect_catalog_intent,
    match_web_greeting,
)
from app.ai.client import FALLBACK_MODEL_NAME, GeminiClient
from app.ai.disclaimer import disclaimer_for, inject_disclaimer
from app.ai.errors import AIError
from app.ai.fallback import (
    INJECTION_MESSAGE,
    NO_CONTEXT_MESSAGE,
    OFF_TOPIC_MESSAGE,
    build_fallback_answer,
    store_display_name,
)
from app.ai.guardrails import (
    MAX_QUESTION_CHARS,
    classify_off_topic,
    detect_prompt_injection,
    filter_urls,
    has_store_or_platform_term,
    match_feedback_phrase,
    normalize_text,
)
from app.ai.prompts import (
    QA_SYSTEM_INSTRUCTION,
    build_compact_game_index,
    build_game_metadata,
    build_qa_prompt,
)
from app.ai.schemas import QAAnswerOutput, parse_strict_json
from app.ai.telemetry import log_ai_call
from app.core.config import Settings
from app.core.display import sanitize_claim_url
from app.core.ranking import classify_offer
from app.core.repositories import GameRepository
from app.core.visibility import VisibilityContext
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
    claim_urls: list[str] = field(default_factory=list)


def _is_empty(value: Any) -> bool:
    return value is None or value == "" or value == [] or value == {}


_QUERY_STOPWORDS = frozenset(
    {
        "the",
        "and",
        "for",
        "are",
        "you",
        "with",
        "what",
        "when",
        "where",
        "which",
        "how",
        "any",
        "all",
        "free",
        "game",
        "games",
        "giveaway",
        "giveaways",
        "pc",
        "does",
        "have",
        "this",
        "that",
    }
)
_NUMBER_WORDS: dict[str, int] = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
}
_EXPLICIT_COUNT_RE = re.compile(
    r"(?P<prefix>\b(?:up to|top|first|last|next|showing|listed|at least|"
    r"more than|over|under|another|remaining)\s+|\bof\s+(?:the|these|those)\s+)?"
    r"\b(?P<num>\d+|one|two|three|four|five|six|seven|eight|nine|ten)\b"
    r"(?:\s+[a-z0-9'-]+){0,3}\s+"
    r"\b(?:games?|giveaways?|deals?|titles?|offers?)\b",
    re.IGNORECASE,
)
_BOTH_COUNT_RE = re.compile(
    r"\bboth\b(?:\s+[a-z0-9'-]+){0,4}\s+"
    r"\b(?:games?|giveaways?|deals?|titles?|offers?|epic|steam|gog|itch|indiegala|ubisoft)\b",
    re.IGNORECASE,
)
_TOTAL_CUE_RE = re.compile(
    r"\b(?:there\s+(?:is|are)|only|total|all|active|available|currently)\b",
    re.IGNORECASE,
)
_SUBSET_QUALIFIER_RE = re.compile(
    r"\b(?:rpg|action|puzzle|strategy|simulation|horror|ending|today|tomorrow|"
    r"worth|under|over)\b",
    re.IGNORECASE,
)
_PARTITIVE_AFTER_RE = re.compile(r"^\s+of\s+(?:the|these|those)\b", re.IGNORECASE)


def _select_relevant_games(question: str, all_games: list[Game], limit: int) -> list[Game]:
    """Select the top `limit` active games most relevant to `question`, keeping newest tie-break."""
    if len(all_games) <= limit:
        return list(all_games)

    q_lower = question.lower()
    q_tokens = {
        tok
        for tok in re.findall(r"[a-z0-9]+", q_lower)
        if len(tok) >= 3 and tok not in _QUERY_STOPWORDS
    }

    scored: list[tuple[int, int, Game]] = []
    for idx, game in enumerate(all_games):
        score = 0
        norm_title = (game.normalized_title or game.title or "").lower().strip()
        if norm_title and len(norm_title) >= 3 and norm_title in q_lower:
            score += 12

        title_tokens = {
            tok
            for tok in re.findall(r"[a-z0-9]+", (game.title or "").lower())
            if len(tok) >= 3 and tok not in _QUERY_STOPWORDS
        }
        overlap = len(q_tokens & title_tokens)
        if overlap:
            score += 4 * overlap

        store_slug = (game.store or "").strip().lower()
        store_label = store_display_name(store_slug).lower()
        if (store_slug and re.search(rf"\b{re.escape(store_slug)}\b", q_lower)) or (
            store_label and store_label in q_lower
        ):
            score += 5

        for genre in game.genres or []:
            g_low = str(genre).strip().lower()
            if g_low and g_low in q_lower:
                score += 2

        for plat in game.platforms or []:
            p_low = str(plat).strip().lower()
            if p_low and p_low != "pc" and p_low in q_lower:
                score += 1

        scored.append((-score, idx, game))

    scored.sort(key=lambda item: (item[0], item[1]))
    return [item[2] for item in scored[:limit]]


def _parse_count_token(token: str) -> int | None:
    lowered = token.strip().lower()
    if lowered.isdigit():
        return int(lowered)
    return _NUMBER_WORDS.get(lowered)


def _has_mismatched_count(answer: str, index_games: Sequence[Game]) -> bool:
    """Return True if an answer states a giveaway count that conflicts with `index_games`."""
    if not index_games:
        return False

    for sentence in re.split(r"(?<=[.!?])\s+|\n+", answer):
        sent = sentence.strip()
        if not sent:
            continue

        matched_stores = [slug for slug, pat in _STORE_PATTERNS if pat.search(sent)]
        has_subset_qualifier = bool(_SUBSET_QUALIFIER_RE.search(sent))
        stated_counts: list[int] = []

        if _BOTH_COUNT_RE.search(sent):
            stated_counts.append(2)

        for match in _EXPLICIT_COUNT_RE.finditer(sent):
            if match.group("prefix"):
                continue
            trailing = sent[match.end() : match.end() + 20]
            if _PARTITIVE_AFTER_RE.match(trailing):
                continue
            val = _parse_count_token(match.group("num"))
            if val is not None:
                stated_counts.append(val)

        if not stated_counts:
            continue

        if len(matched_stores) == 1:
            if has_subset_qualifier:
                continue
            target_store = matched_stores[0]
            expected = sum(
                1 for game in index_games if (game.store or "").strip().lower() == target_store
            )
            if any(stated != expected for stated in stated_counts):
                return True
        elif len(matched_stores) == 0:
            if not _TOTAL_CUE_RE.search(sent) or has_subset_qualifier:
                continue
            expected_total = len(index_games)
            if any(stated != expected_total for stated in stated_counts):
                return True

    return False


class GroundedQA:
    """Answers questions strictly from stored metadata; blocks injection and off-topic."""

    CATALOG_LIMIT = 20
    INDEX_LIMIT = 200
    RELEVANT_DETAIL_LIMIT = 8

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
        is_refusal: bool | None = None,
        claim_urls: list[str] | None = None,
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
        resolved_refusal = status in ("blocked", "off_topic") if is_refusal is None else is_refusal
        return ChatResult(
            answer=inject_disclaimer(text, is_fallback=is_fallback, is_refusal=resolved_refusal),
            status=status,
            is_fallback=is_fallback,
            fallback_reason=reason,
            game_ids=game_ids,
            disclaimer=disclaimer_for(is_fallback, is_refusal=resolved_refusal),
            latency_ms=latency_ms,
            claim_urls=list(claim_urls or []),
        )

    @staticmethod
    def _extract_safe_claim_urls(games: Sequence[Game]) -> list[str]:
        seen: dict[str, None] = {}
        for game in games:
            safe = sanitize_claim_url(game.claim_url)
            if safe:
                seen.setdefault(safe, None)
        return list(seen.keys())

    def _validate_model_answer(
        self,
        output: QAAnswerOutput,
        metadata_list: list[dict[str, Any]],
        games: list[Game],
        *,
        question: str = "",
        index_games: Sequence[Game] | None = None,
        catalog_index: list[dict[str, Any]] | None = None,
    ) -> QAAnswerOutput:
        """Post-checks on a parsed model answer; raises AIError when unusable."""
        if detect_prompt_injection(output.answer) or self._leaks_secret(output.answer):
            raise AIError(ai_errors.OUTPUT_GUARDRAIL)

        all_meta = metadata_list + (catalog_index or [])
        if output.status == "off_topic" and question and has_store_or_platform_term(question):
            raise AIError(ai_errors.UNGROUNDED_ANSWER, "false_off_topic")

        if output.status == "answered":
            if not output.cited_fields:
                raise AIError(ai_errors.UNGROUNDED_ANSWER, "no citations")
            for field in output.cited_fields:
                if all(_is_empty(meta.get(field)) for meta in all_meta):
                    raise AIError(ai_errors.UNGROUNDED_ANSWER, f"empty field {field}")
            if index_games and _has_mismatched_count(output.answer, index_games):
                raise AIError(ai_errors.UNGROUNDED_ANSWER, "mismatched_count")

        url_pool = index_games if index_games is not None else games
        allowed = {game.claim_url for game in url_pool if game.claim_url}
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

        if (feedback_reply := match_feedback_phrase(q)) is not None:
            return self._finish(
                session,
                started=started,
                text=feedback_reply,
                status="answered",
                is_fallback=True,
                is_refusal=True,
                reason="feedback:acknowledged",
                model_name=GUARDRAIL_MODEL_NAME,
                succeeded=True,
                game_ids=[],
            )

        if (greeting_reply := match_web_greeting(q)) is not None:
            return self._finish(
                session,
                started=started,
                text=greeting_reply,
                status="answered",
                is_fallback=True,
                is_refusal=True,
                reason="greeting:friendly",
                model_name=GUARDRAIL_MODEL_NAME,
                succeeded=True,
                game_ids=[],
            )

        if (
            catalog_intent := detect_catalog_intent(
                q,
                game_scoped=game_id is not None,
                include_vague_and_slash=True,
            )
        ) is not None:
            page = GameRepository.list_ranked_games(
                session,
                store=catalog_intent.store_slug,
                category=catalog_intent.category,
                sort="best",
                limit=CATALOG_LIST_LIMIT,
                settings=self._settings,
            )
            catalog_games = [item.game for item in page.items]
            classifications = {item.game.id: item.classification for item in page.items}
            if page.total == 0:
                text = (
                    NO_CONTEXT_MESSAGE
                    if (catalog_intent.store_slug is None and catalog_intent.category is None)
                    else build_plain_catalog_reply(
                        [],
                        0,
                        store_slug=catalog_intent.store_slug,
                        category=catalog_intent.category,
                    )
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
            shown_catalog = catalog_games[:CATALOG_LIST_LIMIT]
            return self._finish(
                session,
                started=started,
                text=build_plain_catalog_reply(
                    catalog_games,
                    page.total,
                    store_slug=catalog_intent.store_slug,
                    category=catalog_intent.category,
                    classifications=classifications,
                    hidden_category_counts=(
                        page.hidden_category_counts if not catalog_intent.category else None
                    ),
                    rank_order=self._settings.offer_rank_order_list,
                ),
                status="answered",
                is_fallback=True,
                reason="catalog:db_filter",
                model_name="catalog-db",
                succeeded=True,
                game_ids=[g.id for g in catalog_games],
                claim_urls=self._extract_safe_claim_urls(shown_catalog),
            )

        scoped = game_id is not None
        if scoped:
            game = GameRepository.get_by_id(session, game_id)
            if game is None:
                raise GameNotFoundError(f"Game {game_id} not found")
            vis = VisibilityContext.load(session)
            classifications = {
                game.id: classify_offer(game, api_type=vis.get_api_type(game))
            }
            all_active = [game]
            detail_games = [game]
            catalog_index: list[dict[str, Any]] | None = None
        else:
            ranked_page = GameRepository.list_ranked_games(
                session,
                sort="best",
                limit=self.INDEX_LIMIT,
                offset=0,
                settings=self._settings,
            )
            all_active = [item.game for item in ranked_page.items]
            classifications = {item.game.id: item.classification for item in ranked_page.items}
            detail_games = _select_relevant_games(q, all_active, self.RELEVANT_DETAIL_LIMIT)
            catalog_index = build_compact_game_index(all_active, classifications=classifications)
        game_ids = [g.id for g in detail_games]

        if classify_off_topic(q, [g.title for g in all_active], has_game=scoped):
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

        if not all_active:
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

        fallback_games = detail_games + [g for g in all_active if g not in detail_games]
        if not self._client.is_configured:
            fallback = build_fallback_answer(
                q,
                fallback_games,
                game_scoped=scoped,
                classifications=classifications,
            )
            cited_pool = [
                g
                for g in all_active
                if g.id in set(game_ids) or (g.claim_url and g.claim_url in fallback.answer)
            ]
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
                claim_urls=(
                    self._extract_safe_claim_urls(cited_pool)
                    if fallback.status == "answered"
                    else []
                ),
            )

        metadata_list = [
            build_game_metadata(g, classification=classifications.get(g.id))[0]
            for g in detail_games
        ]
        model_name = self._client.model_name
        try:
            raw = await self._client.generate_json(
                system_instruction=QA_SYSTEM_INSTRUCTION,
                prompt=build_qa_prompt(q, metadata_list, catalog_index=catalog_index),
                response_schema=QAAnswerOutput,
                max_output_tokens=512,
                task_type=TASK_TYPE,
            )
            parsed = parse_strict_json(raw, QAAnswerOutput)
            output = self._validate_model_answer(
                parsed,
                metadata_list,
                detail_games,
                question=q,
                index_games=all_active,
                catalog_index=catalog_index,
            )
        except AIError as exc:
            fallback = build_fallback_answer(
                q,
                fallback_games,
                game_scoped=scoped,
                classifications=classifications,
            )
            cited_pool = [
                g
                for g in all_active
                if g.id in set(game_ids) or (g.claim_url and g.claim_url in fallback.answer)
            ]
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
                claim_urls=(
                    self._extract_safe_claim_urls(cited_pool)
                    if fallback.status == "answered"
                    else []
                ),
            )

        cited_pool = [
            g
            for g in all_active
            if g.id in set(game_ids) or (g.claim_url and g.claim_url in output.answer)
        ]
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
            claim_urls=(
                self._extract_safe_claim_urls(cited_pool)
                if output.status == "answered"
                else []
            ),
        )
