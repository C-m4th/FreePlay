"""Strict Pydantic schemas for Gemini structured outputs and JSON parsing."""

import json
import re
from typing import Any, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from app.ai import errors as ai_errors
from app.ai.errors import AIError
from app.ai.guardrails import contains_disallowed_url

CitationField = Literal[
    "title",
    "store",
    "end_date",
    "worth",
    "genres",
    "platforms",
    "min_specs",
    "description",
    "claim_url",
    "source_attribution",
    "status",
    "ai_genre_tags",
    "category",
    "category_label",
    "needs_base_game",
]

ALLOWED_CITATION_FIELDS: tuple[str, ...] = (
    "title",
    "store",
    "end_date",
    "worth",
    "genres",
    "platforms",
    "min_specs",
    "description",
    "claim_url",
    "source_attribution",
    "status",
    "ai_genre_tags",
    "category",
    "category_label",
    "needs_base_game",
)

_TAG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 &'\-]{0,31}$")

T = TypeVar("T", bound=BaseModel)


class GameSummaryOutput(BaseModel):
    """Validated AI (or fallback) summary of a single giveaway."""

    model_config = ConfigDict(extra="forbid")

    summary: str = Field(min_length=20, max_length=400)
    genre_tags: list[str] = Field(default_factory=list, max_length=5)
    platform: str = Field(min_length=1, max_length=120)
    expiry: str | None = Field(default=None, max_length=100)

    @field_validator("summary")
    @classmethod
    def _validate_summary(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 20:
            raise ValueError("summary too short")
        if contains_disallowed_url(cleaned):
            raise ValueError("summary must not contain URLs")
        return cleaned

    @field_validator("platform")
    @classmethod
    def _validate_platform(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("platform must not be empty")
        if contains_disallowed_url(cleaned):
            raise ValueError("platform must not contain URLs")
        return cleaned

    @field_validator("expiry")
    @classmethod
    def _validate_expiry(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            return None
        if contains_disallowed_url(cleaned):
            raise ValueError("expiry must not contain URLs")
        return cleaned

    @field_validator("genre_tags")
    @classmethod
    def _validate_tags(cls, values: list[str]) -> list[str]:
        result: list[str] = []
        seen: set[str] = set()
        for raw in values:
            tag = raw.strip()
            if not _TAG_RE.match(tag):
                raise ValueError("invalid genre tag")
            key = tag.lower()
            if key not in seen:
                seen.add(key)
                result.append(tag)
        return result


class QAAnswerOutput(BaseModel):
    """Validated grounded answer produced by the Q&A model or fallback templates."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["answered", "not_in_metadata", "off_topic"]
    answer: str = Field(min_length=1, max_length=800)
    cited_fields: list[CitationField] = Field(default_factory=list, max_length=15)


_FENCE_RE = re.compile(r"^```(?:json|JSON)?\s*\n?(.*?)\n?```$", re.DOTALL)


def _reject_constant(name: str) -> Any:
    raise ValueError(f"non-finite JSON constant {name}")


def parse_strict_json(raw: str, model: type[T]) -> T:
    """Parse raw model text as a single JSON object and validate it strictly."""
    text = (raw or "").strip()
    fence = _FENCE_RE.match(text)
    if fence:
        text = fence.group(1).strip()
    try:
        data = json.loads(text, parse_constant=_reject_constant)
    except (ValueError, RecursionError) as exc:
        raise AIError(ai_errors.INVALID_JSON, type(exc).__name__) from exc
    if not isinstance(data, dict):
        raise AIError(ai_errors.INVALID_JSON, "expected a JSON object")
    try:
        return model.model_validate(data, strict=True)
    except ValidationError as exc:
        raise AIError(
            ai_errors.SCHEMA_VALIDATION, f"{exc.error_count()} validation error(s)"
        ) from exc
