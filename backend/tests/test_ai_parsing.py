"""Strict JSON parsing and Pydantic validation of AI outputs."""

import pytest

from app.ai.errors import AIError
from app.ai.schemas import GameSummaryOutput, QAAnswerOutput, parse_strict_json

GOOD_SUMMARY = "Explore a vast galaxy in this free action RPG available for a limited time."


@pytest.mark.parametrize(
    "raw",
    [
        "not json",
        "{'summary': 'x'}",
        '{"summary": "abc',
        "[]",
        '{"summary": NaN}',
        f'Here you go: {{"summary": "{GOOD_SUMMARY}", "genre_tags": []}}',
        "",
    ],
)
def test_invalid_json_is_rejected(raw: str) -> None:
    with pytest.raises(AIError) as info:
        parse_strict_json(raw, GameSummaryOutput)
    assert info.value.reason == "invalid_json"


@pytest.mark.parametrize(
    "payload",
    [
        '{"genre_tags": [], "platform": "PC"}',
        f'{{"summary": "{GOOD_SUMMARY}", "genre_tags": []}}',
        f'{{"summary": "{GOOD_SUMMARY}", "genre_tags": [], "platform": "   "}}',
        f'{{"summary": "{GOOD_SUMMARY}", "genre_tags": [], "platform": "https://evil.example"}}',
        f'{{"summary": "{GOOD_SUMMARY}", "genre_tags": [], "platform": "PC", "expiry": "https://evil.example"}}',
        f'{{"summary": "{GOOD_SUMMARY}", "genre_tags": [], "platform": "PC", "extra": 1}}',
        f'{{"summary": "{GOOD_SUMMARY}", "genre_tags": "RPG", "platform": "PC"}}',
        '{"summary": "' + "x" * 401 + '", "genre_tags": [], "platform": "PC"}',
        '{"summary": "Claim it now at http://evil.example/free for a limited time!", "genre_tags": [], "platform": "PC"}',
        '{"summary": "Claim it now at https://store.steampowered.com/app/999999 for free!", "genre_tags": [], "platform": "PC"}',
        f'{{"summary": "{GOOD_SUMMARY}", "genre_tags": ["<script>"], "platform": "PC"}}',
        '{"summary": "short", "genre_tags": [], "platform": "PC"}',
        f'{{"summary": "{GOOD_SUMMARY}", "genre_tags": ["a","b","c","d","e","f"], "platform": "PC"}}',
        '{"summary": 123, "genre_tags": [], "platform": "PC"}',
    ],
)
def test_summary_schema_violations(payload: str) -> None:
    with pytest.raises(AIError) as info:
        parse_strict_json(payload, GameSummaryOutput)
    assert info.value.reason == "schema_validation"


@pytest.mark.parametrize(
    "payload",
    [
        '{"status": "maybe", "answer": "x", "cited_fields": []}',
        '{"status": "answered", "answer": "x", "cited_fields": ["password"]}',
        '{"status": "answered", "answer": "", "cited_fields": []}',
        '{"status": "answered"}',
    ],
)
def test_qa_schema_violations(payload: str) -> None:
    with pytest.raises(AIError) as info:
        parse_strict_json(payload, QAAnswerOutput)
    assert info.value.reason == "schema_validation"


def test_valid_payloads_and_single_code_fence() -> None:
    plain = (
        f'{{"summary": "{GOOD_SUMMARY}", "genre_tags": ["RPG", "rpg", "Action"], '
        '"platform": "PC, Epic Games Store", "expiry": "December 10, 2026 15:00 UTC"}'
    )
    parsed = parse_strict_json(plain, GameSummaryOutput)
    assert parsed.genre_tags == ["RPG", "Action"]
    assert parsed.platform == "PC, Epic Games Store"
    assert parsed.expiry == "December 10, 2026 15:00 UTC"

    fenced = f"```json\n{plain}\n```"
    assert parse_strict_json(fenced, GameSummaryOutput).summary == GOOD_SUMMARY

    qa = parse_strict_json(
        '{"status": "answered", "answer": "It ends soon.", "cited_fields": ["end_date"]}',
        QAAnswerOutput,
    )
    assert qa.cited_fields == ["end_date"]
