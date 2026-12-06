# FreePlay: Progress Log

> Updated by the agent at the end of every phase. Treat this file as the project's memory.

## Current status
- Current phase: Phase 0-M (migration)
- Last completed gate: none
- Last git tag: none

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
- **Status:** Verified — **PASSES** (D1–D6 + live `400` deadline bug fixed, **212/212** tests pass, 3-call live smoke test on `gemini-3.5-flash-lite` succeeded with `used_fallback=False`)
- **Completed:** Gemini client (typed errors, sanitized 200-char redacted error details, `10s` `HttpOptions` server deadline clamp + `8s` client `asyncio.wait_for`), strict-JSON summarizer (1-retry on invalid JSON/schema, `platform` & `expiry` fields, 2–3 line non-spoiler prompt), grounded Q&A, guardrails (injection, off-topic, strict `claim_url`-only URL allow-list), required disclaimers, deterministic fallback, AI call logging, `POST /api/chat` (rate-limited), `scripts/eval_ai.py` (`--csv` export + `--throttle-seconds`), `backend/requirements.lock`. Full audit & verification report in `docs/PHASE2_TEST_REPORT.md`.
- **Tests / evidence:**
  - Fresh Python 3.13.17 venv (`requirements.txt` with `opentelemetry-api==1.45.3`): `pip check` clean, `208/208` passed (`97.3%` coverage on `backend/app/ai/`), and after the 4 new error-detail/timeout-clamp/throttle tests: **212/212 pytest tests pass** (0 failed, 0 skipped) in `22.05s`.
  - Unmocked fallback verified in fresh venv for missing `GEMINI_API_KEY` and TCP-tarpit timeout (`timeout: TimeoutError`).
  - `scripts/eval_ai.py --csv` offline pass **35/35 (`1.0`)**, writes 12-column CSV (last 6 blank for manual store-page verification) and supports `--throttle-seconds`.
  - Live Gemini smoke test (`backend/.env`, `GEMINI_MODEL=gemini-3.5-flash-lite`, `ai_call_logs` rows `7–9`):
    - Call 1 summarization (`game_id=2`): `1144.3 ms`, `used_fallback=False`, valid `GameSummaryOutput`, required disclaimer present, `0` disallowed URLs.
    - Call 2 grounded Q&A: `937.2 ms`, `used_fallback=False`, valid `QAAnswerOutput` / `ChatResponse`, required disclaimer present, `0` disallowed URLs.
    - Call 3 off-topic Q&A: `0.1 ms`, `status='off_topic'`, `model_name='guardrail'`, `blocked:off_topic`, required disclaimer present.
    - Average live Gemini latency: **`1040.8 ms` (`1.04 s`)** vs `< 3.0 s` target.
- **Key decisions (and why):** guardrails run before any model call; model output re-validated (schema, grounding, strict `claim_url`-only filter); fallback reasons logged server-side only (sanitized, secret-redacted, max 200 chars); untrusted descriptions sanitized before prompting; `HttpOptions.timeout` clamped to `>= 10_000 ms` (`X-Server-Timeout` minimum) while `asyncio.wait_for` enforces `GEMINI_TIMEOUT_SECONDS`; `opentelemetry-api==1.45.3` pinned + `requirements.lock` added.
- **Known issues / TODOs:**
  - Review & approve proposed free-tier resilience enhancements: global `GEMINI_MAX_RPM` limiter, 429 cooldown circuit-breaker, and per-game summary caching.
  - Wire `GameSummarizer.enrich_pending()` into the scheduler in Phase 3.
- **Prerequisites for Phase 3:** Wire `GameSummarizer.enrich_pending()` into the scheduler (and optionally add RPM/cooldown/caching if approved).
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
### Phase 3: Telegram + Discord + Dispatcher
### Phase 4: Web Portal + Admin Dashboard
### Phase 5: Testing, Evaluation, Docs
### Phase 6: Extended Channels (optional)

## Decisions register
| Date | Decision | Reason |
|---|---|---|

## Open questions for the lecturer / myself
-