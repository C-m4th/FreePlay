# FreePlay — AI-Powered Free PC Game Alert & Broadcasting System

**Course:** TICT3153 Software Engineering, University of Vavuniya  
**Student:** M G C M Fernando (`2022ICTS52`)  
**Showcase:** ICT Expo 5.0 (Final Deadline: 23 December 2026)  
**Repository:** https://github.com/C-m4th/FreePlay.git

FreePlay aggregates limited-time free PC game giveaways exclusively from **official and permitted APIs/feeds**, enriches them using Google Gemini AI (with deterministic fallback templates when AI is unavailable or unconfigured), and broadcasts alerts across a Web Portal and official messaging channels.

---

## Compliance & Hard Constraints

- **Official Data Sources Only:** GamerPower public API, CheapShark API, and configurable official RSS feeds (`feedparser`).
- **Zero Scraping & Zero Unofficial Wrappers:** No HTML scraping (`BeautifulSoup`, `Selenium`, `Playwright`, `Scrapy`) and no unofficial WhatsApp emulators (`baileys`, `whatsapp-web.js`).
- **Mandatory Attribution & Alert/List URL Rule:** Visible active hyperlink attribution to [GamerPower](https://www.gamerpower.com) wherever GamerPower data is displayed, and CheapShark outbound links routed via `https://www.cheapshark.com/redirect?dealID=...`. The **only** outbound URLs and clickable channel pointers permitted in alerts and game lists are: the stored `claim_url` per game, plus static links/pointers owned by the deterministic formatter — GamerPower attribution (`https://www.gamerpower.com` when `game.source == "gamerpower"` or for RSS items from a `gamerpower.com` feed), the Telegram `FreePlay Alerts` channel link (built strictly from valid `TELEGRAM_CHANNEL_ID` `@username` or `TELEGRAM_CHANNEL_URL` `https://t.me/...`), and the Discord channel pointer (`<#DISCORD_CHANNEL_ID>` built strictly from numeric `DISCORD_CHANNEL_ID`, omitted if unset/non-numeric, with untrusted `<#ID>` mentions neutralized). AI and user text remain strictly limited to `claim_url`.
- **No Auto-Claiming:** Never claims or purchases games on behalf of users; never links to pirated, cracked, or grey-market keys.

---

## Quick Start for Evaluators (Fresh Clone — Windows PowerShell)

Verify prerequisites first: **Python `3.13`** (`py -3.13 --version`) and **Node.js `>= 22.12.0`** (`node --version`; tested on `v24.19.0` / `npm 11.17.0`).

```powershell
# 1. Create the Python 3.13 virtualenv and install pinned backend dependencies
cd backend
py -3.13 -m venv .venv
.\.venv\Scripts\pip.exe install -r requirements.txt
# Optional exact transitive lock (clean-machine reproducibility):
# .\.venv\Scripts\pip.exe install -r requirements.txt -c requirements.lock

# 2. Create backend\.env from template and generate local secrets
Copy-Item .env.example .env
.\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_hex(32))"
.\.venv\Scripts\python.exe ..\scripts\make_admin_hash.py
# Paste the generated values into JWT_SECRET_KEY and ADMIN_PASSWORD_HASH in backend\.env
# (Set ADMIN_USERNAME=admin or your chosen operator username.
#  Outside DEMO_MODE=true, FastAPI refuses to start with the placeholder JWT_SECRET_KEY.)

# 3. Install pinned frontend dependencies and build frontend\dist
cd ..\frontend
npm ci
npm run build

# 4. Seed the SEPARATE fictional demo database (never touches backend\freeplay.db)
cd ..
backend\.venv\Scripts\python.exe scripts\seed_demo.py --reset

# 5. Start the entire demo portal in ONE command
.\scripts\run_demo.ps1
```

Open **http://127.0.0.1:8000** in your browser. You will see the `"Demo data — not real offers"` banner, 25 fictional giveaways across all 6 category tabs and 8 store chips (with 3 active offers intentionally left unsent for Broadcast Now demos), local SVG artwork (no external hotlinks), and the working offline **Ask FreePlay** chat widget. Press `Ctrl+C` to stop.

> **Before each usability study session day:** run `.\scripts\run_demo.ps1 -Reseed` (optional: `-SoonestHours 12`, default `12`, must stay `< 24`) so the soonest full game's live **seconds countdown** stays fresh all session and the terminal prints the **FreePlay Demo Answer Key** (soonest full game, Epic DLC needing base game, key giveaways, playtests, trials, Xbox item, and unsent Broadcast Now rows with exact UTC end times).

### Three Run Modes (Windows PowerShell)

The **demo database path** is set by `DATABASE_URL=sqlite:///./freeplay_demo.db` (inside `scripts/run_demo.ps1`, without modifying `backend/.env`) and defaults to `backend\freeplay_demo.db` in `scripts/seed_demo.py` (overridable via `--db-path`). `seed_demo.py` **hard-refuses** any path named `freeplay.db` (exit code `2`).

| Mode | Database | Scheduler / Ingestion / Enrichment | Bots / Live Send | Command (from repo root) |
| :--- | :--- | :--- | :--- | :--- |
| **1. Real Data** | `backend\freeplay.db` | Enabled (`ENABLE_SCHEDULER=true`) | Controlled by `ENABLE_TELEGRAM` / `ENABLE_DISCORD` in `backend\.env` | `cd backend; .\.venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port 8000` |
| **2. Offline Demo** *(recommended for evaluators & backup video)* | `backend\freeplay_demo.db` | **Forced OFF** (`DEMO_MODE=true`) | **Forced OFF** (`DEMO_ALLOW_LIVE_SEND=false`; live send API blocked / HTTP `409`) | `.\scripts\run_demo.ps1` *(add `-Reseed` to recreate demo DB)* |
| **3. Live Demo (Test Channels)** | `backend\freeplay_demo.db` | **Forced OFF** (`DEMO_MODE=true`) | Enabled only when `ENABLE_TELEGRAM`/`ENABLE_DISCORD=true` in `.env` (**capped at 3 games/call**) | `.\scripts\run_demo.ps1 -AllowLiveSend` |

> **Single Uvicorn worker only:** Never pass `--workers > 1` or `--reload` when bots or schedulers are active.

---

## Monorepo Architecture Layout

```text
Free Play/
├── backend/
│   ├── app/
│   │   ├── main.py             # FastAPI app factory, lifespan, CSP/security headers, SPA 404 fallback
│   │   ├── core/               # config.py, logging.py (secret redaction), db.py, security.py, display.py, ranking.py, visibility.py
│   │   ├── models/             # SQLAlchemy 2.x models (Game, Subscriber, BroadcastLog, AICallLog, AuditLog)
│   │   ├── schemas/            # Pydantic v2 schemas (incl. GameRead display fields, facets, portal config)
│   │   ├── ingestion/          # Official source adapters, normalizer, dedup, reconciler
│   │   ├── ai/                 # Gemini client, summarizer, grounded Q&A, guardrails, fallback
│   │   ├── channels/           # Channel interface + Telegram & Discord plugins
│   │   ├── broadcast/          # Isolated multi-channel fan-out dispatcher + admin alerts + DEMO guards
│   │   ├── api/                # REST routers (health, portal, games, chat, admin/channels/health)
│   │   └── scheduler/          # APScheduler 3.x poll/expire/enrich/broadcast jobs
│   ├── tests/                  # Automated pytest suite (424 offline tests)
│   ├── .env.example            # Environment configuration template (69 settings)
│   ├── pytest.ini
│   ├── requirements-dev.txt    # Dev-only tools (ruff, pytest-cov, freezegun)
│   ├── requirements.lock       # Locked clean-machine transitive versions
│   └── requirements.txt        # Exact Python 3.13-compatible package pins
├── frontend/                   # React 19 + Vite 8 + Tailwind 4 + TypeScript portal (32 Vitest tests)
│   ├── public/demo-images/     # 6 self-hosted SVG placeholder banners for DEMO_MODE
│   └── src/                    # HomePage, AdminLoginPage, AdminDashboardPage, RequireAdmin, GameCard, ChatWidget, StatusPanel, BroadcastLogTable, BroadcastNowPanel
├── docs/                       # SRS, FRONTEND.md, PROGRESS.md, Mermaid diagrams, PHASE2/PHASE3 test reports
│   └── diagrams/
├── scripts/                    # run_demo.ps1, seed_demo.py, eval_ai.py, explain_ranking.py, dedup/expire/cleanup CLIs
├── .gitignore
└── README.md
```

---

## Backend Dependency Rationale (Python 3.13.17 Verified)

| Package | Pinned Version | Why It Is Needed |
| :--- | :--- | :--- |
| `fastapi` | `0.165.1` | Core REST API framework with typed Pydantic v2 validation and OpenAPI docs. |
| `uvicorn` | `0.55.0` | ASGI server to run FastAPI locally and in production. |
| `opentelemetry-api` | `1.45.3` | Pins `fastapi==0.165.1` transitive telemetry dependency (`1.46.0` breaks `fastapi.telemetry._asgi`). |
| `SQLAlchemy` | `2.1.9` | Parameterized ORM supporting SQLite (default) and MySQL via `DATABASE_URL`. |
| `pydantic` | `2.14.4` | Strict request, response, and AI structured-output schema validation. |
| `pydantic-settings` | `2.16.4` | Typed `.env` configuration loader with startup validation. |
| `python-dotenv` | `1.2.4` | Loads local `.env` files cleanly. |
| `PyJWT` | `2.15.1` | HS256 JSON Web Token creation and verification for Admin endpoints. |
| `pwdlib[argon2]` | `0.4.2` | Argon2id password hashing compatible with Python 3.13 (replaces deprecated `passlib`/`crypt`). |
| `httpx` | `0.28.1` | Async HTTP client for FastAPI `TestClient` and official API polling (`GamerPower` / `CheapShark`). |
| `feedparser` | `6.0.14` | Parses official RSS/Atom giveaway feeds cleanly without HTML scraping. |
| `APScheduler` | `3.11.3` | Stable 3.x `AsyncIOScheduler` for periodic polling, expiry, and broadcasting (avoids 4.x alpha). |
| `google-genai` | `3.7.0` | Official Google Gemini SDK (`from google import genai`) supporting Pydantic structured outputs. |
| `python-telegram-bot` | `22.8` | Official async Telegram Bot API (`v21+`) for channel alerts, inline buttons, and DM Q&A. |
| `discord.py` | `2.7.1` | Official Discord API library for rich channel embeds and slash commands. |
| `aiohttp` | `3.14.5` | Direct async HTTP dependency required by `discord.py` (`Webhook.from_url`). |
| `audioop-lts` | `0.2.2` | Python 3.13 compatibility shim required by `discord.py` (stdlib `audioop` removed in PEP 594). |
| `pytest` / `pytest-asyncio` / `respx` | `9.2.0` / `1.5.0` / `0.23.1` | Unit, integration, async, and mocked-HTTP (`respx`) test suite. |
| *(Dev-only)* `ruff` / `pytest-cov` / `freezegun` | `0.17.6` / `7.1.0` / `1.5.5` | Optional dev tools in `backend/requirements-dev.txt` for linting, coverage, and future-date clock verification (`FREEPLAY_FREEZE_UTC`). |

---

## Phase 2 — AI Layer

Modules in `backend/app/ai/`: `client.py` (Gemini SDK wrapper, typed errors), `schemas.py` (strict Pydantic outputs + JSON parsing), `guardrails.py` (prompt-injection, URL allow-list, off-topic), `prompts.py`, `fallback.py` (deterministic templates), `disclaimer.py`, `summarizer.py`, `qa.py` (grounded Q&A), `telemetry.py` (AI call logging to `ai_call_logs`).

| Fallback reason | Cause |
| :--- | :--- |
| `missing_api_key` | `GEMINI_API_KEY`/`GEMINI_MODEL` not set (no SDK call is made) |
| `quota_exceeded` (`client_rpm_limit:*`, `minute_quota:*`, `daily_quota:*`, `cooldown_active:*`) | Client RPM budget, `429` quota error, or active cooldown circuit-breaker |
| `timeout`, `server_error`, `auth_error`, `client_error`, `network_error` | Gemini/API failure |
| `empty_response`, `invalid_json`, `schema_validation` | Output not valid strict JSON for the schema |
| `output_guardrail`, `ungrounded_answer` | Output contained injection text/secret, or cited metadata that is absent |
| `blocked:prompt_injection`, `blocked:off_topic`, `no_context` | Guardrail decisions (no model call) |

### `POST /api/chat`

```powershell
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/chat -ContentType "application/json" `
  -Body '{"question":"When does it end?","game_id":1}'
```

Response: `{answer, status, game_ids, is_fallback, disclaimer}` where `status` is `answered`, `not_in_metadata`, `off_topic` or `blocked`. Errors: `404` unknown `game_id`, `422` invalid body (empty or over 500 chars), `429` rate limit (`CHAT_RATE_LIMIT_PER_MINUTE`). Every answer ends with the AI-assisted/automated disclaimer.

### Free-Tier Quota Protection & Privacy Note

- **Default Model (`gemini-3.5-flash-lite`):** Selected as the default in `backend/.env.example` because the Google AI Studio free tier allows **15 requests/min and 500 requests/day** on `gemini-3.5-flash-lite` (vs. 5 requests/min and 20 requests/day on `gemini-3.8-flash`).
- **Per-Process RPM Limiter (`GEMINI_MAX_RPM`):** Defaults to `12` RPM (`0` disables) with `GEMINI_SUMMARY_RESERVED_RPM=3` reserved for background summarization so chat bursts cannot starve scheduler enrichment. This limiter is **in-memory per process and assumes a single Uvicorn worker**.
- **429 Cooldown Circuit-Breaker:** On HTTP `429` / `RESOURCE_EXHAUSTED`, calls route straight to deterministic templates for `GEMINI_COOLDOWN_SECONDS=60` (per-minute limits) or `GEMINI_DAILY_COOLDOWN_SECONDS=600` (when the error indicates a daily quota limit).
- **DB-Backed Summary Reuse:** `GameSummarizer` skips Gemini when `game.ai_summary` is already stored with `ai_is_fallback=False`, and only retries stored fallback summaries once cooldown is inactive.
- **Free-Tier Privacy Note:** On the Google AI Studio free tier, prompts and responses sent to Gemini may be used by Google to improve its products. FreePlay strictly limits Gemini payloads to public game giveaway metadata and user gaming questions — never sending PII, emails, phone numbers, chat IDs, or secrets.

### AI Evaluation Benchmark

```powershell
backend\.venv\Scripts\python.exe scripts\eval_ai.py                              # offline (template fallback), writes docs\ai_eval_report.md + docs\ai_eval_results.csv
backend\.venv\Scripts\python.exe scripts\eval_ai.py --live --throttle-seconds 4.5  # real Gemini (15 RPM safe)
```

---

## Phase 3 — Messaging Channels & Broadcast Dispatcher

- **Sequential Per-Game Fan-Out (Latency Trade-Off):** `BroadcastDispatcher` delivers each game sequentially across enabled channels inside isolated `try/except` blocks rather than firing concurrent DB writes across channels. This prevents SQLite `database is locked` contention and enforces predictable `BROADCAST_SEND_DELAY_SECONDS` (`3.0s`) flood-guard pacing, at the cost of higher worst-case sweep latency if one channel stalls or backs off up to `BROADCAST_RETRY_MAX_SECONDS` (`30s`) before the next channel runs.

### Manual Live Test (Windows PowerShell)

Run all commands from `backend\` using a **single Uvicorn worker** (never `--workers > 1` or `--reload` with live bots). Stop Uvicorn (`Ctrl+C`) before running the one-shot Telegram/Discord scripts so two Telegram pollers do not trigger `409 Conflict`.

1. **Baseline (`ENABLE_TELEGRAM=false`, `ENABLE_DISCORD=false`):**
   ```powershell
   .\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
   ```
   In a second PowerShell window (`cd backend`):
   ```powershell
   Invoke-RestMethod -Uri "http://127.0.0.1:8000/health" | ConvertTo-Json -Depth 4
   try { Invoke-RestMethod -Uri "http://127.0.0.1:8000/api/admin/channels/health" } catch { $_.Exception.Response.StatusCode.value__ }
   $token = .\.venv\Scripts\python.exe -c "from app.core.config import get_settings; from app.core.security import create_access_token; print(create_access_token('admin', get_settings()))"
   Invoke-RestMethod -Uri "http://127.0.0.1:8000/api/admin/channels/health" -Headers @{ Authorization = "Bearer $token" } | ConvertTo-Json -Depth 4
   Remove-Variable token
   ```
2. **Stage A — Telegram First (`ENABLE_TELEGRAM=true`, `ENABLE_DISCORD=false`):**
   - Start Uvicorn, verify `/health` shows `telegram: "ok"`, and test `/start`, `/help`, `/latest` (default 6 items via `TELEGRAM_LIST_MAX_ITEMS`, multi-part splitting with `TELEGRAM_SPLIT_PAUSE_SECONDS=0.4` across up to 3 messages, and config-only `FreePlay Alerts` footer from `TELEGRAM_CHANNEL_ID` / `TELEGRAM_CHANNEL_URL`), `/steam`, `/epicgames`, `/gog`, `/subscribe steam`, private DM Q&A, and `/unsubscribe`.
   - Stop Uvicorn (`Ctrl+C`), then run one ingestion + broadcast cycle and inspect SQLite (never prints secrets):
   ```powershell
   .\.venv\Scripts\python.exe ..\scripts\live_ingest_once.py
   .\.venv\Scripts\python.exe ..\scripts\live_broadcast_once.py
   .\.venv\Scripts\python.exe ..\scripts\db_inspect.py
   .\.venv\Scripts\python.exe ..\scripts\live_broadcast_once.py   # confirm sent=0 (zero duplicates)
   ```
3. **Stage B — Add Discord (`ENABLE_DISCORD=true`):**
   - Start Uvicorn (`setup_hook()` syncs all 8 slash commands to `DISCORD_GUILD_ID` when set, or globally otherwise; press `Ctrl+R` in Discord Desktop/Web if the slash-command picker still shows old commands), verify `/health` shows both `"ok"`, and test `/help` (ephemeral), `/latest [store]`, `/steam`, `/epicgames`, `/gog` (default 5 items via `DISCORD_LIST_MAX_ITEMS`, Rich Embed lists up to 2 embeds with compact `·` lines and `<#DISCORD_CHANNEL_ID>` pointer), `/ask` (catalog queries render as Rich Embeds with 0 Gemini calls; plain link replies send with `suppress_embeds=True`), `/subscribe`, and `/unsubscribe`.
   - Stop Uvicorn (`Ctrl+C`), then run one broadcast cycle with `--discord` (waits for Discord Gateway readiness) and re-check for zero duplicates:
   ```powershell
   .\.venv\Scripts\python.exe ..\scripts\live_broadcast_once.py --discord
   .\.venv\Scripts\python.exe ..\scripts\db_inspect.py
   .\.venv\Scripts\python.exe ..\scripts\live_broadcast_once.py --discord   # confirm sent=0 (zero duplicates)
   ```
4. **Admin Alert Once Without Spamming (`ENABLE_TELEGRAM=true` + `TELEGRAM_ADMIN_CHAT_ID` set, Uvicorn stopped):**
   ```powershell
   .\.venv\Scripts\python.exe ..\scripts\live_admin_alert_once.py
   ```

> **Tip (`BROADCAST_MAX_AGE_HOURS`):** Scheduled/one-shot broadcasts enforce the flood guard (`BROADCAST_MAX_AGE_HOURS=48`, `BROADCAST_MAX_PER_SWEEP=5`, oldest-first, `3s` pacing). If existing games in `freeplay.db` are older than 48 hours during manual testing, either ingest fresh giveaways with `live_ingest_once.py` or temporarily raise `BROADCAST_MAX_AGE_HOURS` (and optionally set `BROADCAST_MAX_PER_SWEEP=2` for a small smoke test) in `backend/.env`, then restore `48` / `5` afterward.

### Bot Setup (Telegram & Discord)

- **Telegram:**
  1. Create a bot via `@BotFather` (`/newbot`) and copy its token into `TELEGRAM_BOT_TOKEN` in `backend/.env`.
  2. Add the bot as an **Administrator** (with permission to post messages) to your public/private alerts channel, then set `TELEGRAM_CHANNEL_ID` (`@YourChannel` or numeric `-100...` ID; when numeric, optionally set `TELEGRAM_CHANNEL_URL=https://t.me/...` for the clickable `'FreePlay Alerts'` footer).
  3. Set `TELEGRAM_ADMIN_CHAT_ID` to your numeric Telegram user/admin chat ID (and send `/start` to the bot once so Telegram lets the bot DM you failure alerts).
  4. On startup, FreePlay registers all `8` lowercase menu commands (`start`, `help`, `latest`, `steam`, `epicgames`, `gog`, `subscribe`, `unsubscribe`) via `setMyCommands`.
- **Discord:**
  1. In the Discord Developer Portal, create an Application + Bot and copy the token into `DISCORD_BOT_TOKEN`. Keep **Privileged Gateway Intents disabled** (FreePlay uses non-privileged `discord.Intents.default()` only).
  2. Under **OAuth2 → URL Generator**, select scopes `bot` + `applications.commands` and permissions `Send Messages`, `Embed Links`, `View Channel`, and `Use External Emojis` (optional), then invite the bot to your test server.
  3. Set `DISCORD_CHANNEL_ID` (strictly numeric target channel ID — also used for the config-only `<#DISCORD_CHANNEL_ID>` footer pointer), optionally `DISCORD_GUILD_ID` for instant guild slash-command sync (leave blank for global sync), and optionally `DISCORD_WEBHOOK_URL` as an embed-only delivery fallback. If Discord's client caches stale slash commands, press `Ctrl+R`.

### Environment Variables Summary (`backend/.env.example`)

All `69` configuration keys are documented with safe defaults/placeholders in [`backend/.env.example`](backend/.env.example):
- **App, Demo & Security:** `APP_NAME`, `APP_ENV`, `LOG_LEVEL`, `CORS_ORIGINS`, `DEMO_MODE` (`false`), `DEMO_ALLOW_LIVE_SEND` (`false`), `SERVE_FRONTEND` (`true`), `DATABASE_URL` (SQLite default; MySQL URL commented), `ADMIN_USERNAME`, `ADMIN_PASSWORD_HASH`, `JWT_SECRET_KEY`, `JWT_EXPIRE_MINUTES`, `ADMIN_LOGIN_RATE_LIMIT_PER_MINUTE` (`5`), `CHAT_RATE_LIMIT_PER_MINUTE`.
- **Gemini AI & Free-Tier Quotas:** `GEMINI_API_KEY`, `GEMINI_MODEL` (`gemini-3.5-flash-lite`), `GEMINI_TIMEOUT_SECONDS` (`8.0`), `GEMINI_MAX_RPM` (`12`), `GEMINI_SUMMARY_RESERVED_RPM` (`3`), `GEMINI_COOLDOWN_SECONDS` (`60`), `GEMINI_DAILY_COOLDOWN_SECONDS` (`600`).
- **Ingestion, Reconciliation, Enrichment & Scheduler:** `ENABLE_SCHEDULER`, `POLL_INTERVAL_MINUTES` (`30`), `EXPIRY_INTERVAL_MINUTES` (`15`), `ENRICH_JOB_INTERVAL_MINUTES` (`10`), `ENRICH_JOB_BATCH` (`3`), `HTTP_TIMEOUT_SECONDS` (`10.0`), `USER_AGENT`, `GAMERPOWER_BASE_URL`, `CHEAPSHARK_BASE_URL`, `RSS_FEEDS`, `RECONCILE_MISS_THRESHOLD` (`2`), `RECONCILE_MIN_RATIO` (`0.5`), `RECONCILE_MAX_EXPIRE_RATIO` (`0.30`), `RECONCILE_MAX_EXPIRE_ABS` (`10`).
- **Offer Classification & List Ranking (Step 8i v3 + A2):** `OFFER_RANK_ORDER` (default `full_game_store,full_game_key,store_content,early_access,playtest_beta,trial_temporary,unclassified_game`; all 7 categories must appear exactly once), `LIST_SORT_MODE` (`newest` default, or `ending_soon_then_newest`), `LIST_STORE_TIEBREAK` (`steam,epic,gog,other`, applied only when `listed_time` ties), `LIST_ORDER_WITHIN_RANK` (`time` default, or `store_then_time`). Lists and queries support category-word filters with zero new slash commands (e.g., `/latest playtests`, `/latest steam keys`, `"show playtests"`, `"dlc"`, `"keys"`, `"betas"`). Broadcast alert selection and order stay unchanged (only `non_game` exclusion applies).
- **Telegram & Discord:** `ENABLE_TELEGRAM`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHANNEL_ID`, `TELEGRAM_CHANNEL_URL`, `TELEGRAM_ADMIN_CHAT_ID`, `TELEGRAM_CONNECT/READ/WRITE_TIMEOUT_SECONDS` (`15.0`), `TELEGRAM_LIST_MAX_ITEMS` (`6`), `TELEGRAM_SPLIT_PAUSE_SECONDS` (`0.4`); `ENABLE_DISCORD`, `DISCORD_BOT_TOKEN`, `DISCORD_CHANNEL_ID`, `DISCORD_WEBHOOK_URL`, `DISCORD_GUILD_ID`, `DISCORD_INVITE_URL`, `DISCORD_LIST_MAX_ITEMS` (`5`).
- **Broadcast & Admin Alerts:** `BROADCAST_INTERVAL_MINUTES` (`5`), `BROADCAST_MAX_AGE_HOURS` (`48`), `BROADCAST_MAX_PER_SWEEP` (`5`), `BROADCAST_SEND_DELAY_SECONDS` (`3.0`), `BROADCAST_ENRICH_TIMEOUT_SECONDS` (`10.0`), `BROADCAST_MAX_RETRIES` (`3`), `BROADCAST_MAX_TOTAL_ATTEMPTS` (`5`), `BROADCAST_RETRY_BASE_SECONDS` (`1.0`), `BROADCAST_RETRY_MAX_SECONDS` (`30.0`), `ADMIN_ALERT_FAILURE_THRESHOLD` (`3`), `ADMIN_ALERT_COOLDOWN_SECONDS` (`900`), plus `ENABLE_META=false` / `ENABLE_WHATSAPP=false` (deferred).

### Operational & Maintenance Scripts (Windows PowerShell)

Run all backend/ops scripts from `backend\` with Uvicorn stopped before running DB repair or live bot commands:

```powershell
# 1. Inspect SQLite state safely (read-only; never prints secrets)
.\.venv\Scripts\python.exe ..\scripts\db_inspect.py

# 2. One-shot live ingestion / broadcast / admin alert checks
.\.venv\Scripts\python.exe ..\scripts\live_ingest_once.py
.\.venv\Scripts\python.exe ..\scripts\live_broadcast_once.py            # Telegram only (if enabled)
.\.venv\Scripts\python.exe ..\scripts\live_broadcast_once.py --discord  # Wait for Discord Gateway
.\.venv\Scripts\python.exe ..\scripts\live_admin_alert_once.py

# 3. Cross-source duplicate repair (dry-run by default; --apply creates backups/freeplay-<UTC>.db first)
.\.venv\Scripts\python.exe ..\scripts\dedup_existing.py
.\.venv\Scripts\python.exe ..\scripts\dedup_existing.py --apply

# 4. Refresh specific or date-flagged AI summaries (dry-run by default)
.\.venv\Scripts\python.exe ..\scripts\resummarize.py --flagged-dates
.\.venv\Scripts\python.exe ..\scripts\resummarize.py --ids 18 --apply
.\.venv\Scripts\python.exe ..\scripts\resummarize.py --ids 18 --apply --template-only

# 5. Stale-offer & non-game cleanup CLIs (dry-run by default; --apply backs up DB first)
.\.venv\Scripts\python.exe ..\scripts\expire_stale.py
.\.venv\Scripts\python.exe ..\scripts\expire_stale.py --apply
.\.venv\Scripts\python.exe ..\scripts\cleanup_non_games.py
.\.venv\Scripts\python.exe ..\scripts\cleanup_non_games.py --apply

# 6. Read-only offer ranking report (shows rank, category, listed_time source, Discord/Telegram cut lines)
.\.venv\Scripts\python.exe ..\scripts\explain_ranking.py
.\.venv\Scripts\python.exe ..\scripts\explain_ranking.py --store steam
```

### Known Limitations

- **Gemini Free-Tier Quotas & Privacy:** `gemini-3.5-flash-lite` enforces 15 RPM / 500 RPD limits and Google AI Studio free-tier terms allow Google to use prompts for product improvement (FreePlay never sends PII or secrets).
- **Single Uvicorn Worker Only:** In-process limiters, cooldown state, alert counters, dispatcher locking, scheduler jobs, and Telegram polling require a single worker process without `--reload` when bots are enabled.
- **Channel-Only Alerts in Phase 3:** `/subscribe` stores privacy-safe `(platform, chat_id)` and store filters cleanly, while individual subscriber DM push alerts remain deferred (disclosed in `/subscribe` replies).
- **SQLite Tested Only:** Schema/ORM models are MySQL-ready via `DATABASE_URL`, but all automated and live tests ran against SQLite (`PyMySQL` untested).
- **No Adapter HTTP Retry Loop / Email Alerts:** Source adapters rely on `10.0s` timeouts and 30-min scheduling rather than an internal per-request retry/rate-limit loop (`FR-005` Partial), and admin failure alerts support Telegram only (`FR-041` Email future work).

---

## Phase 4 — Web Portal, Admin Dashboard & Broadcast Now

Full frontend component map, security headers/CSP, and Vite/FastAPI serving details live in [`docs/FRONTEND.md`](docs/FRONTEND.md).

- **Admin Credentials (`scripts/make_admin_hash.py`):** Run from `backend\` (hidden password prompt, never echoes the password or stores it in shell history):
  ```powershell
  .\.venv\Scripts\python.exe ..\scripts\make_admin_hash.py
  ```
  Copy the printed Argon2id hash into `ADMIN_PASSWORD_HASH` (wrapped in single quotes to prevent `$` expansion), set `ADMIN_USERNAME=admin`, and set `JWT_SECRET_KEY` (`python -c "import secrets; print(secrets.token_hex(32))"`). Outside `DEMO_MODE=true`, FastAPI **refuses to start** with the placeholder `JWT_SECRET_KEY`.
- **DEMO-ONLY Admin Credentials (never use your real password for demos):** For an offline demo session in PowerShell, generate a throwaway Argon2id hash for a demo-only password (for example `DemoOnly!2026` — never your personal/production password) and pass it only to the current terminal process before launching `.\scripts\run_demo.ps1`:
  ```powershell
  $demoHash = backend\.venv\Scripts\python.exe -c "from app.core.security import hash_password; print(hash_password('DemoOnly!2026'))"
  $env:ADMIN_USERNAME = "admin"
  $env:ADMIN_PASSWORD_HASH = $demoHash
  .\scripts\run_demo.ps1 -Reseed
  ```
  Then sign in at `http://127.0.0.1:8000/admin/login` with username `admin` and `DemoOnly!2026`.
- **Admin Access & Authentication (`/admin/login`, `/admin`):** Subtle **Admin** link in the public footer (hidden from the participant header); admin pages inject `<meta name="robots" content="noindex">`. `POST /api/admin/login` verifies `ADMIN_PASSWORD_HASH` (Argon2id), returns identical `401` messages whether username or password is wrong, enforces `ADMIN_LOGIN_RATE_LIMIT_PER_MINUTE` (default `5`/min per IP, `429` + `Retry-After: 60`), records sanitized `admin.login_success` / `admin.login_failed` audit rows, and returns a short-lived HS256 JWT stored in `sessionStorage` (`freeplay_admin_token`). Any `401` on protected requests clears storage and redirects via `RequireAdmin` to `/admin/login?expired=1` with a `"Session expired"` notice.
- **Safe Admin Overview & History:** `GET /api/admin/summary` returns operational booleans, counts, and timestamps only (`database_ok`, `ai_configured`, `scheduler_enabled`, `demo_mode`, active/pending counts, `last_ingestion`/`last_enrichment`/`last_broadcast` times, `broadcast_totals` by status) — never configuration values, tokens, usernames, URLs, or IDs. `GET /api/admin/channels/health` is reused unchanged, and `GET /api/admin/broadcasts` returns paginated delivery history (`limit <= 50`, `offset`, filterable by channel and status, joined with game titles, sanitized errors).
- **Manual Broadcast Now (`POST /api/admin/broadcast`):** Defaults safely to `dry_run: true` using read-only `preview_broadcast(...)` (`0` sends, `0` DB writes, `0` Gemini calls), displaying a preview table titled **"Nothing has been sent yet"**. Live execution requires `dry_run: false` **and** `confirm: true` (else `400`), shows an explicit confirmation dialog listing exact games and target channels, disables buttons while running, runs as `actor="admin:<username>"`, caps `override_flood_guard` limits at `25` (writing `admin.override_flood_guard`), rejects concurrent live broadcasts with `409`, returns per-channel `channel_summaries` with sanitized errors, and returns `409` in `DEMO_MODE=true` unless `DEMO_ALLOW_LIVE_SEND=true` **and** channel flags are enabled (max `3` games per call).

---

## Clean-Machine Setup (Windows PowerShell)

### 1. Create and Activate the Python 3.13 Virtual Environment
Make sure Python `3.13` is installed (`py -3.13 --version` or full path to `python.exe`):

```powershell
cd backend
py -3.13 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

For fully deterministic transitive dependency versions on any clean machine, you can also install using the locked constraints/freeze file:

```powershell
pip install -r requirements.txt -c requirements.lock
```

For local development, linting, coverage, and future-date clock checks, install the dev-only tools separately (never merged into runtime `requirements.txt` or `requirements.lock`):

```powershell
pip install -r requirements-dev.txt
.\.venv\Scripts\ruff.exe check app tests ..\scripts
.\.venv\Scripts\pytest.exe -q --cov=app --cov-report=term-missing
$env:FREEPLAY_FREEZE_UTC='2026-12-23T12:00:00Z'; .\.venv\Scripts\pytest.exe -q; Remove-Item Env:FREEPLAY_FREEZE_UTC
```

> If `py -3.13` is not registered with the launcher, replace `py -3.13` with your Python 3.13 executable path (for example, `C:\Users\<USER>\AppData\Local\Python\pythoncore-3.13-64\python.exe -m venv .venv`).

### 2. Configure Environment Variables
Copy `.env.example` to `.env` inside `backend/`:

```powershell
Copy-Item .env.example .env
```

Generate a secure Argon2id admin password hash (hidden prompt) and JWT secret, then paste them into `backend/.env`:

```powershell
.\.venv\Scripts\python.exe ..\scripts\make_admin_hash.py
.\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_hex(32))"
```

*(Leaving `GEMINI_API_KEY` blank is completely safe — FreePlay boots and runs in deterministic template-fallback mode. When enabled, `GEMINI_MODEL` is read strictly from `.env` — default `gemini-3.5-flash-lite` for its higher 15 RPM / 500 RPD free-tier quota.)*

### 3. Run the Automated Tests

```powershell
.\.venv\Scripts\pytest.exe -v
```

### 4. Start the Backend Server

Use `--reload` **only** during REST API development with `ENABLE_TELEGRAM=false` and `ENABLE_DISCORD=false`. When live bots are enabled, run a single Uvicorn worker without `--reload`:

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000   # bots disabled only
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000            # live Telegram/Discord enabled
```

Verify the liveness endpoint in another PowerShell window:

```powershell
Invoke-RestMethod -Uri "http://127.0.0.1:8000/health"
```
