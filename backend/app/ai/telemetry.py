"""AI call telemetry: persists AICallLog rows and emits one safe log line per call.

Prompts, user questions, and API keys are never logged.
"""

import logging

from sqlalchemy.orm import Session

from app.core.repositories import AICallLogRepository

logger = logging.getLogger("freeplay.ai")


def log_ai_call(
    session: Session | None,
    *,
    task_type: str,
    model_name: str,
    latency_ms: float,
    succeeded: bool,
    used_fallback: bool,
    fallback_reason: str | None = None,
    game_id: int | None = None,
) -> None:
    """Record one AI call (or fallback/guardrail decision)."""
    if session is not None:
        AICallLogRepository.record(
            session,
            task_type=task_type,
            model_name=model_name,
            latency_ms=latency_ms,
            succeeded=succeeded,
            used_fallback=used_fallback,
            fallback_reason=fallback_reason,
            game_id=game_id,
        )
    level = logging.WARNING if used_fallback else logging.INFO
    logger.log(
        level,
        "ai_call task=%s model=%s latency_ms=%.1f succeeded=%s used_fallback=%s reason=%s game_id=%s",
        task_type,
        model_name,
        latency_ms,
        succeeded,
        used_fallback,
        fallback_reason,
        game_id,
    )
