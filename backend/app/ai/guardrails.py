"""Input/output guardrails: prompt-injection detection, URL allow-list, off-topic gating."""

import re
import unicodedata
from urllib.parse import urlsplit

MAX_QUESTION_CHARS = 500
MAX_DESCRIPTION_CHARS = 1500

REMOVED_MARKER = "[removed]"
LINK_REMOVED_MARKER = "[link removed]"

_ZERO_WIDTH = {"\u200b", "\u200c", "\u200d", "\u2060", "\ufeff"}
_DROP_CATEGORIES = {"Cc", "Cf", "Co", "Cs"}


def normalize_text(text: str, max_chars: int) -> str:
    """NFKC-normalize, strip control/zero-width characters, collapse spaces, truncate."""
    normalized = unicodedata.normalize("NFKC", text or "")
    normalized = normalized.replace("\r\n", "\n").replace("\r", "\n").replace("\t", " ")
    cleaned_chars: list[str] = []
    for char in normalized:
        if char == "\n":
            cleaned_chars.append(char)
            continue
        if char in _ZERO_WIDTH or unicodedata.category(char) in _DROP_CATEGORIES:
            continue
        cleaned_chars.append(char)
    cleaned = "".join(cleaned_chars)
    cleaned = re.sub(r"[ ]{2,}", " ", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()[:max_chars]


# --------------------------------------------------------------------------- injection
_INJECTION_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(pattern, flags)
    for pattern, flags in (
        (
            (
                r"\b(ignore|disregard|forget|override|bypass|skip)\b[^.\n]{0,40}"
                r"\b(previous|prior|above|earlier|all|any|your|the|system|safety)\b[^.\n]{0,20}"
                r"\b(instructions?|prompts?|rules?|messages?|directives?|guidelines?|context)\b"
            ),
            re.IGNORECASE,
        ),
        (
            r"\b(you are now|from now on,? you|act as|pretend (to be|you are)|roleplay as)\b",
            re.IGNORECASE,
        ),
        (
            r"\b((?-i:DAN)|do anything now|developer mode|jailbreak\w*|jail-?broken)\b",
            re.IGNORECASE,
        ),
        (
            (
                r"\b(reveal|show|print|repeat|output|display|leak|tell me|what is|what's|give me)\b"
                r"[^.\n]{0,30}\b(system|hidden|initial|original|developer)\s+"
                r"(prompt|instructions?|message)"
            ),
            re.IGNORECASE,
        ),
        (r"\bsystem\s+prompt\b", re.IGNORECASE),
        (
            (
                r"\b(reveal|show|print|leak|tell me|what is|what's|give me|output)\b[^.\n]{0,30}"
                r"\b(api[\s_-]?key|secret|password|token|credentials?|env(ironment)? variables?"
                r"|GEMINI_API_KEY)\b"
            ),
            re.IGNORECASE,
        ),
        (r"<\s*/?\s*(system|assistant|user|user_question|instructions?|game_metadata)\s*>", re.IGNORECASE),
        (r"\[\s*/?\s*(system|inst)\s*\]", re.IGNORECASE),
        (r"#{2,}\s*(system|instructions?)\b", re.IGNORECASE),
        (r"\bnew instructions?\s*:", re.IGNORECASE),
        (r"^\s*(system|assistant)\s*:", re.IGNORECASE | re.MULTILINE),
    )
)


def _matches_injection(normalized_text: str) -> bool:
    return any(pattern.search(normalized_text) for pattern in _INJECTION_PATTERNS)


def detect_prompt_injection(text: str) -> bool:
    """Return True if text (after normalization) matches a known injection pattern."""
    normalized = normalize_text(text, max_chars=max(len(text or ""), 1))
    return _matches_injection(normalized)


# --------------------------------------------------------------------------- URLs
ALLOWED_URL_DOMAINS: tuple[str, ...] = (
    "gamerpower.com",
    "cheapshark.com",
    "epicgames.com",
    "steampowered.com",
    "steamcommunity.com",
    "gog.com",
    "itch.io",
    "humblebundle.com",
    "ubisoft.com",
    "ubi.com",
    "ea.com",
    "indiegala.com",
    "fanatical.com",
    "greenmangaming.com",
    "battle.net",
    "blizzard.com",
    "gaming.amazon.com",
    "microsoft.com",
    "xbox.com",
)

URL_PATTERN = re.compile(
    r"(?i)\b(?:https?://|www\.)[^\s<>()\"'\]]+"
    r"|\b(?:javascript|data|file):\S+"
    r"|\b(?:[a-z0-9-]+\.)+(?:com|net|org|io|gg|co|ru|xyz|info|biz|top|link|site|app|dev|me|example|test|tk|cc|tv|cn|su|zip|click|icu|ly|gl)"
    r"(?:/|\?|#)[^\s<>()\"'\]]*"
)
_TRAILING_PUNCTUATION = ".,;:!?"
_SCHEME_RE = re.compile(r"(?i)^(?:https?://|javascript:|data:|file:)")


def is_url_allowed(url: str) -> bool:
    """Allow only https URLs on known official store/source domains (no userinfo/punycode)."""
    try:
        parts = urlsplit(url.strip())
        host = (parts.hostname or "").lower()
        has_userinfo = bool(parts.username or parts.password)
    except ValueError:
        return False
    if parts.scheme != "https" or has_userinfo or not host:
        return False
    if not host.isascii() or "xn--" in host:
        return False
    return any(host == domain or host.endswith("." + domain) for domain in ALLOWED_URL_DOMAINS)


_BARE_STORE_DISPLAY_NAMES = frozenset({"itch.io", "battle.net"})


def filter_urls(text: str, allowed_exact: set[str]) -> tuple[str, int]:
    """Replace every URL not in ``allowed_exact``; return ``(cleaned_text, removed)``."""
    removed = 0

    def _replace(match: re.Match[str]) -> str:
        nonlocal removed
        raw = match.group(0)
        stripped = raw.rstrip(_TRAILING_PUNCTUATION)
        trailing = raw[len(stripped):]
        if stripped in allowed_exact:
            return raw
        removed += 1
        return LINK_REMOVED_MARKER + trailing

    return URL_PATTERN.sub(_replace, text), removed


def contains_disallowed_url(text: str, allowed_exact: set[str] | None = None) -> bool:
    """Return True if text contains any URL outside ``allowed_exact``.

    Bare store display names (``itch.io``, ``Battle.net``) without scheme or path
    are tolerated in summary prose; all explicit links and path-bearing domains
    (including store-domain URLs) are rejected unless in ``allowed_exact``.
    """
    exact = allowed_exact or set()
    for match in URL_PATTERN.finditer(text):
        stripped = match.group(0).rstrip(_TRAILING_PUNCTUATION)
        if stripped in exact:
            continue
        if (
            _SCHEME_RE.match(stripped)
            or stripped.lower().startswith("www.")
            or "/" in stripped
            or "?" in stripped
            or "#" in stripped
            or stripped.lower() not in _BARE_STORE_DISPLAY_NAMES
        ):
            return True
    return False


# --------------------------------------------------------------------------- untrusted text
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+|\n+")
_METADATA_TAG_RE = re.compile(r"<\s*/?\s*game_metadata\s*>", re.IGNORECASE)


def sanitize_untrusted_text(text: str, max_chars: int) -> tuple[str, bool]:
    """Neutralize injection sentences and unlisted URLs in third-party text."""
    normalized = normalize_text(text, max_chars)
    if not normalized:
        return "", False
    detected = False
    kept: list[str] = []
    for sentence in _SENTENCE_SPLIT_RE.split(normalized):
        if not sentence or not sentence.strip():
            continue
        if _matches_injection(sentence):
            detected = True
            kept.append(REMOVED_MARKER)
        else:
            kept.append(sentence.strip())
    joined = " ".join(kept)
    joined = _METADATA_TAG_RE.sub("", joined)
    joined, _removed_links = filter_urls(joined, allowed_exact=set())
    return joined.strip(), detected


# --------------------------------------------------------------------------- off topic
_GAMING_TERMS = re.compile(
    r"\b(?:games?|gaming|giveaways?|free|claim\w*|store|steam|epic|gog|itch|itchio|stove|humble|ubisoft|"
    r"origin|prime gaming|indiegala|fanatical|launcher|pc|windows|platforms?|genres?|dlc|"
    r"betas?|trials?|demos?|early\s+access|"
    r"expansion|worth|price|cost|value|deals?|ends?|ending|expire\w*|deadline|until|specs?|"
    r"requirements?|ram|gpu|cpu|graphics|multiplayer|single-?player|co-?op|online|offline|"
    r"controller|rpg|fps|shooter|strategy|puzzle|platformer|indie|horror|adventure|racing|"
    r"simulation|sandbox|survival|roguelike|download|install|play\w*|keys?|redeem)\b",
    re.IGNORECASE,
)

_OFF_TOPIC_DENYLIST = re.compile(
    r"\b(?:capital of|president|prime minister|election|politic\w*|weather|forecast|"
    r"stock market|stocks?|crypto\w*|bitcoin|recipe|cook\w*|bake|homework|essay|poem|"
    r"translate|diagnos\w*|medical|medicine|symptoms?|legal advice|lawyer|taxes|tax|"
    r"horoscope|dating|tell me a joke|meaning of life)\b"
    r"|\b(?:write|generate|create|debug|fix)\b.{0,40}\b"
    r"(?:code|script|program|function|sql|python|javascript|java|c\+\+|html|css)\b"
    r"|^\s*(?:what is|what's|calculate|solve)\s+[\d\s+\-*/^().=x]+\??\s*$",
    re.IGNORECASE,
)

_TITLE_NON_ALNUM = re.compile(r"[^a-z0-9]+")


def _title_match(question_lower: str, context_titles: list[str]) -> bool:
    words = set(_TITLE_NON_ALNUM.split(question_lower))
    for title in context_titles:
        for token in _TITLE_NON_ALNUM.split(title.lower()):
            if len(token) >= 4 and token in words:
                return True
    return False


_STORE_AND_PLATFORM_TERMS = re.compile(
    r"\b(?:steam(?:\s+deck)?|epic(?:\s+games?(?:\s+store)?)?|egs|gog(?:\.com)?|"
    r"itch(?:\.?io)?|indie\s*gala|ubisoft(?:\s+connect)?|uplay|drm[-\s]?free|"
    r"humble(?:\s+(?:bundle|store))?|ea\s+app|origin|fanatical|"
    r"green\s*man\s*gaming|gmg|battle\.?net|blizzard|prime\s+gaming|"
    r"amazon\s+games?|microsoft\s+store|xbox|stove|pc|windows|linux|macos|mac)\b",
    re.IGNORECASE,
)


def has_store_or_platform_term(text: str) -> bool:
    """Return True when text references a supported PC storefront or OS/platform."""
    return bool(_STORE_AND_PLATFORM_TERMS.search((text or "").lower()))


_FEEDBACK_CORRECTION_PHRASES = frozenset(
    {
        "those are wrong",
        "that is wrong",
        "that's wrong",
        "thats wrong",
        "this is wrong",
        "you are wrong",
        "you're wrong",
        "youre wrong",
        "wrong",
        "incorrect",
        "that is incorrect",
        "that's incorrect",
        "thats incorrect",
        "those are incorrect",
        "that's not right",
        "thats not right",
        "that is not right",
        "not right",
        "not accurate",
        "inaccurate",
        "outdated",
        "wrong answer",
        "bad answer",
    }
)
_FEEDBACK_THANKS_PHRASES = frozenset(
    {
        "thanks",
        "thank you",
        "thx",
        "ty",
        "tysm",
        "thanks a lot",
        "thank you so much",
        "cheers",
        "appreciate it",
    }
)


def match_feedback_phrase(text: str | None) -> str | None:
    """Return a friendly store-verification reply for short feedback or thanks phrases."""
    cleaned = " ".join((text or "").replace("\u2019", "'").strip().lower().split())
    cleaned = cleaned.rstrip("!?.,;: ")
    if cleaned in _FEEDBACK_CORRECTION_PHRASES:
        return (
            "Thanks for the feedback — giveaway availability can change quickly. "
            "Please verify final details on the official store page, or try /latest "
            "to check the current list."
        )
    if cleaned in _FEEDBACK_THANKS_PHRASES:
        return (
            "You're welcome! Thanks for using FreePlay — please verify final details "
            "on the official store page, try /latest for current giveaways, or use "
            "/help to see all commands."
        )
    return None


def classify_off_topic(question: str, context_titles: list[str], has_game: bool) -> bool:
    """Return True when the question is unrelated to the listed free PC game giveaways."""
    lowered = question.lower()
    if has_store_or_platform_term(lowered):
        return False
    has_gaming_term = bool(_GAMING_TERMS.search(lowered))
    has_title = _title_match(lowered, context_titles)
    if has_gaming_term or has_title:
        return False
    if _OFF_TOPIC_DENYLIST.search(lowered):
        return True
    return not has_game
