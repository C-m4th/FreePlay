"""AI disclaimer text and idempotent injection helpers (no app imports)."""

AI_DISCLAIMER = (
    "AI-assisted response — verify final specs and expiry on the official store page."
)

FALLBACK_DISCLAIMER = (
    "Template fallback (AI unavailable). "
    "AI-assisted response — verify final specs and expiry on the official store page."
)


def disclaimer_for(is_fallback: bool) -> str:
    """Return the correct disclaimer for AI-generated or template-generated text."""
    return FALLBACK_DISCLAIMER if is_fallback else AI_DISCLAIMER


def inject_disclaimer(text: str, *, is_fallback: bool) -> str:
    """Append the disclaimer once; calling twice leaves the text unchanged."""
    disclaimer = disclaimer_for(is_fallback)
    stripped = text.rstrip()
    if stripped.endswith(disclaimer):
        return stripped
    return f"{stripped}\n\n{disclaimer}"
