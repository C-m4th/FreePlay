# FreePlay: Progress Log

> Updated by the agent at the end of every phase. Treat this file as the project's memory.

## Current status
- Current phase: Phase 3 — Telegram + Discord + Dispatcher (**Step 8c items 1–3/5 complete; continuing items 4–5 before live re-test**)
- Last completed gate: Phase 2 verified (`phase-2-done`, 227/227 offline tests passing, live `gemini-3.5-flash-lite` smoke test passed)
- Last git tag: `phase-2-done`

## Phase log

### Phase 0-M: Migration
- **Status:** Not started
- **Completed:**
- **Tests / evidence:**
- **Key decisions (and why):**
- **Known issues / TODOs:**
- **Prerequisites for next phase:**
- **Defence notes:**
- **Commit / tag:**

### Phase 1: Ingestion + Database
(same fields as above)

### Phase 2: AI Layer
- **Status:** Verified — **PASSES** (D1–D6 + live `400` deadline bug fixed + free-tier RPM/cooldown/DB-reuse implemented; **227/227** tests pass; live smoke test succeeded)
- **Completed:** Gemini client (typed errors, sanitized 200-char redacted error details, `10s` `HttpOptions` server deadline clamp + `8s` client `asyncio.wait_for`, per-process `GEMINI_MAX_RPM` limiter with `GEMINI_SUMMARY_RESERVED_RPM` reserve, `429` `60s`/`600s` cooldown circuit-breaker), strict-JSON summarizer (1-retry on invalid JSON/schema, `platform` & `expiry` fields, 2–3 line non-spoiler prompt, DB-backed summary reuse & cooldown-aware fallback retry), grounded Q&A, guardrails (injection, off-topic, strict `claim_url`-only URL allow-list), required disclaimers, deterministic fallback, AI call logging, `POST /api/chat` (rate-limited), `scripts/eval_ai.py` (`--csv` export + `--throttle-seconds`), `backend/requirements.lock`, `.env.example` (`gemini-3.5-flash-lite` default), and `README.md` free-tier/privacy documentation. Full report in `docs/PHASE2_TEST_REPORT.md`.
- **Tests / evidence:**
  - Fresh Python 3.13.17 venv (`requirements.txt` with `opentelemetry-api==1.45.3`): `pip check` clean, `208/208` passed (`97.3%` coverage on `backend/app/ai/`).
  - Final full offline suite after all fixes and free-tier resilience features: **227/227 pytest tests pass** (0 failed, 0 skipped) in `22.58s`; `ruff check` **0 errors** on all changed AI/config files.
  - Unmocked fallback verified in fresh venv for missing `GEMINI_API_KEY` and TCP-tarpit timeout (`timeout: TimeoutError`).
  - `scripts/eval_ai.py --csv` offline pass **35/35 (`1.0`)**, writes 12-column CSV (last 6 blank for manual store-page verification) and supports `--throttle-seconds`.
  - Live Gemini smoke test (`backend/.env`, `GEMINI_MODEL=gemini-3.5-flash-lite`, `ai_call_logs` rows `7–9`):
    - Call 1 summarization (`game_id=2`): `1144.3 ms`, `used_fallback=False`, valid `GameSummaryOutput`, required disclaimer present, `0` disallowed URLs.
    - Call 2 grounded Q&A: `937.2 ms`, `used_fallback=False`, valid `QAAnswerOutput` / `ChatResponse`, required disclaimer present, `0` disallowed URLs.
    - Call 3 off-topic Q&A: `0.1 ms`, `status='off_topic'`, `model_name='guardrail'`, `blocked:off_topic`, required disclaimer present.
    - Average live Gemini latency: **`1040.8 ms` (`1.04 s`)** vs `< 3.0 s` target.
- **Key decisions (and why):** guardrails run before any model call; model output re-validated (schema, grounding, strict `claim_url`-only filter); fallback reasons logged server-side only (sanitized, secret-redacted, max 200 chars); untrusted descriptions sanitized before prompting; `HttpOptions.timeout` clamped to `>= 10_000 ms` (`X-Server-Timeout` minimum) while `asyncio.wait_for` enforces `GEMINI_TIMEOUT_SECONDS`; `GEMINI_MAX_RPM` limiter + `429` cooldown are per-process assuming single Uvicorn worker; DB-backed summary reuse avoids in-memory cache drift; `gemini-3.5-flash-lite` chosen as default for 15 RPM / 500 RPD free-tier quota; `opentelemetry-api==1.45.3` pinned + `requirements.lock` added.
- **Known issues / TODOs:**
  - Wire `GameSummarizer.enrich_pending()` into the scheduler in Phase 3.
- **Prerequisites for Phase 3:** Wire `GameSummarizer.enrich_pending()` into the scheduler.
- **Commits:**
  - `1520aae` `fix(deps): pin opentelemetry-api==1.45.3 and add requirements.lock` (D5)
  - `3ebd089` `fix(ai): restrict URL allow-list to stored claim_url` (D2)
  - `3ec4550` `fix(ai): align AI disclaimer wording to specification` (D3)
  - `dd7f797` `fix(ai): add single JSON retry, platform/expiry fields, and non-spoiler prompt` (D1)
  - `c7829fc` `fix(ai): align absent-metadata message to specification` (D6)
  - `a7549ed` `feat(eval): add CSV export with manual verification columns to eval_ai.py` (D4)
  - `8983063` `test(ai): add missing guardrail, fallback, logging, and Unicode/Sinhala tests`
  - `38cf1f7` `fix(ai): log sanitized truncated API error details without leaking secrets`
  - `00cf0df` `fix(ai): clamp Gemini HttpOptions timeout to 10s minimum server deadline`
  - `fd6e881` `feat(eval): add --throttle-seconds option to scripts/eval_ai.py`
  - `7c6febf` `feat(ai): add per-process GEMINI_MAX_RPM limiter with summary reserve`
  - `ab24709` `feat(ai): add 429 cooldown circuit-breaker for minute and daily quotas`
  - `1e7c384` `feat(ai): reuse stored non-fallback summaries and retry fallbacks after cooldown`
### Phase 3: Telegram + Discord + Dispatcher
- **Status:** In progress — **Step 8c (Live-test fixes 3/5 complete; continuing 4–5 before live re-test & Step 9)**
- **Completed:**
  - **Step 1 (`6697b57`, `feat(config)`):** Added `DISCORD_GUILD_ID` (optional dev guild sync), broadcast flood-guard/retry-cap/pacing settings (`BROADCAST_INTERVAL_MINUTES`, `BROADCAST_MAX_AGE_HOURS=48`, `BROADCAST_MAX_PER_SWEEP=5`, `BROADCAST_SEND_DELAY_SECONDS=3.0`, `BROADCAST_MAX_RETRIES=3`, `BROADCAST_MAX_TOTAL_ATTEMPTS=5`, `BROADCAST_RETRY_BASE_SECONDS=1.0`, `BROADCAST_RETRY_MAX_SECONDS=30.0`), and admin alert threshold/cooldown settings (`ADMIN_ALERT_FAILURE_THRESHOLD=3`, `ADMIN_ALERT_COOLDOWN_SECONDS=900`) to `Settings` and `backend/.env.example`; pinned `aiohttp==3.14.5` explicitly in `backend/requirements.txt` (already locked in `requirements.lock`); strengthened `SecretRedactingFilter`, `sanitize_error_message()`, and third-party logger filtering (`httpx`, `httpcore`, `telegram`, `discord`, `aiohttp`) for Telegram bot URLs/tokens, Discord Bot headers, and Discord webhook URLs.
  - **Step 2 (`0c9b6cc`, `feat(channels)`):** Added `Channel` ABC (`send_alert`, `healthcheck`, `name`, `enabled`, `start`, `stop`), `ChannelHealth`, `SendResult`, and typed errors (`ChannelRateLimitError`, `ChannelTransientError`, `ChannelPermanentError`) in `backend/app/channels/base.py`; added `ChannelManager` (skips disabled channels, reports `"disabled"` health, isolates startup/shutdown/health failures) in `backend/app/channels/manager.py`; added privacy-preserving `SubscriberRepository` (strips non-ID/PII keys, immediate hard-delete on `unsubscribe`) and `BroadcastLogRepository` (preserves terminal `"sent"` state, pending query enforces active/unexpired check, 48h window, oldest-first ordering, per-sweep cap, and partial-failure retries) in `backend/app/core/repositories.py`.
  - **Dev Tooling & Style (`740c8e1` `chore(dev)`, `09c14d1` `style(phase3)`):** Added `backend/requirements-dev.txt` (`ruff==0.17.6`, `pytest-cov==7.1.0`) without modifying runtime `requirements.txt` or `requirements.lock`, documented dev install + alert URL rule in `README.md`, and fixed all 8 `ruff` findings across Steps 1–2 files.
  - **Step 3 (`3dc868c`, `feat(channels)`):** Added `backend/app/channels/formatting.py` implementing Telegram HTML and Discord Rich Embed formatters (`format_telegram_alert`, `format_telegram_latest`, `format_telegram_qa_reply`, `format_discord_embed`, `format_discord_latest`, `format_discord_qa_reply`) obeying `"claim_url plus one static attribution link owned by the formatter"`, strict platform limits (Telegram `1000/1024` caption, `4000/4096` text; Discord `200/256` title, `1024` field, `5800/6000` total embed, `1950/2000` message), `/latest` 5-game cap, HTML/Markdown/mention escaping, deterministic fallback when `ai_summary` is absent, and truncation preserving both static GamerPower attribution and required disclaimers.
  - **Step 4 (`0a84477`, `feat(telegram)`):** Added `TelegramChannel(Channel)` in `backend/app/channels/telegram_channel.py` (exported in `backend/app/channels/__init__.py`) using `python-telegram-bot==22.8`: non-blocking `Application`/`Updater` polling lifecycle, channel-only `send_alert` (`send_photo` + inline `"Claim Now"` button with `send_message` fallback on missing/bad media and `LinkPreviewOptions(is_disabled=True)`), `RetryAfter` (`int` & `timedelta`) / `TimedOut` / `NetworkError` / `Forbidden` / `BadRequest` mapping with token redaction, `healthcheck()` via `get_me()`, `/start`, `/help`, `/subscribe` (honest DM-not-enabled reply + chat ID & store filters only), `/unsubscribe` (immediate hard-delete), `/latest` (5-game cap, 0 Gemini calls), and private-DM Q&A routed through `GroundedQA` + per-user `SlidingWindowRateLimiter`.
  - **Step 5 (`90ef917`, `feat(discord)`):** Added `DiscordChannel(Channel)`, `ClaimNowView`, and `_FreePlayDiscordClient` (`discord.Intents.default()`, `app_commands.CommandTree`, guild-scoped sync when `DISCORD_GUILD_ID` is set) in `backend/app/channels/discord_channel.py` (exported in `backend/app/channels/__init__.py`) using `discord.py==2.7.1`: bot mode Rich Embed + `"Claim Now"` link button + `AllowedMentions.none()`, optional `DISCORD_WEBHOOK_URL` fallback (embed-only with Claim field, no `View`), `RateLimited`/429/5xx/`Forbidden` error mapping with token & webhook URL redaction, `healthcheck()`, and slash commands `/ask` (`defer(thinking=True)` + `GroundedQA` + per-user limiter), `/latest` (5-game cap, 0 Gemini calls), `/subscribe` (IDs only, no username, honest DM-not-enabled reply), and `/unsubscribe` (immediate hard-delete).
  - **Pre-Step-6 Attribution Fix (`0cf60ef`, `fix(channels)`):** Added `is_gamerpower_attributed(game)` in `backend/app/channels/formatting.py` so the static GamerPower hyperlink is emitted when `game.source == "gamerpower"` OR when `game.source == "rss"` and stored `source_attribution` / `claim_url` host belongs to `gamerpower.com` (never from AI output); added tests in `backend/tests/test_formatting.py` for GamerPower API, `gamerpower.com` RSS, CheapShark, other RSS feeds, lookalike hosts, and AI URL injection.
  - **Step 6 (`857e375`, `feat(broadcast)`):** Added `BroadcastLogRepository.reset_abandoned(...)` in `backend/app/core/repositories.py`, `BroadcastDispatcher` + `BroadcastSweepReport` + `ChannelDeliveryOutcome` in `backend/app/broadcast/dispatcher.py`, `broadcast_now()` in `backend/app/broadcast/service.py` (exported in `backend/app/broadcast/__init__.py`), and `backend/tests/test_broadcast_dispatcher.py`: sequential per-game multi-channel fan-out with per-channel fault isolation, `asyncio.Lock` concurrency guard, bounded exponential backoff + jitter (injectable `sleep`/`rng`/`clock`), `Retry-After` honoring & `BROADCAST_RETRY_MAX_SECONDS` cap with rate-limit deferrals (`> cap`) NOT counting toward `BroadcastLog.attempts`, `ChannelPermanentError` doing 1 attempt/sweep and abandoning at `BROADCAST_MAX_TOTAL_ATTEMPTS=5`, active/unexpired enforcement, flood guard (`48h` / `5/sweep` / oldest-first / `3s` pacing), `broadcast_now(..., retry_abandoned=True)` resetting abandoned rows with audit trail while preserving `"sent"` rows, per-attempt sanitized `AuditLog` rows, and sequential latency trade-off documented in `README.md`.
  - **Step 7 (`49dfe52`, `feat(alerts)`):** Added `AdminAlertService` and `AdminTelegramSender` in `backend/app/broadcast/admin_alerts.py` (exported in `backend/app/broadcast/__init__.py`) and `backend/tests/test_admin_alerts.py`: per-component consecutive failure tracking (`ADMIN_ALERT_FAILURE_THRESHOLD=3`), cooldown suppression (`ADMIN_ALERT_COOLDOWN_SECONDS=900`), recovery reset via `record_success()`, clean no-op when Telegram or `TELEGRAM_ADMIN_CHAT_ID` is unset/unavailable, secret-redacted alert text and `AuditLog` rows (`admin.alert_sent` / `admin.alert_failed`), and isolated delivery error handling.
  - **Step 8a (`26319c2`, `feat(scheduler)`):** Updated `ChannelManager.stop_all(..., order=...)` in `backend/app/channels/manager.py`, added `BROADCAST_JOB_ID`, `BroadcastJobReport`, and `run_broadcast_job` (non-blocking `GameSummarizer.enrich_pending()` before broadcast with deterministic template fallback on AI unavailability/errors) in `backend/app/scheduler/jobs.py`, `manager.py`, and `__init__.py`; hooked ingestion source failures & recoveries into `AdminAlertService` and triggered broadcast on `inserted > 0`; wired `ChannelManager`, `AdminAlertService`, and `BroadcastDispatcher` inside FastAPI `lifespan` (`backend/app/main.py`) with `start_channels` defaulting to `False` when `app_env == "testing"` and exact graceful shutdown order `scheduler -> Telegram -> Discord -> DB`; added tests in `backend/tests/test_scheduler_and_expiry.py`.
  - **Step 8b (`d0c859b`, `feat(api)`):** Added safe `channels: dict[str, ChannelStatus]` (`"disabled" | "ok" | "degraded"` only) to `HealthResponse` and `public_health_summary()` wiring on `GET /health` and `/api/health` (`backend/app/schemas/health.py`, `backend/app/api/health.py`); added `AdminChannelsHealthResponse` and JWT-protected `GET /api/admin/channels/health` (`Depends(get_current_admin)`) in `backend/app/api/admin.py` (registered in `backend/app/main.py`); updated `backend/tests/test_health.py` and added `backend/tests/test_admin_channels_api.py` (leaving login & manual broadcast endpoints for Phase 4).
  - **Live-Test Helpers (`bb699bd`, `chore(scripts)`):** Added `scripts/live_ingest_once.py`, `scripts/live_broadcast_once.py` (`--discord`), `scripts/live_admin_alert_once.py`, and read-only `scripts/db_inspect.py` with `README.md` PowerShell walkthrough.
  - **Step 8c-1 (`4d109ab`, `fix(broadcast)`):** Diagnosed why games 25 & 26 broadcast template fallback at `09:35:58–09:36:02` while `/latest` later showed AI summaries (`enrich_pending(limit=5)` spent all 5 slots on old backlog games `1..5` ordered by `id ASC` before `BroadcastDispatcher` sent games `25..26`; games `25..26` were enriched later at `12:19:29–12:19:31`). Added `AI_CALL_LOGS` to `scripts/db_inspect.py`, `BROADCAST_ENRICH_TIMEOUT_SECONDS=10.0` in `Settings` & `.env.example`, `GameSummarizer.enrich_game_ids(...)` (targets only the sweep's pending games needing enrichment, respects RPM limiter & skips wait on cooldown, bounded timeout with template fallback), wired into `BroadcastDispatcher.dispatch_pending` & `run_broadcast_job`, isolated `test_settings` (`_env_file=None`) in `backend/tests/conftest.py`, and added targeted enrichment/timeout/cooldown tests in `backend/tests/test_broadcast_dispatcher.py`.
  - **Step 8c-2 (`7ff1966`, `fix(ai)`):** Separated disclaimers in `backend/app/ai/disclaimer.py` (`AI_DISCLAIMER` unchanged solely for AI-generated outputs; `TEMPLATE_DISCLAIMER`/`FALLBACK_DISCLAIMER` = `"Summary generated from store data — verify final specs and expiry on the official store page."`; `REFUSAL_DISCLAIMER` = `"FreePlay assistant — ask about listed free PC game giveaways or check the official store page."`). Updated `backend/app/ai/qa.py`, `backend/app/channels/formatting.py`, `scripts/eval_ai.py`, and tests (`test_ai_guardrails.py`, `test_ai_qa.py`, `test_formatting.py`, `test_telegram_channel.py`, `test_discord_channel.py`).
  - **Step 8c-3 (`fix(guardrails)`):** Updated `URL_PATTERN` in `backend/app/ai/guardrails.py` so bare domain names without scheme, `www.`, or `/path`/`?`/`#` (e.g. `"(itch.io)"`) are preserved in titles and summaries while real/path-bearing URLs are still stripped; added tests for `"OUTBREAK BREAKER (itch.io) Giveaway"` in `backend/tests/test_ai_guardrails.py` and `backend/tests/test_formatting.py`.
- **Tests / evidence:**
  - Step 1 (`6697b57`): `pip check` clean, `py_compile` clean, full offline suite **230 passed** (`16.46s`).
  - Step 2 (`0c9b6cc`): `py_compile` clean, full offline suite **237 passed** (`15.38s`).
  - Dev tooling & style (`740c8e1`, `09c14d1`): `ruff check` **0 errors** across Steps 1–2 files; full offline suite **237 passed** (`14.01s`).
  - Step 3 (`3dc868c`): `ruff check` **0 errors**; full offline suite **243 passed** (`13.92s`).
  - Step 4 (`0a84477`): `ruff check` **0 errors**; full offline suite **249 passed** (`15.68s`).
  - Step 5 (`90ef917`): `ruff check` **0 errors** across ALL Phase 3 files (`app/core/config.py`, `app/core/logging.py`, `app/core/repositories.py`, `app/channels/`, and all Phase 3 test files); full offline suite **255 passed** (`15.73s`).
  - Pre-Step-6 Attribution Fix (`0cf60ef`): `ruff check` **0 errors** across all Phase 3 files; full offline suite **256 passed** (`15.49s`).
  - Step 6 (`857e375`): `ruff check` **0 errors** across all Phase 3 files (`app/core/`, `app/channels/`, `app/broadcast/`, and Phase 3 test files); full offline suite **261 passed** (`16.25s`).
  - Step 7 (`49dfe52`): `ruff check` **0 errors** across all Phase 3 files; full offline suite **264 passed** (`16.56s`).
  - Step 8a (`26319c2`): `ruff check` **0 errors** across all Phase 3, scheduler, and `main.py` files; full offline suite **267 passed** (`17.22s`).
  - Step 8b (`d0c859b`): `ruff check` **0 errors** across all Phase 3, API, schema, and test files; full offline suite **270 passed** (`16.60s`).
  - Step 8c-1 (`4d109ab`): `ruff check` **0 errors**; full offline suite **272 passed** (`16.60s`).
  - Step 8c-2 (`7ff1966`): `ruff check` **0 errors**; full offline suite **272 passed** (`16.91s`).
  - Step 8c-3: `ruff check` **0 errors**; full offline suite **274 passed** (`16.72s`).
- **Source Attribution & Terms Compliance (all 3 permitted sources):**
  - **Alert URL Rule:** `claim_url` plus one static attribution link owned by the deterministic formatter (`https://www.gamerpower.com` when `game.source == "gamerpower"` or when `game.source == "rss"` originates from a `gamerpower.com` feed, determined strictly from stored metadata); AI/LLM output remains strictly limited to `claim_url`.
  - **1. GamerPower API (`https://www.gamerpower.com/api-read`):**
    > *"We believe in empowering the gaming community. That's why the GamerPower API is free for both personal and commercial use. We simply ask for attribution with an active hyperlink back to GamerPower.com to spread the word about awesome gaming giveaways."*
    - **Status:** Compliant (**Option A** implemented in `formatting.py`: Telegram `Source: <a href="https://www.gamerpower.com">GamerPower</a>` with link preview disabled; Discord `[GamerPower](https://www.gamerpower.com)` in the `Source` embed field).
  - **2. CheapShark API (`https://apidocs.cheapshark.com/`):**
    > *"The API is completely free, the only condition being that you use CheapShark links when sending users to deals on any of the stores we track (see details in Deals section below). This is how we pay for hosting and development! To reiterate, you may not make use of our API if you use your own affiliate links for ANY of the stores we track. However, you are free to monetize using other methods (Display Ads, Subscriptions, Patreon, etc.) In addition, while not a requirement, it is always appreciated if you mention somewhere that your app or site is making use of the CheapShark API."*
    - **Status:** Compliant (`CheapSharkSource` strictly sets `claim_url` to `https://www.cheapshark.com/redirect?dealID=...` with no custom affiliate links, and alerts display plain-text `Source: CheapShark`).
  - **3. Configured RSS Feed (`https://www.gamerpower.com/rss/pc`):**
    - **Status:** Compliant (`is_gamerpower_attributed()` in `formatting.py` emits the static GamerPower hyperlink when `game.source == "rss"` and stored `source_attribution` or `claim_url` host is `gamerpower.com` / `*.gamerpower.com`, while omitting it for other RSS feeds and CheapShark).
- **Steps 6–9 Plan Essentials & Risks (in-repo reference):**
  - **Step 6 Decisions & Risks:** Sequential per-game fan-out avoids SQLite write-lock contention and keeps `3s` pacing predictable (trade-off: higher sweep latency if one channel backs off up to `30s`, documented in `README.md`). First-run flood mitigated by `48h` max age, `5/sweep` cap, oldest-first order, and `3s` pacing. Mid-sweep duplicate risk mitigated by committing `BroadcastLog` immediately per `(game, channel)` + `asyncio.Lock`. `ChannelPermanentError` stops in-sweep retries (1/sweep) and abandons at `5` lifetime attempts. Rate-limit deferrals (`retry_after > BROADCAST_RETRY_MAX_SECONDS`) do NOT increment `BroadcastLog.attempts`. `broadcast_now(..., retry_abandoned=True)` resets `"abandoned"` rows with an audit log while preserving `"sent"` rows.
  - **Step 7 (`feat(alerts)`):** `AdminAlertService` (`backend/app/broadcast/admin_alerts.py` + `tests/test_admin_alerts.py`): consecutive failure threshold (`3`), cooldown (`900s`), recovery reset, clean no-op when Telegram/`TELEGRAM_ADMIN_CHAT_ID` unset, sanitized errors, `AuditLog` entries (`admin.alert_sent` / `admin.alert_failed`).
  - **Step 8a (`feat(scheduler)`):** Wire `BROADCAST_JOB_ID` (`run_broadcast_job`) + post-ingestion trigger; non-blocking `GameSummarizer.enrich_pending()` before broadcast (falls back to deterministic template if AI unavailable); hook ingestion/channel errors into `AdminAlertService`; wire `ChannelManager` inside FastAPI `lifespan` (`start_channels` default `False` when `app_env == "testing"`) with explicit shutdown order `scheduler -> Telegram -> Discord -> DB`.
  - **Step 8b (`feat(api)`):** Public `/health` & `/api/health` get safe `channels` dict (`"disabled" | "ok" | "degraded"`); JWT-protected `GET /api/admin/channels/health` (`Depends(get_current_admin)`). Leave login/broadcast endpoints for Phase 4.
  - **Step 9 (`docs(phase3)` — wait for user's live-test results first):** `docs/PHASE3_TEST_REPORT.md` (traceability matrix, `pytest-cov`, secret & forbidden-tech scans), `README.md` updates, Defence Notes (5 examiner Q&As), tag `phase-3-done`.
- **Next:** User runs ordered PowerShell manual live test (Telegram first, then Discord), then reports results before starting Step 9 (`docs/PHASE3_TEST_REPORT.md`, `README.md`, Defence Notes, tag `phase-3-done`).

### Phase 4: Web Portal + Admin Dashboard
### Phase 5: Testing, Evaluation, Docs
### Phase 6: Extended Channels (optional)

## Decisions register
| Date | Decision | Reason |
|---|---|---|
| 2026-12-08 | Bot lifecycle inside FastAPI `lifespan` (single Uvicorn worker), channel-only `send_alert` (no subscriber DM fan-out in Phase 3), `/latest` reads DB summaries (0 Gemini calls), flood guard (`48h` / `5` per sweep / `3s` delay), lifetime retry cap (`5` attempts -> `"abandoned"`), zero DB DDL changes | Keeps local demo single-command, shares in-process `GeminiRpmLimiter` & `429` cooldown, preserves privacy & rate limits, and reuses existing SQLAlchemy tables cleanly |
| 2026-12-09 | Option A alert URL rule (`claim_url` + 1 static formatter-owned GamerPower link when `game.source == "gamerpower"` or `game.source == "rss"` from a `gamerpower.com` feed); dev-only `ruff==0.17.6` + `pytest-cov==7.1.0` in `backend/requirements-dev.txt` | Satisfies GamerPower active-hyperlink Terms of Use for both API and RSS items without loosening AI guardrails, and keeps runtime `requirements.txt` / `requirements.lock` clean |

| 2026-12-09 | Sequential per-game fan-out, 1-per-sweep permanent errors (abandoned at 5), non-counting rate-limit deferrals, and `broadcast_now(..., retry_abandoned=True)` | Prevents SQLite write-lock contention and flood bursts while keeping `"sent"` strictly terminal and giving admins safe recovery for previously abandoned deliveries |

## Open questions for the lecturer / myself
- None open for Phase 3 Steps 6–9.