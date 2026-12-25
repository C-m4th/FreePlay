# FreePlay Web Portal & Admin Frontend (`frontend/`)

This document describes the architecture, security controls, backend-only display rule contract, and Windows PowerShell workflows for the **FreePlay** React web portal and admin dashboard (Phase 4).

## Stack & Runtime Requirements

- **Node.js:** `>= 22.12.0` (verified locally on **Node `v24.19.0` / npm `11.17.0`**)
- **Framework:** React `19.3.1`, React DOM `19.3.1`, React Router DOM `7.18.8`, TypeScript `6.0.3`
- **Build & Styling:** Vite `8.4.5`, `@vitejs/plugin-react` `6.3.1`, Tailwind CSS `4.3.5` (`@tailwindcss/vite`), `lucide-react` `1.94.0`
- **Quality & Testing:** ESLint `10.17.0`, `typescript-eslint` `8.77.0`, Prettier `3.10.3`, Vitest `5.1.2`, `jsdom` `31.3.0`, React Testing Library (`@testing-library/react` `16.3.3`, `@testing-library/jest-dom` `8.0.0`, `@testing-library/user-event` `14.6.15`)
- **Strict Dependency Pinning:** Every version in `frontend/package.json` is pinned exactly (no `^` or `~`), and `frontend/package-lock.json` is committed. `frontend/node_modules/` and `frontend/dist/` are gitignored.
- **No Forbidden Automation Libraries:** Zero Playwright, Puppeteer, Selenium, Cypress, or scraping packages.

## Component Map (Slices 1–5 + Part A + C1–C4)

```text
frontend/
  public/demo-images/               # 6 local SVG placeholder banners (no hotlinking)
  src/
    main.tsx                        # React root mount
    App.tsx                         # BrowserRouter (/, /admin/login, /admin, /admin/*)
    index.css                       # Tailwind CSS v4 entry
    types/api.ts                    # TypeScript contracts matching FastAPI schemas
    lib/
      api.ts                        # Relative /api fetch helpers + adminFetch (central 401 logout)
      auth.ts                       # sessionStorage JWT token helper + AUTH_EXPIRED_EVENT
      useNoIndex.ts                 # Injects <meta name="robots" content="noindex"> on admin pages
      text.ts                       # Disclaimer stripper & exact claim_urls-only linkifier
      urls.ts                       # Strict https:// link & safe image source validators
    pages/
      HomePage.tsx                  # Public directory, facet counts, guided empty states, 120s refresh
      AdminLoginPage.tsx            # Operator login form (Argon2id + JWT, 429 & Session expired notice)
      AdminDashboardPage.tsx        # Protected dashboard shell (DEMO banner, refresh, sign out, noindex)
      __tests__/HomePage.test.tsx   # RTL integration tests (mocked fetch + fake timers)
      __tests__/AdminAuth.test.tsx  # Login, RequireAdmin guard, noindex, pagination, fake-timer 401
    components/
      GameCard.tsx                  # Card UI, 4-line clamp toggle, image fallback, Ask button
      ChatWidget.tsx                # Accessible floating Q&A dialog (70vh/bottom-sheet, Clear chat)
      CountdownTimer.tsx            # Adaptive Date.now() diff timer + local/UTC <time>
      HowWeSortPopover.tsx          # Accessible popover explaining default ranking order
      Footer.tsx                    # Mandatory GamerPower link, channel links, subtle Admin link
      RequireAdmin.tsx              # Atomic 3-state route guard (ok | missing | expired)
      StatusPanel.tsx               # Safe summary cards (DB/AI/scheduler/totals/times) + channel health
      BroadcastLogTable.tsx         # Paginated, filterable delivery history (local time + UTC tooltip)
      BroadcastNowPanel.tsx         # "Nothing has been sent yet" preview, confirm list, per-channel result
      __tests__/CountdownTimer.test.tsx
      __tests__/GameCard.test.tsx
      __tests__/ChatWidget.test.tsx
      __tests__/BroadcastNowPanel.test.tsx
    test/setup.ts                   # @testing-library/jest-dom + cleanup setup
```

*Note:* Slice 6 (P3 extras: audit/error viewer UI and ingestion/dedup stats UI) remains cut unless explicitly requested.

## Data Flow

1. On mount, `HomePage` calls `GET /api/portal/config` for non-secret portal metadata (`app_name`, `demo_mode`, `gamerpower_url`, `telegram_channel_url`, `discord_invite_url`, `last_checked_at`, `last_checked_display`, category tabs, and store chips).
2. `HomePage` calls `GET /api/games?sort=best&limit=18&offset=0` and `GET /api/games/facets` in parallel (with optional `store`, comma-separated `category`, and literal `q` search query) to render both ranked offers and live tab/store counts plus guided empty-state buttons when a filter combination has zero matches.
3. All filtering, `VisibilityContext` hiding (expired, stale, suspect, unconfirmed RSS, merged-duplicate, non-game), ranking (`OFFER_RANK_ORDER` + UTC listed time + active sibling API-type inheritance), search escaping, and pagination totals are computed on the backend.
4. While the browser tab is visible (`!document.hidden`), `HomePage` performs an explicit silent refresh every `120s` (pausing automatically when hidden and resuming when visible) to update `"Last checked"`, offers, and facet counts **without** resetting filters, search text, scroll position, or an open chat panel.
5. Clicking **Load more** fetches the next slice (`offset = games.length`) so every active offer is reachable (unlike Discord's 5-item cap).
6. Opening **Ask FreePlay** (floating button or per-card **Ask about this game** button) calls `POST /api/chat`, runs pre-AI parity shortcuts (greetings, feedback, vague/category/store queries, and slash commands like `/latest`, `/steam`, `/latest epic` with 0 Gemini calls), renders plain text only (linkifying strictly exact URLs returned in `claim_urls` as `"Claim link"` anchors), never prints `"None"` for missing end dates (`"Limited time (check store page)"`), shows a neutral `"Assistant"` badge for greetings vs `"Guardrail"` for refusals, includes `"Clear chat"`, auto-scrolls to the newest answer, uses a `70vh` bottom-right desktop panel and full-width mobile bottom sheet, handles `429` (`Retry-After`) countdowns and store-data fallback badges cleanly, includes a one-time non-error note explaining that feeds lack CPU/GPU/RAM specs, and restores focus to the trigger button on close or `Escape`.
7. When `frontend/dist` is built and `SERVE_FRONTEND=true`, FastAPI serves static assets from `/assets` and uses a `404` exception handler (only for `GET`/`HEAD` requests outside `/api`, `/health`, `/docs`, `/redoc`, `/openapi.json`, `/.well-known`, and `/assets`). Existing static files inside `dist` (such as `/favicon.svg` and `/demo-images/*.svg`) are served directly; `index.html` is served **only** when `Accept` includes `text/html` and the path has no file extension, so API routes are never shadowed and probes like `/.well-known/appspecific/com.chrome.devtools.json` return plain `404`.
8. The public header hides Admin access from study participants; a subtle **Admin** link lives in the footer (`/admin`).
9. **Admin Authentication & Dashboard (Slice 4):** `AdminLoginPage` and `AdminDashboardPage` inject `<meta name="robots" content="noindex">` via `useNoIndex()` (removed cleanly on unmount). `AdminLoginPage` calls `POST /api/admin/login` directly (bypassing `adminFetch` so wrong-password `401` errors stay inline), stores the Bearer JWT in `sessionStorage` (`freeplay_admin_token`), and redirects to `/admin`. `RequireAdmin` listens for `AUTH_EXPIRED_EVENT` with an atomic 3-state transition (`"ok" | "missing" | "expired"`) so any `401` from protected `adminFetch` calls clears storage and redirects to `/admin/login?expired=1` with a `"Session expired"` notice. `AdminDashboardPage` loads `GET /api/admin/summary` (DB/AI/scheduler booleans, counts, `broadcast_totals`, and last ingestion/enrichment/broadcast timestamps — never config values, tokens, usernames, or IDs), `GET /api/admin/channels/health` (unchanged), and paginated `GET /api/admin/broadcasts` (`limit=25`, max `50`, `offset`, channel/status filters, local time with readable UTC tooltip).
10. **Manual Broadcast Now (Slice 5):** `BroadcastNowPanel` shows an upfront notice in `DEMO_MODE` without `DEMO_ALLOW_LIVE_SEND` that live sending is disabled and only the preview works. **Preview (dry run)** calls `POST /api/admin/broadcast` with `dry_run: true` (read-only `preview_broadcast(...)`, `0` sends, `0` DB writes, `0` Gemini calls) and displays a table titled **"Nothing has been sent yet"**. **Send Broadcast Now** stays disabled until a non-empty unblocked preview exists and no request is running, opens an accessible confirmation dialog (`Escape` closes) listing the **exact games and target channels**, sends `dry_run: false` and `confirm: true` (with optional audited `override_flood_guard`, `max_age_hours`, `limit <= 25`, and `retry_abandoned`), disables buttons while running, refreshes health and history automatically on completion, and displays both sweep totals and per-channel `sent/failed/skipped` breakdowns.

## Offline Demo Mode (`DEMO_MODE=true`)

- `scripts/seed_demo.py` builds a separate fictional SQLite database at `backend/freeplay_demo.db` (**hard-refuses `freeplay.db`**) with 25 visible active offers covering every category tab, store chip, and edge case (plus 1 expired row, 1 active `non_game` row, and exactly 3 active unsent offers reserved for manual Broadcast Now demos), local `/demo-images/*.svg` placeholder banners, and `https://example.com/demo/...` claim links.
- `DEMO_MODE=true` forces scheduler, ingestion, reconciliation, and enrichment jobs OFF and enables the visible `"Demo data — not real offers"` banner in the header. Bot channels and manual live sends remain OFF unless `DEMO_ALLOW_LIVE_SEND=true` (capped at 3 games per call).
- `scripts/run_demo.ps1` checks `frontend/dist/index.html`, seeds `backend/freeplay_demo.db` when missing (or with `-Reseed`), applies demo env vars for the current process only, and launches single-worker Uvicorn at `http://127.0.0.1:8000`.

## Backend-Only Display Rules & Bot Parity

React **never** recomputes business or display rules. Every card renders fields produced by `backend/app/core/display.py` and `GameRead` (`backend/app/schemas/game.py`):

| API Field | Backend Rule | Shared With |
| --- | --- | --- |
| `store_display` | Title-derived store label for generic `pc`/`drm-free` rows (incl. `Microsoft Store (Xbox)`) | Telegram & Discord formatters |
| `platform_display` | Deduplicated platform list with redundant store tokens stripped (`None` when redundant) | Same concept as bot `Store == Platform` check |
| `offer_category_label` | Authoritative `OfferClassification.short_label` (incl. `DLC (needs base game)`) | Telegram & Discord list formatters |
| `end_date_iso` / `end_date_display` | UTC ISO-8601 (`...Z`) for countdown math + unpadded UTC string (`"Limited time"` if null) | `format_end_date()` |
| `summary_display` | AI summary (if non-fallback and date-grounded) or concise `build_list_template_summary_from_fields()` | Telegram & Discord list formatters |
| `summary_badge` / `summary_label` | `"AI summary"` vs `"Store data"` + exact three-tier disclaimer string (`AI_DISCLAIMER` / `TEMPLATE_DISCLAIMER`) | `disclaimer_for()` |
| `is_gamerpower_attributed` / `source_label` | True only for `gamerpower` API or `gamerpower.com` RSS metadata | `VisibilityContext._is_gp_attributed()` |

Parity between `GameRead` and both `format_telegram_latest` and `format_discord_latest` is verified automatically in `backend/tests/test_portal_api.py`.

## Security Controls

- **Zero raw HTML:** No `dangerouslySetInnerHTML` anywhere in `frontend/src/`. Untrusted titles, summaries, and chat replies render strictly as React text nodes.
- **Strict CSP & Security Headers (`backend/app/main.py`):**
  - `Content-Security-Policy: default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' https:; font-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'` (zero inline `style={{}}` props in React components).
  - `X-Content-Type-Options: nosniff`, `Referrer-Policy: strict-origin-when-cross-origin`, `X-Frame-Options: DENY`, `Permissions-Policy: camera=(), microphone=(), geolocation=()`.
- **Safe Links & Images:** Backend validates `claim_url` (`https://` only, else `null`), `image_url` (`https://` or safe root-relative path), and `DISCORD_INVITE_URL` (`https://discord.gg/...` or `https://discord.com/invite/...`). Frontend re-validates via `src/lib/urls.ts`, adds `target="_blank" rel="noopener noreferrer"` on every external link, sets `loading="lazy"`, `decoding="async"`, fixed `aspect-[16/9]`, and `referrerPolicy="no-referrer"` on every `<img>`, and falls back to an inline SVG placeholder on missing/broken images. Long card summaries (`> 200` chars) clamp to 4 lines with an accessible `"Read more"` / `"Show less"` toggle keeping `summary_label` visible.
- **Startup JWT Guard:** Outside `DEMO_MODE=true`, FastAPI refuses to boot if `JWT_SECRET_KEY` is blank or still set to the default placeholder.
- **Admin Login Hardening:** `POST /api/admin/login` uses Argon2id (`pwdlib`), constant-time username comparison, identical `401` messages for wrong username/password, configurable `ADMIN_LOGIN_RATE_LIMIT_PER_MINUTE` (default `5`/min per IP, `429` + `Retry-After: 60`), sanitized audit rows (`admin.login_success` / `admin.login_failed`), and returns `503` if `ADMIN_PASSWORD_HASH` is unset. `override_flood_guard=true` always writes `admin.override_flood_guard` to `audit_logs`, and concurrent live broadcasts return HTTP `409`.
- **Search & Pagination Bounds:** `GET /api/games` caps `limit <= 50` and `q <= 100`, and escapes SQL `LIKE` wildcards (`\`, `%`, `_`). `GET /api/admin/broadcasts` caps `limit <= 50`.

## Automated Test Suite

- **Backend:** `424` offline pytest tests (default, frozen `2026-12-23`, and frozen `2027-01-15`), `ruff` `0` errors.
- **Frontend:** `32` Vitest + React Testing Library tests across `6` files (`CountdownTimer`, `GameCard`, `ChatWidget`, `HomePage`, `AdminAuth`, `BroadcastNowPanel`).

## Windows PowerShell Commands

### Install & Check
```powershell
cd frontend
npm ci
npm run typecheck
npm run lint
npm run format:check
npm test
npm run build
```

### One-Command Offline Demo (`scripts/run_demo.ps1`)
```powershell
.\scripts\run_demo.ps1          # Offline demo DB + portal at http://127.0.0.1:8000
.\scripts\run_demo.ps1 -Reseed  # Recreate backend\freeplay_demo.db (default -SoonestHours 12) and print Answer Key
```

### Run One-Command Mode (Real Data, FastAPI Serves `frontend/dist` at `:8000`)
```powershell
# 1. Build frontend
cd frontend
npm run build
cd ..

# 2. Ensure backend/.env has a real JWT_SECRET_KEY (if not already set):
#    cd backend; .\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_hex(32))"

# 3. Start backend + portal on http://127.0.0.1:8000 (single worker)
cd backend
.\.venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port 8000
```

### Run Development Mode (Vite Dev Proxy `:5173` -> FastAPI `:8000`)
```powershell
# Terminal 1 (backend)
cd backend
.\.venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port 8000

# Terminal 2 (frontend HMR)
cd frontend
npm run dev
```
Open `http://127.0.0.1:5173`. Vite proxies `/api` and `/health` to `http://127.0.0.1:8000`.
