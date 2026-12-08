# FreePlay: Progress Log

> Updated by the agent at the end of every phase. Treat this file as the project's memory.

## Current status
- Current phase: Phase 3 — Telegram + Discord + Dispatcher (**Steps 1–5 complete; paused at mid-phase handoff for Steps 6–9 in a fresh chat**)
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
- **Status:** In progress — **Mid-Phase Handoff after Step 5** (ready for Steps 6–9 in a fresh chat)
- **Completed:**
  - **Step 1 (`6697b57`, `feat(config)`):** Added `DISCORD_GUILD_ID` (optional dev guild sync), broadcast flood-guard/retry-cap/pacing settings (`BROADCAST_INTERVAL_MINUTES`, `BROADCAST_MAX_AGE_HOURS=48`, `BROADCAST_MAX_PER_SWEEP=5`, `BROADCAST_SEND_DELAY_SECONDS=3.0`, `BROADCAST_MAX_RETRIES=3`, `BROADCAST_MAX_TOTAL_ATTEMPTS=5`, `BROADCAST_RETRY_BASE_SECONDS=1.0`, `BROADCAST_RETRY_MAX_SECONDS=30.0`), and admin alert threshold/cooldown settings (`ADMIN_ALERT_FAILURE_THRESHOLD=3`, `ADMIN_ALERT_COOLDOWN_SECONDS=900`) to `Settings` and `backend/.env.example`; pinned `aiohttp==3.14.5` explicitly in `backend/requirements.txt` (already locked in `requirements.lock`); strengthened `SecretRedactingFilter`, `sanitize_error_message()`, and third-party logger filtering (`httpx`, `httpcore`, `telegram`, `discord`, `aiohttp`) for Telegram bot URLs/tokens, Discord Bot headers, and Discord webhook URLs.
  - **Step 2 (`0c9b6cc`, `feat(channels)`):** Added `Channel` ABC (`send_alert`, `healthcheck`, `name`, `enabled`, `start`, `stop`), `ChannelHealth`, `SendResult`, and typed errors (`ChannelRateLimitError`, `ChannelTransientError`, `ChannelPermanentError`) in `backend/app/channels/base.py`; added `ChannelManager` (skips disabled channels, reports `"disabled"` health, isolates startup/shutdown/health failures) in `backend/app/channels/manager.py`; added privacy-preserving `SubscriberRepository` (strips non-ID/PII keys, immediate hard-delete on `unsubscribe`) and `BroadcastLogRepository` (preserves terminal `"sent"` state, pending query enforces active/unexpired check, 48h window, oldest-first ordering, per-sweep cap, and partial-failure retries) in `backend/app/core/repositories.py`.
  - **Dev Tooling & Style (`740c8e1` `chore(dev)`, `09c14d1` `style(phase3)`):** Added `backend/requirements-dev.txt` (`ruff==0.17.6`, `pytest-cov==7.1.0`) without modifying runtime `requirements.txt` or `requirements.lock`, documented dev install + alert URL rule in `README.md`, and fixed all 8 `ruff` findings across Steps 1–2 files.
  - **Step 3 (`3dc868c`, `feat(channels)`):** Added `backend/app/channels/formatting.py` implementing Telegram HTML and Discord Rich Embed formatters (`format_telegram_alert`, `format_telegram_latest`, `format_telegram_qa_reply`, `format_discord_embed`, `format_discord_latest`, `format_discord_qa_reply`) obeying `"claim_url plus one static attribution link owned by the formatter"`, strict platform limits (Telegram `1000/1024` caption, `4000/4096` text; Discord `200/256` title, `1024` field, `5800/6000` total embed, `1950/2000` message), `/latest` 5-game cap, HTML/Markdown/mention escaping, deterministic fallback when `ai_summary` is absent, and truncation preserving both static GamerPower attribution and required disclaimers.
  - **Step 4 (`0a84477`, `feat(telegram)`):** Added `TelegramChannel(Channel)` in `backend/app/channels/telegram_channel.py` (exported in `backend/app/channels/__init__.py`) using `python-telegram-bot==22.8`: non-blocking `Application`/`Updater` polling lifecycle, channel-only `send_alert` (`send_photo` + inline `"Claim Now"` button with `send_message` fallback on missing/bad media and `LinkPreviewOptions(is_disabled=True)`), `RetryAfter` (`int` & `timedelta`) / `TimedOut` / `NetworkError` / `Forbidden` / `BadRequest` mapping with token redaction, `healthcheck()` via `get_me()`, `/start`, `/help`, `/subscribe` (honest DM-not-enabled reply + chat ID & store filters only), `/unsubscribe` (immediate hard-delete), `/latest` (5-game cap, 0 Gemini calls), and private-DM Q&A routed through `GroundedQA` + per-user `SlidingWindowRateLimiter`.
  - **Step 5 (`feat(discord)`):** Added `DiscordChannel(Channel)`, `ClaimNowView`, and `_FreePlayDiscordClient` (`discord.Intents.default()`, `app_commands.CommandTree`, guild-scoped sync when `DISCORD_GUILD_ID` is set) in `backend/app/channels/discord_channel.py` (exported in `backend/app/channels/__init__.py`) using `discord.py==2.7.1`: bot mode Rich Embed + `"Claim Now"` link button + `AllowedMentions.none()`, optional `DISCORD_WEBHOOK_URL` fallback (embed-only with Claim field, no `View`), `RateLimited`/429/5xx/`Forbidden` error mapping with token & webhook URL redaction, `healthcheck()`, and slash commands `/ask` (`defer(thinking=True)` + `GroundedQA` + per-user limiter), `/latest` (5-game cap, 0 Gemini calls), `/subscribe` (IDs only, no username, honest DM-not-enabled reply), and `/unsubscribe` (immediate hard-delete).
- **Tests / evidence:**
  - Step 1 (`6697b57`): `pip check` clean, `py_compile` clean, full offline suite **230 passed** (`16.46s`).
  - Step 2 (`0c9b6cc`): `py_compile` clean, full offline suite **237 passed** (`15.38s`).
  - Dev tooling & style (`740c8e1`, `09c14d1`): `ruff check` **0 errors** across Steps 1–2 files; full offline suite **237 passed** (`14.01s`).
  - Step 3 (`3dc868c`): `ruff check` **0 errors**; full offline suite **243 passed** (`13.92s`).
  - Step 4 (`0a84477`): `ruff check` **0 errors**; full offline suite **249 passed** (`15.68s`).
  - Step 5: `ruff check` **0 errors** across ALL Phase 3 files (`app/core/config.py`, `app/core/logging.py`, `app/core/repositories.py`, `app/channels/`, and all Phase 3 test files); full offline suite **255 passed** (`15.73s`).
- **Source Attribution & Terms Compliance (all 3 permitted sources):**
  - **Alert URL Rule:** `claim_url` plus one static attribution link owned by the deterministic formatter (`https://www.gamerpower.com` solely when `game.source == "gamerpower"`); AI/LLM output remains strictly limited to `claim_url`.
  - **1. GamerPower API (`https://www.gamerpower.com/api-read`):**
    > *"We believe in empowering the gaming community. That's why the GamerPower API is free for both personal and commercial use. We simply ask for attribution with an active hyperlink back to GamerPower.com to spread the word about awesome gaming giveaways."*
    - **Status:** Compliant (**Option A** implemented in `formatting.py`: Telegram `Source: <a href="https://www.gamerpower.com">GamerPower</a>` with link preview disabled; Discord `[GamerPower](https://www.gamerpower.com)` in the `Source` embed field).
  - **2. CheapShark API (`https://apidocs.cheapshark.com/`):**
    > *"The API is completely free, the only condition being that you use CheapShark links when sending users to deals on any of the stores we track (see details in Deals section below). This is how we pay for hosting and development! To reiterate, you may not make use of our API if you use your own affiliate links for ANY of the stores we track. However, you are free to monetize using other methods (Display Ads, Subscriptions, Patreon, etc.) In addition, while not a requirement, it is always appreciated if you mention somewhere that your app or site is making use of the CheapShark API."*
    - **Status:** Compliant (`CheapSharkSource` strictly sets `claim_url` to `https://www.cheapshark.com/redirect?dealID=...` with no custom affiliate links, and alerts display plain-text `Source: CheapShark`).
  - **3. Configured RSS Feed (`https://www.gamerpower.com/rss/pc`):**
    - **Status (Unclear / No Standalone RSS Clause):** GamerPower does not publish a separate RSS-specific attribution clause beyond its general site Terms of Use (personal, non-commercial limited license; no commercial resale/exploitation) and its API Terms of Use (active hyperlink back to `GamerPower.com`). Academic non-commercial showcase usage fits the personal/non-commercial scope; currently the formatter triggers the static GamerPower hyperlink strictly on `game.source == "gamerpower"` (and GamerPower items normally ingest/dedup via `GamerPowerSource`). Flagged in Open Decisions whether `game.source == "rss"` entries from `gamerpower.com` should also emit the GamerPower hyperlink.
- **Mid-Phase Handoff (for Steps 6–9 in a fresh chat):**
  - **What is done (zero DB DDL changes, 255/255 offline tests green, `ruff` 0 errors):**
    - Config + flood-guard/retry-cap settings + `DISCORD_GUILD_ID` + strengthened secret redaction (`app/core/config.py`, `app/core/logging.py`, `backend/.env.example`, `aiohttp==3.14.5` in `requirements.txt`, `ruff==0.17.6` + `pytest-cov==7.1.0` in `backend/requirements-dev.txt`).
    - Channel plugin contract (`Channel`, `ChannelManager`, typed errors) + `SubscriberRepository` + `BroadcastLogRepository` (`app/channels/base.py`, `app/channels/manager.py`, `app/core/repositories.py`).
    - Formatters (`app/channels/formatting.py`), `TelegramChannel` (`app/channels/telegram_channel.py`), `DiscordChannel` (`app/channels/discord_channel.py`).
  - **What is next (in order, 1 commit per step, `ruff` + full `pytest` + `PROGRESS.md` after each):**
    1. **Step 6 (`feat(broadcast)`):** `backend/app/broadcast/dispatcher.py` + `service.py` + `tests/test_broadcast_dispatcher.py` — isolated multi-channel fan-out, `asyncio.Lock` concurrency guard, bounded exponential backoff + jitter (injectable `sleep`/`rng`), honor `Retry-After` (capped), flood-guard defaults (`48h` / `5` per sweep / `3s` pacing) with explicit override kwargs for future `"Broadcast Now"` (`broadcast_now()`), lifetime retry cap (`5 -> "abandoned"`), never broadcast expired/`end_date`-passed games, per-`(game, channel, attempt)` `audit_logs`, and `broadcast_logs` idempotency (`"sent"` never re-sent or downgraded).
    2. **Step 7 (`feat(alerts)`):** `backend/app/broadcast/admin_alerts.py` + `tests/test_admin_alerts.py` — thresholded (`ADMIN_ALERT_FAILURE_THRESHOLD=3`) + cooldown (`ADMIN_ALERT_COOLDOWN_SECONDS=900`) Telegram error alerts to `TELEGRAM_ADMIN_CHAT_ID` on repeated ingestion/channel failures, recovery counter reset, `audit_logs` record, secret-redacted errors, no-op when Telegram/admin chat ID unavailable.
    3. **Step 8a (`feat(scheduler)`):** Wire `GameSummarizer.enrich_pending()` (non-blocking: if summary still absent/fallback, formatting falls back deterministically) + `BroadcastDispatcher` into `run_broadcast_job` (`BROADCAST_JOB_ID`, plus post-ingestion trigger when new games inserted), hook `AdminAlertService` into ingestion & channel failures, and manage `ChannelManager` `start_all()`/`stop_all()` inside `main.py` lifespan (gated by `start_channels` like `start_scheduler`).
    4. **Step 8b (`feat(api)`):** Add safe `channels: dict[str, str]` (`"disabled" | "ok" | "degraded"`) to public `GET /health` & `/api/health`, and add JWT-protected `GET /api/admin/channels/health` (`Depends(get_current_admin)`) in `backend/app/api/admin.py`.
    5. **Step 9 (`docs(phase3)`):** Full offline tests, `ruff check`, secret & forbidden-tech scans, `docs/PHASE3_TEST_REPORT.md` (traceability matrix requirement -> code -> test), `README.md` updates (single Uvicorn worker invariant, Telegram admin-alert availability limitation, free-tier Gemini RPM/cooldown interactions, optional subscriber DM fan-out listed as future work, ordered manual live test checklist), Defence Notes (5 examiner questions), suggest tag `phase-3-done`.
  - **Open decisions / reminders:**
    - Confirm whether `game.source == "rss"` entries from `gamerpower.com/rss/pc` (`source_attribution` starting with `"GamerPower"`) should also emit the static GamerPower attribution link or keep `game.source == "gamerpower"` strictly.
    - Keep all tests 100% offline with mocks; run ordered manual live checks only after Step 9 starting with `ENABLE_TELEGRAM=false, ENABLE_DISCORD=false`.
- **Source Attribution & Terms Compliance (all 3 permitted sources):**
  - **Alert URL Rule:** `claim_url` plus one static attribution link owned by the deterministic formatter (`https://www.gamerpower.com` solely when `game.source == "gamerpower"`); AI/LLM output remains strictly limited to `claim_url`.
  - **1. GamerPower API (`https://www.gamerpower.com/api-read`):**
    > *"We believe in empowering the gaming community. That's why the GamerPower API is free for both personal and commercial use. We simply ask for attribution with an active hyperlink back to GamerPower.com to spread the word about awesome gaming giveaways."*
    - **Status:** Compliant (**Option A** implemented in `formatting.py`: Telegram `Source: <a href="https://www.gamerpower.com">GamerPower</a>` with link preview disabled; Discord `[GamerPower](https://www.gamerpower.com)` in the `Source` embed field).
  - **2. CheapShark API (`https://apidocs.cheapshark.com/`):**
    > *"The API is completely free, the only condition being that you use CheapShark links when sending users to deals on any of the stores we track (see details in Deals section below). This is how we pay for hosting and development! To reiterate, you may not make use of our API if you use your own affiliate links for ANY of the stores we track. However, you are free to monetize using other methods (Display Ads, Subscriptions, Patreon, etc.) In addition, while not a requirement, it is always appreciated if you mention somewhere that your app or site is making use of the CheapShark API."*
    - **Status:** Compliant (`CheapSharkSource` strictly sets `claim_url` to `https://www.cheapshark.com/redirect?dealID=...` with no custom affiliate links, and alerts display plain-text `Source: CheapShark`).
  - **3. Configured RSS Feed (`https://www.gamerpower.com/rss/pc`):**
    - **Status (Unclear / No Standalone RSS Clause):** GamerPower does not publish a separate RSS-specific attribution clause beyond its general site Terms of Use (personal, non-commercial limited license; no commercial resale/exploitation) and its API Terms of Use (active hyperlink back to `GamerPower.com`). Academic non-commercial showcase usage fits the personal/non-commercial scope; currently the formatter triggers the static GamerPower hyperlink strictly on `game.source == "gamerpower"` (and GamerPower items normally ingest/dedup via `GamerPowerSource`). Flagged in Open Questions whether `game.source == "rss"` entries from `gamerpower.com` should also emit the GamerPower hyperlink.
- **Known issues / TODOs:**
  - Confirm if `game.source == "rss"` entries from `gamerpower.com` (`source_attribution` starting with `"GamerPower"`) should also receive the static GamerPower hyperlink.
- **Next:** Step 6 (`BroadcastDispatcher` + `broadcast_now()`), then Steps 7–9 (see Mid-Phase Handoff above).

### Phase 4: Web Portal + Admin Dashboard
### Phase 5: Testing, Evaluation, Docs
### Phase 6: Extended Channels (optional)

## Decisions register
| Date | Decision | Reason |
|---|---|---|
| 2026-12-08 | Bot lifecycle inside FastAPI `lifespan` (single Uvicorn worker), channel-only `send_alert` (no subscriber DM fan-out in Phase 3), `/latest` reads DB summaries (0 Gemini calls), flood guard (`48h` / `5` per sweep / `3s` delay), lifetime retry cap (`5` attempts -> `"abandoned"`), zero DB DDL changes | Keeps local demo single-command, shares in-process `GeminiRpmLimiter` & `429` cooldown, preserves privacy & rate limits, and reuses existing SQLAlchemy tables cleanly |
| 2026-12-09 | Option A alert URL rule (`claim_url` + 1 static formatter-owned GamerPower link when `game.source == "gamerpower"`); dev-only `ruff==0.17.6` + `pytest-cov==7.1.0` in `backend/requirements-dev.txt` | Satisfies GamerPower active-hyperlink Terms of Use without loosening AI guardrails, and keeps runtime `requirements.txt` / `requirements.lock` clean |

## Open questions for the lecturer / myself
- Should `game.source == "rss"` entries originating from `https://www.gamerpower.com/rss/pc` (`source_attribution == "GamerPower (https://www.gamerpower.com)"`) also receive the static formatter GamerPower hyperlink, or keep it strictly `game.source == "gamerpower"`?