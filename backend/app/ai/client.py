"""Thin async wrapper around the official google-genai SDK with typed error mapping."""

import asyncio
import re
import threading
import time
from collections import deque
from collections.abc import Callable
from typing import Any, Literal

import httpx
from google import genai
from google.genai import errors as genai_errors
from google.genai import types
from pydantic import BaseModel

from app.ai import errors as ai_errors
from app.ai.errors import AIError
from app.core.config import Settings

FALLBACK_MODEL_NAME = "fallback-template"
# Gemini API enforces a 10s minimum on the X-Server-Timeout header set by HttpOptions.timeout;
# shorter client deadlines (default 8.0s) are enforced via asyncio.wait_for().
MIN_SERVER_TIMEOUT_MS = 10_000
MAX_ERROR_DETAIL_CHARS = 200
_SECRET_PATTERN = re.compile(
    r"(AIza[A-Za-z0-9_\-]{10,}|(?i:(?:api[_-]?key|key)\s*[:=]\s*[^\s&\"',}]+))"
)
_DAILY_QUOTA_PATTERN = re.compile(
    r"(?:per[_\s-]?day|daily|requestsperday|\brpd\b)",
    re.IGNORECASE,
)


def classify_quota_kind(detail: str) -> Literal["daily", "minute"]:
    """Distinguish daily quota exhaustion from per-minute rate limits."""
    return "daily" if _DAILY_QUOTA_PATTERN.search(detail or "") else "minute"


class GeminiRpmLimiter:
    """Per-process sliding-window Gemini RPM limiter (assumes a single Uvicorn worker).

    Reserves a small share of the per-minute budget for background summarization
    so bursty public Q&A traffic cannot starve scheduled giveaway enrichment.
    """

    def __init__(
        self,
        max_rpm: int,
        reserved_summary_rpm: int = 0,
        *,
        window_seconds: float = 60.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._max_rpm = max(0, max_rpm)
        self._reserved_summary_rpm = max(0, reserved_summary_rpm)
        self._window_seconds = window_seconds
        self._clock = clock
        self._all_hits: deque[float] = deque()
        self._chat_hits: deque[float] = deque()
        self._lock = threading.Lock()

    def allow(self, task_type: str = "chat") -> tuple[bool, str | None]:
        """Return (allowed, reason) and record the request timestamp if allowed."""
        if self._max_rpm <= 0:
            return True, None
        now = self._clock()
        cutoff = now - self._window_seconds
        with self._lock:
            while self._all_hits and self._all_hits[0] <= cutoff:
                self._all_hits.popleft()
            while self._chat_hits and self._chat_hits[0] <= cutoff:
                self._chat_hits.popleft()

            if len(self._all_hits) >= self._max_rpm:
                return False, "client_rpm_limit:global"

            if task_type != "summarize":
                reserved = min(self._reserved_summary_rpm, self._max_rpm)
                chat_cap = max(0, self._max_rpm - reserved)
                if len(self._chat_hits) >= chat_cap:
                    return False, "client_rpm_limit:summary_reserved"
                self._chat_hits.append(now)

            self._all_hits.append(now)
            return True, None


class GeminiClient:
    """Calls Gemini for strict JSON output; raises AIError on every failure mode."""

    def __init__(
        self,
        settings: Settings,
        sdk_client: Any | None = None,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._settings = settings
        self._sdk_client = sdk_client
        self._clock = clock
        self._rpm_limiter = GeminiRpmLimiter(
            settings.gemini_max_rpm,
            settings.gemini_summary_reserved_rpm,
            clock=clock,
        )
        self._cooldown_lock = threading.Lock()
        self._cooldown_until: float = 0.0
        self._cooldown_kind: Literal["daily", "minute"] | None = None

    @property
    def cooldown_kind(self) -> Literal["daily", "minute"] | None:
        """Return active cooldown kind ('minute' or 'daily'), or None when inactive."""
        now = self._clock()
        with self._cooldown_lock:
            if self._cooldown_until > 0.0 and now < self._cooldown_until:
                return self._cooldown_kind
            self._cooldown_until = 0.0
            self._cooldown_kind = None
            return None

    @property
    def is_in_cooldown(self) -> bool:
        """True while a 429 cooldown circuit-breaker is active."""
        return self.cooldown_kind is not None

    def _activate_cooldown(self, kind: Literal["daily", "minute"]) -> None:
        duration = (
            self._settings.gemini_daily_cooldown_seconds
            if kind == "daily"
            else self._settings.gemini_cooldown_seconds
        )
        if duration <= 0.0:
            return
        with self._cooldown_lock:
            self._cooldown_until = self._clock() + duration
            self._cooldown_kind = kind

    @property
    def is_configured(self) -> bool:
        return self._settings.is_ai_configured

    @property
    def model_name(self) -> str:
        if self.is_configured and self._settings.gemini_model:
            return self._settings.gemini_model.strip()
        return FALLBACK_MODEL_NAME

    def _sanitize_error_detail(self, exc: Exception) -> str:
        """Build a secret-free, single-line, 200-char max error summary for telemetry."""
        code = getattr(exc, "code", None)
        status = str(getattr(exc, "status", "") or "").strip()
        message = str(getattr(exc, "message", None) or "").strip()
        prefix = f"{code if code is not None else ''} {status}".strip()
        if prefix and message:
            raw = f"{prefix} - {message}"
        else:
            raw = prefix or message or str(exc) or type(exc).__name__

        cleaned = re.sub(r"\s+", " ", raw).strip()
        configured_key = (self._settings.gemini_api_key or "").strip()
        if len(configured_key) >= 6:
            cleaned = cleaned.replace(configured_key, "[REDACTED]")
        cleaned = _SECRET_PATTERN.sub("[REDACTED]", cleaned)
        if len(cleaned) > MAX_ERROR_DETAIL_CHARS:
            cleaned = cleaned[: MAX_ERROR_DETAIL_CHARS - 3].rstrip() + "..."
        return cleaned

    def _get_sdk_client(self) -> Any:
        if self._sdk_client is None:
            timeout_ms = max(
                MIN_SERVER_TIMEOUT_MS,
                int(self._settings.gemini_timeout_seconds * 1000),
            )
            self._sdk_client = genai.Client(
                api_key=(self._settings.gemini_api_key or "").strip(),
                http_options=types.HttpOptions(
                    timeout=timeout_ms,
                    retry_options=types.HttpRetryOptions(attempts=1),
                ),
            )
        return self._sdk_client

    async def generate_json(
        self,
        *,
        system_instruction: str,
        prompt: str,
        response_schema: type[BaseModel],
        temperature: float = 0.2,
        max_output_tokens: int = 512,
        task_type: str = "chat",
    ) -> str:
        """Return the raw JSON text produced by Gemini or raise AIError."""
        if not self.is_configured:
            raise AIError(ai_errors.MISSING_API_KEY)

        active_kind = self.cooldown_kind
        if active_kind is not None:
            raise AIError(ai_errors.QUOTA_EXCEEDED, f"cooldown_active:{active_kind}")

        allowed, limit_reason = self._rpm_limiter.allow(task_type)
        if not allowed:
            raise AIError(ai_errors.QUOTA_EXCEEDED, limit_reason)

        try:
            sdk = self._get_sdk_client()
            config = types.GenerateContentConfig(
                system_instruction=system_instruction,
                temperature=temperature,
                max_output_tokens=max_output_tokens,
                response_mime_type="application/json",
                response_json_schema=response_schema.model_json_schema(),
            )
            response = await asyncio.wait_for(
                sdk.aio.models.generate_content(
                    model=self.model_name,
                    contents=prompt,
                    config=config,
                ),
                timeout=self._settings.gemini_timeout_seconds,
            )
            text = response.text
        except AIError:
            raise
        except (TimeoutError, httpx.TimeoutException) as exc:
            raise AIError(ai_errors.TIMEOUT, type(exc).__name__) from exc
        except genai_errors.ClientError as exc:
            code = getattr(exc, "code", None)
            status = str(getattr(exc, "status", "") or "")
            detail = self._sanitize_error_detail(exc)
            if code == 429 or status == "RESOURCE_EXHAUSTED":
                kind = classify_quota_kind(detail)
                self._activate_cooldown(kind)
                tagged = f"{kind}_quota: {detail}"
                if len(tagged) > MAX_ERROR_DETAIL_CHARS:
                    tagged = tagged[: MAX_ERROR_DETAIL_CHARS - 3].rstrip() + "..."
                raise AIError(ai_errors.QUOTA_EXCEEDED, tagged) from exc
            if code in (401, 403):
                raise AIError(ai_errors.AUTH_ERROR, detail) from exc
            raise AIError(ai_errors.CLIENT_ERROR, detail) from exc
        except genai_errors.ServerError as exc:
            raise AIError(ai_errors.SERVER_ERROR, self._sanitize_error_detail(exc)) from exc
        except genai_errors.APIError as exc:
            raise AIError(ai_errors.CLIENT_ERROR, self._sanitize_error_detail(exc)) from exc
        except httpx.HTTPError as exc:
            raise AIError(ai_errors.NETWORK_ERROR, type(exc).__name__) from exc
        except Exception as exc:
            raise AIError(ai_errors.UNEXPECTED_ERROR, type(exc).__name__) from exc

        if text is None or not str(text).strip():
            raise AIError(ai_errors.EMPTY_RESPONSE)
        return str(text).strip()
