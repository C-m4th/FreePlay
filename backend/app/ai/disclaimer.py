"""AI disclaimer text and idempotent injection helpers (no app imports)."""

AI_DISCLAIMER = (
    "AI-generated from official giveaway data; it may be incomplete or out of date. "
    "Always verify details on the official store page before claiming. "
    "FreePlay never claims games for you."
)

FALLBACK_DISCLAIMER = (
    "Automated response generated from official giveaway data without AI. "
    "Always verify details on the official store page before claiming. "
    "FreePlay never claims games for you."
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
