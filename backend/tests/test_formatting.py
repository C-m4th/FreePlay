"""Tests for Telegram HTML and Discord Embed formatters, truncation, and URL rules."""

import re
from datetime import UTC, datetime

import pytest

from app.ai.disclaimer import AI_DISCLAIMER, FALLBACK_DISCLAIMER
from app.channels.formatting import (
    DISCORD_EMBED_MAX_TOTAL,
    DISCORD_FIELD_VALUE_LIMIT,
    DISCORD_MESSAGE_MAX_CHARS,
    GAMERPOWER_ATTRIBUTION_URL,
    LATEST_MAX_GAMES,
    TELEGRAM_CAPTION_MAX_VISIBLE,
    TELEGRAM_MESSAGE_MAX_VISIBLE,
    format_discord_embed,
    format_discord_latest,
    format_discord_qa_reply,
    format_telegram_alert,
    format_telegram_latest,
    format_telegram_qa_reply,
    telegram_visible_length,
)
from app.models import Game, compute_url_hash

_URL_EXTRACT_RE = re.compile(r"https?://[^\s<>\"')\]]+")


def _make_game(**overrides: object) -> Game:
    claim_url = str(overrides.pop("claim_url", "https://www.gamerpower.com/open/test-game"))
    defaults: dict[str, object] = {
        "id": 1,
        "title": "Starfall Odyssey",
        "normalized_title": "starfall odyssey",
        "store": "epic",
        "source": "gamerpower",
        "source_id": "gp-1",
        "source_attribution": "GamerPower (https://www.gamerpower.com)",
        "claim_url": claim_url,
        "claim_url_hash": compute_url_hash(claim_url),
        "image_url": "https://cdn.example.com/starfall.jpg",
        "description_raw": "Explore a vast galaxy.",
        "end_date": datetime(2026, 12, 20, 18, 0, tzinfo=UTC),
        "worth": "$19.99",
        "genres": ["Action", "RPG"],
        "platforms": ["PC", "Epic Games Store"],
        "ai_summary": "A concise non-spoiler space RPG free for a limited time.",
        "ai_genre_tags": ["Action", "RPG"],
        "ai_is_fallback": False,
        "status": "active",
    }
    defaults.update(overrides)
    return Game(**defaults)


def test_gamerpower_attribution_link_present_only_for_gamerpower_source() -> None:
    """Static GamerPower hyperlink appears for gamerpower source and never for other sources."""
    gp_game = _make_game(source="gamerpower")
    tg_gp = format_telegram_alert(gp_game)
    expected_tg_link = f'Source: <a href="{GAMERPOWER_ATTRIBUTION_URL}">GamerPower</a>'
    assert expected_tg_link in tg_gp.caption_html
    assert expected_tg_link in tg_gp.text_html

    dc_gp = format_discord_embed(gp_game)
    source_fields = [f for f in dc_gp.fields if f.name == "Source"]
    assert len(source_fields) == 1
    assert source_fields[0].value == f"[GamerPower]({GAMERPOWER_ATTRIBUTION_URL})"
    assert GAMERPOWER_ATTRIBUTION_URL not in (dc_gp.footer.text or "")

    for other_source, expected_label in (("cheapshark", "CheapShark"), ("rss", "RSS Feed")):
        other_claim = "https://www.cheapshark.com/redirect?dealID=xyz"
        other_game = _make_game(source=other_source, claim_url=other_claim)
        tg_other = format_telegram_alert(other_game)
        assert GAMERPOWER_ATTRIBUTION_URL not in tg_other.caption_html
        assert GAMERPOWER_ATTRIBUTION_URL not in tg_other.text_html
        assert f"Source: {expected_label}" in tg_other.caption_html

        dc_other = format_discord_embed(other_game)
        other_source_field = next(f for f in dc_other.fields if f.name == "Source")
        assert other_source_field.value == expected_label
        assert GAMERPOWER_ATTRIBUTION_URL not in str(dc_other.to_dict())


def test_malicious_title_and_summary_cannot_inject_formatting_or_urls() -> None:
    """Alert URL rule: only claim_url plus static formatter attribution link may appear."""
    claim = "https://store.epicgames.com/en-US/p/clean-game"
    malicious = _make_game(
        source="gamerpower",
        claim_url=claim,
        title='<script>alert(1)</script> [Free](https://evil.com) @everyone',
        ai_summary=(
            "Claim fast at https://phish.example/login or <a href='https://evil.org'>here</a> "
            "and ping @here for **free keys**."
        ),
        ai_is_fallback=False,
    )

    tg = format_telegram_alert(malicious)
    assert "<script>" not in tg.caption_html
    assert "https://evil.com" not in tg.caption_html
    assert "https://evil.org" not in tg.text_html
    assert "https://phish.example" not in tg.text_html
    assert "&lt;script&gt;" in tg.caption_html
    extracted_tg_urls = set(_URL_EXTRACT_RE.findall(tg.text_html))
    assert extracted_tg_urls <= {GAMERPOWER_ATTRIBUTION_URL}
    assert tg.claim_url == claim

    dc = format_discord_embed(malicious, include_claim_field=True)
    rendered_dc = str(dc.to_dict())
    assert "https://evil.com" not in rendered_dc
    assert "https://evil.org" not in rendered_dc
    assert "https://phish.example" not in rendered_dc
    assert "\\@everyone" in (dc.title or "") or "@\u200beveryone" in (dc.title or "")
    assert "@\u200bhere" in (dc.description or "")
    extracted_dc_urls = set(_URL_EXTRACT_RE.findall(rendered_dc))
    assert extracted_dc_urls <= {claim, GAMERPOWER_ATTRIBUTION_URL, "https://cdn.example.com/starfall.jpg"}


def test_attribution_link_and_disclaimer_survive_extreme_truncation() -> None:
    """5000-char inputs stay within Telegram/Discord limits while keeping attribution & disclaimer."""
    long_title = "Extreme Odyssey " * 320
    long_summary = "Detailed gameplay overview without spoilers. " * 140
    game = _make_game(
        source="gamerpower",
        title=long_title,
        ai_summary=long_summary,
        ai_is_fallback=False,
    )

    tg = format_telegram_alert(game)
    assert telegram_visible_length(tg.caption_html) <= TELEGRAM_CAPTION_MAX_VISIBLE
    assert telegram_visible_length(tg.text_html) <= TELEGRAM_MESSAGE_MAX_VISIBLE
    assert f'href="{GAMERPOWER_ATTRIBUTION_URL}"' in tg.caption_html
    assert f'href="{GAMERPOWER_ATTRIBUTION_URL}"' in tg.text_html
    assert AI_DISCLAIMER in tg.caption_html
    assert AI_DISCLAIMER in tg.text_html

    dc = format_discord_embed(game, include_claim_field=True)
    assert len(dc.title or "") <= 256
    assert len(dc) <= DISCORD_EMBED_MAX_TOTAL
    for field in dc.fields:
        assert len(field.value or "") <= DISCORD_FIELD_VALUE_LIMIT
    source_field = next(f for f in dc.fields if f.name == "Source")
    assert GAMERPOWER_ATTRIBUTION_URL in (source_field.value or "")
    assert dc.footer.text == AI_DISCLAIMER


def test_missing_ai_summary_uses_deterministic_fallback_and_validates_urls() -> None:
    """Games lacking ai_summary deterministically render template fallback without AI calls."""
    game = _make_game(
        ai_summary=None,
        ai_is_fallback=False,
        image_url="javascript:alert(1)",
    )
    tg = format_telegram_alert(game)
    assert tg.image_url is None
    assert FALLBACK_DISCLAIMER in tg.caption_html

    dc = format_discord_embed(game)
    assert dc.image.url is None
    assert dc.footer.text == FALLBACK_DISCLAIMER

    bad_game = _make_game(claim_url="http://insecure.example.com/deal")
    with pytest.raises(ValueError, match="https://"):
        format_telegram_alert(bad_game)
    with pytest.raises(ValueError, match="https://"):
        format_discord_embed(bad_game)


def test_latest_formatting_caps_to_five_games_and_respects_limits() -> None:
    """/latest caps 8 active games to 5 on both platforms and handles empty catalog cleanly."""
    games = [
        _make_game(
            id=idx,
            title=f"Giveaway Number {idx}",
            normalized_title=f"giveaway number {idx}",
            claim_url=f"https://www.gamerpower.com/open/game-{idx}",
            source="gamerpower" if idx % 2 == 1 else "cheapshark",
            ai_summary="Long summary " * 40,
            ai_is_fallback=False,
        )
        for idx in range(1, 9)
    ]

    tg_latest = format_telegram_latest(games)
    assert telegram_visible_length(tg_latest) <= TELEGRAM_MESSAGE_MAX_VISIBLE
    for idx in range(1, LATEST_MAX_GAMES + 1):
        assert f"Giveaway Number {idx}" in tg_latest
    for idx in range(LATEST_MAX_GAMES + 1, 9):
        assert f"Giveaway Number {idx}" not in tg_latest
    assert AI_DISCLAIMER in tg_latest
    assert GAMERPOWER_ATTRIBUTION_URL in tg_latest

    dc_latest = format_discord_latest(games)
    assert len(dc_latest.fields) == LATEST_MAX_GAMES
    assert len(dc_latest) <= DISCORD_EMBED_MAX_TOTAL
    assert dc_latest.footer.text == AI_DISCLAIMER

    assert "No active free PC game giveaways" in format_telegram_latest([])
    empty_dc = format_discord_latest([])
    assert "No active free PC game giveaways" in (empty_dc.description or "")


def test_qa_reply_formatting_filters_urls_escapes_mentions_and_keeps_disclaimer() -> None:
    """Q&A formatters allow only stored claim_url, cap lengths, and keep exact disclaimer."""
    allowed = "https://store.epicgames.com/en-US/p/starfall"
    raw_answer = (
        "Claim Starfall at https://store.epicgames.com/en-US/p/starfall "
        "and avoid https://evil.example/phish @everyone "
        + ("extra detail " * 350)
        + f"\n\n{AI_DISCLAIMER}"
    )

    tg_reply = format_telegram_qa_reply(
        raw_answer,
        disclaimer=AI_DISCLAIMER,
        allowed_urls={allowed},
    )
    assert telegram_visible_length(tg_reply) <= TELEGRAM_MESSAGE_MAX_VISIBLE
    assert allowed in tg_reply
    assert "https://evil.example" not in tg_reply
    assert tg_reply.count(AI_DISCLAIMER) == 1

    dc_reply = format_discord_qa_reply(
        raw_answer,
        disclaimer=AI_DISCLAIMER,
        allowed_urls={allowed},
    )
    assert len(dc_reply) <= DISCORD_MESSAGE_MAX_CHARS
    assert allowed in dc_reply
    assert "https://evil.example" not in dc_reply
    assert "@\u200beveryone" in dc_reply
    assert dc_reply.count(AI_DISCLAIMER) == 1
    assert dc_reply.endswith(AI_DISCLAIMER)
