"""GeminiClient: timeout, 500, quota, auth, network, empty, and missing-key behavior."""

import httpx
import pytest
from app.ai.client import GeminiClient, classify_quota_kind
from app.ai.errors import AIError
from app.ai.schemas import GameSummaryOutput
from app.core.config import Settings
from google.genai import errors as genai_errors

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


async def test_rpm_limiter_allows_denies_and_recovers_after_window(
    ai_settings: Settings,
) -> None:
    now = [100.0]
    settings = ai_settings.model_copy(
        update={"gemini_max_rpm": 2, "gemini_summary_reserved_rpm": 0}
    )
    sdk = FakeSDK(respond('{"ok": true}'))
    client = GeminiClient(settings, sdk_client=sdk, clock=lambda: now[0])

    assert await _call(client) == '{"ok": true}'
    now[0] += 10.0
    assert await _call(client) == '{"ok": true}'
    with pytest.raises(AIError) as info:
        await _call(client)
    assert info.value.reason == "quota_exceeded"
    assert info.value.detail == "client_rpm_limit:global"
    assert len(sdk.calls) == 2

    now[0] += 51.0  # first request at t=100.0 aged past 60s window (now=161.0)
    assert await _call(client) == '{"ok": true}'
    assert len(sdk.calls) == 3


async def test_rpm_limiter_disabled_when_zero(ai_settings: Settings) -> None:
    settings = ai_settings.model_copy(
        update={"gemini_max_rpm": 0, "gemini_summary_reserved_rpm": 3}
    )
    sdk = FakeSDK(respond('{"ok": true}'))
    client = GeminiClient(settings, sdk_client=sdk, clock=lambda: 50.0)
    for _ in range(5):
        assert await _call(client) == '{"ok": true}'
    assert len(sdk.calls) == 5


async def test_rpm_limiter_reserves_slots_for_summarize_so_chat_cannot_starve(
    ai_settings: Settings,
) -> None:
    settings = ai_settings.model_copy(
        update={"gemini_max_rpm": 5, "gemini_summary_reserved_rpm": 2}
    )
    sdk = FakeSDK(respond('{"ok": true}'))
    client = GeminiClient(settings, sdk_client=sdk, clock=lambda: 200.0)

    for _ in range(3):
        await client.generate_json(
            system_instruction="sys",
            prompt="p",
            response_schema=GameSummaryOutput,
            task_type="chat",
        )
    with pytest.raises(AIError) as chat_err:
        await client.generate_json(
            system_instruction="sys",
            prompt="p",
            response_schema=GameSummaryOutput,
            task_type="chat",
        )
    assert chat_err.value.reason == "quota_exceeded"
    assert chat_err.value.detail == "client_rpm_limit:summary_reserved"
    assert len(sdk.calls) == 3

    for _ in range(2):
        await client.generate_json(
            system_instruction="sys",
            prompt="p",
            response_schema=GameSummaryOutput,
            task_type="summarize",
        )
    assert len(sdk.calls) == 5

    with pytest.raises(AIError) as sum_err:
        await client.generate_json(
            system_instruction="sys",
            prompt="p",
            response_schema=GameSummaryOutput,
            task_type="summarize",
        )
    assert sum_err.value.reason == "quota_exceeded"
    assert sum_err.value.detail == "client_rpm_limit:global"


@pytest.mark.parametrize(
    ("detail", "expected"),
    [
        ("Quota exceeded for GenerateRequestsPerDayPerProjectPerModel", "daily"),
        ("Requests per day limit reached", "daily"),
        ("Daily quota exhausted", "daily"),
        ("RPD exceeded", "daily"),
        ("429 RESOURCE_EXHAUSTED - Requests per minute exceeded", "minute"),
        ("429 RESOURCE_EXHAUSTED", "minute"),
    ],
)
def test_classify_quota_kind_daily_vs_minute(detail: str, expected: str) -> None:
    assert classify_quota_kind(detail) == expected


async def test_429_minute_quota_activates_60s_cooldown_and_expires(
    ai_settings: Settings,
) -> None:
    now = [1000.0]
    err_429 = genai_errors.ClientError(
        429,
        {"error": {"code": 429, "status": "RESOURCE_EXHAUSTED", "message": "RPM limit hit"}},
    )
    calls = {"count": 0}

    def _behavior() -> str:
        calls["count"] += 1
        if calls["count"] == 1:
            raise err_429
        return '{"ok": true}'

    sdk = FakeSDK(_behavior)
    client = GeminiClient(ai_settings, sdk_client=sdk, clock=lambda: now[0])

    with pytest.raises(AIError) as first:
        await _call(client)
    assert first.value.reason == "quota_exceeded"
    assert first.value.detail is not None and first.value.detail.startswith("minute_quota:")
    assert client.is_in_cooldown is True
    assert client.cooldown_kind == "minute"

    now[0] += 30.0
    with pytest.raises(AIError) as during:
        await _call(client)
    assert during.value.detail == "cooldown_active:minute"
    assert len(sdk.calls) == 1  # SDK not called during cooldown

    now[0] += 31.0  # t = 1061.0 -> past 60s cooldown
    assert client.is_in_cooldown is False
    assert await _call(client) == '{"ok": true}'
    assert len(sdk.calls) == 2


async def test_429_daily_quota_activates_600s_cooldown_and_redacts_secrets(
    ai_settings: Settings,
) -> None:
    now = [2000.0]
    err_daily = genai_errors.ClientError(
        429,
        {
            "error": {
                "code": 429,
                "status": "RESOURCE_EXHAUSTED",
                "message": (
                    "GenerateRequestsPerDayPerProjectPerModel exceeded; "
                    f"key={ai_settings.gemini_api_key}"
                ),
            }
        },
    )
    calls = {"count": 0}

    def _behavior() -> str:
        calls["count"] += 1
        if calls["count"] == 1:
            raise err_daily
        return '{"ok": true}'

    sdk = FakeSDK(_behavior)
    client = GeminiClient(ai_settings, sdk_client=sdk, clock=lambda: now[0])

    with pytest.raises(AIError) as first:
        await _call(client)
    assert first.value.detail is not None
    assert first.value.detail.startswith("daily_quota:")
    assert ai_settings.gemini_api_key not in first.value.detail
    assert "[REDACTED]" in first.value.detail
    assert client.cooldown_kind == "daily"

    now[0] += 65.0  # past 60s minute window, still inside 600s daily cooldown
    with pytest.raises(AIError) as during:
        await _call(client)
    assert during.value.detail == "cooldown_active:daily"
    assert len(sdk.calls) == 1

    now[0] += 536.0  # t = 2601.0 -> past 600s daily cooldown
    assert client.is_in_cooldown is False
    assert await _call(client) == '{"ok": true}'
    assert len(sdk.calls) == 2
