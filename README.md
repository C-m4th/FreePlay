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

## Monorepo Architecture Layout

```text
Free Play/
├── backend/
│   ├── app/
│   │   ├── main.py             # FastAPI app factory, lifespan, CORS
│   │   ├── core/               # config.py, logging.py (secret redaction), db.py, security.py
│   │   ├── models/             # SQLAlchemy 2.x models (Game, Subscriber, BroadcastLog, AICallLog, AuditLog)
│   │   ├── schemas/            # Pydantic v2 schemas
│   │   ├── ingestion/          # Official source adapters, normalizer, dedup (Phase 1)
│   │   ├── ai/                 # Gemini client, summarizer, grounded Q&A, guardrails, fallback (Phase 2)
│   │   ├── channels/           # Channel interface + Telegram & Discord plugins (Phase 4)
│   │   ├── broadcast/          # Isolated multi-channel fan-out dispatcher (Phase 3)
│   │   ├── api/                # REST routers (health.py in Phase 0; games/chat/admin in Phase 3)
│   │   └── scheduler/          # APScheduler 3.x poll/expire/broadcast jobs (Phase 3)
│   ├── tests/                  # Automated pytest suite
│   ├── .env.example            # Environment configuration template
│   ├── pytest.ini
│   └── requirements.txt        # Exact Python 3.13-compatible package pins
├── frontend/                   # React + Vite + Tailwind portal (Phase 5)
├── docs/                       # SRS, Mermaid diagrams, evaluation & usability docs (Phase 6)
│   └── diagrams/
├── scripts/                    # eval_ai.py & seed_demo.py (Phase 6)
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
| `audioop-lts` | `0.2.2` | Python 3.13 compatibility shim required by `discord.py` (stdlib `audioop` removed in PEP 594). |
| `pytest` / `pytest-asyncio` / `respx` | `9.2.0` / `1.5.0` / `0.23.1` | Unit, integration, async, and mocked-HTTP (`respx`) test suite. |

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

For local development, linting, and coverage checks, install the dev-only tools separately (never merged into runtime `requirements.txt` or `requirements.lock`):

```powershell
pip install -r requirements-dev.txt
.\.venv\Scripts\ruff.exe check app tests
```

> If `py -3.13` is not registered with the launcher, replace `py -3.13` with your Python 3.13 executable path (for example, `C:\Users\<USER>\AppData\Local\Python\pythoncore-3.13-64\python.exe -m venv .venv`).

### 2. Configure Environment Variables
Copy `.env.example` to `.env` inside `backend/`:

```powershell
Copy-Item .env.example .env
```

Generate a secure Argon2id admin password hash and JWT secret, then paste them into `backend/.env`:

```powershell
.\.venv\Scripts\python.exe -c "from app.core.security import hash_password; print(hash_password('YourStrongAdminPassword'))"
.\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_hex(32))"
```

*(Leaving `GEMINI_API_KEY` blank is completely safe — FreePlay boots and runs in deterministic template-fallback mode. When enabled, `GEMINI_MODEL` is read strictly from `.env` — default `gemini-3.5-flash-lite` for its higher 15 RPM / 500 RPD free-tier quota.)*

### 3. Run the Automated Tests

```powershell
.\.venv\Scripts\pytest.exe -v
```

### 4. Start the Backend Server

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Verify the liveness endpoint in another PowerShell window:

```powershell
Invoke-RestMethod -Uri "http://127.0.0.1:8000/health"
```
