"""Typed AI failure reasons shared by the Gemini client, parsers, and services."""

MISSING_API_KEY = "missing_api_key"
TIMEOUT = "timeout"
SERVER_ERROR = "server_error"
QUOTA_EXCEEDED = "quota_exceeded"
AUTH_ERROR = "auth_error"
CLIENT_ERROR = "client_error"
NETWORK_ERROR = "network_error"
EMPTY_RESPONSE = "empty_response"
INVALID_JSON = "invalid_json"
SCHEMA_VALIDATION = "schema_validation"
OUTPUT_GUARDRAIL = "output_guardrail"
UNGROUNDED_ANSWER = "ungrounded_answer"
UNEXPECTED_ERROR = "unexpected_error"


class AIError(Exception):
    """Raised for any recoverable AI failure; callers switch to deterministic fallback."""

    def __init__(self, reason: str, detail: str | None = None) -> None:
        self.reason = reason
        self.detail = detail
        super().__init__(reason if not detail else f"{reason}: {detail}")

    @property
    def log_reason(self) -> str:
        """Compact reason string stored in AICallLog.fallback_reason."""
        return str(self)
