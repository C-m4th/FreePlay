"""Seed a SEPARATE fictional FreePlay demo database (never touches freeplay.db).

Usage (Windows PowerShell from repo root):
    backend\\.venv\\Scripts\\python.exe scripts\\seed_demo.py --reset
"""

from __future__ import annotations

import argparse
import hashlib
import sys
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.db import Base
from app.core.repositories import AuditLogRepository
from app.ingestion.normalizer import normalize_title
from app.models.ai_call_log import AICallLog
from app.models.audit_log import AuditLog
from app.models.broadcast_log import BroadcastLog
from app.models.game import Game

DEFAULT_DEMO_DB = BACKEND_DIR / "freeplay_demo.db"
DEFAULT_SOONEST_HOURS = 12.0
FORBIDDEN_PATHS = (
    (BACKEND_DIR / "freeplay.db").resolve(),
    (REPO_ROOT / "freeplay.db").resolve(),
)


@dataclass(frozen=True)
class DemoGameSpec:
    """Fictional giveaway fixture definition with relative UTC timestamps."""

    game_id: int
    title: str
    store: str
    source: str
    source_id: str
    slug: str
    image_url: str | None
    description_raw: str
    worth: str | None
    genres: tuple[str, ...]
    platforms: tuple[str, ...]
    end_offset: timedelta | None
    first_seen_offset: timedelta
    published_offset: timedelta
    api_type: str | None = None
    ai_summary: str | None = None
    ai_is_fallback: bool = False
    status: str = "active"
    unsent: bool = False
    confirm_source: str = "gamerpower"


def _url_hash(url: str) -> str:
    return hashlib.sha256(url.encode("utf-8")).hexdigest()


def _parse_now(raw: str | None) -> datetime:
    if not raw:
        return datetime.now(UTC).replace(microsecond=0)
    cleaned = raw.strip()
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    parsed = datetime.fromisoformat(cleaned)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def is_forbidden_db_path(target: Path) -> bool:
    """Refuse any path named freeplay.db or resolving to a real project database."""
    if target.name.strip().lower() == "freeplay.db":
        return True
    resolved = target.resolve()
    return resolved in FORBIDDEN_PATHS


def build_demo_specs(*, soonest_hours: float = DEFAULT_SOONEST_HOURS) -> list[DemoGameSpec]:
    """Return 27 fictional rows: 25 visible (3 unsent) + 1 expired + 1 active non-game.

    Titles and descriptions intentionally avoid the standalone word 'demo' because
    ranking.py treats '\\bdemo\\b' as a temporary trial/demo offer marker. Fictionality
    is signaled by the portal 'Demo data — not real offers' banner, https://example.com/demo/
    links, and local /demo-images/*.svg placeholder banners.
    """
    return [
        # --- full_game_store (9 visible rows) ---
        DemoGameSpec(
            game_id=1,
            title="Starward Drift (Steam) Giveaway",
            store="steam",
            source="gamerpower",
            source_id="demo-gp-001",
            slug="starward-drift",
            image_url="/demo-images/demo-action.svg",
            description_raw="Pilot agile star-racers across orbital rings in solo and local time trials.",
            worth="$14.99",
            genres=("Action", "Racing"),
            platforms=("PC", "Steam"),
            end_offset=timedelta(hours=soonest_hours),
            first_seen_offset=timedelta(minutes=30),
            published_offset=timedelta(hours=2),
            api_type="Game",
            ai_summary=(
                "Starward Drift is a brisk arcade space racer focused on tight drift lines "
                "across orbital tracks, featuring solo time-trial ladders and local split-screen heats."
            ),
            unsent=True,
        ),
        DemoGameSpec(
            game_id=2,
            title="Meadow Keep (Epic Games) Giveaway",
            store="epic",
            source="gamerpower",
            source_id="demo-gp-002",
            slug="meadow-keep",
            image_url="/demo-images/demo-strategy.svg",
            description_raw="Build a cozy valley settlement, trade timber, and defend stone walls.",
            worth="$19.99",
            genres=("Strategy", "Indie"),
            platforms=("PC", "Epic Games Store"),
            end_offset=timedelta(days=6),
            first_seen_offset=timedelta(minutes=60),
            published_offset=timedelta(hours=5),
            api_type="Game",
            ai_summary=(
                "Build a welcoming hillside village from timber cottages and windmills while balancing "
                "seasonal harvests, caravan trade routes, and calm tower-defense nights across handcrafted "
                "meadow maps. Designed for relaxed solo sessions with flexible difficulty sliders and "
                "optional sandbox building."
            ),
            unsent=True,
        ),
        DemoGameSpec(
            game_id=3,
            title="Vault Runner (GOG) Giveaway",
            store="gog",
            source="gamerpower",
            source_id="demo-gp-003",
            slug="vault-runner",
            image_url="/demo-images/demo-rpg.svg",
            description_raw="Classic dungeon crawler with turn-based grid movement.",
            worth="$9.99",
            genres=("RPG",),
            platforms=("PC", "GOG"),
            end_offset=None,
            first_seen_offset=timedelta(hours=6),
            published_offset=timedelta(hours=8),
            api_type="Game",
            ai_summary=None,
            ai_is_fallback=True,
        ),
        DemoGameSpec(
            game_id=4,
            title="Signal Lamp (itchio) Giveaway",
            store="pc",
            source="gamerpower",
            source_id="demo-gp-004",
            slug="signal-lamp",
            image_url="/demo-images/demo-indie.svg",
            description_raw="Guide passing vessels through foggy coves using rhythmic Morse lanterns.",
            worth="$4.99",
            genres=("Adventure", "Puzzle"),
            platforms=("PC",),
            end_offset=timedelta(days=4),
            first_seen_offset=timedelta(hours=8),
            published_offset=timedelta(hours=10),
            api_type="Game",
            ai_summary=(
                "Operate a quiet coastal lighthouse and steer ships past jagged reefs using "
                "gentle light-pattern puzzles and atmospheric ocean soundscapes."
            ),
        ),
        DemoGameSpec(
            game_id=5,
            title="Harbor Lantern (IndieGala) Giveaway",
            store="drm-free",
            source="gamerpower",
            source_id="demo-gp-005",
            slug="harbor-lantern",
            image_url="/demo-images/demo-indie.svg",
            description_raw="Cozy harbor puzzle adventure packed with miniature docks.",
            worth="$5.99",
            genres=("Puzzle", "Indie"),
            platforms=("PC", "DRM-free"),
            end_offset=None,
            first_seen_offset=timedelta(hours=10),
            published_offset=timedelta(hours=12),
            api_type="Game",
            ai_summary=None,
            ai_is_fallback=True,
        ),
        DemoGameSpec(
            game_id=6,
            title="Ember Workshop (Stove) Giveaway",
            store="pc",
            source="gamerpower",
            source_id="demo-gp-006",
            slug="ember-workshop",
            image_url="/demo-images/demo-strategy.svg",
            description_raw="Craft clockwork lanterns and automate tiny workshop conveyor belts.",
            worth="$7.99",
            genres=("Simulation", "Indie"),
            platforms=("PC", "Stove"),
            end_offset=timedelta(days=9),
            first_seen_offset=timedelta(hours=12),
            published_offset=timedelta(hours=15),
            api_type="Game",
            ai_summary=(
                "Restore a forgotten mountain smithy by wiring compact conveyor belts, "
                "melting ore, and shipping handcrafted clockwork curios to nearby towns."
            ),
        ),
        DemoGameSpec(
            game_id=7,
            title="Pixel Rover (Xbox) Giveaway",
            store="pc",
            source="gamerpower",
            source_id="demo-gp-007",
            slug="pixel-rover-xbox",
            image_url="/demo-images/demo-action.svg",
            description_raw="Drive a compact rover across low-gravity craters with snappy physics.",
            worth="$4.49",
            genres=("Action", "Arcade"),
            platforms=("PC", "Xbox Series X|S", "Xbox One"),
            end_offset=None,
            first_seen_offset=timedelta(hours=14),
            published_offset=timedelta(hours=18),
            api_type="Game",
            ai_summary=(
                "Bounce across dusty crater tracks in a retro lunar rover featuring quick "
                "checkpoint restarts and customizable suspension tuning."
            ),
        ),
        DemoGameSpec(
            game_id=8,
            title="Clockwork Isles (PC) Giveaway",
            store="pc",
            source="gamerpower",
            source_id="demo-gp-008",
            slug="clockwork-isles",
            image_url=None,  # Intentional missing image to demonstrate SVG fallback.
            description_raw="Explore floating brass islands and rebuild ancient wind bridges.",
            worth="$11.99",
            genres=("Adventure",),
            platforms=("PC",),
            end_offset=timedelta(days=8),
            first_seen_offset=timedelta(hours=16),
            published_offset=timedelta(hours=20),
            api_type="Game",
            ai_summary=(
                "Jump between suspended brass islands, align giant wind turbines, and "
                "chart hidden sky harbors at your own pace."
            ),
        ),
        DemoGameSpec(
            game_id=9,
            title="Quest Chronicle (DRM-free) Giveaway",
            store="drm-free",
            source="cheapshark",
            source_id="demo-cs-009",
            slug="quest-chronicle",
            image_url="/demo-images/demo-rpg.svg",
            description_raw="Compact party-based fantasy RPG from a fictional partner feed.",
            worth="$12.99",
            genres=("RPG", "Strategy"),
            platforms=("PC", "DRM-free"),
            end_offset=timedelta(days=10),
            first_seen_offset=timedelta(hours=18),
            published_offset=timedelta(hours=22),
            api_type=None,
            ai_summary=None,
            ai_is_fallback=True,
            confirm_source="cheapshark",
        ),
        # --- full_game_key (3 visible rows) ---
        DemoGameSpec(
            game_id=10,
            title="Crimson Beacon Steam Key Giveaway",
            store="steam",
            source="gamerpower",
            source_id="demo-gp-010",
            slug="crimson-beacon-key",
            image_url="/demo-images/demo-action.svg",
            description_raw="Redeem your Steam key via Fanatical while partner supplies remain.",
            worth="$14.99",
            genres=("Action", "Shooter"),
            platforms=("PC", "Steam"),
            end_offset=timedelta(days=3),
            first_seen_offset=timedelta(minutes=90),
            published_offset=timedelta(hours=24),
            api_type="Game",
            ai_summary=(
                "Fast top-down sci-fi shooter offered as a third-party Steam key. "
                "Fight escalating drone waves across modular space-station decks."
            ),
            unsent=True,
        ),
        DemoGameSpec(
            game_id=11,
            title="Mossy Ruins GOG Key Giveaway",
            store="gog",
            source="gamerpower",
            source_id="demo-gp-011",
            slug="mossy-ruins-key",
            image_url="/demo-images/demo-rpg.svg",
            description_raw="Claim a limited GOG key code via partner giveaway portal.",
            worth="$8.99",
            genres=("RPG", "Indie"),
            platforms=("PC", "GOG"),
            end_offset=timedelta(days=7),
            first_seen_offset=timedelta(hours=22),
            published_offset=timedelta(hours=28),
            api_type="Game",
            ai_summary=None,
            ai_is_fallback=True,
        ),
        DemoGameSpec(
            game_id=12,
            title="Iron Railings Epic Key Giveaway",
            store="epic",
            source="gamerpower",
            source_id="demo-gp-012",
            slug="iron-railings-key",
            image_url="/demo-images/demo-strategy.svg",
            description_raw="Redeem your Epic key through an official partner giveaway.",
            worth="$16.99",
            genres=("Strategy", "Simulation"),
            platforms=("PC", "Epic Games Store"),
            end_offset=timedelta(days=5),
            first_seen_offset=timedelta(hours=25),
            published_offset=timedelta(hours=30),
            api_type="Game",
            ai_summary=(
                "Plan regional freight rail networks across mountain passes in this "
                "third-party Epic key giveaway featuring campaign and endless maps."
            ),
        ),
        # --- store_content (5 visible rows; includes Epic DLC & needs_base_game) ---
        DemoGameSpec(
            game_id=13,
            title="Frostline Frontier: Winter Train Pack",
            store="epic",
            source="gamerpower",
            source_id="demo-gp-013",
            slug="frostline-winter-pack",
            image_url="/demo-images/demo-dlc.svg",
            description_raw=(
                "Seasonal locomotive pack for Frostline Frontier. Requires the base game "
                "Frostline Frontier on Epic Games Store."
            ),
            worth="$5.99",
            genres=("Simulation",),
            platforms=("PC", "Epic Games Store"),
            end_offset=timedelta(days=11),
            first_seen_offset=timedelta(hours=27),
            published_offset=timedelta(hours=32),
            api_type="DLC",
            ai_summary=None,
            ai_is_fallback=True,
        ),
        DemoGameSpec(
            game_id=14,
            title="Star Guild: Nebula Skin Pack DLC",
            store="steam",
            source="gamerpower",
            source_id="demo-gp-014",
            slug="star-guild-nebula-dlc",
            image_url="/demo-images/demo-dlc.svg",
            description_raw=(
                "Cosmetic fleet liveries and cockpit decals. Requires the base game "
                "Star Guild on Steam."
            ),
            worth="$6.99",
            genres=("Action",),
            platforms=("PC", "Steam"),
            end_offset=timedelta(days=14),
            first_seen_offset=timedelta(hours=29),
            published_offset=timedelta(hours=34),
            api_type="DLC",
            ai_summary=(
                "Adds decorative nebula ship skins and cockpit banners to Star Guild. "
                "Base game ownership on Steam is required to redeem."
            ),
        ),
        DemoGameSpec(
            game_id=15,
            title="Tactics Arena Starter Bundle DLC",
            store="epic",
            source="gamerpower",
            source_id="demo-gp-015",
            slug="tactics-starter-dlc",
            image_url="/demo-images/demo-dlc.svg",
            description_raw="In-game banner and cosmetic starter bundle for Tactics Arena.",
            worth="$4.99",
            genres=("Strategy",),
            platforms=("PC", "Epic Games Store"),
            end_offset=None,
            first_seen_offset=timedelta(hours=31),
            published_offset=timedelta(hours=36),
            api_type="DLC",
            ai_summary=None,
            ai_is_fallback=True,
        ),
        DemoGameSpec(
            game_id=16,
            title="Harbor Command: Fleet Emblem Loot",
            store="ubisoft",
            source="gamerpower",
            source_id="demo-gp-016",
            slug="harbor-emblem-loot",
            image_url="/demo-images/demo-dlc.svg",
            description_raw="In-game emblem loot pack for Harbor Command.",
            worth="$2.99",
            genres=("Strategy",),
            platforms=("PC", "Ubisoft Connect"),
            end_offset=timedelta(days=12),
            first_seen_offset=timedelta(hours=33),
            published_offset=timedelta(hours=38),
            api_type="Loot",
            ai_summary=None,
            ai_is_fallback=True,
        ),
        DemoGameSpec(
            game_id=17,
            title="Skyward Builders Soundtrack Pack",
            store="gog",
            source="gamerpower",
            source_id="demo-gp-017",
            slug="skyward-soundtrack-dlc",
            image_url="/demo-images/demo-dlc.svg",
            description_raw="Digital soundtrack DLC. Requires the base game on GOG.",
            worth="$3.99",
            genres=("Indie",),
            platforms=("PC", "GOG"),
            end_offset=timedelta(days=20),
            first_seen_offset=timedelta(hours=35),
            published_offset=timedelta(hours=40),
            api_type="DLC",
            ai_summary=(
                "Includes lossless orchestral tracks composed for Skyward Builders "
                "as an optional add-on package."
            ),
        ),
        # --- early_access (2 visible rows) ---
        DemoGameSpec(
            game_id=18,
            title="Cinder Forge Early Access Giveaway",
            store="steam",
            source="gamerpower",
            source_id="demo-gp-018",
            slug="cinder-forge-ea",
            image_url="/demo-images/demo-playtest.svg",
            description_raw="Early access crafting sandbox featuring cooperative island building.",
            worth="$17.99",
            genres=("Sandbox", "Survival"),
            platforms=("PC", "Steam"),
            end_offset=timedelta(days=15),
            first_seen_offset=timedelta(hours=37),
            published_offset=timedelta(hours=42),
            api_type="Early Access",
            ai_summary=(
                "Explore volcanic archipelagos, gather alloys, and prototype fortresses "
                "in an active early access survival crafting build."
            ),
        ),
        DemoGameSpec(
            game_id=19,
            title="Dune Gliders Early Access Giveaway",
            store="itch",
            source="gamerpower",
            source_id="demo-gp-019",
            slug="dune-gliders-ea",
            image_url="/demo-images/demo-indie.svg",
            description_raw="Early access desert gliding game on itch.io.",
            worth="$6.99",
            genres=("Indie", "Sports"),
            platforms=("PC", "itch.io"),
            end_offset=None,
            first_seen_offset=timedelta(hours=39),
            published_offset=timedelta(hours=44),
            api_type="Early Access",
            ai_summary=None,
            ai_is_fallback=True,
        ),
        # --- playtest_beta (3 visible rows) ---
        DemoGameSpec(
            game_id=20,
            title="Echo Quarry Playtest (Steam) Giveaway",
            store="steam",
            source="gamerpower",
            source_id="demo-gp-020",
            slug="echo-quarry-playtest",
            image_url="/demo-images/demo-playtest.svg",
            description_raw="Join the closed co-op mining playtest on Steam.",
            worth=None,
            genres=("Co-op", "Action"),
            platforms=("PC", "Steam"),
            end_offset=timedelta(days=2),
            first_seen_offset=timedelta(hours=41),
            published_offset=timedelta(hours=46),
            api_type="Beta",
            ai_summary=(
                "Test underground sonar gadgets and team extraction missions in a "
                "limited-seat closed playtest build."
            ),
        ),
        DemoGameSpec(
            game_id=21,
            title="Glass Citadel Closed Beta Giveaway",
            store="stove",
            source="gamerpower",
            source_id="demo-gp-021",
            slug="glass-citadel-beta",
            image_url="/demo-images/demo-playtest.svg",
            description_raw="Closed beta preview access for Glass Citadel on Stove.",
            worth=None,
            genres=("RPG",),
            platforms=("PC", "Stove"),
            end_offset=timedelta(days=5),
            first_seen_offset=timedelta(hours=42),
            published_offset=timedelta(hours=48),
            api_type="Beta",
            ai_summary=None,
            ai_is_fallback=True,
        ),
        DemoGameSpec(
            game_id=22,
            title="Copper Reef Playtest Giveaway",
            store="epic",
            source="gamerpower",
            source_id="demo-gp-022",
            slug="copper-reef-playtest",
            image_url="/demo-images/demo-playtest.svg",
            description_raw="Preview underwater exploration mechanics in this Epic playtest.",
            worth=None,
            genres=("Adventure",),
            platforms=("PC", "Epic Games Store"),
            end_offset=None,
            first_seen_offset=timedelta(hours=43),
            published_offset=timedelta(hours=50),
            api_type="Beta",
            ai_summary=(
                "Dive across sunken reef laboratories and test oxygen management "
                "upgrades in an early public playtest."
            ),
        ),
        # --- trial_temporary (2 visible rows) ---
        DemoGameSpec(
            game_id=23,
            title="Baywatch Tactics Free Weekend Giveaway",
            store="ubisoft",
            source="gamerpower",
            source_id="demo-gp-023",
            slug="baywatch-tactics-weekend",
            image_url="/demo-images/demo-strategy.svg",
            description_raw="Free weekend trial access to Baywatch Tactics on Ubisoft Connect.",
            worth="$29.99",
            genres=("Strategy", "Tactics"),
            platforms=("PC", "Ubisoft Connect"),
            end_offset=timedelta(days=2, hours=6),
            first_seen_offset=timedelta(hours=44),
            published_offset=timedelta(hours=52),
            api_type="Game",
            ai_summary=(
                "Command coastal rescue squads across turn-based missions during a "
                "temporary free weekend event."
            ),
        ),
        DemoGameSpec(
            game_id=24,
            title="Lantern Valley Free Trial Giveaway",
            store="microsoft",
            source="gamerpower",
            source_id="demo-gp-024",
            slug="lantern-valley-trial",
            image_url="/demo-images/demo-indie.svg",
            description_raw="Temporary free trial weekend on Microsoft Store.",
            worth="$19.99",
            genres=("Adventure", "Indie"),
            platforms=("PC", "Microsoft Store"),
            end_offset=timedelta(days=3, hours=12),
            first_seen_offset=timedelta(hours=45),
            published_offset=timedelta(hours=54),
            api_type="Game",
            ai_summary=None,
            ai_is_fallback=True,
        ),
        # --- unclassified_game (1 visible row) ---
        DemoGameSpec(
            game_id=25,
            title="Amber Signals Offer",
            store="pc",
            source="rss",
            source_id="https://example.com/demo/amber-signals",
            slug="amber-signals",
            image_url="/demo-images/demo-indie.svg",
            description_raw="Limited promo edition of Amber Signals.",
            worth="$3.99",
            genres=("Puzzle",),
            platforms=("PC",),
            end_offset=timedelta(days=18),
            first_seen_offset=timedelta(hours=46),
            published_offset=timedelta(hours=56),
            api_type=None,
            ai_summary=None,
            ai_is_fallback=True,
        ),
        # --- Intentional expired row (hidden by VisibilityContext) ---
        DemoGameSpec(
            game_id=26,
            title="Ancient Relic (Steam) Giveaway",
            store="steam",
            source="gamerpower",
            source_id="demo-gp-026",
            slug="ancient-relic-expired",
            image_url="/demo-images/demo-rpg.svg",
            description_raw="Historical expired fixture row for Broadcast History.",
            worth="$9.99",
            genres=("RPG",),
            platforms=("PC", "Steam"),
            end_offset=-timedelta(days=3),
            first_seen_offset=timedelta(days=10),
            published_offset=timedelta(days=10),
            api_type="Game",
            ai_summary=None,
            ai_is_fallback=True,
            status="expired",
        ),
        # --- Intentional active non-game row (hidden by VisibilityContext) ---
        DemoGameSpec(
            game_id=27,
            title="Giveaway Tracker Chrome Extension",
            store="pc",
            source="gamerpower",
            source_id="demo-gp-027",
            slug="tracker-extension",
            image_url="/demo-images/demo-indie.svg",
            description_raw="Browser utility extension, not a PC game.",
            worth=None,
            genres=(),
            platforms=("PC",),
            end_offset=None,
            first_seen_offset=timedelta(hours=47),
            published_offset=timedelta(hours=58),
            api_type="Other",
            ai_summary=None,
            ai_is_fallback=True,
            status="active",
        ),
    ]


def _format_spec_end_utc(spec: DemoGameSpec, anchor: datetime) -> str:
    if spec.end_offset is None:
        return "Limited time"
    end_dt = (anchor + spec.end_offset).astimezone(UTC)
    return f"{end_dt.strftime('%B')} {end_dt.day}, {end_dt.strftime('%Y %H:%M UTC')}"


def format_answer_key(
    specs: list[DemoGameSpec],
    anchor: datetime,
    *,
    soonest_hours: float = DEFAULT_SOONEST_HOURS,
) -> str:
    """Build a facilitator Answer Key matching the seeded fictional usability-study DB."""
    by_id = {spec.game_id: spec for spec in specs}

    def _line(spec: DemoGameSpec) -> str:
        worth = f" | worth {spec.worth}" if spec.worth else ""
        return f"  - {spec.title} (id={spec.game_id}{worth} | ends {_format_spec_end_utc(spec, anchor)})"

    lines = [
        f"=== FreePlay Demo Answer Key (anchor {_format_spec_end_utc(DemoGameSpec(0, '', '', '', '', '', None, '', None, (), (), timedelta(0), timedelta(0), timedelta(0)), anchor)}, soonest {soonest_hours:g}h) ===",
        "Full game ending soonest (<24h live seconds countdown):",
        _line(by_id[1]),
        "Epic DLC that needs a base game:",
        _line(by_id[13]),
        "Key giveaways:",
        _line(by_id[10]),
        _line(by_id[11]),
        _line(by_id[12]),
        "Playtests / Betas:",
        _line(by_id[20]),
        _line(by_id[21]),
        _line(by_id[22]),
        "Trials / Free weekends:",
        _line(by_id[23]),
        _line(by_id[24]),
        "Xbox / Microsoft Store item:",
        _line(by_id[7]),
        "Unsent Broadcast Now demo games (oldest first):",
        _line(by_id[10]),
        _line(by_id[2]),
        _line(by_id[1]),
    ]
    return "\n".join(lines)


def _validate_soonest_hours(value: float) -> float:
    if not (0.5 <= value < 24.0):
        raise ValueError(
            f"--soonest-hours must be in [0.5, 24.0) so the live seconds countdown stays visible (got {value})."
        )
    return float(value)


def seed_demo_database(
    db_path: Path,
    *,
    reset: bool = False,
    now: datetime | None = None,
    soonest_hours: float = DEFAULT_SOONEST_HOURS,
) -> dict[str, int]:
    """Create and populate a fictional demo SQLite database; refuses freeplay.db."""
    if is_forbidden_db_path(db_path):
        raise ValueError(
            f"Refusing to seed '{db_path}'. seed_demo.py never writes to freeplay.db."
        )
    hours = _validate_soonest_hours(soonest_hours)

    anchor = _parse_now(None) if now is None else _parse_now(now.isoformat())
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if reset:
        for suffix in ("", "-wal", "-shm"):
            candidate = Path(f"{db_path}{suffix}")
            if candidate.exists():
                candidate.unlink()

    engine = create_engine(
        f"sqlite:///{db_path.resolve().as_posix()}",
        future=True,
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(bind=engine)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)

    specs = build_demo_specs(soonest_hours=hours)
    try:
        with factory() as session:
            existing_count = len(session.scalars(select(Game.id)).all())
            if existing_count > 0 and not reset:
                return {"games": existing_count, "skipped": 1}

            gp_confirmed: list[int] = []
            cs_confirmed: list[int] = []
            entry_types_by_id: dict[str, str] = {}
            entry_published_by_id: dict[str, str] = {}
            sent_logs = 0
            unsent_games = 0
            ai_logs = 0

            for spec in specs:
                claim_url = f"https://example.com/demo/{spec.slug}"
                source_attr = (
                    "GamerPower (https://www.gamerpower.com)"
                    if spec.source == "gamerpower"
                    else "CheapShark Demo Feed"
                    if spec.source == "cheapshark"
                    else "Demo RSS Feed"
                )
                game = Game(
                    id=spec.game_id,
                    title=spec.title,
                    normalized_title=normalize_title(spec.title),
                    store=spec.store,
                    source=spec.source,
                    source_id=spec.source_id,
                    source_attribution=source_attr,
                    claim_url=claim_url,
                    claim_url_hash=_url_hash(claim_url),
                    image_url=spec.image_url,
                    description_raw=spec.description_raw,
                    end_date=(anchor + spec.end_offset) if spec.end_offset is not None else None,
                    worth=spec.worth,
                    genres=list(spec.genres),
                    platforms=list(spec.platforms),
                    min_specs=None,
                    ai_summary=spec.ai_summary,
                    ai_genre_tags=list(spec.genres),
                    ai_is_fallback=spec.ai_is_fallback,
                    first_seen=anchor - spec.first_seen_offset,
                    updated_at=anchor - spec.first_seen_offset,
                    status=spec.status,
                )
                session.add(game)

                if spec.status == "active":
                    if spec.confirm_source == "cheapshark":
                        cs_confirmed.append(spec.game_id)
                    else:
                        gp_confirmed.append(spec.game_id)

                if spec.source == "gamerpower" and spec.api_type:
                    entry_types_by_id[spec.source_id] = spec.api_type
                    entry_published_by_id[spec.source_id] = (
                        (anchor - spec.published_offset)
                        .isoformat()
                        .replace("+00:00", "Z")
                    )

                session.add(
                    AICallLog(
                        task_type="summarize",
                        game_id=spec.game_id,
                        model_name="demo-ai" if not spec.ai_is_fallback else "template-fallback",
                        latency_ms=420.0 if not spec.ai_is_fallback else 1.2,
                        succeeded=not spec.ai_is_fallback,
                        used_fallback=spec.ai_is_fallback,
                        fallback_reason=None if not spec.ai_is_fallback else "missing_api_key",
                        created_at=anchor - spec.first_seen_offset,
                    )
                )
                ai_logs += 1

                if spec.game_id == 26:
                    # Sample failed/abandoned rows attached only to the expired fixture.
                    session.add(
                        BroadcastLog(
                            game_id=spec.game_id,
                            channel_name="telegram",
                            status="abandoned",
                            attempts=5,
                            error_message="Demo historical timeout (expired offer)",
                            sent_at=anchor - timedelta(days=3),
                        )
                    )
                    session.add(
                        BroadcastLog(
                            game_id=spec.game_id,
                            channel_name="discord",
                            status="failed",
                            attempts=2,
                            error_message="Demo transient HTTP 503",
                            sent_at=anchor - timedelta(days=3),
                        )
                    )
                elif spec.status == "active" and spec.api_type != "Other":
                    if spec.unsent:
                        unsent_games += 1
                    else:
                        for channel in ("telegram", "discord"):
                            session.add(
                                BroadcastLog(
                                    game_id=spec.game_id,
                                    channel_name=channel,
                                    status="sent",
                                    attempts=1,
                                    error_message=None,
                                    sent_at=anchor - spec.first_seen_offset + timedelta(minutes=2),
                                )
                            )
                            sent_logs += 1

            AuditLogRepository.record(
                session,
                event_type="reconcile.source_snapshot",
                actor="seed_demo",
                message="Seeded fictional GamerPower demo snapshot",
                details={
                    "source": "gamerpower",
                    "confirmed_game_ids": gp_confirmed,
                    "entry_types_by_id": entry_types_by_id,
                    "entry_published_by_id": entry_published_by_id,
                    "slug_to_id": {},
                },
            )
            AuditLogRepository.record(
                session,
                event_type="reconcile.source_snapshot",
                actor="seed_demo",
                message="Seeded fictional CheapShark demo snapshot",
                details={
                    "source": "cheapshark",
                    "confirmed_game_ids": cs_confirmed,
                },
            )
            session.add(
                AuditLog(
                    event_type="ingestion.poll",
                    actor="seed_demo",
                    message="Seeded offline demo database (fictional offers only)",
                    details={"demo_mode": True, "visible_offers": 25},
                    created_at=anchor - timedelta(minutes=12),
                )
            )
            session.commit()
            return {
                "games": len(specs),
                "visible_expected": 25,
                "unsent_games": unsent_games,
                "sent_logs": sent_logs,
                "ai_logs": ai_logs,
                "skipped": 0,
            }
    finally:
        engine.dispose()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Seed a separate fictional FreePlay demo DB.")
    parser.add_argument(
        "--db-path",
        type=Path,
        default=DEFAULT_DEMO_DB,
        help="Target SQLite path (default: backend/freeplay_demo.db). Refuses freeplay.db.",
    )
    parser.add_argument(
        "--reset",
        action="store_true",
        help="Delete and recreate the demo database before seeding.",
    )
    parser.add_argument(
        "--now",
        type=str,
        default=None,
        help="Optional ISO-8601 UTC anchor timestamp for reproducible seeding.",
    )
    parser.add_argument(
        "--soonest-hours",
        type=float,
        default=DEFAULT_SOONEST_HOURS,
        help="Hours until the soonest full game expires (default: 12, must be in [0.5, 24)).",
    )
    args = parser.parse_args(argv)

    if is_forbidden_db_path(args.db_path):
        print(
            f"ERROR: Refusing to seed '{args.db_path}'. "
            "seed_demo.py never writes to freeplay.db.",
            file=sys.stderr,
        )
        return 2

    try:
        hours = _validate_soonest_hours(args.soonest_hours)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    anchor = _parse_now(args.now)
    summary: dict[str, Any] = seed_demo_database(
        args.db_path,
        reset=args.reset,
        now=anchor,
        soonest_hours=hours,
    )
    if summary.get("skipped"):
        print(
            f"Demo database already populated at {args.db_path} ({summary['games']} rows). "
            "Pass --reset to recreate it."
        )
        return 0
    print(
        f"Seeded demo DB at {args.db_path}: "
        f"games={summary['games']}, visible_expected={summary['visible_expected']}, "
        f"unsent_games={summary['unsent_games']}, sent_logs={summary['sent_logs']}"
    )
    print()
    print(format_answer_key(build_demo_specs(soonest_hours=hours), anchor, soonest_hours=hours))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
