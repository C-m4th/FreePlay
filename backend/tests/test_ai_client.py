"""GeminiClient: timeout, 500, quota, auth, network, empty, and missing-key behavior."""

import httpx
import pytest
from google.genai import errors as genai_errors

from app.ai.client import GeminiClient
from app.ai.errors import AIError
from app.ai.schemas import GameSummaryOutput
from app.core.config import Settings
from tests.ai_fakes import FakeSDK, hang, raise_, respond


async def _call(client: GeminiClient) -> str:
    return await client.generate_json(
        system_instruction="sys",
        prompt="prompt",
        response_schema=GameSummaryOutput,
    )


async def test_missing_api_key_raises_without_building_sdk(
    test_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    def _boom(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("SDK client must not be constructed without an API key")

    monkeypatch.setattr("app.ai.client.genai.Client", _boom)
    client = GeminiClient(test_settings)
    assert client.is_configured is False
    assert client.model_name == "fallback-template"
    with pytest.raises(AIError) as info:
        await _call(client)
    assert info.value.reason == "missing_api_key"


async def test_key_without_model_counts_as_unconfigured(test_settings: Settings) -> None:
    settings = test_settings.model_copy(update={"gemini_api_key": "abcdefghijk"})
    with pytest.raises(AIError) as info:
        await _call(GeminiClient(settings))
    assert info.value.reason == "missing_api_key"


@pytest.mark.parametrize(
    ("behavior", "reason"),
    [
        (hang(), "timeout"),
        (raise_(httpx.ReadTimeout("t")), "timeout"),
        (raise_(TimeoutError()), "timeout"),
        (
            raise_(
                genai_errors.ServerError(
                    500, {"error": {"code": 500, "message": "boom", "status": "INTERNAL"}}
                )
            ),
            "server_error",
        ),
        (
            raise_(
                genai_errors.ServerError(
                    503, {"error": {"code": 503, "message": "down", "status": "UNAVAILABLE"}}
                )
            ),
            "server_error",
        ),
        (
            raise_(
                genai_errors.ClientError(
                    429,
                    {"error": {"code": 429, "message": "Quota", "status": "RESOURCE_EXHAUSTED"}},
                )
            ),
            "quota_exceeded",
        ),
        (
            raise_(
                genai_errors.ClientError(
                    403,
                    {"error": {"code": 403, "message": "no", "status": "PERMISSION_DENIED"}},
                )
            ),
            "auth_error",
        ),
        (
            raise_(
                genai_errors.ClientError(
                    400, {"error": {"code": 400, "message": "bad", "status": "INVALID_ARGUMENT"}}
                )
            ),
            "client_error",
        ),
        (raise_(httpx.ConnectError("refused")), "network_error"),
        (raise_(RuntimeError("surprise")), "unexpected_error"),
        (respond(None), "empty_response"),
        (respond("   "), "empty_response"),
    ],
)
async def test_failures_map_to_typed_reasons(
    ai_settings: Settings, behavior, reason: str
) -> None:
    client = GeminiClient(ai_settings, sdk_client=FakeSDK(behavior))
    with pytest.raises(AIError) as info:
        await _call(client)
    assert info.value.reason == reason
    assert ai_settings.gemini_api_key not in str(info.value)


async def test_success_sends_model_and_json_config(ai_settings: Settings) -> None:
    sdk = FakeSDK(respond('  {"ok": true}  '))
    client = GeminiClient(ai_settings, sdk_client=sdk)
    assert await _call(client) == '{"ok": true}'
    assert len(sdk.calls) == 1
    call = sdk.calls[0]
    assert call["model"] == "gemini-test-model"
    assert call["config"].response_mime_type == "application/json"
    assert call["config"].system_instruction == "sys"


async def test_error_detail_is_sanitized_redacted_and_truncated(ai_settings: Settings) -> None:
    msg = (
        f"Invalid schema field additionalProperties with key={ai_settings.gemini_api_key} "
        f"and AIzaSyFakeLeakToken123456789 " + ("x" * 260)
    )
    exc = genai_errors.ClientError(
        400, {"error": {"code": 400, "status": "INVALID_ARGUMENT", "message": msg}}
    )
    client = GeminiClient(ai_settings, sdk_client=FakeSDK(raise_(exc)))
    with pytest.raises(AIError) as info:
        await _call(client)

    detail = info.value.detail
    assert info.value.reason == "client_error"
    assert detail is not None
    assert len(detail) <= 200
    assert detail.endswith("...")
    assert "additionalProperties" in detail
    assert ai_settings.gemini_api_key not in detail
    assert "AIzaSyFakeLeakToken123456789" not in detail
    assert "[REDACTED]" in detail


def test_sdk_client_clamps_http_timeout_to_minimum_10s(
    ai_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: list[dict[str, object]] = []

    def _fake_client(*, api_key: str, http_options: object) -> object:
        captured.append({"api_key": api_key, "http_options": http_options})
        return object()

    monkeypatch.setattr("app.ai.client.genai.Client", _fake_client)

    default_8s = ai_settings.model_copy(update={"gemini_timeout_seconds": 8.0})
    GeminiClient(default_8s)._get_sdk_client()
    assert captured[-1]["http_options"].timeout == 10_000  # type: ignore[attr-defined]
    assert captured[-1]["http_options"].retry_options.attempts == 1  # type: ignore[attr-defined]

    low_timeout = ai_settings.model_copy(update={"gemini_timeout_seconds": 0.6})
    GeminiClient(low_timeout)._get_sdk_client()
    assert captured[-1]["http_options"].timeout == 10_000  # type: ignore[attr-defined]

    high_timeout = ai_settings.model_copy(update={"gemini_timeout_seconds": 15.0})
    GeminiClient(high_timeout)._get_sdk_client()
    assert captured[-1]["http_options"].timeout == 15_000  # type: ignore[attr-defined]
