"""Thin async wrapper around the official google-genai SDK with typed error mapping."""

import asyncio
import re
from typing import Any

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


class GeminiClient:
    """Calls Gemini for strict JSON output; raises AIError on every failure mode."""

    def __init__(self, settings: Settings, sdk_client: Any | None = None) -> None:
        self._settings = settings
        self._sdk_client = sdk_client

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
    ) -> str:
        """Return the raw JSON text produced by Gemini or raise AIError."""
        if not self.is_configured:
            raise AIError(ai_errors.MISSING_API_KEY)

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
                raise AIError(ai_errors.QUOTA_EXCEEDED, detail) from exc
            if code in (401, 403):
                raise AIError(ai_errors.AUTH_ERROR, detail) from exc
            raise AIError(ai_errors.CLIENT_ERROR, detail) from exc
        except genai_errors.ServerError as exc:
            raise AIError(ai_errors.SERVER_ERROR, self._sanitize_error_detail(exc)) from exc
        except genai_errors.APIError as exc:
            raise AIError(ai_errors.CLIENT_ERROR, self._sanitize_error_detail(exc)) from exc
        except httpx.HTTPError as exc:
            raise AIError(ai_errors.NETWORK_ERROR, type(exc).__name__) from exc
        except Exception as exc:  # noqa: BLE001 - never let SDK surprises escape
            raise AIError(ai_errors.UNEXPECTED_ERROR, type(exc).__name__) from exc

        if text is None or not str(text).strip():
            raise AIError(ai_errors.EMPTY_RESPONSE)
        return str(text).strip()
