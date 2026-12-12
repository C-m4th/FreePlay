# Software Process Model — FreePlay

**Course:** TICT3153 Software Engineering, University of Vavuniya  
**Student:** M G C M Fernando (`2022ICTS52`)  
**Target Showcase:** ICT Expo 5.0 (Final Deadline: 23 December 2026)  
**Baseline:** Commit `f37506c` (`main`, Phase 3 Step 8e complete; `321` automated tests passing across `26` test files)

---

## 1. Selected Process Model & Justification

FreePlay follows an **Agile Iterative-Incremental** process model, reinforced with two targeted engineering practices suited to an API-driven AI system:
- **Risk-first external API probing** (borrowed from Spiral) before locking module designs (e.g., verifying GamerPower, CheapShark, `google-genai`, Telegram Bot API, and Discord API contracts against live behavior and official docs).
- **Paired module-level automated testing** (borrowed from V-Model) so every implemented layer carries its own unit, integration, fallback, and regression suite before moving forward.

### Why Agile Iterative-Incremental Fits FreePlay
1. **External APIs & Quotas Evolve Under Real Execution:** FreePlay depends on third-party APIs whose undocumented behaviors only surface during live testing (such as Google Gemini's `10s` `X-Server-Timeout` minimum header, free-tier `15 RPM / 500 RPD` vs `5 RPM / 20 RPD` quota differences, Telegram's `4096`-character HTML limit, and real user DM query phrasing). Iterative increments allow rapid hardening without discarding upstream architecture.
2. **Solo Developer Under a Fixed Academic Deadline:** A solo university student building for ICT Expo 5.0 (deadline `23 December 2026`) cannot absorb heavy multi-team Scrum ceremonies or rigid Waterfall sign-off gates, yet still needs predictable vertical slices, Conventional Commit checkpoints, and git tags (`phase-2-done`, `phase-3-mid`) for academic defence.
3. **Demo-Ready at Every Phase Gate:** Each phase produces a runnable, testable increment—first the ingestion DB & API (Phase 1), then the AI & fallback layer (Phase 2), then live Telegram/Discord broadcasting (Phase 3), followed by the React Web Portal & Admin Dashboard (`Planned, Phase 4`) and formal evaluation (`Planned, Phase 5`).

---

## 2. Process Model Comparison

| Evaluation Criterion | **Agile Iterative-Incremental (Selected)** | **Waterfall** | **V-Model** | **Spiral** | **Throwaway / Evolutionary Prototyping** |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **External API & Quota Discovery** | **High:** Each sprint integrates real APIs early and adapts to live findings (e.g., Gemini `400` deadline fix, free-tier RPM/cooldown, Telegram DM Step 8c–8e). | **Low:** Assumes all API behaviors are known upfront before coding; late integration causes costly rework. | **Low–Medium:** Strong test mapping, but rigid phase locks resist mid-project adjustments when third-party quotas or UX issues appear. | **High:** Explicitly models technical risks per cycle, but formal risk-analysis documentation every loop adds excess overhead. | **High:** Fast initial API exploration, but prototypes often accumulate unmaintainable technical debt without discipline. |
| **Early Defect & Regression Detection** | **High:** Continuous `pytest` + `respx` + `ruff` verification per step (`321` tests across `26` files). | **Low:** Testing happens late at the end of implementation, hiding integration and fallback defects. | **Very High:** Every requirement maps directly to test levels, though delayed until full implementation without iterative slicing. | **High:** Validates risky components early, though test automation is not inherently prescribed per increment. | **Low–Medium:** Ad-hoc manual checks often skip edge cases (e.g., guardrails, SQLite lock contention, secret redaction). |
| **Solo-Developer Overhead** | **Low–Medium:** Lightweight plan-approve-build-test loop tracked via `docs/PROGRESS.md` and git commits/tags. | **Medium:** Heavy upfront specification before any runnable artifact exists. | **Medium–High:** Formal test matrices per phase slow solo iteration on exploratory bot UX. | **High:** Repeated formal risk matrices and stakeholder sign-offs per cycle are disproportionate for one developer. | **Low:** Minimal process, risking missing SRS/traceability artifacts required for TICT3153. |
| **Incremental Demo Readiness (ICT Expo 5.0)** | **Excellent:** Every completed phase is demonstrably runnable (`uvicorn`, Telegram/Discord bots, eval CLI). | **Poor:** No usable software exists until final integration. | **Fair:** Working software arrives only after coding and testing phases converge. | **Good:** Produces prototypes and evolutionary builds each spiral. | **Fair:** UI/bot demo appears fast, but hardening into production-grade architecture often requires rewrites. |
| **Suitability Verdict for FreePlay** | **Best Fit** — balances fast live-API feedback, strict `pytest` regression safety, and clean academic traceability. | Rejected — too rigid for third-party APIs and live chatbot UX. | Partially adopted — test traceability retained inside our Agile sprints. | Partially adopted — risk-first API verification retained without heavy ceremony. | Rejected — insufficient reliability, security, and maintainability rigor. |

---

## 3. Real Iteration / Sprint Mapping (Commits `1c13863` → `f37506c`)

Every completed iteration below is mapped directly from the git commit history and `docs/PROGRESS.md`.

### Sprint 0 — Phase 0: Core Foundation & Monorepo Scaffold
- **Dates & Commits:** `2026-12-04` (`1c13863`, `e2abaa2`)
- **Sprint Goal:** Bootstrap a Python 3.13-compatible FastAPI + SQLAlchemy 2.x backend foundation, security utilities, secret-redacting logging, and `/health` endpoint.
- **Key Deliverables:** Monorepo directory layout, `backend/app/main.py`, `core/config.py`, `core/db.py`, `core/logging.py`, `core/security.py`, all 5 SQLAlchemy models (`Game`, `Subscriber`, `BroadcastLog`, `AICallLog`, `AuditLog`), and initial unit tests.
- **What Verification Taught Us:** Python `3.13` removed legacy standard-library modules (`crypt`, `audioop` under PEP 594). Choosing `pwdlib[argon2]==0.4.2` instead of `passlib` prevented Python `3.13` runtime incompatibility from day one, and embedding `SecretRedactingFilter` early prevented credentials from leaking in future exception traces.

### Sprint 1 — Phase 1: Official Ingestion, Deduplication & Scheduler
- **Dates & Commits:** `2026-12-04` (`394a1ea`)
- **Sprint Goal:** Implement official-only ingestion (`GamerPower`, `CheapShark`, `RSS`), cross-source normalization & deduplication, periodic `APScheduler` jobs, and public `GET /api/games` endpoints.
- **Key Deliverables:** `app/ingestion/` (`base.py`, `gamerpower.py`, `cheapshark.py`, `rss.py`, `normalizer.py`, `dedup.py`, `pipeline.py`, `__main__.py`), `app/scheduler/` (`jobs.py`, `manager.py`), `app/api/games.py`, and `respx`-mocked source/dedup/scheduler tests.
- **What Integration Testing Taught Us:**
  - SQLite strips timezone offsets when storing `DateTime` columns, while MySQL InnoDB limits index lengths on long `TEXT` URLs. Implementing `UTCDateTime` (`app/core/db.py`) and SHA-256 `claim_url_hash` (`String(64)`) resolved both cross-database portability issues cleanly.
  - Preserving raw query encodings in `normalize_url()` was necessary so CheapShark `dealID` parameters containing `%2F` are never corrupted when stripping `utm_*` tracking parameters.

### Sprint 2 — Phase 2: AI Layer, Audit Remediation & Live Gemini Hardening
- **Dates & Commits:** `2026-12-05` to `2026-12-06` (`facc87d` → `c7afad4`, tagged `phase-2-done`)
- **Sprint Goal:** Deliver Gemini-backed summarization and metadata-grounded Q&A with prompt-injection/URL guardrails, deterministic fallbacks, `POST /api/chat`, `scripts/eval_ai.py`, and verified live Gemini execution.
- **Key Deliverables:** `app/ai/` (`client.py`, `schemas.py`, `prompts.py`, `guardrails.py`, `fallback.py`, `disclaimer.py`, `summarizer.py`, `qa.py`, `telemetry.py`), `app/api/chat.py`, `core/rate_limit.py`, `scripts/eval_ai.py`, `backend/requirements.lock`, `docs/PHASE2_TEST_REPORT.md` (**`227` passing tests**, `97.3%` coverage on `app/ai/`).
- **What Live & Clean-Venv Testing Taught Us (`docs/PROGRESS.md`, `docs/PHASE2_TEST_REPORT.md`):**
  - **Transitive Dependency Breakage (D5):** Fresh Python `3.13.17` venv testing revealed `opentelemetry-api==1.46.0` broke `fastapi==0.165.1` (`fastapi.telemetry._asgi`). Fixed by pinning `opentelemetry-api==1.45.3` and generating `backend/requirements.lock`.
  - **Audit Findings D1–D6:** Verification surfaced 6 specification gaps—fixed by adding 1-retry JSON parsing + `platform`/`expiry` fields (`D1`), restricting AI URL allow-listing strictly to `game.claim_url` (`D2`), aligning exact AI disclaimer & absent-metadata wording (`D3`, `D6`), and adding 12-column manual-review CSV export to `scripts/eval_ai.py` (`D4`).
  - **Live Gemini `400 INVALID_ARGUMENT` Deadline Bug:** Real Gemini API calls rejected `HttpOptions(timeout=8000)` because Google's `X-Server-Timeout` header enforces a `10s` minimum (`00cf0df`). Fixed by clamping `HttpOptions.timeout` to `max(10_000, ...)` while preserving `8.0s` client `asyncio.wait_for`.
  - **Free-Tier Quota Reality:** Switching default `GEMINI_MODEL` to `gemini-3.5-flash-lite` (15 RPM / 500 RPD vs 5 RPM / 20 RPD on `gemini-3.8-flash`), adding `GeminiRpmLimiter` (`12` RPM with `3` reserved for summarization), `429` cooldown circuit-breaker (`60s` minute / `600s` daily), DB-backed summary reuse, and `--throttle-seconds` kept live usage within free-tier limits. Live smoke test averaged **`1040.8 ms` (`1.04 s`)** latency across summarization and Q&A.

### Sprint 3A — Phase 3 Steps 1–8b: Core Channels, Dispatcher, Admin Alerts & Lifespan Wiring
- **Dates & Commits:** `2026-12-08` to `2026-12-09` (`6697b57` → `bb699bd`, tagged `phase-3-mid` at Step 5)
- **Sprint Goal:** Build pluggable Telegram and Discord channels, fault-isolated multi-channel `BroadcastDispatcher`, thresholded `AdminAlertService`, FastAPI `lifespan` orchestration, public/admin health endpoints, and live-test CLI scripts.
- **Key Deliverables:** `app/channels/` (`base.py`, `manager.py`, `formatting.py`, `telegram_channel.py`, `discord_channel.py`), `app/broadcast/` (`dispatcher.py`, `service.py`, `admin_alerts.py`), `SubscriberRepository` & `BroadcastLogRepository`, `app/api/admin.py`, `backend/requirements-dev.txt`, and `scripts/live_*.py` + `scripts/db_inspect.py` (**`270` passing tests**, `0` `ruff` errors).
- **What Design & Pre-Live Verification Taught Us:**
  - **RSS GamerPower Attribution (`0cf60ef`):** RSS items ingested from `https://www.gamerpower.com/rss/pc` carry `source == "rss"` rather than `"gamerpower"`, so `is_gamerpower_attributed()` was added to inspect stored `source_attribution` and `claim_url` host cleanly.
  - **SQLite Contention & Bot Polling Collisions:** Sequential per-game fan-out avoids SQLite `database is locked` errors, and keeping FastAPI/Uvicorn to a single worker avoids Telegram `409 Conflict` polling errors.

### Sprint 3B — Phase 3 Step 8c: Live Broadcast & Telegram Bot Resilience
- **Dates & Commits:** `2026-12-10` (`4d109ab` → `2352ce6`)
- **Sprint Goal:** Resolve real defects uncovered during the first live Telegram broadcast and DM Q&A session.
- **Key Deliverables:** Targeted `GameSummarizer.enrich_game_ids()` (`10.0s` timeout), three-tier disclaimers (`disclaimer.py`), `URL_PATTERN` bare-domain fix (`guardrails.py`), `15.0s` Telegram timeouts + `_safe_reply` 1-retry + sanitized `handle_error`, human-readable UTC dates, and zero-AI greeting/vague-query hints (**`280` passing tests**).
- **What Live Testing Taught Us (`docs/PROGRESS.md`):**
  - **Backlog Starvation Bug (`4d109ab`):** Live DB inspection showed games `25` and `26` were broadcast at `09:35:58–09:36:02` with template fallbacks even though `/latest` later showed AI summaries (`12:19:29–12:19:31`). Root cause: `enrich_pending(limit=5)` spent all 5 enrichment slots on older backlog games `1..5` (`id ASC`) before dispatching `25..26`. Replacing it with target-only `enrich_game_ids` solved the starvation.
  - **Truthful Disclaimers (`7ff1966`):** Showing `"AI-assisted response"` on template fallbacks and guardrail refusals was misleading; splitting into `AI_DISCLAIMER`, `TEMPLATE_DISCLAIMER`, and `REFUSAL_DISCLAIMER` made every output accurate.
  - **Bare Domain Titles (`626ad9c`):** Real giveaway `"OUTBREAK BREAKER (itch.io) Giveaway"` had `(itch.io)` mistakenly stripped by `URL_PATTERN`. Preserving bare store display names (`itch.io`, `Battle.net`) while still stripping `http(s)://`, `www.`, and path-bearing URLs fixed title integrity.
  - **Telegram Network Timeouts (`34ff4c8`):** Real Telegram polling/reply timeouts required raising default PTB timeouts to `15.0s`, adding 1-retry `_safe_reply`, and stripping bot tokens/URLs in `handle_error`.

### Sprint 3C — Phase 3 Step 8d: Live DM Q&A Catalog Accuracy & Regression Suite
- **Dates & Commits:** `2026-12-10` (`1e1d409` → `64603eb`)
- **Sprint Goal:** Eliminate AI catalog omissions, count hallucinations, and false `off_topic` refusals observed on natural-language Telegram DM queries.
- **Key Deliverables:** `app/ai/catalog_intent.py`, `<active_catalog_index>` + top-8 relevant `<game_metadata>` + `_has_mismatched_count`, `has_store_or_platform_term` + `false_off_topic` guard, `match_feedback_phrase`, 30-game catalog regression test (`test_qa_catalog_regression.py`), and 10 new `eval_ai.py` cases (`45` total) (**`310` passing tests**).
- **What Live Testing Taught Us (`docs/PROGRESS.md`):**
  - Free-form store queries (`"Free steam"`, `"New epic games"`) should not depend on probabilistic LLM recall. Routing them deterministically through `detect_catalog_intent()` (`0` Gemini calls) guarantees exact database counts and 100% recall.
  - Passing `<active_catalog_index>` for all active games (`2,592` chars / `~648` est. input tokens on `22` active games in `freeplay.db`) while shrinking full `<game_metadata>` from `20` to `8` games cut total prompt size from `13,745` to `7,310` chars (`-6,435` chars / `~-1,609` net est. tokens per call).
  - Real users send short corrections/thanks (`"those are wrong"`, `"thanks"`); handling them deterministically with `REFUSAL_DISCLAIMER` avoids false refusals or wasted Gemini calls.

### Sprint 3D — Phase 3 Step 8e: Telegram Command Parity, Multi-Part Splitting & Channel Footer
- **Dates & Commits:** `2026-12-11` (`0285704` → `f37506c`)
- **Sprint Goal:** Unify Telegram slash commands with DM store queries, support safe multi-part HTML lists up to 6 items, and add a config-only channel footer.
- **Key Deliverables:** Case-insensitive `/steam`, `/epicgames`, `/gog` handlers, startup `setMyCommands` (8 commands), `TELEGRAM_LIST_MAX_ITEMS=6` (keeping Discord at `5`), greedy whole-game HTML packing across up to 3 messages (`<=3900` split budget, `0.4s` pause), config-only `FreePlay Alerts` footer, updated URL rule docs, and `test_telegram_step8e.py` (**`321` passing tests**, `0` `ruff` errors).
- **What Live UX Review Taught Us:** Long lists with 6+ games risk exceeding Telegram's `4096`-character limit or cutting mid-HTML tag. Atomic block packing with a progressive summary-shortening ladder guarantees balanced HTML and preserves both GamerPower attribution and the footer on every run.

### Planned Sprints (Upcoming)
- **Phase 3 Step 9 (Current Gate):** User runs live Telegram DM re-test and Discord live test (`README.md` walkthrough), followed by `docs/PHASE3_TEST_REPORT.md`, Defence Notes, and git tag `phase-3-done`.
- **Sprint 4 — Phase 4 (`Planned, Phase 4`):** Admin REST routes (`POST /api/admin/login`, `POST /api/admin/broadcast`, broadcast/audit/stats endpoints) + React/Vite/Tailwind Web Portal and Admin Dashboard (`frontend/`).
- **Sprint 5 — Phase 5 (`Planned, Phase 5`):** `scripts/seed_demo.py`, 30–50 live giveaway evaluation (`eval_ai.py --live` + manual store-page CSV verification -> `docs/AI_EVALUATION.md`), `docs/USABILITY.md` SUS study (`SUS >= 75`), and final `docs/TEST_REPORT.md`.
- **Sprint 6 — Phase 6 (`Planned, Phase 6`):** Optional Meta Graph API v21.0 & WhatsApp Business Cloud API channels behind feature flags.

---

## 4. Product Backlog & Kanban Snapshot

| Done (Verified in Repo) | In Progress / Verification Gate | Up Next (`Planned, Phase 4`) | Backlog (`Planned, Phase 5 & 6`) |
| :--- | :--- | :--- | :--- |
| • Phase 0: FastAPI, SQLAlchemy models, Argon2id/JWT, Secret Redaction (`1c13863`–`e2abaa2`) | • Phase 3 Live Re-Test: User manual Telegram DM re-test + Discord live test | • `POST /api/admin/login` (using `app/schemas/auth.py`) | • `scripts/seed_demo.py` (`Phase 5`) |
| • Phase 1: GamerPower, CheapShark, RSS, Normalizer, Dedup, APScheduler, `GET /api/games` (`394a1ea`) | • Phase 3 Step 9: `docs/PHASE3_TEST_REPORT.md`, Defence Notes, `phase-3-done` tag | • `POST /api/admin/broadcast` (wiring `broadcast_now()`) & Admin log/stats endpoints | • 30–50 item live `eval_ai.py` + manual store-page verification -> `docs/AI_EVALUATION.md` (`Phase 5`) |
| • Phase 2: Gemini Summarizer, Grounded Q&A, Guardrails, Fallbacks, `POST /api/chat`, `eval_ai.py`, RPM/Cooldown (`phase-2-done`, 227 tests) | • Academic Documentation Suite: `docs/SRS.md`, `docs/diagrams/`, `docs/PROCESS_MODEL.md` *(current deliverable)* | • React + Vite + Tailwind Public Web Portal (`GameCard`, `StoreFilter`, `CountdownTimer`, `ChatWidget`, GamerPower footer) | • SUS Usability Study (`SUS >= 75`, `>= 80%` AI preference) -> `docs/USABILITY.md` (`Phase 5`) |
| • Phase 3 Steps 1–8e: Channel ABC/Manager, Formatters, Telegram & Discord Channels, `BroadcastDispatcher`, `AdminAlertService`, `/health` & `/api/admin/channels/health`, Catalog Routing, Step 8e Parity (`f37506c`, 321 tests) | | • Protected Admin Dashboard (`Admin Login`, `StatusPanel`, `BroadcastLog`, error/audit logs, manual `"Broadcast Now"` modal) & ESLint/Prettier | • Final `docs/TEST_REPORT.md` (`Phase 5`) • Optional `MetaChannel` & `WhatsAppChannel` behind feature flags (`Phase 6`) • *(Optional Could)* Email admin alerts (`FR-041`) |

---

## 5. Definition of Done (DoD)

Aligned with `docs/AGENT_RULES.md`, an increment or phase in FreePlay is **Done** only when every applicable criterion below is satisfied:
1. **Plan & Official API Verification:** Implementation plan approved prior to coding; external API endpoints, parameters, and library behaviors verified against official documentation or live probes (never guessed).
2. **Hard-Constraint Compliance:** Zero prohibited libraries (`baileys`, `whatsapp-web.js`, scraping tools), zero hardcoded secrets or committed `.env` values, mandatory GamerPower attribution and CheapShark redirect URLs preserved, and strict outbound URL rules enforced.
3. **Code Quality & Static Checks:** Type hints and docstrings present; `ruff check` passes with `0` errors on touched backend files; `pip check` clean; for Phase 4 frontend work, `npm run build` and ESLint/Prettier pass cleanly.
4. **Automated & Live Verification Evidence:** New/updated `pytest` tests written alongside code; full offline test suite passes with `0` failures and `0` skipped assertions; application starts cleanly and live-test/browser walkthrough evidence is recorded.
5. **Documentation & Defence Readiness:** `README.md` (Windows PowerShell steps), `docs/PROGRESS.md`, and relevant phase test reports updated; concise **Defence Notes** (purpose, design rationale, data flow, and likely examiner Q&As) prepared.
6. **Clean Version Control:** Changes committed in small, logical increments with Conventional Commit messages and milestone tags at phase gates.
