"""AI, store-data template, and guardrail-refusal disclaimer helpers (no app imports)."""

AI_DISCLAIMER = (
    "AI-assisted response — verify final specs and expiry on the official store page."
)

TEMPLATE_DISCLAIMER = (
    "Summary generated from store data — verify final specs and expiry on the official store page."
)

# Backwards-compatible alias for fallback summary/answer callers.
FALLBACK_DISCLAIMER = TEMPLATE_DISCLAIMER

REFUSAL_DISCLAIMER = (
    "FreePlay assistant — ask about listed free PC game giveaways or check the official store page."
)


def disclaimer_for(is_fallback: bool, *, is_refusal: bool = False) -> str:
    """Return the truthful footer for AI, store-data template, or guardrail refusal text."""
    if is_refusal:
        return REFUSAL_DISCLAIMER
    return TEMPLATE_DISCLAIMER if is_fallback else AI_DISCLAIMER


def inject_disclaimer(text: str, *, is_fallback: bool, is_refusal: bool = False) -> str:
    """Append the disclaimer once; calling twice leaves the text unchanged."""
    disclaimer = disclaimer_for(is_fallback, is_refusal=is_refusal)
    stripped = text.rstrip()
    if stripped.endswith(disclaimer):
        return stripped
    return f"{stripped}\n\n{disclaimer}"
