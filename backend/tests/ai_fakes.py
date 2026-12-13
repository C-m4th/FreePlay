"""Test doubles for the google-genai SDK and game seeding helpers (no network)."""

import asyncio
from collections.abc import Callable
from datetime import datetime, timedelta
from types import SimpleNamespace
from typing import Any

from sqlalchemy.orm import Session

from app.ai.fallback import format_end_date
from app.models import Game, compute_url_hash
from app.models.game import utc_now

Behavior = Callable[[], Any]


class FakeModels:
    """Mimics `client.aio.models`, recording every call."""

    def __init__(self, behavior: Behavior) -> None:
        self._behavior = behavior
        self.calls: list[dict[str, Any]] = []

    async def generate_content(self, *, model: str, contents: Any, config: Any = None) -> Any:
        self.calls.append({"model": model, "contents": contents, "config": config})
        result = self._behavior()
        if asyncio.iscoroutine(result):
            result = await result
        return SimpleNamespace(text=result)


class FakeSDK:
    """Stand-in for `genai.Client` exposing `.aio.models`."""

    def __init__(self, behavior: Behavior) -> None:
        self.models = FakeModels(behavior)
        self.aio = SimpleNamespace(models=self.models)

    @property
    def calls(self) -> list[dict[str, Any]]:
        return self.models.calls


def respond(text: str | None) -> Behavior:
    return lambda: text


def raise_(exc: BaseException) -> Behavior:
    def _behavior() -> Any:
        raise exc

    return _behavior


def hang() -> Behavior:
    async def _sleep() -> str:
        await asyncio.sleep(30)
        return "{}"

    return lambda: _sleep()


def sequence(*behaviors: Behavior) -> Behavior:
    """Return successive behaviors per call (repeats the final one if exhausted)."""
    iterator = iter(behaviors)
    last = behaviors[-1]

    def _next() -> Any:
        nonlocal last
        try:
            current = next(iterator)
            last = current
        except StopIteration:
            current = last
        return current()

    return _next


def default_future_end_date(now: datetime | None = None) -> datetime:
    """Return a deterministic future UTC deadline relative to ``now``."""
    base = (now or utc_now()).replace(minute=0, second=0, microsecond=0)
    return base + timedelta(days=5)


def make_valid_summary_json(end_date: datetime | None = None) -> str:
    """Build valid strict summary JSON matching ``end_date`` (date-free if None)."""
    expiry = format_end_date(end_date) if end_date is not None else "Limited time"
    return (
        '{"summary": "Explore a vast galaxy in this free action RPG available for a limited time.", '
        '"genre_tags": ["Action", "RPG"], '
        '"platform": "PC, Epic Games Store", '
        f'"expiry": "{expiry}"}}'
    )


def make_game(session: Session, **overrides: Any) -> Game:
    """Seed the default 'Starfall Odyssey' giveaway (override any column)."""
    now = utc_now().replace(microsecond=0)
    first_seen = overrides.get("first_seen") or (now - timedelta(hours=1))
    values: dict[str, Any] = {
        "title": "Starfall Odyssey",
        "normalized_title": "starfall odyssey",
        "store": "epic",
        "source": "gamerpower",
        "source_id": "gp-starfall",
        "source_attribution": "GamerPower (https://www.gamerpower.com)",
        "claim_url": "https://www.gamerpower.com/open/starfall-odyssey",
        "description_raw": "A space exploration RPG.",
        "end_date": default_future_end_date(now),
        "worth": "$24.99",
        "genres": ["Action", "RPG"],
        "platforms": ["PC", "Epic Games Store"],
        "min_specs": None,
        "first_seen": first_seen,
        "updated_at": first_seen,
        "status": "active",
    }
    values.update(overrides)
    values.setdefault("claim_url_hash", compute_url_hash(values["claim_url"]))
    values["claim_url_hash"] = compute_url_hash(values["claim_url"])
    game = Game(**values)
    session.add(game)
    session.commit()
    session.refresh(game)
    return game


def make_second_game(session: Session, **overrides: Any) -> Game:
    """Seed a Steam giveaway 'Pixel Harbor' with min specs and no worth."""
    values: dict[str, Any] = {
        "title": "Pixel Harbor",
        "normalized_title": "pixel harbor",
        "store": "steam",
        "source": "cheapshark",
        "source_id": "cs-pixel",
        "source_attribution": "CheapShark (https://www.cheapshark.com)",
        "claim_url": "https://www.cheapshark.com/redirect?dealID=abc",
        "description_raw": "A relaxing harbor management game.",
        "end_date": None,
        "worth": None,
        "genres": ["Simulation"],
        "platforms": ["PC", "Steam"],
        "min_specs": "4 GB RAM, integrated graphics",
    }
    values.update(overrides)
    return make_game(session, **values)


VALID_SUMMARY_JSON = make_valid_summary_json(None)
