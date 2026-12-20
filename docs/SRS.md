# Software Requirements Specification (SRS)
## FreePlay — AI-Powered Free PC Game Alert & Broadcasting System

| Field | Value |
| :--- | :--- |
| **Course / Module** | TICT3153 Software Engineering, University of Vavuniya |
| **Student / Author** | M G C M Fernando (Reg No: `2022ICTS52`) |
| **Target Showcase** | ICT Expo 5.0 (Final Deadline: 23 December 2026) |
| **Standard Reference** | ISO/IEC/IEEE 29148:2018 |
| **Repository Baseline** | Phase 3 complete + Step 8h & Step 8i v3 (`387` automated tests across `37` test files, `89.8%` `app/` coverage, `62/62` `.env.example` parity, verified frozen `2026-12-23` & `2027-01-15`) |
| **Live Gate Note** | Live Telegram, Discord, dedup, stale-offer, and non-game cleanup checks passed; Step 8i v3 ranking live re-test ready; see [`docs/PHASE3_TEST_REPORT.md`](PHASE3_TEST_REPORT.md) (`phase-3-done` deferred until user confirms) |

### Implementation Status Legend

| Status Label | Meaning |
| :--- | :--- |
| **Implemented** | Implemented in `backend/app/` or `scripts/` and verified by automated `pytest` tests (and/or live tests noted). |
| **Partial** | Core mechanism is implemented, while one or more sub-clauses of the requirement are not yet built. |
| **Not Implemented** | Specified in `docs/AGENT_RULES.md`, but no implementation or test exists in the repository. |
| **Planned, Phase 4** | Public Web Portal, Admin Dashboard, and remaining Admin REST endpoints scheduled for Phase 4 (`frontend/` currently contains `.gitkeep` only). |
| **Planned, Phase 5** | Full-scale 30–50 item manual store-page live AI evaluation, SUS usability study, `scripts/seed_demo.py`, and consolidated test report. |
| **Planned, Phase 6** | Optional extended channels (Meta Graph API v21.0 and WhatsApp Business Cloud API), disabled behind feature flags (`ENABLE_META=false`, `ENABLE_WHATSAPP=false`). |

---

## 1. Introduction

### 1.1 Purpose
This Software Requirements Specification (SRS) defines the verifiable functional, non-functional, external interface, data, and compliance requirements for **FreePlay**. It establishes a single source of truth grounded strictly in the implemented backend codebase (`backend/app/`, `scripts/`) and project governance rules (`AGENTS.md`, `docs/AGENT_RULES.md`, `docs/PROGRESS.md`), distinguishing implemented capabilities from `Planned, Phase 4`, `Planned, Phase 5`, and `Planned, Phase 6` work for academic assessment and ICT Expo 5.0 defence.

### 1.2 Scope
FreePlay aggregates limited-time free PC game giveaways exclusively from official and permitted APIs/feeds (GamerPower public API, CheapShark public API, and configurable official RSS feeds), normalizes and deduplicates records idempotently into a relational database, enriches giveaways using Google Gemini AI (with deterministic template fallbacks when AI is unconfigured, rate-limited, or unavailable), and distributes alerts and grounded Q&A across messaging channels (Telegram and Discord) and REST APIs. A React + Vite + Tailwind Web Portal and Admin Dashboard are **Planned, Phase 4**, and Meta/WhatsApp Cloud API extensions are **Planned, Phase 6**.

### 1.3 Definitions, Acronyms, and Abbreviations

| Term / Acronym | Definition |
| :--- | :--- |
| **API** | Application Programming Interface |
| **ASGI** | Asynchronous Server Gateway Interface (`uvicorn`) |
| **CORS** | Cross-Origin Resource Sharing |
| **Dedup** | Cross-source giveaway deduplication (`claim_url_hash` and `(store, normalized_title)`) |
| **DM** | Direct Message (private 1-to-1 chat with the Telegram bot) |
| **EGS** | Epic Games Store (canonical slug `epic`) |
| **ERD** | Entity-Relationship Diagram |
| **HTML** | HyperText Markup Language (`ParseMode.HTML` in Telegram) |
| **JWT** | JSON Web Token (`HS256` via `PyJWT`) |
| **MVP** | Minimum Viable Product |
| **ORM** | Object-Relational Mapping (`SQLAlchemy 2.x`) |
| **PII** | Personally Identifiable Information (emails, phone numbers, personal names) |
| **PTB** | `python-telegram-bot` (`v22.8`, async) |
| **Q&A** | Grounded Question and Answer service (`GroundedQA`) |
| **REST** | Representational State Transfer HTTP/JSON API |
| **RPD / RPM** | Requests Per Day / Requests Per Minute (Gemini free-tier quota metrics) |
| **RSS** | Really Simple Syndication / Atom feed (`feedparser`) |
| **SDK** | Software Development Kit (`google-genai`) |
| **SRS** | Software Requirements Specification |
| **SUS** | System Usability Scale (`10`-question usability instrument) |
| **ToS** | Terms of Service |
| **UTC** | Coordinated Universal Time |
| **ZWJ / ZWSP** | Zero-Width Joiner (`\u200d`) / Zero-Width Space (`\u200b`) |

### 1.4 References
1. Repository Governance & Rules: `AGENTS.md`, `docs/AGENT_RULES.md`
2. Project Progress & Decisions Log: `docs/PROGRESS.md`
3. Phase 2 AI Verification Report: [`docs/PHASE2_TEST_REPORT.md`](PHASE2_TEST_REPORT.md)
4. Phase 3 Verification & Test Report: [`docs/PHASE3_TEST_REPORT.md`](PHASE3_TEST_REPORT.md)
5. Repository Setup & Operational Guide: `README.md`
5. ISO/IEC/IEEE 29148:2018 — Systems and software engineering — Life cycle processes — Requirements engineering
6. GamerPower Public API Documentation: `https://www.gamerpower.com/api-read`
7. CheapShark API Documentation: `https://apidocs.cheapshark.com/`
8. Google Gemini API (`google-genai` Python SDK)
9. Telegram Bot API (`python-telegram-bot` v22.8)
10. Discord API (`discord.py` v2.7.1)
11. Meta Graph API v21.0 & WhatsApp Business Cloud API (**Planned, Phase 6**)

### 1.5 Overview
Section 2 describes the system perspective, user classes, operating environment, constraints, and assumptions. Section 3 details all external interfaces. Sections 4 and 5 specify numbered functional (`FR-001`–`FR-054`) and non-functional (`NFR-001`–`NFR-013`) requirements. Section 6 records out-of-scope exclusions. Section 7 provides the full Requirements Traceability Matrix, and Section 8 documents the AI Evaluation Plan and Legal/Ethical considerations.

---

## 2. Overall Description

### 2.1 Product Perspective
FreePlay is a modular, plugin-based monorepo system (`backend/`, `frontend/` [`Planned, Phase 4`], `scripts/`, `docs/`). Core responsibilities are decoupled via abstract base classes:
- **`Source` (`backend/app/ingestion/base.py`)**: Standard interface (`name`, `fetch()`) implemented by `GamerPowerSource`, `CheapSharkSource`, and `RSSSource`.
- **`Channel` (`backend/app/channels/base.py`)**: Standard interface (`name`, `enabled`, `send_alert()`, `healthcheck()`, `start()`, `stop()`) implemented by `TelegramChannel` and `DiscordChannel` and coordinated by `ChannelManager` (`backend/app/channels/manager.py`).
- **In-Process Lifecycle (`backend/app/main.py`)**: FastAPI `lifespan` initializes the database (`init_db`), starts enabled channels (`ChannelManager.start_all`), and starts `APScheduler` (`AsyncIOScheduler`) for periodic polling, expiration, and broadcasting inside a single ASGI process.

See [`docs/diagrams/02_system_architecture.md`](diagrams/02_system_architecture.md) for the full component diagram.

### 2.2 Product Functions Summary
- **Implemented (Phases 0–3):**
  - Concurrent official giveaway ingestion (GamerPower, CheapShark, configurable RSS), normalization, and cross-source deduplication.
  - Scheduled ingestion (`30 min`), expiration (`15 min`), and broadcast (`5 min` + post-insert trigger) jobs.
  - Gemini Flash structured-JSON summarization (`GameSummaryOutput`) and metadata-grounded Q&A (`QAAnswerOutput`) with guardrails, three-tier disclaimers, free-tier RPM/cooldown protection, and deterministic template fallback.
  - Multi-channel alert broadcasting to Telegram channels and Discord channels/webhooks with fault isolation, bounded retries, flood guards, and idempotent `BroadcastLog` persistence.
  - Interactive Telegram bot commands (`/start`, `/help`, `/latest`, `/steam`, `/epicgames`, `/gog`, `/subscribe`, `/unsubscribe`) and private-DM Q&A, plus Discord slash commands (`/ask`, `/latest`, `/steam`, `/epicgames`, `/gog`, `/help`, `/subscribe`, `/unsubscribe`).
  - Thresholded, cooldown-protected Telegram admin failure alerts (`AdminAlertService`), public REST routes (`/health`, `/api/health`, `/api/games`, `/api/games/{game_id}`, `/api/chat`), and JWT-protected `GET /api/admin/channels/health`.
- **Planned, Phase 4:** React + Vite + Tailwind public Web Portal, Admin Dashboard, and admin REST endpoints (`POST /api/admin/login`, `POST /api/admin/broadcast`, broadcast history, audit/error logs, ingestion/dedup stats).
- **Planned, Phase 5:** Full 30–50 item manual store-page live AI evaluation (`docs/AI_EVALUATION.md`), SUS usability evaluation (`docs/USABILITY.md`), `scripts/seed_demo.py`, and final consolidated test report (`docs/TEST_REPORT.md`).
- **Planned, Phase 6:** Optional Meta Graph API v21.0 (Facebook Page + Instagram Business) and WhatsApp Business Cloud API channels behind feature flags.

### 2.3 User Classes and Characteristics

| User Class | Description | Primary Interfaces Used | Authentication |
| :--- | :--- | :--- | :--- |
| **Gamer** | Budget-conscious PC gamer (e.g., university student) looking for free-to-keep giveaways and quick game/expiry/spec answers. | Telegram DM Q&A and bot commands; Discord `/ask`, `/latest`, `/steam`, `/epicgames`, `/gog`, and `/help`; `GET /api/games`, `POST /api/chat`; Web Portal (`Planned, Phase 4`). | None (public, rate-limited on Q&A). |
| **Community Follower** | Member of the FreePlay Telegram channel (`TELEGRAM_CHANNEL_ID`) or Discord server alert channel (`DISCORD_CHANNEL_ID`) receiving automated alerts and managing store preferences. | Telegram channel & `/subscribe` / `/unsubscribe`; Discord alert channel & `/subscribe` / `/unsubscribe`. | Platform chat/user ID only (no FreePlay account). |
| **Admin** | System operator maintaining `.env` configuration, monitoring channel/source health, responding to Telegram error alerts, and executing evaluation/ops scripts. | `backend/.env`, `GET /api/admin/channels/health`, `TELEGRAM_ADMIN_CHAT_ID` alerts, `scripts/*.py`; Admin Dashboard & login/broadcast APIs (`Planned, Phase 4`). | Argon2id password hash + HS256 Bearer JWT (`get_current_admin`). |

### 2.4 Operating Environment
- **Target OS:** Windows (primary development and evaluation environment using Windows PowerShell; clean-machine setup documented in `README.md`).
- **Backend Runtime:** Python `3.13` (verified on Python `3.13.17`), FastAPI `0.165.1`, Uvicorn `0.55.0`, SQLAlchemy `2.1.9`, Pydantic `2.14.4`, `pydantic-settings==2.16.4`, APScheduler `3.11.3`.
- **Database:** SQLite default (`DATABASE_URL=sqlite:///./freeplay.db`) with `check_same_thread=False`, `PRAGMA foreign_keys=ON`, and `UTCDateTime` TypeDecorator; MySQL-ready via `DATABASE_URL` (requires installing `PyMySQL`, not currently in `backend/requirements.txt`).
- **Frontend (`Planned, Phase 4`):** React + Vite + Tailwind CSS executing in standard desktop and mobile web browsers against the FastAPI REST API (`CORS_ORIGINS` allowlist).

### 2.5 Design and Implementation Constraints
1. **Official Data Sources Only & Zero Scraping:** Data ingestion is restricted strictly to GamerPower public API, CheapShark public API, and configurable official RSS feeds (`feedparser`). HTML scraping (`BeautifulSoup`, `Selenium`, `Playwright`, `Puppeteer`, `Cheerio`, `Scrapy`) and unofficial WhatsApp emulators (`@whiskeysockets/baileys`, `whatsapp-web.js`) are strictly prohibited.
2. **Fixed Pinned Stack:** Exact dependency pins in `backend/requirements.txt` and `backend/requirements.lock` (including `opentelemetry-api==1.45.3` to prevent `fastapi.telemetry._asgi` breakage in `1.46.0`, `audioop-lts==0.2.2` for `discord.py` on Python `3.13`, and `aiohttp==3.14.5`). Dev-only tools (`ruff==0.17.6`, `pytest-cov==7.1.0`, `freezegun==1.5.5`) live separately in `backend/requirements-dev.txt`.
3. **Gemini Free-Tier Quota Constraints:** `GEMINI_MODEL` must be loaded from `.env` (default `gemini-3.5-flash-lite` for 15 RPM / 500 RPD free-tier quota vs. 5 RPM / 20 RPD on `gemini-3.8-flash`). Enforced by `GeminiRpmLimiter` (`GEMINI_MAX_RPM=12`, `GEMINI_SUMMARY_RESERVED_RPM=3`), `429` cooldown circuit-breaker (`60s` minute / `600s` daily), and DB-backed summary reuse (`Game.ai_is_fallback=False`).
4. **Single Uvicorn Worker Constraint:** FreePlay must run as a **single Uvicorn worker** (never `--workers > 1` or `--reload` with live bots) because `GeminiRpmLimiter`, `429` cooldown state, `SlidingWindowRateLimiter`, `AdminAlertService` failure counters, `BroadcastDispatcher._lock`, `APScheduler`, and Telegram long-polling run in-process (two Telegram pollers cause `409 Conflict`).
5. **Sequential SQLite Fan-Out:** `BroadcastDispatcher` delivers each game sequentially across channels rather than firing concurrent DB writes across channels, avoiding SQLite write-lock contention and preserving `BROADCAST_SEND_DELAY_SECONDS=3.0` pacing.
6. **Outbound Alert & AI URL Policy:** AI outputs may emit **only** the stored `claim_url`. Channel alerts and game lists may emit **only** each game's stored `claim_url` plus formatter-owned static links/pointers: `https://www.gamerpower.com` (for `source == "gamerpower"` or `source == "rss"` originating from a `gamerpower.com` host), the config-derived `FreePlay Alerts` Telegram channel URL (`https://t.me/...`), and Discord's config-derived `<#DISCORD_CHANNEL_ID>` channel pointer (strictly numeric `DISCORD_CHANNEL_ID`; untrusted `<#ID>` mentions are neutralized). CheapShark deals must always use `https://www.cheapshark.com/redirect?dealID=...` with no custom affiliate links.

### 2.6 Assumptions and Dependencies
- External APIs (GamerPower, CheapShark, configured RSS feeds, Google Gemini, Telegram Bot API, Discord API) maintain their documented HTTP contracts and availability; transient outages are handled via fault isolation, retries, and fallback templates.
- The backend must boot and serve core APIs cleanly even when `GEMINI_API_KEY`, `TELEGRAM_BOT_TOKEN`, `DISCORD_BOT_TOKEN`, or `DISCORD_WEBHOOK_URL` are unset.
- Internet connectivity is required for live polling, Gemini inference, and live Telegram/Discord delivery; all `372` automated unit/integration tests run completely offline using `respx`, deterministic fakes, and clock-independent relative dates (verified at today, `2026-12-23`, and `2027-01-15`).
- `scripts/seed_demo.py` (referenced in `docs/AGENT_RULES.md`) is not yet present in `scripts/` (`Planned, Phase 5`).

---

## 3. External Interface Requirements

### 3.1 GamerPower Public API (`backend/app/ingestion/gamerpower.py`)
- **Endpoint & Parameters:**
  - Ingested giveaways: `GET {GAMERPOWER_BASE_URL}/giveaways?platform=pc&type=game` (default base `https://www.gamerpower.com/api`).
  - Complete reconciliation snapshot: `GET {GAMERPOWER_BASE_URL}/giveaways?platform=pc` (capturing all active PC giveaway types including `Game`, `DLC`, `Loot`, and `Beta` into `last_active_snapshot` for stale-offer reconciliation, RSS confirmation, and missing `end_date` enrichment without ingesting unrequested `DLC`/`Loot`/`Beta` rows into `games`).
- **Headers & Timeout:** Custom `User-Agent` (`FreePlay/1.0 (+University-of-Vavuniya-TICT3153; Official-API-Client)`), `HTTP_TIMEOUT_SECONDS=10.0`.
- **Response Handling:** HTTP `201` or `{"status": 0}` returns an empty list `[]`. Only entries with `status == "Active"` (when provided) and `type` not in `{"dlc", "loot", "in-game loot", "beta"}` are parsed for `type=game` ingestion (while `?platform=pc` retains all active types in `SourceActiveSnapshot`). Combines `description` and `instructions`, extracts `open_giveaway_url` (falling back to `gamerpower_url`), `image` (or `thumbnail`), `worth`, `platforms`, and `end_date` (or `expiration_date`). Sets `source_attribution = "GamerPower (https://www.gamerpower.com)"`.
- **Errors:** Non-2xx (except `201`), timeouts, network errors, and malformed JSON raise `SourceFetchError` (`retryable=True` for timeouts, network errors, HTTP `429`, and `>= 500`).

### 3.2 CheapShark Public API (`backend/app/ingestion/cheapshark.py`)
- **Endpoints & Parameters:**
  - `GET {CHEAPSHARK_BASE_URL}/deals?upperPrice=0&onSale=1&pageSize=60` (default base `https://www.cheapshark.com/api/1.0`).
  - Lazy store metadata lookup `GET {CHEAPSHARK_BASE_URL}/stores` when an unknown `storeID` is encountered (falls back gracefully to the built-in 18-entry `CHEAPSHARK_STORE_MAP` if `/stores` fails).
- **Filtering & Attribution:** Strictly keeps deals with finite `salePrice == 0.0`. Constructs `claim_url` strictly as `https://www.cheapshark.com/redirect?dealID={dealID}`. Computes `worth_raw` from `normalPrice > 0.0`, summarizes Steam rating and Metacritic score into `description_raw`, and sets `source_attribution = "CheapShark (https://www.cheapshark.com)"`.

### 3.3 Official RSS/Atom Feeds (`backend/app/ingestion/rss.py`)
- **Configuration:** Comma-separated `RSS_FEEDS` (default `https://www.gamerpower.com/rss/pc`).
- **Protocol & Parsing:** Fetches XML via `httpx.AsyncClient` (`10.0s` timeout, custom `User-Agent`) and parses via `feedparser==6.0.14`. Strips HTML tags from summaries using stdlib `HTMLParser` (`_HTMLTextExtractor` in `normalizer.py`). Filters out DLC/loot/beta entries by tags and title regex *(note: limited-time in-game offers may appear through the RSS feed when unlabelled in RSS metadata and are confirmed + `end_date`-enriched against the complete `?platform=pc` API snapshot)*.
- **RSS API-Confirmation Rule:** When a valid GamerPower `?platform=pc` snapshot exists for a poll, RSS items absent from it are skipped without inserting or reactivating (`ingest.skipped_unconfirmed_rss` audit log). When no valid snapshot exists (outage, HTTP `201`, or anomalous drop), new RSS items are inserted as unconfirmed and hidden by `VisibilityContext` from public lists, `/api/games`, Q&A, and broadcasts until a later valid snapshot confirms them.
- **Fault Isolation & Attribution:** Failures on one feed do not abort remaining configured feeds (`SourceFetchError` is raised only if all feeds fail and `errors` is non-empty). Assigns `"GamerPower (https://www.gamerpower.com)"` when the feed host is `gamerpower.com` or `*.gamerpower.com`, else `RSS ({host})`.

### 3.4 Google Gemini API (`backend/app/ai/client.py`)
- **SDK & Model:** Official `google-genai==3.7.0` (`from google import genai`). Model identifier is read strictly from `GEMINI_MODEL` (default `gemini-3.5-flash-lite` in `backend/.env.example`).
- **Call Configuration:** `sdk.aio.models.generate_content` with `GenerateContentConfig(system_instruction=..., temperature=0.2, max_output_tokens=400|512, response_mime_type="application/json", response_json_schema=...)`.
- **Deadlines & Quotas:** Clamps `HttpOptions.timeout` to `max(10_000, int(gemini_timeout_seconds * 1000))` (`X-Server-Timeout` minimum `10s`) with `HttpRetryOptions(attempts=1)`, while enforcing `GEMINI_TIMEOUT_SECONDS=8.0` via `asyncio.wait_for`. Protected by `GeminiRpmLimiter` and `429` cooldown circuit-breaker. Error details are secret-redacted and truncated to `200` chars.

### 3.5 Telegram Bot API (`backend/app/channels/telegram_channel.py`, `backend/app/channels/formatting.py`)
- **Library & Transport:** `python-telegram-bot==22.8` async long-polling (`Application.builder()` + `Updater.start_polling(drop_pending_updates=True)`), with `15.0s` connect/read/write timeouts (`TELEGRAM_CONNECT_TIMEOUT_SECONDS`, `TELEGRAM_READ_TIMEOUT_SECONDS`, `TELEGRAM_WRITE_TIMEOUT_SECONDS`).
- **Startup Registration:** Registers 8 lowercase commands via `setMyCommands`: `start`, `help`, `latest`, `steam`, `epicgames`, `gog`, `subscribe`, `unsubscribe`.
- **Outbound Alerts (`send_alert`):** Posts to `TELEGRAM_CHANNEL_ID` using `send_photo` (caption `<= 1000` visible chars, HTML `ParseMode.HTML`, inline `"Claim Now"` URL button); falls back to `send_message` (`<= 4000` visible chars, `LinkPreviewOptions(is_disabled=True)`) if `image_url` is absent or `BadRequest` occurs.
- **Game Lists & Multi-Part Splitting:** `format_telegram_game_list_parts` packs up to `TELEGRAM_LIST_MAX_ITEMS=6` whole-game HTML blocks across up to `3` messages (`TELEGRAM_LIST_SPLIT_BUDGET=3900`, `TELEGRAM_SPLIT_PAUSE_SECONDS=0.4`) with config-only `FreePlay Alerts` channel footer and truthful disclaimer.
- **Health & Admin Alerts:** `healthcheck()` probes `bot.get_me()`; `send_admin_text()` sends plain text (`<= 4096` chars) to `TELEGRAM_ADMIN_CHAT_ID`.

### 3.6 Discord API (`backend/app/channels/discord_channel.py`, `backend/app/channels/formatting.py`)
- **Library & Intents:** `discord.py==2.7.1` + `aiohttp==3.14.5`, using non-privileged `discord.Intents.default()`.
- **Gateway & Slash Commands:** `_FreePlayDiscordClient` registers 8 lowercase slash commands (`/ask`, `/latest [store]`, `/steam`, `/epicgames`, `/gog`, `/help`, `/subscribe [store]`, `/unsubscribe`) on `app_commands.CommandTree`, copying and syncing to `DISCORD_GUILD_ID` (instant dev sync) or globally. `/ask`, `/latest`, `/steam`, `/epicgames`, and `/gog` invoke `interaction.response.defer(thinking=True)` within Discord's `3s` interaction window; `/help`, `/subscribe`, and `/unsubscribe` reply ephemerally.
- **Game Lists & Anti-Unfurl Replies:** All list-type replies (`/latest`, `/steam`, `/epicgames`, `/gog`, and `/ask` catalog replies) render identically as Rich Embeds via `format_discord_game_list_embeds` (default cap `DISCORD_LIST_MAX_ITEMS=5`, compact `" · "` metadata without dangling delimiters, summary-shortening ladder before splitting across up to `2` embeds, config-only `<#DISCORD_CHANNEL_ID>` pointer once before the truthful footer disclaimer, and `AllowedMentions.none()`). Remaining plain-content `/ask` replies containing links always set `suppress_embeds=True` and `AllowedMentions.none()`.
- **Outbound Alerts (`send_alert`):** Primary bot delivery posts a Rich Embed (`title <= 200`, `field <= 1024`, `total <= 5800`, `footer <= 2048`) with persistent `ClaimNowView` link button and `AllowedMentions.none()` to `DISCORD_CHANNEL_ID`. Optional `DISCORD_WEBHOOK_URL` fallback sends embed-only with a `[Claim Now]` field when bot mode is unavailable or fails (except on `ChannelRateLimitError`).

### 3.7 Backend REST API (`backend/app/api/`, `backend/app/main.py`)
CORS middleware restricts origins via `CORS_ORIGINS` (default `http://localhost:5173,http://127.0.0.1:5173`; wildcard `*` rejected when `APP_ENV=production`), allowing methods `GET, POST, PUT, DELETE, OPTIONS` and headers `Authorization, Content-Type`.

| Endpoint | Auth | Status | Request / Query Params | Response & HTTP Codes |
| :--- | :--- | :--- | :--- | :--- |
| `GET /health` & `GET /api/health` | Public | **Implemented** | None | `200` (`HealthResponse`: `status`, `app_name`, `environment`, `database_ok`, `ai_configured`, `channels: {name: disabled\|ok\|degraded}`, `timestamp`); `503` if DB check fails. |
| `GET /api/games` | Public | **Implemented** | `store`, `active_only=true`, `limit=50` (`1..200`), `offset=0` | `200` (`GameListResponse`: `items: list[GameRead]` incl. computed `ai_disclaimer`, `total`). |
| `GET /api/games/{game_id}` | Public | **Implemented** | Path `game_id: int` | `200` (`GameRead`); `404` if unknown. |
| `POST /api/chat` | Public (Rate-limited) | **Implemented** | JSON `ChatRequest` (`question` `1..500` chars, optional `game_id >= 1`, `extra="forbid"`) | `200` (`ChatResponse`: `answer`, `status`, `game_ids`, `is_fallback`, `disclaimer`); `404` unknown `game_id`; `422` validation error; `429` (`Retry-After: 60`). |
| `GET /api/admin/channels/health` | Bearer JWT (`get_current_admin`) | **Implemented** | `Authorization: Bearer <jwt>` | `200` (`AdminChannelsHealthResponse`: `checked_at`, `channels: list[ChannelHealth]`); `401` missing/invalid/expired JWT. |
| `POST /api/admin/login` | Public (Credentials) | **Planned, Phase 4** | Planned `AdminLoginRequest` (`app/schemas/auth.py` exists) | Planned `TokenResponse` (HS256 JWT) / `401`. |
| `POST /api/admin/broadcast` | Bearer JWT | **Planned, Phase 4** | Planned manual trigger (calls `broadcast_now` service) | Planned `BroadcastSweepReport` / `401`. |
| Admin Logs / Stats Endpoints | Bearer JWT | **Planned, Phase 4** | Planned broadcast history, audit/error logs, ingestion stats | Planned JSON responses / `401`. |

### 3.8 Web User Interface (`Planned, Phase 4`)
- **Frontend Stack:** React + Vite + Tailwind CSS inside `frontend/` (currently `.gitkeep` only).
- **Pages & Components (`Planned, Phase 4`):**
  - Public Directory (`GameCard`, `StoreFilter`, `CountdownTimer`, `ChatWidget`, GamerPower attribution footer, responsive loading/error/empty states).
  - Admin Login & Admin Dashboard (`StatusPanel`, `BroadcastLog`, error/audit logs, dedup/ingestion stats, manual `"Broadcast Now"` confirmation modal + result view).

---

## 4. Functional Requirements

### 4.1 Ingestion (`FR-001`–`FR-006`)

| ID | Requirement | Priority | Status | Acceptance Criterion | Verifying Test(s) |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **FR-001** | The system shall define a common `Source` interface (`name`, `fetch`) and ingest giveaways exclusively from GamerPower API, CheapShark API, and configurable official RSS feeds. | Must | **Implemented** | `build_default_sources()` instantiates only `GamerPowerSource`, `CheapSharkSource`, and `RSSSource`; no HTML scraping libraries are imported or used. | `tests/test_sources.py` |
| **FR-002** | `GamerPowerSource` shall query `/giveaways?platform=pc&type=game`, exclude `DLC`, `Loot`, `In-Game Loot`, `Beta`, and non-active items, handle HTTP `201` empty responses, and attach GamerPower attribution. | Must | **Implemented** | Valid PC games produce `RawGameItem` with `source="gamerpower"` and `GAMERPOWER_ATTRIBUTION`; DLC/expired/malformed items are skipped; HTTP `201` returns `[]`. | `tests/test_sources.py` |
| **FR-003** | `CheapSharkSource` shall query `/deals?upperPrice=0&onSale=1&pageSize=60`, accept only `salePrice == 0.0`, resolve store names via static map + lazy `/stores`, and set `claim_url` exclusively to `https://www.cheapshark.com/redirect?dealID=<id>`. | Must | **Implemented** | Paid deals (`salePrice > 0`) are excluded; redirect URLs preserve `dealID`; `/stores` lookup failures fall back safely without dropping deals. | `tests/test_sources.py` |
| **FR-004** | `RSSSource` shall fetch and parse all comma-separated `RSS_FEEDS` using `httpx` and `feedparser`, strip HTML tags from descriptions, filter DLC/loot/beta items, isolate per-feed failures, and assign GamerPower attribution for `gamerpower.com` feeds. | Must | **Implemented** | One failing RSS feed does not prevent other feeds from returning items; malformed XML raises `SourceFetchError`; GamerPower RSS host sets GamerPower attribution. | `tests/test_sources.py`, `tests/test_normalizer.py` |
| **FR-005** | `IngestionPipeline` shall run `APScheduler` polls (`POLL_INTERVAL_MINUTES=30`), enforce `HTTP_TIMEOUT_SECONDS=10.0` and custom `USER_AGENT`, isolate per-source errors, and record `AuditLog` rows cleanly. *(In-request HTTP retry-with-backoff loop and per-source HTTP rate-limiter are unimplemented future hardening.)* | Must | **Partial** | Scheduled poll, `10.0s` timeout, custom `User-Agent`, per-source fault isolation, and `ingestion.poll`/`ingestion.source_error` audit logs pass automated tests. **Gap:** no in-request HTTP retry loop or per-source HTTP rate-limiter inside source adapters (`SourceFetchError.retryable` flags and 30-min cadence used instead). | `tests/test_ingestion_and_dedup.py`, `tests/test_scheduler_and_expiry.py`, `tests/test_sources.py` |
| **FR-006** | `run_expiry_job` shall sweep active games on `EXPIRY_INTERVAL_MINUTES=15` and mark records with `end_date <= now` as `expired`, recording a `scheduler.expiry` audit log. | Must | **Implemented** | Expired games switch to `status="expired"` and are excluded from default `GET /api/games` queries while historical queries (`active_only=false`) retain them. | `tests/test_scheduler_and_expiry.py`, `tests/test_games_api.py` |

### 4.2 Normalization & Deduplication (`FR-007`–`FR-010`)

| ID | Requirement | Priority | Status | Acceptance Criterion | Verifying Test(s) |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **FR-007** | `normalize_raw_item` shall canonicalize titles (`normalize_title`, incl. stripping `(itchio)`/`(Stove)`), resolve canonical store slugs (`resolve_store` preferring specific stores over generic `pc`/`drm-free` hints, plus `itchio`→`itch` and `stove`), extract canonical GamerPower slugs (`extract_gamerpower_slug`), strip tracking parameters while preserving `dealID` encoding, parse UTC `end_date`, and clean `worth`. | Must | **Implemented** | Cross-source title variants (`Control™`, `Free: Control (Epic Games) Giveaway`, `(itchio)`, `(Stove)`) collapse consistently while keeping sequels/DLC distinct; `https://www.cheapshark.com/redirect?dealID=abc%2F123` preserves `%2F`; sentinel slugs like `/open/n-a` are ignored. | `tests/test_normalizer.py` |
| **FR-008** | The system shall deduplicate giveaways within each batch and at the database layer across `claim_url_hash`, non-sentinel `extract_gamerpower_slug`, `(store, normalized_title)`, and compatible generic/GamerPower title bridges (`stores_are_compatible`), preferring **active** canonical rows first and higher `SOURCE_PRIORITY` (`gamerpower > cheapshark > rss`). `scripts/dedup_existing.py` shall repair historical duplicates without DDL changes (`status="expired"` + `dedup.duplicate_merged` `AuditLog`). | Must | **Implemented** | API+RSS variants (`Die Young`, `Will Glow the Wisp`) merge regardless of arrival order while sequels/DLC/cross-store titles stay distinct; repaired `backend/freeplay.db` live duplicate groups `2 -> 0` with atomic backup and zero channel re-sends. | `tests/test_ingestion_and_dedup.py`, `tests/test_dedup_existing_script.py`, `tests/test_models.py` |
| **FR-009** | Re-polling unchanged feeds (or re-polling after `dedup_existing.py --apply`) shall be idempotent (`inserted=0`, `updated=0`) without reactivating merged duplicates, while API arrivals enrich earlier RSS rows in place preserving `first_seen` and `broadcast_logs`. | Must | **Implemented** | Repeated polls create zero duplicate rows, keep `first_seen` immutable, preserve `broadcast_logs`, never reactivate `is_merged_duplicate` rows, and trigger zero re-broadcasts (`inserted=0` verified live). | `tests/test_ingestion_and_dedup.py`, `tests/test_dedup_existing_script.py` |
| **FR-010** | Incoming giveaways whose parsed `end_date` is already `<= now` shall be stored immediately with `status="expired"`. | Should | **Implemented** | Past-due giveaways persist as `expired` and are never broadcast as active deals. | `tests/test_ingestion_and_dedup.py`, `tests/test_normalizer.py` |
| **FR-010a** | The system shall detect and remediate stale active offers against complete official API snapshots without DDL changes (`reconcile.source_snapshot`): missing offers expire after `RECONCILE_MISS_THRESHOLD=2` valid polls (`expired.missing_from_source`) guarded against empty/anomalous drops and `>30%` AND `>RECONCILE_MAX_EXPIRE_ABS=10` circuit-breaker aborts (`AdminAlertService`), fill null `end_date` values from API snapshots, enforce the RSS API-confirmation rule, flag unconfirmed `end_date=None` rows with past `until/through/ends` description deadlines via ONE shared `VisibilityContext` filter (`GameRepository`, `GroundedQA`, `BroadcastDispatcher`), and provide `scripts/expire_stale.py`. *(Scope note: limited-time in-game offers may appear through the RSS feed.)* | Must | **Implemented** | Stale API/RSS/CheapShark offers expire on 2nd miss while outage/empty/circuit-breaker polls expire `0`; missing DLC `end_date`s enrich cleanly; unconfirmed RSS and past-date suspect rows stay excluded from `/api/games`, bots, Q&A, and broadcasts; `expire_stale.py --apply` reconciles DB atomically (`6 -> 0` stale rows live). | `tests/test_reconciler.py`, `tests/test_visibility.py`, `tests/test_expire_stale_script.py`, `tests/test_stale_offer_e2e.py` |
| **FR-010b** | The system shall classify offers primarily via GamerPower API `type` (from latest valid `reconcile.source_snapshot`) with title/description heuristic fallback (`app/core/ranking.py`), exclude `non_game` offers (extensions, tools, GamerPower self-promos, API type `Other`) at ingestion and inside `VisibilityContext`, rank list and query surfaces (never hard-coding numeric ranks) strictly by configurable `OFFER_RANK_ORDER` (default: `full_game_store,full_game_key,store_content,early_access,playtest_beta,trial_temporary,unclassified_game`), UTC-normalized `listed_time` (`api_published` > `rss_pubdate` > `first_seen`; GamerPower naive `America/New_York` converted to UTC), `LIST_SORT_MODE` (`newest` default; `ending_soon_then_newest` optional), `LIST_ORDER_WITHIN_RANK` (`time` default; `store_then_time` optional), and `LIST_STORE_TIEBREAK` (`steam,epic,gog,other`). Exposed via `GameRepository.list_ranked_games`, `GET /api/games` (`sort=best\|newest\|ending`, `category=`), `GameRead` (`offer_category`, `offer_category_label`, `needs_base_game`), Q&A `<active_catalog_index>`, category words (`/latest playtests`, `/latest steam keys`, `"dlc"`, `"keys"`, `"betas"`), category tags, `"Also available"` hints, and concise list template summaries. Broadcast alert selection and order remain untouched except `non_game` exclusion. | Must | **Implemented** | All 7 rankable categories required exactly once at startup; API `published_date` & RSS `pubDate` compare equal in UTC; `/latest`, `/steam`, `/epicgames`, `/gog`, typed queries, and `/api/games` share one ranking engine; `28/30` (`93.3%`) heuristic-vs-API agreement on scrubbed real fixture; `scripts/cleanup_non_games.py` & read-only `scripts/explain_ranking.py` operational. | `tests/test_ranking.py`, `tests/test_step8i_v3.py`, `tests/test_explain_ranking_script.py`, `tests/test_cleanup_non_games_script.py`, `tests/test_normalizer.py`, `tests/test_reconciler.py` |

### 4.3 AI Summaries (`FR-011`–`FR-015`)

| ID | Requirement | Priority | Status | Acceptance Criterion | Verifying Test(s) |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **FR-011** | `GameSummarizer` shall generate a 2–3 line non-spoiler summary (`GameSummaryOutput`: `summary`, `genre_tags`, `platform`, `expiry`) using `google-genai` and env var `GEMINI_MODEL`, sourcing dates/deadlines strictly from `end_date` (`has_ungrounded_summary_date` guardrail + render shield + `scripts/resummarize.py`), validated strictly with Pydantic v2. | Must | **Implemented** | Valid JSON populates `summary` (20–400 chars), up to 5 `genre_tags`, `platform`, and grounded `expiry`; copied description dates when `end_date=None` or mismatched reject to template fallback (`ungrounded_date`); `ai_call_logs` records `model_name`. | `tests/test_ai_client.py`, `tests/test_ai_parsing.py`, `tests/test_ai_summarizer.py`, `tests/test_resummarize_script.py`, `tests/test_formatting.py` |
| **FR-012** | On `INVALID_JSON` or `SCHEMA_VALIDATION`, `GameSummarizer.summarize` shall retry once (max 2 model calls); non-JSON failures (`timeout`, `quota_exceeded`, `server_error`, etc.) shall not retry and shall immediately fall back. | Must | **Implemented** | Attempt 1 invalid JSON triggers 1 retry; if Attempt 2 succeeds, `is_fallback=False`; if Attempt 2 fails or Attempt 1 times out, fallback runs within `<= 2` (or `1`) calls. | `tests/test_ai_summarizer.py` |
| **FR-013** | When `GEMINI_API_KEY` or `GEMINI_MODEL` is missing or any AI error occurs, the system shall produce a deterministic template card (`build_fallback_summary`) without raising exceptions. | Must | **Implemented** | Missing key makes 0 SDK calls (`fallback_reason="missing_api_key"`); repeated calls produce identical deterministic summaries. | `tests/test_ai_summarizer.py`, `tests/test_config_and_logging.py` |
| **FR-014** | `GameSummarizer` shall reuse stored non-fallback summaries (`ai_is_fallback=False`), retry stored fallback summaries only when `429` cooldown is inactive, and support targeted pre-broadcast `enrich_game_ids` bounded by `BROADCAST_ENRICH_TIMEOUT_SECONDS=10.0`. | Should | **Implemented** | Already-enriched games make 0 Gemini calls; pre-broadcast enrichment targets only pending sweep games so old backlog games cannot starve newly ingested alerts. | `tests/test_ai_summarizer.py`, `tests/test_broadcast_dispatcher.py`, `tests/test_scheduler_and_expiry.py` |
| **FR-015** | `GeminiClient` shall protect free-tier quotas via an in-process `GeminiRpmLimiter` (`GEMINI_MAX_RPM=12`, `GEMINI_SUMMARY_RESERVED_RPM=3`) and a `429` cooldown circuit-breaker (`60s` minute / `600s` daily). | Should | **Implemented** | Chat requests cannot consume summary-reserved RPM slots; HTTP `429` / `RESOURCE_EXHAUSTED` activates minute or daily cooldown and routes subsequent calls straight to fallback. | `tests/test_ai_client.py` |

### 4.4 Grounded Q&A (`FR-016`–`FR-020`)

| ID | Requirement | Priority | Status | Acceptance Criterion | Verifying Test(s) |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **FR-016** | `GroundedQA` shall answer questions strictly from stored game metadata (`QAAnswerOutput` with `cited_fields` validation) and return `"I don't have that information; please check the official store page."` when requested facts are absent. | Must | **Implemented** | Answers without citations or citing empty metadata fields are rejected as `ungrounded_answer` and replaced by deterministic fallback; missing facts return `status="not_in_metadata"` with the exact phrase. | `tests/test_ai_qa.py`, `tests/test_chat_api.py` |
| **FR-017** | Unscoped Q&A shall pass a compact `<active_catalog_index>` (up to 200 active games) plus top-8 relevant `<game_metadata>` records, format expiry dates in human-readable UTC (`December 14, 2026 23:59 UTC`), and reject count hallucinations via `_has_mismatched_count`. | Should | **Implemented** | All active games appear in `<active_catalog_index>` while full metadata stays bounded to 8 games; conflicting numeric counts from Gemini trigger `ungrounded_answer: mismatched_count` fallback. | `tests/test_ai_qa.py`, `tests/test_qa_catalog_regression.py` |
| **FR-018** | Store-filtered and general catalog queries (`detect_catalog_intent`), friendly greetings (`match_friendly_greeting`), vague catalog hints (`match_vague_catalog_query`), and user feedback/thanks (`match_feedback_phrase`) shall resolve deterministically with 0 Gemini calls. | Should | **Implemented** | Queries like `"Free steam"`, `"New epic games"`, `"hi"`, `"games"`, `"those are wrong"`, and `"thanks"` return exact counts/hints/replies with 0 Gemini SDK calls. | `tests/test_ai_qa.py`, `tests/test_formatting.py`, `tests/test_telegram_channel.py`, `tests/test_discord_channel.py`, `tests/test_qa_catalog_regression.py` |
| **FR-019** | On Gemini unavailability or errors, `build_fallback_answer` shall answer single-game and catalog queries deterministically across specs, expiry, worth, store/claim link, genre, platform, and description intents. | Must | **Implemented** | Every supported intent resolves accurately from DB fields or returns `not_in_metadata` when the specific field is absent. | `tests/test_ai_qa.py`, `tests/test_chat_api.py` |
| **FR-020** | `POST /api/chat` shall validate `ChatRequest` (`question` 1–500 chars, optional `game_id >= 1`, `extra="forbid"`), return `404` on unknown `game_id`, enforce `CHAT_RATE_LIMIT_PER_MINUTE=10` (`429`), and never expose internal fallback reasons. | Must | **Implemented** | Invalid payloads return `422`; unknown `game_id` returns `404`; excess calls return `429` with `Retry-After: 60`; HTTP response contains only `{answer, status, game_ids, is_fallback, disclaimer}`. | `tests/test_chat_api.py` |

### 4.5 Guardrails & Disclaimers (`FR-021`–`FR-024`)

| ID | Requirement | Priority | Status | Acceptance Criterion | Verifying Test(s) |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **FR-021** | Guardrails shall block prompt-injection attempts (including NFKC/zero-width obfuscation), sanitize untrusted metadata inside `<game_metadata>`, and reject any model output containing injection markers or the configured `GEMINI_API_KEY`. | Must | **Implemented** | Injection phrases return `status="blocked"` with 0 Gemini calls; injected descriptions are stripped via `sanitize_untrusted_text`; key leaks trigger `OUTPUT_GUARDRAIL` fallback. | `tests/test_ai_guardrails.py`, `tests/test_ai_qa.py`, `tests/test_ai_summarizer.py` |
| **FR-022** | Guardrails shall refuse off-topic questions without calling Gemini while ensuring storefront and PC platform queries are never falsely classified as off-topic (`has_store_or_platform_term` + `false_off_topic` post-check). | Must | **Implemented** | Off-topic questions (weather, recipes, coding) return `status="off_topic"`; store/platform queries bypass denylist refusal and reject false `off_topic` model outputs. | `tests/test_ai_guardrails.py`, `tests/test_ai_qa.py`, `tests/test_qa_catalog_regression.py` |
| **FR-023** | AI outputs shall emit **only** the stored `claim_url` (preserving bare store display names like `itch.io` and `Battle.net` without scheme/path); outbound channel alerts/lists shall permit **only** `claim_url` plus formatter-owned static GamerPower attribution, Telegram `FreePlay Alerts` channel links, and Discord config-only `<#DISCORD_CHANNEL_ID>` pointers (with untrusted `<#ID>` mentions neutralized). | Must | **Implemented** | Fabricated store URLs, lookalike domains, and description URLs are stripped to `[link removed]`; bare `(itch.io)` titles remain intact; untrusted `<#ID>` mentions become `<\u200b#ID>`. | `tests/test_ai_guardrails.py`, `tests/test_ai_qa.py`, `tests/test_ai_summarizer.py`, `tests/test_formatting.py`, `tests/test_telegram_step8e.py`, `tests/test_discord_channel.py` |
| **FR-024** | Every response shall end idempotently with the truthful tier disclaimer: `AI_DISCLAIMER` (real AI), `TEMPLATE_DISCLAIMER` (deterministic store-data template), or `REFUSAL_DISCLAIMER` (guardrail/feedback refusal). | Must | **Implemented** | `inject_disclaimer` appends the exact tier string once and preserves it across Telegram/Discord truncation limits. | `tests/test_ai_guardrails.py`, `tests/test_ai_qa.py`, `tests/test_ai_summarizer.py`, `tests/test_formatting.py` |

### 4.6 Telegram Commands & Channel (`FR-025`–`FR-029`)

| ID | Requirement | Priority | Status | Acceptance Criterion | Verifying Test(s) |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **FR-025** | `TelegramChannel.send_alert` shall post HTML giveaway cards to `TELEGRAM_CHANNEL_ID` using `send_photo` (`<=1000` visible chars) + inline `"Claim Now"` button, falling back to `send_message` (`<=4000` visible chars, disabled link preview) when no image exists or `BadRequest` occurs, deriving display-only store labels from title suffixes on generic stores, hiding redundant `Store == Platform`, and formatting days without leading zeros. | Must | **Implemented** | Alerts include title, derived store (unless identical to Platform), worth (if set), platform, unpadded UTC expiry (`January 9, 2027 23:59 UTC`), genres, summary/template fallback, GamerPower active link (when attributed), disclaimer, and `"Claim Now"` button. | `tests/test_telegram_channel.py`, `tests/test_formatting.py` |
| **FR-026** | `TelegramChannel` shall handle `/start`, `/help`, `/latest [store]`, case-insensitive `/steam`, `/epicgames`, `/gog`, `/subscribe [stores...]`, and `/unsubscribe`, and sync `TELEGRAM_BOT_COMMANDS` via `setMyCommands` on startup (without crashing startup if sync fails). | Must | **Implemented** | All 8 commands respond accurately; `/Steam`, `/EpicGames`, `/GOG`, `/latest steam`, and typed DM `"free steam"` return identical store-filtered results; `setMyCommands` failure logs a warning only. | `tests/test_telegram_channel.py`, `tests/test_telegram_step8e.py` |
| **FR-027** | Telegram game lists shall respect `TELEGRAM_LIST_MAX_ITEMS=6`, show `"Showing X of Y..."` when truncated, pack whole-game HTML blocks across up to `3` messages (`<=3900` split budget, `0.4s` pause), and append the config-only `FreePlay Alerts` channel footer once at the end. | Should | **Implemented** | Lists of 8, 3, and 0 games render valid balanced HTML `<=4096` visible chars per part with preserved GamerPower links and valid `https://t.me/...` (or plain-text fallback) footer. | `tests/test_formatting.py`, `tests/test_telegram_channel.py`, `tests/test_telegram_step8e.py` |
| **FR-028** | Private Telegram DMs (`filters.ChatType.PRIVATE & ~COMMAND`) shall enforce `SlidingWindowRateLimiter`, run zero-AI greeting/vague/catalog/feedback shortcuts, route remaining questions through `GroundedQA`, and render HTML-escaped replies with disabled link previews. | Must | **Implemented** | Excess DMs receive a rate-limit notice; group chats are ignored by DM handler; Q&A replies filter unauthorized URLs and preserve disclaimers. | `tests/test_telegram_channel.py`, `tests/test_qa_catalog_regression.py` |
| **FR-029** | `TelegramChannel` shall apply `15.0s` connect/read/write timeouts, retry transient reply errors once (`_safe_reply`), register a sanitized 1-line `handle_error`, expose `get_me()` in `healthcheck()`, and stop updater/app/shutdown cleanly. | Should | **Implemented** | Timeouts and `RetryAfter` are retried safely without crashing handlers; error logs contain no tokens or raw bot URLs. | `tests/test_telegram_channel.py`, `tests/test_channels_base.py` |

### 4.7 Discord Commands & Channel (`FR-030`–`FR-032`)

| ID | Requirement | Priority | Status | Acceptance Criterion | Verifying Test(s) |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **FR-030** | `DiscordChannel.send_alert` shall deliver Rich Embeds (`<=5800` total chars) with persistent `ClaimNowView` button and `AllowedMentions.none()` to `DISCORD_CHANNEL_ID`, optionally falling back to `DISCORD_WEBHOOK_URL` (embed-only with `[Claim Now]` field), deriving display store labels cleanly and hiding redundant `Store == Platform`. | Must | **Implemented** | Bot delivery attaches `ClaimNowView` and `AllowedMentions.none()`; webhook fallback attaches `[Claim Now]` field; generic `pc`/`drm-free` titles show derived store without DB mutation while redundant `Store == Platform` is hidden. | `tests/test_discord_channel.py`, `tests/test_formatting.py` |
| **FR-031** | `DiscordChannel` shall expose 8 slash commands (`/ask`, `/latest [store]`, `/steam`, `/epicgames`, `/gog`, ephemeral `/help`, `/subscribe [store]`, `/unsubscribe`) synced to `DISCORD_GUILD_ID` or globally, match store filters across both legacy generic rows and new normalized rows, render all list replies identically as compact `" · "` Rich Embeds (`DISCORD_LIST_MAX_ITEMS=5`, `<=2` embeds, `<#DISCORD_CHANNEL_ID>` pointer, three-tier disclaimer parity), set `suppress_embeds=True` on plain link replies, and enforce `AllowedMentions.none()`. | Must | **Implemented** | `/steam`, `/latest steam`, and `/ask "free steam"` return identical Rich Embeds with `"Showing 5 of N..."` and 0 Gemini calls; `/latest indiegala` & `/ask "stove games"` match both old & new rows; `/help` is ephemeral; plain `/ask` link replies set `suppress_embeds=True`. | `tests/test_discord_channel.py`, `tests/test_discord_step8f.py`, `tests/test_formatting.py`, `tests/test_qa_catalog_regression.py` |
| **FR-032** | `DiscordChannel` shall use non-privileged `discord.Intents.default()` and report `disabled`, `ok` (bot or webhook), or `degraded` readiness in `healthcheck()` without exposing tokens or webhook URLs. | Must | **Implemented** | Privileged intents (`message_content`, `members`, `presences`) remain disabled; errors redact `DISCORD_BOT_TOKEN` and `DISCORD_WEBHOOK_URL`. | `tests/test_discord_channel.py` |

### 4.8 Broadcast Dispatcher (`FR-033`–`FR-037`)

| ID | Requirement | Priority | Status | Acceptance Criterion | Verifying Test(s) |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **FR-033** | `BroadcastDispatcher` and `ChannelManager` shall support pluggable `Channel` adapters and deliver each game sequentially across enabled channels with strict per-channel fault isolation. | Must | **Implemented** | One channel failing or raising an unexpected exception never prevents other channels from receiving the alert or crashing the sweep. | `tests/test_channels_base.py`, `tests/test_broadcast_dispatcher.py` |
| **FR-034** | `BroadcastDispatcher` shall enforce an in-process `asyncio.Lock` and persist per-`(game_id, channel_name)` `BroadcastLog` rows where `"sent"` is strictly terminal and immutable, guaranteeing zero duplicate broadcasts across restarts/re-runs. | Must | **Implemented** | Re-running `dispatch_pending` skips already-sent `(game_id, channel_name)` pairs (`skipped_sent`); `BroadcastLogRepository.record_outcome` never overwrites `"sent"`. | `tests/test_models.py`, `tests/test_subscribers.py`, `tests/test_broadcast_dispatcher.py` |
| **FR-035** | `BroadcastDispatcher` shall retry transient errors up to `BROADCAST_MAX_RETRIES=3` per sweep with bounded exponential backoff + jitter (`1s..30s`), honor `Retry-After` (deferring without incrementing `attempts` when `retry_after > 30s`), attempt `ChannelPermanentError` once per sweep, and mark rows `"abandoned"` at `BROADCAST_MAX_TOTAL_ATTEMPTS=5`. | Must | **Implemented** | Rate-limit deferrals emit `broadcast.deferred` without incrementing `attempts`; permanent errors make 1 attempt/sweep; reaching 5 total attempts transitions status to `"abandoned"`. | `tests/test_broadcast_dispatcher.py` |
| **FR-036** | Scheduled sweeps shall apply flood-guard controls (`BROADCAST_MAX_AGE_HOURS=48`, `BROADCAST_MAX_PER_SWEEP=5`, oldest-first ordering, `BROADCAST_SEND_DELAY_SECONDS=3.0` pacing) and skip games that expire mid-sweep (`skipped_expired`). | Must | **Implemented** | Games older than 48h or beyond the 5/sweep cap are not flooded on startup; games expiring before attempt return `skipped_expired`. | `tests/test_subscribers.py`, `tests/test_broadcast_dispatcher.py` |
| **FR-037** | `run_ingestion_job` shall automatically trigger `run_broadcast_job` when `inserted > 0`, and `broadcast_now(..., retry_abandoned=True)` shall re-queue `"abandoned"` rows for active, unexpired games with an audit log while preserving `"sent"` rows. | Must | **Implemented (Service) / Planned, Phase 4 (HTTP)** | Post-insert broadcast runs automatically; `reset_abandoned` clears `"abandoned"` rows to `"failed"` (`attempts=0`) and records `broadcast.retry_abandoned`. HTTP trigger endpoint is `Planned, Phase 4`. | `tests/test_broadcast_dispatcher.py`, `tests/test_scheduler_and_expiry.py` |

### 4.9 Subscriptions & Privacy (`FR-038`–`FR-039`)

| ID | Requirement | Priority | Status | Acceptance Criterion | Verifying Test(s) |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **FR-038** | `SubscriberRepository.subscribe` shall store only `(platform, chat_id)` and allow-listed preference keys (`stores`, `guild_id`, `channel_id`), stripping any PII keys, and `/subscribe` shall truthfully disclose that direct DM push alerts are not yet enabled. | Must | **Implemented** | Attempted PII keys (`email`, `phone`, `username`) are stripped; store slugs are canonicalized; `/subscribe` replies disclose channel-only delivery. | `tests/test_models.py`, `tests/test_subscribers.py`, `tests/test_telegram_channel.py`, `tests/test_discord_channel.py` |
| **FR-039** | `SubscriberRepository.unsubscribe` (invoked by Telegram/Discord `/unsubscribe`) shall immediately hard-delete the subscriber row from the database. | Must | **Implemented** | Following `/unsubscribe`, `SubscriberRepository.get()` returns `None` and the row is removed from `subscribers`. | `tests/test_models.py`, `tests/test_subscribers.py`, `tests/test_telegram_channel.py`, `tests/test_discord_channel.py` |

### 4.10 Admin Error Alerts (`FR-040`–`FR-041`)

| ID | Requirement | Priority | Status | Acceptance Criterion | Verifying Test(s) |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **FR-040** | `AdminAlertService` shall track consecutive failures per component, send a secret-redacted Telegram alert to `TELEGRAM_ADMIN_CHAT_ID` once `ADMIN_ALERT_FAILURE_THRESHOLD=3` is reached, suppress duplicates during `ADMIN_ALERT_COOLDOWN_SECONDS=900`, reset on `record_success()`, and record `admin.alert_sent`/`admin.alert_failed` audit logs. | Must | **Implemented** | Alerts fire on the 3rd consecutive failure, suppress repeats within 900s, reset after recovery, and no-op safely when Telegram or `TELEGRAM_ADMIN_CHAT_ID` is unset. | `tests/test_admin_alerts.py`, `tests/test_scheduler_and_expiry.py`, `tests/test_broadcast_dispatcher.py` |
| **FR-041** | The system may optionally send admin error alerts via email when ingestion or channels fail repeatedly. *(Only Telegram admin alerts are implemented; email alerts remain future work.)* | Could | **Not Implemented (Future Work)** | Configurable SMTP/email alert sender delivers thresholded failure notifications. *(Only Telegram admin alerts are implemented; no SMTP/email code or tests exist.)* | None (`Future Work`) |

### 4.11 Health & Admin API (`FR-042`–`FR-045`)

| ID | Requirement | Priority | Status | Acceptance Criterion | Verifying Test(s) |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **FR-042** | `GET /api/games` and `GET /api/games/{game_id}` shall return active (or all, via `active_only=false`) giveaways filtered by canonical store slug/alias with pagination and computed `ai_disclaimer`. | Must | **Implemented** | Unknown stores return empty results rather than falling back to `pc`; unknown IDs return `404`; `ai_disclaimer` matches `ai_is_fallback`. | `tests/test_games_api.py` |
| **FR-043** | `GET /health` and `GET /api/health` shall verify database readiness (`503` on failure) and report `ai_configured` plus safe `disabled`/`ok`/`degraded` channel labels without exposing secrets or raw error strings. | Must | **Implemented** | Degraded DB returns HTTP `503`; degraded channel returns `"degraded"` label while concealing raw exception messages and tokens. | `tests/test_health.py` |
| **FR-044** | The backend shall verify admin credentials with Argon2id (`pwdlib`), issue/verify HS256 JWT tokens (`PyJWT`), reject placeholder JWT secrets in production, and protect `GET /api/admin/channels/health` with `get_current_admin`. | Must | **Implemented** | Missing, tampered, or expired JWT tokens return HTTP `401`; valid JWT returns sanitized `ChannelHealth` snapshots. | `tests/test_security.py`, `tests/test_admin_channels_api.py` |
| **FR-045** | The backend shall expose REST endpoints for admin login (`POST /api/admin/login`), manual broadcast (`POST /api/admin/broadcast`), broadcast history, audit/error logs, and ingestion/dedup statistics. | Must | **Planned, Phase 4** | Admin login validates Argon2id hash and returns `TokenResponse`; protected routes require valid JWT and return `401` to unauthenticated callers. *(Only `AdminLoginRequest`/`TokenResponse` schemas and `broadcast_now` service exist today.)* | None (`Planned, Phase 4`) |

### 4.12 Web Portal (`FR-046`–`FR-049`, `Planned, Phase 4`)

| ID | Requirement | Priority | Status | Acceptance Criterion | Verifying Test(s) |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **FR-046** | The public Web Portal (`frontend/`) shall display active giveaways (`GameCard`), support storefront filtering (`StoreFilter`), provide an official `"Claim Now"` link, and render responsive loading, error, and empty states. | Must | **Planned, Phase 4** | Desktop and mobile viewports display active games from `GET /api/games` with working store filter and empty/error states. | None (`Planned, Phase 4`) |
| **FR-047** | Each `GameCard` shall display a live expiry countdown (`CountdownTimer`) when `end_date` is known, alongside the stored AI/template summary and truthful disclaimer. | Must | **Planned, Phase 4** | Countdown updates accurately in UTC/local browser time without layout overflow; disclaimer matches `ai_disclaimer`. | None (`Planned, Phase 4`) |
| **FR-048** | The Web Portal shall embed a `ChatWidget` connected to `POST /api/chat` for grounded Q&A, gracefully handling `429` rate-limit and refusal responses. | Must | **Planned, Phase 4** | Users can ask general or game-scoped questions and view answers with disclaimers. | None (`Planned, Phase 4`) |
| **FR-049** | The Web Portal footer shall prominently display a visible active hyperlink attribution back to `https://www.gamerpower.com`. | Must | **Planned, Phase 4** | Attribution link is visible and clickable across all public portal pages. | None (`Planned, Phase 4`) |

### 4.13 Admin Dashboard (`FR-050`–`FR-052`, `Planned, Phase 4`)

| ID | Requirement | Priority | Status | Acceptance Criterion | Verifying Test(s) |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **FR-050** | The Admin Login page shall authenticate operators against `POST /api/admin/login` and store/attach the Bearer JWT cleanly for protected dashboard requests. | Must | **Planned, Phase 4** | Invalid credentials show a safe error; valid login redirects to the Admin Dashboard. | None (`Planned, Phase 4`) |
| **FR-051** | The protected Admin Dashboard shall display channel/API readiness (`StatusPanel` from `/api/admin/channels/health`), broadcast history (`BroadcastLog`), audit/error logs, and ingestion/dedup stats. | Must | **Planned, Phase 4** | Unauthenticated navigation redirects to login; public routes never leak admin log payloads. | None (`Planned, Phase 4`) |
| **FR-052** | The Admin Dashboard shall provide a manual `"Broadcast Now"` button with an explicit confirmation prompt and display the returned `BroadcastSweepReport` summary. | Must | **Planned, Phase 4** | Clicking `"Broadcast Now"` requires confirmation, calls `POST /api/admin/broadcast`, and displays sent/failed/skipped counts. | None (`Planned, Phase 4`) |

### 4.14 Extended Channels (`FR-053`–`FR-054`, `Planned, Phase 6`)

| ID | Requirement | Priority | Status | Acceptance Criterion | Verifying Test(s) |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **FR-053** | An optional `MetaChannel` behind `ENABLE_META=false` shall publish alerts to a Facebook Page and Instagram Business account via the official Meta Graph API v21.0 using a System User/Page token. | Could | **Planned, Phase 6** | Implements `Channel` ABC behind `ENABLE_META`; isolated failures never impact Telegram/Discord. | None (`Planned, Phase 6`) |
| **FR-054** | An optional `WhatsAppChannel` behind `ENABLE_WHATSAPP=false` shall send pre-approved template alerts only to explicitly opted-in users and allow grounded AI Q&A strictly within the 24-hour user-initiated customer-service window. | Could | **Planned, Phase 6** | Uses official WhatsApp Business Cloud API only (never unofficial libraries or automated Channel posting). | None (`Planned, Phase 6`) |

---

## 5. Non-Functional Requirements

| ID | Category | Requirement & Measurable Target | Current Status & Evidence | Verifying Test(s) / Artifact |
| :--- | :--- | :--- | :--- | :--- |
| **NFR-001** | Performance (AI Latency) | Average live Gemini AI response latency shall be **`< 3.0 s`** (`< 3000 ms`), with client timeout **`8.0 s`** (`GEMINI_TIMEOUT_SECONDS`) and server `X-Server-Timeout` clamped `>= 10_000 ms`. Every AI call latency shall be persisted in `ai_call_logs`. | **Target `< 3.0 s` met in Phase 2 smoke test:** 2 live `gemini-3.5-flash-lite` calls measured `1144.3 ms` (summarize) and `937.2 ms` (Q&A) = **`1040.8 ms` (`1.04 s`) avg**. Full 30–50 item live benchmark is `Planned, Phase 5`. | `tests/test_ai_client.py`, `tests/test_models.py`, `docs/PHASE2_TEST_REPORT.md` |
| **NFR-002** | Performance (Fast Paths & Rate Limiting) | Deterministic commands (`/latest`, `/steam`, `/epicgames`, `/gog`), store/catalog intents, greetings, feedback replies, and pre-call guardrails shall make **`0` Gemini calls**. Public Q&A shall rate-limit callers (`CHAT_RATE_LIMIT_PER_MINUTE=10`). Discord slash commands shall defer within **`< 3.0 s`**. | **Implemented** across `GroundedQA`, `TelegramChannel`, `DiscordChannel`, and `/api/chat`. | `tests/test_chat_api.py`, `tests/test_telegram_channel.py`, `tests/test_discord_channel.py`, `tests/test_qa_catalog_regression.py` |
| **NFR-003** | Reliability (Fallback) | Deterministic template fallback shall achieve **`100%` availability** across missing `GEMINI_API_KEY`, timeouts, HTTP `429`/`5xx`/`4xx`, invalid JSON, schema errors, and guardrail violations; the system shall boot without `GEMINI_API_KEY`. | **Implemented & verified** across mocked tests and unmocked clean-venv missing-key + TCP-tarpit timeout tests (`docs/PHASE2_TEST_REPORT.md`). | `tests/test_ai_summarizer.py`, `tests/test_ai_qa.py`, `tests/test_config_and_logging.py` |
| **NFR-004** | Reliability (Fault Isolation & Shutdown) | Failures in one ingestion source, RSS feed, or messaging channel shall never abort sibling sources/channels. FastAPI `lifespan` shall shut down deterministically in order **`scheduler -> Telegram -> Discord -> DB`**. | **Implemented** in `IngestionPipeline`, `ChannelManager`, `BroadcastDispatcher`, and `app/main.py`. | `tests/test_ingestion_and_dedup.py`, `tests/test_channels_base.py`, `tests/test_broadcast_dispatcher.py`, `tests/test_scheduler_and_expiry.py` |
| **NFR-005** | Security (Secrets & Redaction) | Secrets shall reside strictly in `.env` (gitignored); `.env.example` shall contain placeholders only. `SecretRedactingFilter` and `sanitize_error_message()` shall mask secrets across app logs, third-party loggers (`httpx`, `httpcore`, `telegram`, `discord`, `aiohttp`), DB logs, and HTTP responses. | **Implemented**; zero real secrets found across full git history, `.env.example` (`58/58` parity), and working tree (`docs/PHASE3_TEST_REPORT.md`). | `tests/test_config_and_logging.py`, `tests/test_chat_api.py`, `tests/test_admin_channels_api.py`, `tests/test_broadcast_dispatcher.py`, `tests/test_reconciler.py` |
| **NFR-006** | Security (Auth, SQL, CORS, XSS/Escaping) | Admin auth shall use constant-time username check + Argon2id + HS256 JWT (`DEFAULT_JWT_PLACEHOLDER` blocked in `production`). All DB queries shall use parameterized SQLAlchemy 2.x ORM. Wildcard `*` CORS shall be rejected in `production`. All Telegram HTML and Discord Markdown/`@mentions`/`<#channel>` mentions shall be escaped, and `AllowedMentions.none()` enforced. | **Implemented** in `app/core/security.py`, `app/core/config.py`, `app/core/repositories.py`, `app/channels/formatting.py`, `app/channels/discord_channel.py`. | `tests/test_security.py`, `tests/test_config_and_logging.py`, `tests/test_formatting.py`, `tests/test_telegram_step8e.py`, `tests/test_discord_channel.py` |
| **NFR-007** | Privacy & Data Minimisation | `subscribers` shall store only `(platform, chat_id)` and allow-listed `stores`/`guild_id`/`channel_id` (no names, emails, or phone numbers). `/unsubscribe` shall immediately hard-delete the row. Gemini payloads shall contain zero PII or secrets. | **Implemented** in `SubscriberRepository` and `GroundedQA`/`GameSummarizer`. | `tests/test_models.py`, `tests/test_subscribers.py`, `tests/test_telegram_channel.py`, `tests/test_discord_channel.py` |
| **NFR-008** | Legal & ToS Compliance | **`0` forbidden scraping or unofficial WhatsApp libraries**; mandatory active GamerPower hyperlink where GamerPower data/RSS is shown; CheapShark links strictly via `cheapshark.com/redirect?dealID=...` with no custom affiliate links; **`0` auto-claim or piracy links**. | **Implemented** in ingestion adapters, `formatting.py`, `prompts.py`, and `guardrails.py`. | `tests/test_sources.py`, `tests/test_formatting.py`, `tests/test_ai_guardrails.py` |
| **NFR-009** | Usability | Target **`SUS >= 75`** and **`>= 80%` user preference** for AI-enhanced alerts over raw links (`docs/USABILITY.md`, `Planned, Phase 5`). Backend UX already provides readable unpadded UTC dates (`January 9, 2027`), display-derived store labels without duplicate `Store == Platform` clutter, Telegram `setMyCommands`, store-specific empty messages, Discord Rich Embed lists (`suppress_embeds=True`, compact `·` layout, `<#DISCORD_CHANNEL_ID>` pointer), and clean `/help` menus. | **Partial:** Backend bot UX implemented; Web UI (`Planned, Phase 4`) and SUS evaluation study (`Planned, Phase 5`) pending. | `tests/test_telegram_step8e.py`, `tests/test_discord_step8f.py`, `tests/test_telegram_channel.py`, `tests/test_discord_channel.py`, `tests/test_formatting.py` *(SUS study: `Planned, Phase 5`)* |
| **NFR-010** | Maintainability | Modular package separation, PEP 8 compliance (`ruff==0.17.6` 0 errors on Phase 3 modules/tests/scripts), type hints, docstrings, deterministic dependency pinning (`requirements.txt` + `requirements.lock` + `requirements-dev.txt`), and date-independent regression coverage (`372` tests across `33` test files, `89.6%` `app/` coverage). | **Implemented** on backend (verified at current date, `2026-12-23`, and `2027-01-15`); frontend ESLint/Prettier checks are `Planned, Phase 4`. | `backend/requirements.lock`, `backend/requirements-dev.txt`, [`docs/PHASE3_TEST_REPORT.md`](PHASE3_TEST_REPORT.md) |
| **NFR-011** | Portability | Clean-machine setup documented for Windows PowerShell on Python `3.13` (verified `3.13.17`). Database models and `UTCDateTime` / SHA-256 `claim_url_hash` (`String(64)`) support SQLite (default) and MySQL via `DATABASE_URL` (`MySQL` untested). | **Partial (`SQLite` tested only):** Verified in fresh Python `3.13.17` venv on Windows with SQLite; MySQL-ready via `DATABASE_URL` (`PyMySQL` not installed or tested). | `README.md`, `tests/test_scheduler_and_expiry.py`, `tests/test_models.py`, [`docs/PHASE3_TEST_REPORT.md`](PHASE3_TEST_REPORT.md) |
| **NFR-012** | Observability & Auditability | UTC-timestamped structured logs (`%(asctime)sZ`), persistent `ai_call_logs`, `broadcast_logs`, and `audit_logs` tables, public `/health`, admin `/api/admin/channels/health`, and read-only `scripts/db_inspect.py`. | **Implemented** across `app/core/logging.py`, `app/models/`, `app/api/`, and `scripts/db_inspect.py`. | `tests/test_models.py`, `tests/test_health.py`, `tests/test_admin_channels_api.py`, `tests/test_admin_alerts.py` |
| **NFR-013** | AI Quality & Safety Targets | Evaluation targets: **`>= 90%` factual accuracy**, **`0` fabricated claim links**, **`>= 95%` free-now accuracy** (`0` stale offers vs official store pages), **`100%` fallback success**, high injection resistance. | **Offline benchmark verified:** `scripts/eval_ai.py` offline pass `35/35` (`1.0` in `docs/PHASE2_TEST_REPORT.md`), expanded to `45` cases (`test_eval_script.py` passes); stale-offer remediation (`Step 8h`) brought live active staleness to `0/23`. Live 30–50 game manual store-page evaluation is `Planned, Phase 5`. | `scripts/eval_ai.py`, `tests/test_eval_script.py`, `tests/test_qa_catalog_regression.py`, `tests/test_stale_offer_e2e.py` |

---

## 6. Out of Scope

Per `AGENTS.md` and `docs/AGENT_RULES.md`, the following are explicitly excluded from FreePlay:
1. **Unofficial WhatsApp Emulators:** `@whiskeysockets/baileys`, `whatsapp-web.js`, or any reverse-engineered WhatsApp Web/mobile protocol library.
2. **Web Scraping & HTML Parsing of Storefronts/Deal Sites:** `BeautifulSoup`, `Selenium`, `Playwright`, `Puppeteer`, `Cheerio`, `Scrapy`, Reddit scraping, or unofficial Epic/Steam endpoint scraping. *(Note: stdlib `HTMLParser` in `normalizer.py` is used solely to strip HTML markup from permitted RSS feed `<description>` fields.)*
3. **Automated WhatsApp Channel Posting:** Unsupported by the official WhatsApp Business Cloud API.
4. **TikTok Integration:** Deferred permanently to Future Work beyond this project scope.
5. **Auto-Claiming, Purchasing, or Piracy:** Never auto-claims or purchases games on a user's behalf; never distributes or references pirated, cracked, or grey-market keys/sites.
6. **Individual Subscriber DM Push Fan-Out (Core MVP):** `/subscribe` stores privacy-safe channel/store preferences (`stores`), while outbound alerts in Phase 3 target public Telegram and Discord channels only (disclosed honestly in `/subscribe` replies).
7. **Multi-Worker / Distributed Clustering:** FreePlay's in-memory RPM limiter, `429` cooldown, rate limiter, alert counters, and Telegram polling target single-process Uvicorn deployment.

---

## 7. Requirements Traceability Matrix

| ID | Priority | Status | Implementing Module(s) / Symbol(s) | Verifying Test File(s) | Notes / Gaps |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **FR-001** | Must | Implemented | `app/ingestion/base.py` (`Source`), `pipeline.py` (`build_default_sources`) | `tests/test_sources.py` | — |
| **FR-002** | Must | Implemented | `app/ingestion/gamerpower.py` (`GamerPowerSource`) | `tests/test_sources.py` | — |
| **FR-003** | Must | Implemented | `app/ingestion/cheapshark.py` (`CheapSharkSource`) | `tests/test_sources.py` | — |
| **FR-004** | Must | Implemented | `app/ingestion/rss.py` (`RSSSource`), `normalizer.py` (`strip_html_tags`) | `tests/test_sources.py`, `tests/test_normalizer.py` | — |
| **FR-005** | Must | **Partial** | `app/ingestion/pipeline.py`, `base.py` (`open_http_client`), `scheduler/jobs.py` | `tests/test_ingestion_and_dedup.py`, `tests/test_scheduler_and_expiry.py`, `tests/test_sources.py` | Timeout + isolation implemented; no in-request retry loop or per-source HTTP rate-limiter |
| **FR-006** | Must | Implemented | `app/scheduler/jobs.py` (`run_expiry_job`), `core/repositories.py` (`expire_ended_games`) | `tests/test_scheduler_and_expiry.py`, `tests/test_games_api.py` | — |
| **FR-007** | Must | Implemented | `app/ingestion/normalizer.py` (`normalize_raw_item`, `normalize_title`, `normalize_store`, `extract_gamerpower_slug`, `normalize_url`) | `tests/test_normalizer.py` | — |
| **FR-008** | Must | Implemented | `app/ingestion/dedup.py` (`deduplicate_batch`, `stores_are_compatible`), `core/repositories.py` (`find_by_dedup_keys`, `upsert_game`), `scripts/dedup_existing.py` | `tests/test_ingestion_and_dedup.py`, `tests/test_dedup_existing_script.py`, `tests/test_models.py` | — |
| **FR-009** | Must | Implemented | `app/core/repositories.py` (`_merge_existing_game`, `is_merged_duplicate`), `ingestion/pipeline.py` | `tests/test_ingestion_and_dedup.py`, `tests/test_dedup_existing_script.py` | — |
| **FR-010** | Should | Implemented | `app/ingestion/normalizer.py`, `core/repositories.py` | `tests/test_ingestion_and_dedup.py`, `tests/test_normalizer.py` | — |
| **FR-010a** | Must | Implemented | `app/ingestion/reconciler.py`, `app/core/visibility.py`, `app/ingestion/pipeline.py`, `app/core/repositories.py`, `app/broadcast/dispatcher.py`, `scripts/expire_stale.py` | `tests/test_reconciler.py`, `tests/test_visibility.py`, `tests/test_expire_stale_script.py`, `tests/test_stale_offer_e2e.py` | Zero DDL (`reconcile.*` in `audit_logs`) |
| **FR-010b** | Must | Implemented | `app/core/ranking.py`, `app/core/config.py`, `app/core/visibility.py`, `app/core/repositories.py`, `app/ingestion/normalizer.py`, `app/api/games.py`, `app/schemas/game.py`, `app/ai/catalog_intent.py`, `app/channels/formatting.py`, `scripts/cleanup_non_games.py`, `scripts/explain_ranking.py` | `tests/test_ranking.py`, `tests/test_step8i_v3.py`, `tests/test_explain_ranking_script.py`, `tests/test_cleanup_non_games_script.py`, `tests/test_normalizer.py`, `tests/test_reconciler.py` | Zero DDL; alerts untouched except `non_game` exclusion |
| **FR-011** | Must | Implemented | `app/ai/client.py`, `schemas.py` (`GameSummaryOutput`), `prompts.py`, `summarizer.py` (`has_ungrounded_summary_date`), `scripts/resummarize.py` | `tests/test_ai_client.py`, `tests/test_ai_parsing.py`, `tests/test_ai_summarizer.py`, `tests/test_resummarize_script.py`, `tests/test_formatting.py` | — |
| **FR-012** | Must | Implemented | `app/ai/summarizer.py` (`GameSummarizer.summarize`) | `tests/test_ai_summarizer.py` | — |
| **FR-013** | Must | Implemented | `app/ai/fallback.py` (`build_fallback_summary`), `client.py`, `summarizer.py` | `tests/test_ai_summarizer.py`, `tests/test_config_and_logging.py` | — |
| **FR-014** | Should | Implemented | `app/ai/summarizer.py` (`summarize`, `enrich_pending`, `enrich_game_ids`) | `tests/test_ai_summarizer.py`, `tests/test_broadcast_dispatcher.py`, `tests/test_scheduler_and_expiry.py` | — |
| **FR-015** | Should | Implemented | `app/ai/client.py` (`GeminiRpmLimiter`, `_activate_cooldown`), `core/config.py` | `tests/test_ai_client.py` | Single-worker assumption |
| **FR-016** | Must | Implemented | `app/ai/qa.py` (`GroundedQA`), `prompts.py`, `fallback.py` (`NOT_IN_METADATA_TEMPLATE`) | `tests/test_ai_qa.py`, `tests/test_chat_api.py` | — |
| **FR-017** | Should | Implemented | `app/ai/qa.py` (`_select_relevant_games`, `_has_mismatched_count`), `prompts.py` (`build_compact_game_index`), `core/repositories.py` | `tests/test_ai_qa.py`, `tests/test_qa_catalog_regression.py` | — |
| **FR-018** | Should | Implemented | `app/ai/catalog_intent.py`, `guardrails.py` (`match_feedback_phrase`), `channels/formatting.py` | `tests/test_ai_qa.py`, `tests/test_formatting.py`, `tests/test_telegram_channel.py`, `tests/test_discord_channel.py`, `tests/test_qa_catalog_regression.py` | — |
| **FR-019** | Must | Implemented | `app/ai/fallback.py` (`build_fallback_answer`, `_answer_single_game`, `_answer_catalog`) | `tests/test_ai_qa.py`, `tests/test_chat_api.py` | — |
| **FR-020** | Must | Implemented | `app/api/chat.py`, `schemas/chat.py`, `core/rate_limit.py` | `tests/test_chat_api.py` | — |
| **FR-021** | Must | Implemented | `app/ai/guardrails.py` (`detect_prompt_injection`, `sanitize_untrusted_text`), `qa.py`, `summarizer.py` | `tests/test_ai_guardrails.py`, `tests/test_ai_qa.py`, `tests/test_ai_summarizer.py` | — |
| **FR-022** | Must | Implemented | `app/ai/guardrails.py` (`classify_off_topic`, `has_store_or_platform_term`), `qa.py` | `tests/test_ai_guardrails.py`, `tests/test_ai_qa.py`, `tests/test_qa_catalog_regression.py` | — |
| **FR-023** | Must | Implemented | `app/ai/guardrails.py` (`filter_urls`, `contains_disallowed_url`), `channels/formatting.py` | `tests/test_ai_guardrails.py`, `tests/test_ai_qa.py`, `tests/test_ai_summarizer.py`, `tests/test_formatting.py`, `tests/test_telegram_step8e.py`, `tests/test_discord_channel.py` | — |
| **FR-024** | Must | Implemented | `app/ai/disclaimer.py`, `qa.py`, `summarizer.py`, `channels/formatting.py` | `tests/test_ai_guardrails.py`, `tests/test_ai_qa.py`, `tests/test_ai_summarizer.py`, `tests/test_formatting.py` | — |
| **FR-025** | Must | Implemented | `app/channels/telegram_channel.py` (`send_alert`), `channels/formatting.py` (`format_telegram_alert`), `ai/fallback.py` (`resolve_display_store_name`, `format_end_date`) | `tests/test_telegram_channel.py`, `tests/test_formatting.py` | — |
| **FR-026** | Must | Implemented | `app/channels/telegram_channel.py` (`TELEGRAM_BOT_COMMANDS`, `_register_bot_commands`, handlers) | `tests/test_telegram_channel.py`, `tests/test_telegram_step8e.py` | — |
| **FR-027** | Should | Implemented | `app/channels/formatting.py` (`format_telegram_game_list_parts`, `build_telegram_channel_footer`), `telegram_channel.py` | `tests/test_formatting.py`, `tests/test_telegram_channel.py`, `tests/test_telegram_step8e.py` | — |
| **FR-028** | Must | Implemented | `app/channels/telegram_channel.py` (`handle_dm_question`), `core/rate_limit.py` | `tests/test_telegram_channel.py`, `tests/test_qa_catalog_regression.py` | — |
| **FR-029** | Should | Implemented | `app/channels/telegram_channel.py` (`_build_application`, `_safe_reply`, `handle_error`, `healthcheck`, `stop`) | `tests/test_telegram_channel.py`, `tests/test_channels_base.py` | — |
| **FR-030** | Must | Implemented | `app/channels/discord_channel.py` (`send_alert`, `ClaimNowView`), `channels/formatting.py` (`format_discord_embed`), `ai/fallback.py` (`resolve_display_store_name`) | `tests/test_discord_channel.py`, `tests/test_formatting.py` | — |
| **FR-031** | Must | Implemented | `app/channels/discord_channel.py` (`_FreePlayDiscordClient`, 8 handlers), `channels/formatting.py`, `core/repositories.py` (`list_games`) | `tests/test_discord_channel.py`, `tests/test_discord_step8f.py`, `tests/test_formatting.py`, `tests/test_qa_catalog_regression.py` | — |
| **FR-032** | Must | Implemented | `app/channels/discord_channel.py` (`healthcheck`), `core/logging.py` | `tests/test_discord_channel.py` | — |
| **FR-033** | Must | Implemented | `app/channels/base.py` (`Channel`), `channels/manager.py`, `broadcast/dispatcher.py` | `tests/test_channels_base.py`, `tests/test_broadcast_dispatcher.py` | — |
| **FR-034** | Must | Implemented | `app/models/broadcast_log.py`, `core/repositories.py` (`BroadcastLogRepository`), `broadcast/dispatcher.py` | `tests/test_models.py`, `tests/test_subscribers.py`, `tests/test_broadcast_dispatcher.py` | — |
| **FR-035** | Must | Implemented | `app/broadcast/dispatcher.py` (`_deliver_game_to_channel`, `_compute_backoff_delay`), `core/config.py` | `tests/test_broadcast_dispatcher.py` | — |
| **FR-036** | Must | Implemented | `app/core/repositories.py` (`list_pending_games_for_channels`), `broadcast/dispatcher.py` | `tests/test_subscribers.py`, `tests/test_broadcast_dispatcher.py` | — |
| **FR-037** | Must | Implemented (Service) | `app/broadcast/service.py` (`broadcast_now`), `core/repositories.py` (`reset_abandoned`), `scheduler/jobs.py` | `tests/test_broadcast_dispatcher.py`, `tests/test_scheduler_and_expiry.py` | HTTP route is `Planned, Phase 4` |
| **FR-038** | Must | Implemented | `app/models/subscriber.py`, `core/repositories.py` (`SubscriberRepository.subscribe`), `telegram_channel.py`, `discord_channel.py` | `tests/test_models.py`, `tests/test_subscribers.py`, `tests/test_telegram_channel.py`, `tests/test_discord_channel.py` | DM push alerts deferred |
| **FR-039** | Must | Implemented | `app/core/repositories.py` (`SubscriberRepository.unsubscribe`), `telegram_channel.py`, `discord_channel.py` | `tests/test_models.py`, `tests/test_subscribers.py`, `tests/test_telegram_channel.py`, `tests/test_discord_channel.py` | — |
| **FR-040** | Must | Implemented | `app/broadcast/admin_alerts.py` (`AdminAlertService`), `telegram_channel.py` (`send_admin_text`), `scheduler/jobs.py`, `broadcast/dispatcher.py` | `tests/test_admin_alerts.py`, `tests/test_scheduler_and_expiry.py`, `tests/test_broadcast_dispatcher.py` | — |
| **FR-041** | Could | **Not Implemented (Future Work)** | — | — | Telegram admin alerts implemented (`FR-040`); email alerts deferred to future work |
| **FR-042** | Must | Implemented | `app/api/games.py`, `schemas/game.py`, `core/repositories.py` | `tests/test_games_api.py` | — |
| **FR-043** | Must | Implemented | `app/api/health.py`, `schemas/health.py`, `channels/manager.py` | `tests/test_health.py` | — |
| **FR-044** | Must | Implemented | `app/core/security.py`, `api/admin.py`, `schemas/health.py` | `tests/test_security.py`, `tests/test_admin_channels_api.py` | — |
| **FR-045** | Must | **Planned, Phase 4** | Partial scaffolding only: `app/schemas/auth.py`, `app/broadcast/service.py` | — | HTTP routes not built yet |
| **FR-046** | Must | **Planned, Phase 4** | — (`frontend/` has `.gitkeep` only) | — | Web Portal directory UI |
| **FR-047** | Must | **Planned, Phase 4** | — (`frontend/` has `.gitkeep` only) | — | `CountdownTimer` & AI card |
| **FR-048** | Must | **Planned, Phase 4** | — (`frontend/` has `.gitkeep` only) | — | `ChatWidget` UI |
| **FR-049** | Must | **Planned, Phase 4** | — (`frontend/` has `.gitkeep` only) | — | Web Portal GamerPower footer |
| **FR-050** | Must | **Planned, Phase 4** | — (`frontend/` has `.gitkeep` only) | — | Admin Login UI |
| **FR-051** | Must | **Planned, Phase 4** | — (`frontend/` has `.gitkeep` only) | — | Admin Dashboard UI |
| **FR-052** | Must | **Planned, Phase 4** | — (`frontend/` has `.gitkeep` only) | — | Manual `"Broadcast Now"` UI |
| **FR-053** | Could | **Planned, Phase 6** | Config flags only: `core/config.py` (`enable_meta=False`) | — | Meta Graph API v21.0 deferred |
| **FR-054** | Could | **Planned, Phase 6** | Config flags only: `core/config.py` (`enable_whatsapp=False`) | — | WhatsApp Cloud API deferred |
| **NFR-001** | Must | Implemented (Live full eval `Planned, Phase 5`) | `app/ai/client.py`, `ai/telemetry.py`, `models/ai_call_log.py` | `tests/test_ai_client.py`, `tests/test_models.py` | Phase 2 live smoke avg `1040.8 ms` (`1.04 s`) |
| **NFR-002** | Must | Implemented | `app/ai/qa.py`, `catalog_intent.py`, `core/rate_limit.py`, `discord_channel.py` | `tests/test_chat_api.py`, `tests/test_telegram_channel.py`, `tests/test_discord_channel.py`, `tests/test_qa_catalog_regression.py` | — |
| **NFR-003** | Must | Implemented | `app/ai/fallback.py`, `ai/client.py`, `ai/qa.py`, `ai/summarizer.py` | `tests/test_ai_summarizer.py`, `tests/test_ai_qa.py`, `tests/test_config_and_logging.py` | Unmocked timeout/missing-key verified in `docs/PHASE2_TEST_REPORT.md` |
| **NFR-004** | Must | Implemented | `app/main.py` (`lifespan`), `channels/manager.py`, `ingestion/pipeline.py`, `broadcast/dispatcher.py` | `tests/test_scheduler_and_expiry.py`, `tests/test_channels_base.py`, `tests/test_ingestion_and_dedup.py`, `tests/test_broadcast_dispatcher.py` | — |
| **NFR-005** | Must | Implemented | `app/core/logging.py` (`SecretRedactingFilter`, `sanitize_error_message`), `.gitignore`, `backend/.env.example` | `tests/test_config_and_logging.py`, `tests/test_chat_api.py`, `tests/test_admin_channels_api.py`, `tests/test_broadcast_dispatcher.py`, `tests/test_reconciler.py` | Full git-history scan clean; `62/62` `.env.example` parity (`PHASE3_TEST_REPORT.md`) |
| **NFR-006** | Must | Implemented | `app/core/security.py`, `core/config.py`, `core/repositories.py`, `channels/formatting.py`, `discord_channel.py` | `tests/test_security.py`, `tests/test_config_and_logging.py`, `tests/test_formatting.py`, `tests/test_telegram_step8e.py`, `tests/test_discord_channel.py` | — |
| **NFR-007** | Must | Implemented | `app/core/repositories.py` (`SubscriberRepository`), `models/subscriber.py`, `ai/prompts.py` | `tests/test_models.py`, `tests/test_subscribers.py`, `tests/test_telegram_channel.py`, `tests/test_discord_channel.py` | — |
| **NFR-008** | Must | Implemented | `app/ingestion/*`, `channels/formatting.py`, `ai/guardrails.py`, `ai/prompts.py` | `tests/test_sources.py`, `tests/test_formatting.py`, `tests/test_ai_guardrails.py` | — |
| **NFR-009** | Must | **Partial** | `app/channels/{telegram,discord}_channel.py`, `channels/formatting.py`, `ai/{fallback,prompts,catalog_intent}.py` | `tests/test_telegram_step8e.py`, `tests/test_discord_step8f.py`, `tests/test_telegram_channel.py`, `tests/test_discord_channel.py`, `tests/test_formatting.py` | Web UI (`Phase 4`) & SUS study (`Phase 5`) pending |
| **NFR-010** | Must | Implemented (Frontend `Planned, Phase 4`) | `backend/requirements.txt`, `requirements.lock`, `requirements-dev.txt`, `backend/app/` | All 37 test files (`387` tests) + `ruff` + `FREEPLAY_FREEZE_UTC` | Clean `89.8%` `app/` coverage; passes frozen `2026-12-23` & `2027-01-15`; frontend lint `Planned, Phase 4` |
| **NFR-011** | Must | **Partial** | `app/core/db.py` (`UTCDateTime`, `PRAGMA foreign_keys`), `models/game.py` (`claim_url_hash`), `README.md` | `tests/test_models.py`, `tests/test_scheduler_and_expiry.py` | SQLite is the tested DB; MySQL-ready via `DATABASE_URL` but untested (`PyMySQL` not installed) |
| **NFR-012** | Must | Implemented | `app/core/logging.py`, `models/{ai_call_log,broadcast_log,audit_log}.py`, `api/{health,admin}.py`, `scripts/db_inspect.py` | `tests/test_models.py`, `tests/test_health.py`, `tests/test_admin_channels_api.py`, `tests/test_admin_alerts.py` | — |
| **NFR-013** | Must | Implemented (Live manual eval `Planned, Phase 5`) | `scripts/eval_ai.py`, `app/ai/*`, `app/core/visibility.py`, `app/ingestion/reconciler.py` | `tests/test_eval_script.py`, `tests/test_qa_catalog_regression.py`, `tests/test_stale_offer_e2e.py`, `tests/test_step8i_v3.py` | Offline 55-case check passes; `free-now accuracy` target added; manual 30–50 live verification `Planned, Phase 5` |

---

## 8. Appendices

### Appendix A: AI Evaluation Plan
- **Success Targets (`docs/AGENT_RULES.md`):**
  - Factual accuracy against official store pages: **`>= 90%`**
  - **Free-now accuracy** against live official store pages: **`>= 95%`** (target **`0`** stale/expired offers listed or recommended as free)
  - Fabricated claim links: **`0`**
  - Average live AI latency: **`< 3.0 s`** (`< 3000 ms`)
  - Deterministic fallback success rate: **`100%`**
  - Usability (`docs/USABILITY.md`, `Planned, Phase 5`): **`SUS >= 75`** and **`>= 80%`** preference for AI-enhanced alerts over raw links.
- **Automated Benchmark Harness (`scripts/eval_ai.py`):**
  - **Current Case Suite (`55` total cases):** `9` `grounded`, `5` `not_in_metadata`, `5` `off_topic`, `8` `injection_user`, `2` `injection_description`, `3` `false_positive`, `9` `catalog_regression` (Step 8d-5), `1` `feedback_regression`, `10` `ranking_category` (Step 8i v3), and `3` `summary` cases (`G1`, `G2`, `G3`).
  - **Modes & Throttling:** Offline mode (`fallback-template`, no network) and `--live --throttle-seconds 4.5` (protects the 15 RPM free-tier limit on `gemini-3.5-flash-lite`).
  - **Outputs:** Markdown summary report (`docs/ai_eval_report.md` by default), optional JSON (`--json`), and 12-column CSV (`--csv`, default `docs/ai_eval_results.csv`) whose last 6 columns (`verified_store_url`, `factual_accuracy_pass`, `hallucination_detected`, `fabricated_claim_link`, `spoiler_free`, `reviewer_notes`) are left blank for manual store-page verification.
- **Recorded Phase 2 Evidence (`docs/PHASE2_TEST_REPORT.md`):**
  - Offline benchmark run (`35` cases at Phase 2): `overall_pass_rate = 1.0`, `injection_block_rate = 1.0`, `false_positive_rate = 0.0`, `not_in_metadata_accuracy = 1.0`, `latency_p50_ms = 0.14`, `latency_p95_ms = 1.83`.
  - Live 3-call smoke test (`gemini-3.5-flash-lite`): `1144.3 ms` (summarize) and `937.2 ms` (Q&A), avg **`1040.8 ms` (`1.04 s`)**, `0` disallowed URLs, required disclaimers present, off-topic blocked in `0.1 ms`.
- **Planned Phase 5 Evaluation Protocol (`Planned, Phase 5`):** Supply 30–50 real ingested/verified giveaways, execute `eval_ai.py --live --throttle-seconds 4.5`, manually verify every row in the exported CSV against official store pages, conduct the SUS + 5-point raw-vs-AI comparison study in `docs/USABILITY.md`, and compile results in `docs/AI_EVALUATION.md` and `docs/TEST_REPORT.md`.

### Appendix B: Legal, Licensing, and Ethical Considerations
1. **Official API Terms of Service Compliance:**
   - **GamerPower API & RSS:** Free for personal/commercial use with attribution. FreePlay embeds an active hyperlink (`<a href="https://www.gamerpower.com">GamerPower</a>` on Telegram, `[GamerPower](https://www.gamerpower.com)` on Discord) whenever `game.source == "gamerpower"` or `game.source == "rss"` from a `gamerpower.com` host (`is_gamerpower_attributed`).
   - **CheapShark API:** Free on the strict condition that outbound deal links route through CheapShark without custom affiliate links. `CheapSharkSource` sets `claim_url` exclusively to `https://www.cheapshark.com/redirect?dealID=...`.
   - **Telegram & Discord Bot APIs:** Accessed exclusively via official libraries (`python-telegram-bot`, `discord.py`), respecting `RetryAfter` / HTTP `429` rate limits and disabling `@everyone`/`@here` mass mentions (`AllowedMentions.none()`).
   - **Meta & WhatsApp (`Planned, Phase 6`):** Deferred behind feature flags (`ENABLE_META=false`, `ENABLE_WHATSAPP=false`) and restricted to official Meta Graph API v21.0 and WhatsApp Business Cloud API (opt-in templates + 24-hour user-initiated Q&A window only).
2. **Anti-Piracy & User Autonomy:** FreePlay strictly aggregates legitimate free-to-keep giveaways and never performs automated account claiming/purchasing or links to cracked/grey-market key sites.
3. **AI Transparency & Truthfulness:** Three-tier disclaimers (`AI_DISCLAIMER`, `TEMPLATE_DISCLAIMER`, `REFUSAL_DISCLAIMER`) prevent store-data fallback cards or guardrail refusals from misleading users into believing live AI produced them; non-spoiler summary instructions protect player experience; absent metadata triggers an explicit store-verification message rather than guessing.
4. **Privacy & Free-Tier Data Ethics:** No personal names, emails, or phone numbers are stored for messaging subscribers (`SubscriberRepository.sanitize_preferences` strips PII keys), `/unsubscribe` performs immediate hard deletion, and payloads sent to Google AI Studio's free tier contain only public game metadata and user gaming questions (never chat IDs, user IDs, or secrets).
