# FreePlay Web Portal & Admin Frontend (`frontend/`)

This document describes the architecture, security controls, backend-only display rule contract, and Windows PowerShell workflows for the **FreePlay** React web portal and admin dashboard (Phase 4).

## Stack & Runtime Requirements

- **Node.js:** `>= 22.12.0` (verified locally on **Node `v24.19.0` / npm `11.17.0`**)
- **Framework:** React `19.3.1`, React DOM `19.3.1`, React Router DOM `7.18.8`, TypeScript `6.0.3`
- **Build & Styling:** Vite `8.4.5`, `@vitejs/plugin-react` `6.3.1`, Tailwind CSS `4.3.5` (`@tailwindcss/vite`), `lucide-react` `1.94.0`
- **Quality & Testing:** ESLint `10.17.0`, `typescript-eslint` `8.77.0`, Prettier `3.10.3`, Vitest `5.1.2`, `jsdom` `31.3.0`, React Testing Library (`@testing-library/react` `16.3.3`, `@testing-library/jest-dom` `8.0.0`, `@testing-library/user-event` `14.6.15`)
- **Strict Dependency Pinning:** Every version in `frontend/package.json` is pinned exactly (no `^` or `~`), and `frontend/package-lock.json` is committed. `frontend/node_modules/` and `frontend/dist/` are gitignored.
- **No Forbidden Automation Libraries:** Zero Playwright, Puppeteer, Selenium, Cypress, or scraping packages.

## Component Map (Slice 1)

```text
frontend/src/
  main.tsx                          # React root mount
  App.tsx                           # BrowserRouter (/, /admin/* placeholder until Slice 4)
  index.css                         # Tailwind CSS v4 entry
  types/api.ts                      # TypeScript contracts matching FastAPI schemas
  lib/
    api.ts                          # Relative /api fetch helpers (portal config & games)
    urls.ts                         # Strict https:// link & safe image source validators
  pages/
    HomePage.tsx                    # Public directory, filters, search, sort, Load more
    __tests__/HomePage.test.tsx     # RTL integration tests (mocked fetch)
  components/
    GameCard.tsx                    # Card UI, image fallback, disclaimer, Claim Now, source link
    CountdownTimer.tsx              # Adaptive Date.now() diff timer + local/UTC <time>
    HowWeSortPopover.tsx            # Accessible popover explaining default ranking order
    Footer.tsx                      # Mandatory GamerPower link + config-driven channel links
    __tests__/CountdownTimer.test.tsx
    __tests__/GameCard.test.tsx
  test/setup.ts                     # @testing-library/jest-dom + cleanup setup
```

Planned in later Phase 4 slices:
- **Slice 2:** `ChatWidget.tsx` (`POST /api/chat`)
- **Slice 3:** `scripts/seed_demo.py` + `DEMO_MODE` + `DEMO_ALLOW_LIVE_SEND`
- **Slice 4:** `AdminLoginPage.tsx`, `AdminDashboardPage.tsx`, `StatusPanel.tsx`, `BroadcastLogTable.tsx`
- **Slice 5:** `BroadcastNowPanel.tsx` (dry-run preview + confirmation)

## Data Flow

1. On mount, `HomePage` calls `GET /api/portal/config` for non-secret portal metadata (`app_name`, `demo_mode`, `gamerpower_url`, `telegram_channel_url`, `discord_invite_url`, `last_checked_at`, `last_checked_display`, category tabs, and store chips).
2. `HomePage` calls `GET /api/games?sort=best&limit=18&offset=0` (with optional `store`, comma-separated `category`, and literal `q` search query).
3. All filtering, `VisibilityContext` hiding (expired, stale, suspect, unconfirmed RSS, merged-duplicate, non-game), ranking (`OFFER_RANK_ORDER` + UTC listed time), search escaping, and pagination totals are computed on the backend.
4. Clicking **Load more** fetches the next slice (`offset = games.length`) so every active offer is reachable (unlike Discord's 5-item cap).
5. When `frontend/dist` is built and `SERVE_FRONTEND=true`, FastAPI serves static assets from `/assets` and uses a `404` exception handler (only for `GET`/`HEAD` requests outside `/api`, `/health`, `/docs`, `/redoc`, and `/openapi.json`) to serve static files or `index.html` for SPA routes — so API routes registered before or after `create_app()` are never shadowed and unknown `/api/*` paths always return JSON `404`.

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
- **Safe Links & Images:** Backend validates `claim_url` (`https://` only, else `null`), `image_url` (`https://` or safe root-relative path), and `DISCORD_INVITE_URL` (`https://discord.gg/...` or `https://discord.com/invite/...`). Frontend re-validates via `src/lib/urls.ts`, adds `target="_blank" rel="noopener noreferrer"` on every external link, sets `referrerPolicy="no-referrer"` on every `<img>`, and falls back to an inline SVG placeholder on missing/broken images.
- **Startup JWT Guard:** Outside `DEMO_MODE=true`, FastAPI refuses to boot if `JWT_SECRET_KEY` is blank or still set to the default placeholder.
- **Search & Pagination Bounds:** `GET /api/games` caps `limit <= 50` and `q <= 100`, and escapes SQL `LIKE` wildcards (`\`, `%`, `_`).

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

### Run One-Command Mode (FastAPI Serves `frontend/dist` at `:8000`)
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
