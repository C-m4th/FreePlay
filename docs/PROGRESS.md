# FreePlay: Progress Log

> Updated by the agent at the end of every phase. Treat this file as the project's memory.

## Current status
- Current phase: Phase 3 — Telegram + Discord + Dispatcher (Steps 1–2 complete; paused before Step 3 awaiting GamerPower attribution confirmation)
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
- **Status:** In progress (Steps 1–2 complete; **paused before Step 3** for user confirmation on GamerPower active-hyperlink attribution)
- **Completed:**
  - **Step 1 (`6697b57`, `feat(config)`):** Added `DISCORD_GUILD_ID` (optional dev guild sync), broadcast flood-guard/retry-cap/pacing settings (`BROADCAST_INTERVAL_MINUTES`, `BROADCAST_MAX_AGE_HOURS=48`, `BROADCAST_MAX_PER_SWEEP=5`, `BROADCAST_SEND_DELAY_SECONDS=3.0`, `BROADCAST_MAX_RETRIES=3`, `BROADCAST_MAX_TOTAL_ATTEMPTS=5`, `BROADCAST_RETRY_BASE_SECONDS=1.0`, `BROADCAST_RETRY_MAX_SECONDS=30.0`), and admin alert threshold/cooldown settings (`ADMIN_ALERT_FAILURE_THRESHOLD=3`, `ADMIN_ALERT_COOLDOWN_SECONDS=900`) to `Settings` and `backend/.env.example`; pinned `aiohttp==3.14.5` explicitly in `backend/requirements.txt` (already locked in `requirements.lock`); strengthened `SecretRedactingFilter`, `sanitize_error_message()`, and third-party logger filtering (`httpx`, `httpcore`, `telegram`, `discord`, `aiohttp`) for Telegram bot URLs/tokens, Discord Bot headers, and Discord webhook URLs.
  - **Step 2 (`feat(channels)`):** Added `Channel` ABC (`send_alert`, `healthcheck`, `name`, `enabled`, `start`, `stop`), `ChannelHealth`, `SendResult`, and typed errors (`ChannelRateLimitError`, `ChannelTransientError`, `ChannelPermanentError`) in `backend/app/channels/base.py`; added `ChannelManager` (skips disabled channels, reports `"disabled"` health, isolates startup/shutdown/health failures) in `backend/app/channels/manager.py`; added privacy-preserving `SubscriberRepository` (strips non-ID/PII keys, immediate hard-delete on `unsubscribe`) and `BroadcastLogRepository` (preserves terminal `"sent"` state, pending query enforces active/unexpired check, 48h window, oldest-first ordering, per-sweep cap, and partial-failure retries) in `backend/app/core/repositories.py`.
- **Tests / evidence:**
  - Step 1: `pip check` clean (`No broken requirements found.`), `py_compile` clean, full offline suite **230 passed** (`16.46s`).
  - Step 2: `py_compile` clean, full offline suite **237 passed** (`15.38s`).
- **GamerPower Attribution Compliance Check (verified against `https://www.gamerpower.com/api-read`):**
  > **Terms Of Use**
  >
  > *"We believe in empowering the gaming community. That's why the GamerPower API is free for both personal and commercial use. We simply ask for attribution with an active hyperlink back to GamerPower.com to spread the word about awesome gaming giveaways."*
  - **Compliance finding:** Plain-text `"Source: GamerPower"` in Telegram/Discord alert cards does **not** by itself include an active hyperlink back to `GamerPower.com`. **Paused before Step 3 (`formatting.py`)** for user confirmation:
    - **Option A (Recommended — Strict ToS compliance):** Keep AI/LLM output strictly restricted to `game.claim_url`, AND allow the deterministic formatter (never the LLM) to emit one hardcoded static active hyperlink (`https://www.gamerpower.com`) ONLY when `game.source == "gamerpower"` (Telegram HTML: `Source: <a href="https://www.gamerpower.com">GamerPower</a>` with link preview disabled; Discord Embed: `Source: [GamerPower](https://www.gamerpower.com)` in a field/description since embed footers do not render markdown links).
    - **Option B (Strict single-URL alert rule):** Keep plain-text `"Source: GamerPower"` in alert cards (so `game.claim_url` is strictly the only outbound URL in alerts) and satisfy the active-hyperlink clause via the Phase 4 Web Portal footer.
- **Known issues / TODOs:**
  - Confirm GamerPower active-hyperlink format (**Option A** vs **Option B**) before starting Step 3.
  - `ruff` CLI is not installed in `backend/.venv` (only `requirements.txt` runtime/test packages are present).
- **Next:** Step 3 (`formatting.py` — Telegram HTML & Discord Embed formatters), then Step 4 (`telegram_channel.py`), then Step 5 (`discord_channel.py`) + mid-phase handoff.

### Phase 4: Web Portal + Admin Dashboard
### Phase 5: Testing, Evaluation, Docs
### Phase 6: Extended Channels (optional)

## Decisions register
| Date | Decision | Reason |
|---|---|---|
| 2026-12-08 | Bot lifecycle inside FastAPI `lifespan` (single Uvicorn worker), channel-only `send_alert` (no subscriber DM fan-out in Phase 3), `/latest` reads DB summaries (0 Gemini calls), flood guard (`48h` / `5` per sweep / `3s` delay), lifetime retry cap (`5` attempts -> `"abandoned"`), zero DB DDL changes | Keeps local demo single-command, shares in-process `GeminiRpmLimiter` & `429` cooldown, preserves privacy & rate limits, and reuses existing SQLAlchemy tables cleanly |

## Open questions for the lecturer / myself
-