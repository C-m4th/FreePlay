# Phase 3 Verification & Test Report — Telegram, Discord & Broadcast Dispatcher

**Report Date:** 2026-12-20  
**Scope:** Phase 3 messaging channels (`backend/app/channels/`), multi-channel broadcast & admin alerts (`backend/app/broadcast/`), scheduler & lifespan wiring (`backend/app/scheduler/`, `backend/app/main.py`), health & admin API (`backend/app/api/health.py`, `backend/app/api/admin.py`), live-test remediation (Steps 8c–8i v3), clean-machine verification, date-dependence audit, and security/compliance scans.  
**Repository Baseline:** `main` (Step 9 baseline `3fbbebd` + Step 8h + Step 8i v3; **`387`** automated offline tests across **`37`** test files).

---

## Verdict: **PHASE 3 PASSES**

All Phase 3 implementation modules, live-testing fixes (Steps **8c–8i v3**), date-dependence elimination (`2026-12-23` and `2027-01-15`), clean-machine installation checks, and security/forbidden-technology scans pass without error:

- **Full Suite & Refreshed Coverage (`Python 3.13.17` post-Step 8i v3):** All **`387 passed` (`0` failed, `0` skipped)** across **`37`** test files in `27.83s` (`31.66s` with `--cov`), achieving **`89.8%`** (`90%` rounded) overall `app/` coverage (`5,832` statements; `app/ai` `92.8%`, `app/api` `93.5%`, `app/broadcast` `92.9%`, `app/channels` `86.1%`, `app/core` `90.5%`, `app/ingestion` `87.7%`). *(Baseline Step 9 clean-machine venv built strictly from `backend/requirements.txt -c backend/requirements.lock` also verified `pip check` clean and `352/352` pure-runtime execution without `requirements-dev.txt`.)*
- **Static Quality (`ruff`):** **0 errors** across all 32 Step 8i code, script, and test files (pre-existing notices remain in untouched Phase 0–2 files, e.g., `5` `C408 dict()` hints in `scripts/eval_ai.py`).
- **Date-Dependence Audit:** All **`387/387`** tests pass identically at current wall clock (`27.83s`), frozen **`2026-12-23T12:00:00Z`** (`28.15s`), and frozen **`2027-01-15T12:00:00Z`** (`29.02s`).
- **Security & Compliance Scans:** **0** real secrets in git history or working tree, **0** tracked `.env`/`*.db`/`backups/` files, **0** forbidden scraping or unofficial-WhatsApp imports/packages, and **62/62 (`100%`)** `.env.example` parity with `Settings`.
- **Live Verification:** Ordered PowerShell live tests passed for Telegram alerts, DM commands/Q&A, Discord guild slash commands, Rich Embed list rendering, duplicate repair (`2 -> 0` duplicate groups, re-ingestion `inserted=0`), stale-offer remediation via `scripts/expire_stale.py --apply` (`6` of `29` active rows expired `-> 0` stale, `5` DLC `end_date`s enriched, re-ingestion `inserted=0`), and idempotent re-runs (`sent=0`).

---

## 1. Clean-Machine Check, Test Counts & Package Coverage

Verified in a temporary clean virtual environment (`%TEMP%\freeplay-clean-p3`) created directly from `Python 3.13.17`:

| Verification Stage | Command / Inputs | Result | Notes |
| --- | --- | --- | --- |
| **Clean venv + runtime pins** | `pip install -r requirements.txt -c requirements.lock` | **PASS** | Exact deterministic pins cleanly resolved. |
| **Dependency consistency (runtime)** | `pip check` | **PASS** | `No broken requirements found.` |
| **Pure-runtime test suite** | `pytest -q` (without `requirements-dev.txt`) | **PASS (`352 passed` in `20.39s`)** | Confirms zero runtime test reliance on dev tools (`conftest.py` lazy-imports `freezegun`). |
| **Dev tools install** | `pip install -r requirements-dev.txt` | **PASS** | `ruff==0.17.6`, `pytest-cov==7.1.0`, `freezegun==1.5.5`; `pip check` clean. |
| **Phase 3 lint (`ruff`)** | `ruff check` on Phase 3 `app/`, tests & scripts | **0 errors** | Repo-wide total is `13` pre-existing Phase 0–2 notices (`security.py`, `ingestion/`, early tests, `eval_ai.py`). |
| **Coverage run (`pytest-cov`)** | `pytest -q --cov=app --cov-report=term-missing` | **PASS (`352 passed` in `23.72s`)** | Captured per-package metrics below; temporary venv deleted afterward (`TEMP_VENV_EXISTS=False`). |

### Per-Package Coverage Breakdown (`pytest --cov=app`, `387 passed` post-Step 8i v3)

| Package | Statements | Missed | Coverage | Notes |
| --- | ---: | ---: | ---: | --- |
| **`app/ai`** | 1118 | 81 | **92.8%** | Client RPM/cooldown, summarizer date guardrail, grounded Q&A, category-word catalog intent, guardrails, fallbacks. |
| **`app/api`** | 108 | 7 | **93.5%** | `health.py` (100%), `admin.py` (100%), `chat.py` (90%), `games.py` (89%; `sort=best\|newest\|ending`, `category=`). |
| **`app/broadcast`** | 324 | 23 | **92.9%** | `BroadcastDispatcher` (with `VisibilityContext` pre-broadcast guard), `broadcast_now()`, `AdminAlertService`. |
| **`app/channels`** | 1317 | 183 | **86.1%** | `Channel` ABC, `ChannelManager`, Telegram & Discord formatting + handlers (category tags, `"Also available"` hints). |
| **`app/core`** | 1308 | 124 | **90.5%** | `config.py` (100%), `ranking.py` (95%), `visibility.py` (90%), `repositories.py` (85%), `security.py` (94%), `logging.py` (95%). |
| **`app/ingestion`** | 1281 | 157 | **87.7%** | Official sources, UTC `published_date` parsing, `?platform=pc` complete snapshot capture, `reconciler.py` (92%), `pipeline.py` (97%). |
| **Entire `app/` Total** | **5832** | **595** | **89.8%** | Displayed as `90%` by `pytest-cov`; includes `models/`, `schemas/` (100%), `scheduler/`, and `main.py` (100%). |

---

## 2. Date-Dependence Audit & Future-Date Proof

### Audit Methodology & Baseline Findings
1. **Added dev-only clock freezer:** Pinned `freezegun==1.5.5` (Python 3.13 & Windows compatible) in `backend/requirements-dev.txt` only (`requirements.txt` and `requirements.lock` untouched).
2. **Pydantic v2 + `freezegun` import-order finding (baseline probe):** Invoking `freeze_time(...).start()` *before* importing `app.main` raised `pydantic.errors.PydanticSchemaGenerationError` because `freezegun` replaces `datetime.datetime` with `FakeDatetime` prior to `GameRead` schema compilation. Compiling schemas first (`from app.main import create_app`) and starting `freeze_time(..., tick=True)` inside an opt-in session fixture (`FREEPLAY_FREEZE_UTC` in `backend/tests/conftest.py`) ran cleanly with **`352 passed`** at both `2026-12-23T12:00:00Z` (`31.34s`) and `2027-01-15T12:00:00Z` (`27.00s`) — **0 immediate baseline test failures** (because Step 8e-1 had already fixed `test_scheduler_and_expiry.py` and dispatcher/ingestion tests pass explicit `clock`/`now=` parameters).
3. **Latent wall-clock cleanup (Commit `e7bcf94`):** A full scan of `backend/tests/*.py` and `scripts/*.py` uncovered latent fixed-date fixtures (`ai_fakes.make_game` defaulting `end_date` to `2026-12-10`, fixed December `2026` dates in Q&A/regression/API/channel tests and `scripts/eval_ai.py`) that would silently become expired if any test omitted explicit `clock`/`now=` against `utc_now()`. Also removed a duplicate shadowed function in `backend/tests/test_chat_api.py` (`F811`).
4. **Pure calendar-format tests retained:** Unit tests verifying specific date parsing (`parse_end_date("2026-12-31 23:59:59")`) or unpadded single-digit formatting (`"January 9, 2027 23:59 UTC"`, `"December 14, 2026 23:59 UTC"`) remain explicit calendar assertions decoupled from system time.

### Files Updated in `e7bcf94`

| File(s) | Change Made |
| --- | --- |
| `backend/requirements-dev.txt`, `backend/tests/conftest.py` | Added dev-only `freezegun==1.5.5` and opt-in `freeze_clock_if_requested` (`FREEPLAY_FREEZE_UTC`) importing `freezegun` lazily only when set. |
| `backend/tests/ai_fakes.py` | Added `default_future_end_date()` (`utc_now() + 5 days`) and `make_valid_summary_json()`; updated `make_game()` `first_seen`/`updated_at`/`end_date` to use `utc_now()`. |
| `backend/tests/test_ai_summarizer.py`, `test_ai_qa.py`, `test_chat_api.py`, `test_qa_catalog_regression.py` | Replaced hard-coded `2026` expectations with `format_end_date(...)` and `utc_now()`-relative seeding; removed duplicate shadowed `test_chat_api` function (`F811`). |
| `backend/tests/test_games_api.py`, `test_ai_guardrails.py`, `test_telegram_*.py`, `test_discord_*.py` | Replaced hard-coded `datetime(2026, 12, ...)` fixture anchors with `utc_now()`-relative timestamps. |
| `scripts/eval_ai.py` | Added `default_g1_end_date()` so benchmark fixture `G1` stays 5 days in the future on any run date. |

### Post-Fix Future-Date Proof (Refreshed Post-Step 8i v3)

| Clock Mode | Environment (`FREEPLAY_FREEZE_UTC`) | Result (Post-Step 8i v3) | Post-Step 8h |
| --- | --- | --- | --- |
| Current wall clock | *(unset)* | **387 passed** (`27.83s`; `31.66s` +cov) | **372 passed** (`38.46s`) |
| Target ICT Expo deadline | `2026-12-23T12:00:00Z` | **387 passed** (`28.15s`) | **372 passed** (`38.10s`) |
| Post-New-Year future date | `2027-01-15T12:00:00Z` | **387 passed** (`29.02s`) | **372 passed** (`33.93s`) |

Inside the active session fixture, `utc_now().strftime("%Y-%m-%d")` was independently verified to return `"2027-01-15"` (`INSIDE_FIXTURE_UTC= 2027-01-15`).

---

## 3. Security, Secret, Forbidden-Tech & `.env.example` Scans

1. **(a) Secret & Sensitive File Scan (Git History + Working Tree):**
   - `git check-ignore -v` confirmed `.gitignore` ignores `backend/.env`, `.env`, `backend/freeplay.db`, and `backups/`.
   - `git ls-files` and `git log --all --name-only` confirmed **0** tracked `.env`, `.db`, `.sqlite`, or `backups/` files across all commits.
   - Regex scans across `git log --all -p` and tracked working-tree files for `AIza...`, Telegram bot tokens, Discord bot tokens, Discord webhook URLs, private keys, and `$argon2id$` hashes returned **0 real secrets** — only intentional synthetic test literals inside `backend/tests/*.py` (`SecretWebhookPartXYZ`, `AIzaSyFakeKeyForTestingOnly123456`, etc.) and the Phase 2 report reference in `docs/PHASE2_TEST_REPORT.md:31`.
2. **(b) Forbidden-Technology Scan:**
   - `git grep -iEn '(baileys|whiskeysockets|puppeteer|playwright|selenium|beautifulsoup|bs4|cheerio|scrapy|reddit)'` across `backend/app/`, `backend/tests/`, `scripts/`, and `backend/requirements*.txt` returned **0 matches** (`exit=1`). The only repository occurrences are policy-prohibition documentation lines in `AGENTS.md`, `README.md`, `docs/AGENT_RULES.md`, `docs/SRS.md`, `docs/PROCESS_MODEL.md`, and `docs/PHASE2_TEST_REPORT.md`.
3. **(c) `.env.example` Completeness & Placeholder Parity:**
   - Programmatic comparison of `Settings.model_fields` (`62` fields, verified by `tests/test_reconciler.py::test_env_example_matches_all_settings_fields`) against `backend/.env.example` keys returned **`62/62` (`100%`) exact parity**, including all Step 8c–8i v3 settings (`OFFER_RANK_ORDER`, `LIST_SORT_MODE`, `LIST_STORE_TIEBREAK`, `LIST_ORDER_WITHIN_RANK`, `RECONCILE_*`, `TELEGRAM_*`, `DISCORD_*`, `ADMIN_ALERT_*`). All secret fields are blank or placeholders (`CHANGE_ME_TO_A_LONG_RANDOM_HEX_SECRET`).

---

## 4. Requirement → Code → Test Traceability Matrix

Reusing exact requirement IDs from [`docs/SRS.md`](SRS.md):

| Req ID | Requirement Summary | Status | Implementing Module(s) / Symbol(s) | Verifying Test File(s) |
| --- | --- | --- | --- | --- |
| **FR-005** | Scheduled ingestion polling, timeout (`10s`), `User-Agent`, fault isolation, audit logs *(no adapter retry loop / HTTP rate limiter)* | **Partial** | `app/ingestion/pipeline.py`, `base.py`, `app/scheduler/jobs.py` | `tests/test_ingestion_and_dedup.py`, `tests/test_scheduler_and_expiry.py`, `tests/test_sources.py` |
| **FR-007** | Title/store/URL/UTC-date normalization, `(itchio)`/`(Stove)` & sentinel `/open/n-a` handling | Implemented | `app/ingestion/normalizer.py` | `tests/test_normalizer.py` |
| **FR-008** | Cross-source dedup (URL hash, GP slug, store+title, generic bridge, active-first) + `dedup_existing.py` | Implemented | `app/ingestion/dedup.py`, `core/repositories.py`, `scripts/dedup_existing.py` | `tests/test_ingestion_and_dedup.py`, `tests/test_dedup_existing_script.py`, `tests/test_models.py` |
| **FR-009** | Idempotent re-polling without duplicate inserts or reactivating merged duplicates | Implemented | `app/core/repositories.py`, `app/ingestion/pipeline.py` | `tests/test_ingestion_and_dedup.py`, `tests/test_dedup_existing_script.py` |
| **FR-010a** | Complete-snapshot stale-offer reconciliation, `end_date` enrichment, RSS confirmation, past-date description hint, shared `VisibilityContext`, & `scripts/expire_stale.py` | Implemented | `app/ingestion/reconciler.py`, `app/core/visibility.py`, `app/ingestion/pipeline.py`, `app/core/repositories.py`, `app/broadcast/dispatcher.py`, `scripts/expire_stale.py` | `tests/test_reconciler.py`, `tests/test_visibility.py`, `tests/test_expire_stale_script.py`, `tests/test_stale_offer_e2e.py` |
| **FR-010b** | Offer classification (API `type` primary + heuristic fallback), `non_game` exclusion, configurable v3 list ranking (`OFFER_RANK_ORDER`, UTC `published_date`), category words, `GET /api/games` `sort`/`category`, `scripts/cleanup_non_games.py`, & `scripts/explain_ranking.py` | Implemented | `app/core/ranking.py`, `app/core/config.py`, `app/core/visibility.py`, `app/core/repositories.py`, `app/ingestion/normalizer.py`, `app/api/games.py`, `app/schemas/game.py`, `app/ai/catalog_intent.py`, `app/channels/formatting.py`, `scripts/cleanup_non_games.py`, `scripts/explain_ranking.py` | `tests/test_ranking.py`, `tests/test_step8i_v3.py`, `tests/test_explain_ranking_script.py`, `tests/test_cleanup_non_games_script.py`, `tests/test_normalizer.py`, `tests/test_reconciler.py` |
| **FR-011** | Structured Gemini summary + `end_date`-only guardrail + render shield + `resummarize.py` | Implemented | `app/ai/summarizer.py`, `prompts.py`, `channels/formatting.py`, `scripts/resummarize.py` | `tests/test_ai_summarizer.py`, `tests/test_resummarize_script.py`, `tests/test_formatting.py` |
| **FR-014** | Reuse valid summaries; retry fallbacks post-cooldown; bounded target-only `enrich_game_ids` pre-broadcast | Implemented | `app/ai/summarizer.py`, `app/broadcast/dispatcher.py`, `app/scheduler/jobs.py` | `tests/test_ai_summarizer.py`, `tests/test_broadcast_dispatcher.py`, `tests/test_scheduler_and_expiry.py` |
| **FR-015** | Per-process `GeminiRpmLimiter` (`12` RPM, `3` reserved) + `429` cooldown (`60s`/`600s`) | Implemented | `app/ai/client.py`, `app/core/config.py` | `tests/test_ai_client.py` |
| **FR-016** | Metadata-grounded Q&A + explicit store verification fallback when absent | Implemented | `app/ai/qa.py`, `app/ai/prompts.py`, `app/ai/fallback.py` | `tests/test_ai_qa.py`, `tests/test_chat_api.py` |
| **FR-017** | Compact `<active_catalog_index>` (up to `200` active) + top-8 metadata + count-mismatch post-check | Implemented | `app/ai/qa.py`, `app/ai/prompts.py`, `app/core/repositories.py` | `tests/test_ai_qa.py`, `tests/test_qa_catalog_regression.py` |
| **FR-018** | Zero-AI deterministic store/catalog queries, greetings, vague hints, and feedback replies | Implemented | `app/ai/catalog_intent.py`, `guardrails.py`, `channels/formatting.py` | `tests/test_qa_catalog_regression.py`, `tests/test_formatting.py`, `tests/test_telegram_channel.py`, `tests/test_discord_channel.py` |
| **FR-021** | Prompt injection detection, untrusted metadata sanitization, output leak guardrails | Implemented | `app/ai/guardrails.py`, `app/ai/qa.py`, `app/ai/summarizer.py` | `tests/test_ai_guardrails.py`, `tests/test_ai_qa.py`, `tests/test_ai_summarizer.py` |
| **FR-022** | Off-topic gating with store/platform short-circuit (`has_store_or_platform_term`) | Implemented | `app/ai/guardrails.py`, `app/ai/qa.py` | `tests/test_ai_guardrails.py`, `tests/test_ai_qa.py`, `tests/test_qa_catalog_regression.py` |
| **FR-023** | Strict URL allow-list (`claim_url` in AI; `claim_url` + static formatter links/pointers in channels; `<#ID>` neutralized) | Implemented | `app/ai/guardrails.py`, `app/channels/formatting.py` | `tests/test_ai_guardrails.py`, `tests/test_formatting.py`, `tests/test_telegram_step8e.py`, `tests/test_discord_channel.py` |
| **FR-024** | Three-tier idempotent disclaimers (`AI_DISCLAIMER`, `TEMPLATE_DISCLAIMER`, `REFUSAL_DISCLAIMER`) | Implemented | `app/ai/disclaimer.py`, `app/channels/formatting.py` | `tests/test_ai_guardrails.py`, `tests/test_formatting.py`, `tests/test_telegram_channel.py`, `tests/test_discord_channel.py` |
| **FR-025** | Telegram HTML `send_alert` (`send_photo` + button + `send_message` fallback), derived store labels, unpadded dates | Implemented | `app/channels/telegram_channel.py`, `channels/formatting.py`, `ai/fallback.py` | `tests/test_telegram_channel.py`, `tests/test_formatting.py` |
| **FR-026** | 8 Telegram commands (`/start`, `/help`, `/latest`, case-insensitive `/steam`, `/epicgames`, `/gog`, `/subscribe`, `/unsubscribe`) + `setMyCommands` | Implemented | `app/channels/telegram_channel.py` | `tests/test_telegram_channel.py`, `tests/test_telegram_step8e.py` |
| **FR-027** | Telegram list splitting (`<=3900` across `<=3` parts, `6` max, `0.4s` pause) + config-only `FreePlay Alerts` footer | Implemented | `app/channels/formatting.py`, `app/channels/telegram_channel.py` | `tests/test_formatting.py`, `tests/test_telegram_channel.py`, `tests/test_telegram_step8e.py` |
| **FR-028** | Telegram private DM rate-limited Q&A & zero-AI routing | Implemented | `app/channels/telegram_channel.py`, `app/core/rate_limit.py` | `tests/test_telegram_channel.py`, `tests/test_qa_catalog_regression.py` |
| **FR-029** | Telegram `15s` timeouts, `_safe_reply` retry, 1-line `handle_error`, `healthcheck()`, graceful shutdown | Implemented | `app/channels/telegram_channel.py` | `tests/test_telegram_channel.py`, `tests/test_channels_base.py` |
| **FR-030** | Discord Rich Embed `send_alert` + `ClaimNowView` + optional webhook fallback + derived store labels | Implemented | `app/channels/discord_channel.py`, `channels/formatting.py`, `ai/fallback.py` | `tests/test_discord_channel.py`, `tests/test_formatting.py` |
| **FR-031** | Discord 8 slash commands (`/ask`, `/latest`, `/steam`, `/epicgames`, `/gog`, `/help`, `/subscribe`, `/unsubscribe`), Rich Embed lists (`5` max), `suppress_embeds=True`, `<#ID>` pointer | Implemented | `app/channels/discord_channel.py`, `channels/formatting.py`, `core/repositories.py` | `tests/test_discord_channel.py`, `tests/test_discord_step8f.py`, `tests/test_formatting.py`, `tests/test_qa_catalog_regression.py` |
| **FR-032** | Discord non-privileged `Intents.default()`, `healthcheck()`, secret redaction | Implemented | `app/channels/discord_channel.py`, `app/core/logging.py` | `tests/test_discord_channel.py` |
| **FR-033** | Pluggable `Channel` ABC + `ChannelManager` + sequential per-channel fault isolation | Implemented | `app/channels/base.py`, `channels/manager.py`, `broadcast/dispatcher.py` | `tests/test_channels_base.py`, `tests/test_broadcast_dispatcher.py` |
| **FR-034** | `BroadcastDispatcher` `asyncio.Lock` + immutable `"sent"` `BroadcastLog` idempotency | Implemented | `app/broadcast/dispatcher.py`, `core/repositories.py`, `models/broadcast_log.py` | `tests/test_models.py`, `tests/test_subscribers.py`, `tests/test_broadcast_dispatcher.py` |
| **FR-035** | Backoff + jitter (`1s..30s`), `Retry-After` non-counting deferral (`>30s`), 1/sweep permanent error, abandon at `5` | Implemented | `app/broadcast/dispatcher.py`, `app/core/config.py` | `tests/test_broadcast_dispatcher.py` |
| **FR-036** | Flood guard (`48h` max age, `5/sweep`, oldest-first, `3.0s` pacing) + skip expired games | Implemented | `app/core/repositories.py`, `app/broadcast/dispatcher.py` | `tests/test_subscribers.py`, `tests/test_broadcast_dispatcher.py` |
| **FR-037** | Auto-broadcast after `inserted > 0`; `broadcast_now(..., retry_abandoned=True)` *(HTTP route Planned, Phase 4)* | Implemented (Service) | `app/broadcast/service.py`, `core/repositories.py`, `scheduler/jobs.py` | `tests/test_broadcast_dispatcher.py`, `tests/test_scheduler_and_expiry.py` |
| **FR-038** | Privacy-preserving `/subscribe` (platform IDs + store preferences only; honest DM-not-enabled reply) | Implemented | `app/core/repositories.py`, `models/subscriber.py`, `telegram_channel.py`, `discord_channel.py` | `tests/test_models.py`, `tests/test_subscribers.py`, `tests/test_telegram_channel.py`, `tests/test_discord_channel.py` |
| **FR-039** | Immediate hard-delete on `/unsubscribe` | Implemented | `app/core/repositories.py`, `telegram_channel.py`, `discord_channel.py` | `tests/test_models.py`, `tests/test_subscribers.py`, `tests/test_telegram_channel.py`, `tests/test_discord_channel.py` |
| **FR-040** | `AdminAlertService` threshold (`3`), cooldown (`900s`), recovery reset, Telegram admin delivery | Implemented | `app/broadcast/admin_alerts.py`, `telegram_channel.py`, `scheduler/jobs.py`, `broadcast/dispatcher.py` | `tests/test_admin_alerts.py`, `tests/test_scheduler_and_expiry.py`, `tests/test_broadcast_dispatcher.py` |
| **FR-041** | Optional email admin error alerts | **Not Implemented** | *(None — deferred as future work; Telegram admin alerts only)* | None |
| **FR-042** | Public `GET /api/games` & `GET /api/games/{game_id}` | Implemented | `app/api/games.py`, `schemas/game.py`, `core/repositories.py` | `tests/test_games_api.py` |
| **FR-043** | Public `/health` & `/api/health` (`disabled`/`ok`/`degraded` channels, `503` on DB failure) | Implemented | `app/api/health.py`, `schemas/health.py`, `channels/manager.py` | `tests/test_health.py` |
| **FR-044** | JWT admin guard + `GET /api/admin/channels/health` (`401` unauthenticated) | Implemented | `app/core/security.py`, `app/api/admin.py`, `schemas/health.py` | `tests/test_security.py`, `tests/test_admin_channels_api.py` |
| **NFR-001–013** | Latency, fast-path 0-Gemini UX, fallback 100%, shutdown order `scheduler -> Telegram -> Discord -> DB`, SQLite/MySQL portability | Implemented / **Partial (`NFR-009`, `011`)** | `main.py`, `core/`, `ai/`, `channels/`, `broadcast/`, `ingestion/`, `scripts/` | All `33` test files + [`docs/PHASE2_TEST_REPORT.md`](PHASE2_TEST_REPORT.md) |

---

## 5. Summary of Live-Test Evidence (Secrets & IDs Omitted)

All live runs were executed manually by the operator in Windows PowerShell against real Telegram, Discord, and Google Gemini sandboxes with zero tokens, webhook URLs, or numeric chat/channel/guild IDs logged here:

1. **API & Health Baseline (`ENABLE_TELEGRAM=false`, `ENABLE_DISCORD=false`):**
   - `GET /health` returned `status="ok"` and `"disabled"` channel states.
   - `GET /api/admin/channels/health` returned HTTP `401` without a Bearer token and HTTP `200` with detailed per-channel readiness snapshots when authenticated with a valid HS256 admin JWT.
2. **Telegram Live Verification (`ENABLE_TELEGRAM=true`):**
   - Channel broadcast delivered HTML giveaway cards with `send_photo`, inline `"Claim Now"` buttons, GamerPower attribution links (for API and `gamerpower.com` RSS items), unpadded UTC expiry dates, and AI-enriched summaries within the `10s` pre-send enrichment window (`Step 8c-1`).
   - Verified all `8` `setMyCommands` entries, case-insensitive `/steam`, `/epicgames`, `/gog`, `/latest`, multi-part splitting (capped at `6` items, `FreePlay Alerts` channel footer once at the end), `/subscribe` + immediate `/unsubscribe` hard-delete in `subscribers`, and private DM Q&A (including store-catalog consistency, greetings, and feedback phrases).
   - Running `scripts/live_broadcast_once.py` immediately after a sweep confirmed **`sent=0`** (zero duplicates).
   - Running `scripts/live_admin_alert_once.py` verified thresholded failure alerting and cooldown suppression to the configured admin chat without spamming.
3. **Discord Live Verification & Re-Test (`ENABLE_DISCORD=true`):**
   - `setup_hook()` synced all `8` slash commands (`/ask`, `/latest`, `/steam`, `/epicgames`, `/gog`, `/help`, `/subscribe`, `/unsubscribe`) cleanly to the configured dev guild.
   - Channel alerts posted Rich Embeds with persistent `"Claim Now"` link buttons and derived display store names without redundant `Store == Platform` clutter (`World of Tanks`, IndieGala, Stove, itch.io fixes).
   - Verified ephemeral `/help`, identical store list rendering across `/steam`, `/latest steam`, and `/ask "free steam"`, Rich Embed list replies eliminating link auto-unfurling, compact `"·"` metadata without trailing separators, `<#DISCORD_CHANNEL_ID>` channel pointer before the truthful disclaimer, `suppress_embeds=True` on plain link Q&A replies, `/subscribe` + `/unsubscribe`, and **`sent=0`** idempotency on repeat `live_broadcast_once.py --discord`.
4. **Live Duplicate Repair Verification (`scripts/dedup_existing.py`):**
   - Pre-repair dry-run identified the exact `2` duplicate API+RSS groups (`4` active rows: `Die Young` and `Will Glow the Wisp`).
   - Applying `--apply` (with atomic timestamped SQLite backup, `status="expired"` on duplicates, carried `"sent"` `BroadcastLog` rows, and `dedup.duplicate_merged` audit logs) reduced live active duplicate groups from **`2 -> 0`**. Subsequent live `live_ingest_once.py` reported **`inserted=0`** with **zero** channel re-sends.
5. **Live Stale-Offer Remediation (`scripts/expire_stale.py`, Step 8h):**
   - Comparing active live rows against real GamerPower/Epic/Steam store pages on 14 Dec 2026 revealed `6` stale giveaways out of `29` active rows (`20.7%`).
   - `scripts/expire_stale.py` dry-run flagged the exact `6` stale rows (`ids 1, 18, 23, 32, 34, 36`) and `5` active `DLC` RSS rows missing `end_date` (`ids 20, 21, 22, 24, 35`).
   - Applying `--apply` with Uvicorn stopped (creating an atomic timestamped SQLite backup, marking stale rows `status="expired"`, enriching the 5 DLC `end_date`s, writing `expired.missing_from_source` and `reconcile.source_snapshot` rows, preserving all `broadcast_logs`, and causing zero re-broadcasts) reduced live stale active offers from **`6 -> 0`** (`0/23`). A second dry-run showed `0` to expire / `0` to enrich, and two consecutive live ingestions reported `inserted=0` with the 4 lingering expired RSS items not reappearing.

---

## 6. Defects Found by Live Testing and How They Were Fixed

### Step 8c — Telegram Live Broadcast & DM Hardening
- **8c-1 Pre-broadcast enrichment starvation (`4d109ab`):** `enrich_pending(limit=5)` spent all 5 slots on older backlog rows (`id ASC`) before newly ingested giveaways broadcast as `"Template fallback"`. Fixed by adding `BROADCAST_ENRICH_TIMEOUT_SECONDS=10.0`, `GameSummarizer.enrich_game_ids()` targeting only the active sweep's pending games, and `AI_CALL_LOGS` visibility in `scripts/db_inspect.py`.
- **8c-2 Inaccurate footer disclaimers (`7ff1966`):** Guardrail refusals and template fallbacks showed `"Template fallback"` / `"AI-assisted response"`. Split into truthful three-tier disclaimers (`AI_DISCLAIMER`, `TEMPLATE_DISCLAIMER`, `REFUSAL_DISCLAIMER`).
- **8c-3 Over-aggressive title URL stripping (`626ad9c`):** Bare domain labels like `"(itch.io)"` in titles were replaced with `"[link removed]"`. Refined `URL_PATTERN` in `guardrails.py` to strip only URLs with scheme, `www.`, or path/query/fragment markers.
- **8c-4 Telegram resilience & timeouts (`34ff4c8`):** Registered 1-line secret-redacting `handle_error`, added configurable `15.0s` connect/read/write timeouts (`TELEGRAM_*_TIMEOUT_SECONDS`), and added `_safe_reply` single-retry wrapper so reply timeouts never crash handlers.
- **8c-5 Conversational polish & date readability (`2352ce6`):** Added zero-AI friendly greetings (`/help` hint) and vague-catalog hints (`/latest` hint) in Telegram DM + Discord `/ask`, and formatted Q&A dates as `"December 14, 2026 23:59 UTC"`.

### Step 8d — DM Q&A & `/ask` Catalog Completeness
- **8d-1 Non-deterministic AI catalog omissions (`1e1d409`):** Added `backend/app/ai/catalog_intent.py` (`detect_catalog_intent`) + deterministic DB-backed catalog replies across `GroundedQA`, Telegram DM, and Discord `/ask` (`0` Gemini calls, exact counts, store-specific empty messages, `TEMPLATE_DISCLAIMER`).
- **8d-2 Unscoped AI catalog truncation (`821ea8d`):** Added `GameRepository.list_all_active(limit=200)`, compact `<active_catalog_index>` + top-8 relevant `<game_metadata>`, and `_has_mismatched_count` hallucination post-check.
- **8d-3 False `off_topic` rejections on store names (`817a511`):** Fixed `"New steam games"` false positive via `has_store_or_platform_term` pre-check and `false_off_topic` post-check.
- **8d-4 Feedback/correction phrases marked off-topic (`f2ebb38`):** Added `match_feedback_phrase` (`"those are wrong"`, `"thanks"`, etc.) with polite verification reply and `REFUSAL_DISCLAIMER` (`0` Gemini calls).
- **8d-5 Multi-store regression suite (`64603eb`):** Added 30-game multi-store regression tests (`tests/test_qa_catalog_regression.py`) and 10 Step 8d cases to `scripts/eval_ai.py` (`45` total cases).

### Step 8e — Telegram Store Commands, Splitting & Channel Pointer
- **8e-1 Store commands & case-insensitivity (`0285704`):** Added `/steam`, `/epicgames`, `/gog` routed identically with `/latest <store>` and DM queries via PTB's case-insensitive `CommandHandler`.
- **8e-2 Startup bot menu & help alignment (`b5c412e`):** Updated `/start` & `/help` text and added fault-isolated startup `setMyCommands` for all 8 lowercase commands.
- **8e-3 Configurable Telegram list size (`f22b40a`):** Added `TELEGRAM_LIST_MAX_ITEMS=6` with `"Showing X of Y..."` notes (keeping Discord separate).
- **8e-4 Balanced HTML multi-part list splitting (`95f3185`):** Added `format_telegram_game_list_parts` (`<=3900` split budget, `<=3` parts, summary-shortening ladder, `TELEGRAM_SPLIT_PAUSE_SECONDS=0.4`) and sequential fail-stop delivery.
- **8e-5 Config-only `FreePlay Alerts` channel footer (`3a32b74`):** Added `resolve_telegram_channel_url` (`^@[A-Za-z][A-Za-z0-9_]{4,31}$` or strict `TELEGRAM_CHANNEL_URL` `https://t.me/...`, plain text fallback) placed once on the final part.
- **8e-6 URL rule docs (`a88dabd`):** Documented formatter-only outbound URL rules in `formatting.py`, `README.md`, and `docs/PROGRESS.md`.
- **8e-7 Step 8e verification suite (`f37506c`):** Added end-to-end tests in `tests/test_telegram_step8e.py`.

### Step 8f — Discord Commands, Anti-Unfurl Embeds & Polish
- **8f-1 Discord store slash commands & setting (`ac4e957`):** Added `/steam`, `/epicgames`, `/gog` synced to `DISCORD_GUILD_ID`/globally with `DISCORD_LIST_MAX_ITEMS=5`.
- **8f-2 Ephemeral `/help` command (`9b20f81`):** Added ephemeral `/help` listing all 8 commands, privacy guarantees, and AI verification notice.
- **8f-3 Rich Embed lists & link suppression (`8010f72`):** Rendered all Discord list replies as Rich Embeds (`<=2` embeds) and set `suppress_embeds=True` on plain-content link replies.
- **8f-4 Discord three-tier disclaimer parity (`9ac3f8a`):** Aligned Discord lists and Q&A replies with `AI_DISCLAIMER`, `TEMPLATE_DISCLAIMER`, and `REFUSAL_DISCLAIMER`.
- **8f-5 Clean compact `"·"` list formatting (`1e42db3`):** Replaced mixed separators and dangling dashes when worth/platform/end-date are missing.
- **8f-6 Config-only `<#CHANNEL_ID>` pointer & mention hardening (`b4564b3`):** Added strict numeric `DISCORD_CHANNEL_ID` footer pointer and neutralized untrusted `<#ID>` channel mentions in user/game text.
- **8f-7 Docs update (`8e039b9`):** Synced `README.md`, `docs/SRS.md`, `docs/diagrams/01_use_case.md`, and `docs/PROGRESS.md`.
- **8f-8 Step 8f verification suite (`a6fb843`):** Added end-to-end Discord tests in `tests/test_discord_step8f.py`.

### Step 8g — Cross-Source Dedup, Display Polish & Date Guardrail
- **8g-1 API+RSS cross-source dedup (`1df60c0`):** Added `(itchio)`/`(Stove)` normalization, specific-store precedence over `pc`/`drm-free`, non-sentinel `extract_gamerpower_slug` (`/open/<slug>` ↔ `/<slug>`), `stores_are_compatible` bridge, active-first multi-key lookup, and non-reactivation guard for merged duplicates with zero DDL changes.
- **8g-2 Duplicate repair CLI (`1dbf8ec`):** Added `scripts/dedup_existing.py` (dry-run default, Uvicorn/lock guard, atomic `backups/freeplay-<UTC>.db` copy, single transaction, `"sent"` preservation, `status="expired"` + `dedup.duplicate_merged` `AuditLog`).
- **8g-3 Derived display store labels & filter parity (`5ee0130`):** Derived clean `IndieGala`/`Stove`/`itch.io` display labels from title suffixes on generic stores, hid redundant `Store == Platform`, and kept filters compatible with both legacy generic rows and new normalized rows.
- **8g-4 `end_date`-only summarizer guardrail & `scripts/resummarize.py` (`024afaa`):** Prohibited copying description dates (`DUNK Dec 6`), added `has_ungrounded_summary_date` validation + render shield, and added dry-run-default `scripts/resummarize.py`.
- **8g-5 Unpadded UTC day format (`3953f99`):** Removed leading zeros from UTC day numbers (`"January 9, 2027 23:59 UTC"`) consistently across cards, lists, prompts, and fallbacks.
- **8g-6 Traceability & Defence docs (`4f1b267`):** Documented root causes, single-source test gaps, and `2 -> 0` repair counts in `docs/SRS.md` and `docs/PROGRESS.md`.

### Step 8h — Stale-Offer Remediation & Complete-Snapshot Reconciliation
- **Root Cause & Real-World Comparison (14 Dec 2026):** Manual verification against real Epic Games Store, Steam, and GamerPower pages uncovered **`6` stale active rows out of `29` (`20.7%`)**: `Dying Light - Hellraid` (`id=34`, RSS-sourced item already expired on GamerPower while still lingering in `rss/pc`, where `4` of `12` RSS items were already expired), `Dying Light: The Beast - Action Hero Essentials` (`id=32`, disappeared from CheapShark `$0` deals and now `$7.00` on Epic), `DUNK Playtest` (`id=18`, `end_date=None`, whose `"until December 6"` description clue had only been suppressed in summaries rather than treated as an expiry signal when unconfirmed), plus `3` older API giveaways (`ids 1, 23, 36`) that vanished from GamerPower's active list with `end_date=None`. Why mocks missed it: unit tests had no complete-list absence check, and `GamerPowerSource` (`?type=game`) omitted `5` active `DLC` RSS offers (`ids 20, 21, 22, 24, 35`) from its API list. **Before / after live counts:** **`6` stale active rows of `29` (`20.7%`) → `0` of `23` (`0.0%`)**, plus **`5`** DLC `end_date`s backfilled.
- **8h-a Complete-Snapshot Reconciler, Enrichment & Circuit-Breaker (`3d80734`):** Captured complete `?platform=pc` (all active PC types including `Game`, `DLC`, `Loot`, `Beta`) and CheapShark `$0` snapshots into zero-DDL `reconcile.source_snapshot` `AuditLog` entries; implemented two-miss scheduler expiry (`expired.missing_from_source`), non-overwriting `end_date` enrichment, empty/anomalous-drop guards, AND-gated `>30%` AND `>RECONCILE_MAX_EXPIRE_ABS=10` circuit-breaker with `AdminAlertService`, `AuditLogRepository.list_operational()` filtering, and `58/58` `.env.example` parity.
- **8h-b Human-Reviewed Remediation CLI (`7aa90b0`):** Added `scripts/expire_stale.py` (dry-run default using one official snapshot pair; `--apply` verifies Uvicorn/SQLite stopped, creates atomic `backups/freeplay-<UTC>.db`, expires stale rows & fills `end_date`s in one transaction, preserves `broadcast_logs`, never triggers re-broadcasts, and excludes `dedup.duplicate_merged`).
- **8h-c1 RSS API-Confirmation Rule (`2ebf565`):** Skipped unconfirmed RSS entries when a valid GamerPower `?platform=pc` snapshot exists (`ingest.skipped_unconfirmed_rss`), allowed outage/empty-snapshot RSS inserts only as hidden unconfirmed rows, and blocked RSS reactivation of already-expired rows.
- **8h-c2 Past-Date Description Hint & Shared `VisibilityContext` (`cfbc07e`):** Added `app/core/visibility.py` (`extract_past_description_deadline` catching DUNK `"until December 6"` without false positives on `"March into battle"` / future / rollover phrases, plus ONE shared `VisibilityContext` evaluator) wired consistently across `GameRepository.list_games(active_only=True)`, `GameRepository.list_all_active`, `BroadcastLogRepository.list_pending_games_for_channels`, and `BroadcastDispatcher._deliver_game_to_channel`.
- **8h-c3 End-to-End Stale-Offer Suite (`1f2211b`):** Added `tests/test_stale_offer_e2e.py` proving `/api/games`, Telegram, Discord, Q&A `<active_catalog_index>`, and `BroadcastDispatcher` emit zero stale, unconfirmed, or suspect rows after reconciliation and handle API outages, empty `201`, and `>30% + >10` circuit-breaker aborts safely.

### Step 8i v3 — Offer Classification, Eastern Timezone Fix & List Ranking
- **Observed Live Defect (15 & 18 Dec 2026):** Pure newest-`first_seen` ordering buried full games behind playtests and DLC (`/latest` showed `Giveaway Alerts Chrome Extension` as #2 and 3 playtests ahead of keys/DLC; `/steam` showed 3 playtests first, then DLC, then `Dwarven Realms` key). Non-game rows (`ids 40, 42`) were cleaned up via `scripts/cleanup_non_games.py --apply` on 18 Dec (`audit_logs` `154–155`, `cleanup.non_game_expired`), leaving **`22`** active rows.
- **Timezone Discovery (8/8 Live API/RSS Pairs):** Comparing GamerPower API `published_date` against GamerPower RSS `<pubDate>` across 8 matched giveaways revealed an exact **`+5.0` hour** EST offset on every pair (e.g., `bebok-invasion-xbox-giveaway`: API `'2026-12-19 18:55:28'` vs RSS `'Sat, 19 Dec 26 23:55:28 +0000'`). GamerPower API timestamps are naive **US Eastern Time (`America/New_York`, UTC-5 EST / UTC-4 EDT)** while RSS `<pubDate>` is explicit UTC. Normalized via `ZoneInfo("America/New_York")` (with UTC-5 fallback) in `parse_gamerpower_published_date()` so API and RSS timestamps compare equal in UTC.
- **30-Entry Scrubbed Fixture Agreement (`backend/tests/fixtures/gamerpower_scrubbed_30.json`):** Heuristic-vs-API agreement rate is **`28/30` (`93.3%`)** with `2` logged `classifier_disagreement` cases:
  1. `id=3890` `Epic Extras (Epic Games) Giveaway` — API `DLC` vs heuristic `full_game_store` (title omits DLC/add-on cue)
  2. `id=3849` `Kettlebell: Inferno Hotel Afterimage Effect Key Giveaway` — API `DLC` vs heuristic `full_game_key` (effect key without explicit `"DLC"` text)
- **Commits (`1a`–`5`):**
  - `1c9150e` / `bef427d`: initial classifier, `non_game` ingestion/visibility exclusion, and `scripts/cleanup_non_games.py`.
  - `52d450b` (**1a**): swapped default `OFFER_RANK_ORDER` (`full_game_key` before `store_content`), strict all-7-once startup validation, added `LIST_STORE_TIEBREAK`, `LIST_ORDER_WITHIN_RANK`, default `LIST_SORT_MODE=newest`, `"DLC (needs base game)"`, `in-game goodies` regex (`62/62` `.env.example` parity).
  - `e6de171` (**1b**): UTC `published_date` parsing, compact `reconcile.source_snapshot` (`entry_published_by_id` + `slug_to_id`, zero DDL, no duplicated slug maps) + `reconcile.rss_published`, `VisibilityContext.get_listed_time()`, `listed_time`/tie-break sorting in `rank_offers()`.
  - `a93b6fe` (**2**): wired `GameRepository.list_ranked_games()`, `GameRead` computed fields, `GET /api/games` (`sort=best|newest|ending`, `category=`), `build_compact_game_index` category fields + `QA_SYSTEM_INSTRUCTION`, Telegram/Discord `_reply_game_list` (broadcast alerts untouched).
  - `4a2e0cf` (**3**): category tags, `"Also available"` footer hints, category-word filters (`/latest playtests`, `/latest steam keys`, `"dlc"`, `"keys"`, `"betas"`), `pure_newest` mode for `GET /api/games?sort=newest`, guardrail terms (`betas/trials/demos/early access`), concise `build_list_template_summary()`.
  - `63dcb5f` (**4**): read-only `scripts/explain_ranking.py` + `tests/test_explain_ranking_script.py`.
  - `24c1ab2` (**5**): `gamerpower_scrubbed_30.json`, `tests/test_step8i_v3.py`, and +10 `ranking_category` cases in `scripts/eval_ai.py` (`55` total cases).

---

## 7. Known Limitations

1. **Gemini Free-Tier Quota & Data Privacy:** Default `GEMINI_MODEL=gemini-3.5-flash-lite` operates under Google AI Studio free-tier limits (`15 RPM / 500 RPD`, enforced via `GeminiRpmLimiter` + `429` cooldown circuit-breaker). Prompts submitted to the free tier may be used by Google to improve its products; FreePlay transmits only public game metadata and gaming questions (never PII, chat IDs, or secrets).
2. **Single Uvicorn Worker Requirement:** `GeminiRpmLimiter`, `429` cooldown timestamps, `/api/chat` and bot `SlidingWindowRateLimiter` instances, `AdminAlertService` failure counters, `BroadcastDispatcher._lock`, `APScheduler`, and Telegram long-polling all reside in-process. Running `--workers > 1` or `--reload` with bots enabled is unsupported (`409 Conflict` / split quotas).
3. **Individual Subscriber DM Push Alerts Deferred (`FR-038`):** `/subscribe` stores privacy-safe `(platform, chat_id)` and store filters cleanly, while automated Phase 3 alerts broadcast only to configured Telegram/Discord channels. Direct per-user DM notifications remain future work (truthfully disclosed in `/subscribe` replies).
4. **SQLite Tested Only (MySQL-Ready via `DATABASE_URL`, Untested):** All schemas (`UTCDateTime`, `String(64)` SHA-256 `claim_url_hash`) are designed for SQLite and MySQL, but all `387` automated tests and live runs executed against SQLite (`DATABASE_URL=sqlite:///./freeplay.db`); live MySQL with `PyMySQL` has not yet been tested (`NFR-011` Partial).
8. **Snapshot Audit-Row Retention (Future Work):** `reconcile.source_snapshot` (~9.5 KB per poll) and `reconcile.rss_published` rows accumulate in `audit_logs` without automatic pruning; scheduled pruning should be added before multi-month server hosting.
5. **No In-Request Per-Source HTTP Retry or Rate-Limiter Loop (`FR-005` Partial):** `GamerPowerSource`, `CheapSharkSource`, and `RSSSource` enforce `10.0s` timeouts, custom `User-Agent`, and `SourceFetchError` isolation across 30-minute polling intervals, but lack an internal per-request retry/backoff loop or per-source HTTP rate-limiter inside the source adapters.
6. **Email Admin Alerts Not Implemented (`FR-041`):** Thresholded error alerts deliver exclusively via Telegram (`TELEGRAM_ADMIN_CHAT_ID`); SMTP/email admin notifications are unimplemented and remain future work.
7. **Sequential Per-Game Broadcast Fan-Out:** `BroadcastDispatcher` delivers each game sequentially across enabled channels to avoid SQLite write-lock contention and preserve `3.0s` pacing, trading off higher sweep latency if a single channel stalls or backs off up to `BROADCAST_RETRY_MAX_SECONDS=30.0s`.
