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
- **Status:** Verified — **PASSES PENDING LIVE TEST** (D1–D6 fixed and missing tests added; awaiting live Gemini smoke test with user key)
- **Completed:** Gemini client (typed errors), strict-JSON summarizer (1-retry on invalid JSON/schema, `platform` & `expiry` fields, 2–3 line non-spoiler prompt), grounded Q&A, guardrails (injection, off-topic, strict `claim_url`-only URL allow-list), required disclaimers, deterministic fallback, AI call logging, `POST /api/chat` (rate-limited), `scripts/eval_ai.py` with `--csv` export, `backend/requirements.lock`. Full audit & verification report in `docs/PHASE2_TEST_REPORT.md`.
- **Tests / evidence:**
  - Fresh Python 3.13.17 venv (`requirements.txt` with `opentelemetry-api==1.45.3`): `pip check` clean, **208/208 pytest tests pass** (0 failed, 0 skipped) in `12.00s`.
  - Coverage run (`208 passed` in `15.04s`): `backend/app/ai/` statement coverage **97.3%** (`587/603`); `app/api/chat.py` **90%**; overall `app/` **92%**.
  - Unmocked fallback verified in fresh venv for missing `GEMINI_API_KEY` and TCP-tarpit timeout (`timeout: TimeoutError`).
  - `scripts/eval_ai.py --csv` offline pass **35/35 (`1.0`)**, writes 12-column CSV (last 6 blank for manual store-page verification).
  - Live Gemini smoke test: **SKIPPED** per user instruction (pending user-supplied key).
- **Key decisions (and why):** guardrails run before any model call; model output re-validated (schema, grounding, strict `claim_url`-only filter); fallback reasons logged server-side only; untrusted descriptions sanitized before prompting; `opentelemetry-api==1.45.3` pinned + `requirements.lock` added for deterministic clean-machine installs.
- **Known issues / TODOs:**
  - Run Section 8 live smoke test (<=3 calls) once `GEMINI_API_KEY` is provided, and confirm `GEMINI_MODEL` name in official docs.
  - Wire `GameSummarizer.enrich_pending()` into the scheduler in Phase 3.
- **Prerequisites for Phase 3:** Run the live Gemini smoke test (< 3.0 s avg latency) and wire `GameSummarizer.enrich_pending()` into the scheduler.
- **Commits:**
  - `1520aae` `fix(deps): pin opentelemetry-api==1.45.3 and add requirements.lock` (D5)
  - `3ebd089` `fix(ai): restrict URL allow-list to stored claim_url` (D2)
  - `3ec4550` `fix(ai): align AI disclaimer wording to specification` (D3)
  - `dd7f797` `fix(ai): add single JSON retry, platform/expiry fields, and non-spoiler prompt` (D1)
  - `c7829fc` `fix(ai): align absent-metadata message to specification` (D6)
  - `a7549ed` `feat(eval): add CSV export with manual verification columns to eval_ai.py` (D4)
  - `8983063` `test(ai): add missing guardrail, fallback, logging, and Unicode/Sinhala tests`
### Phase 3: Telegram + Discord + Dispatcher
### Phase 4: Web Portal + Admin Dashboard
### Phase 5: Testing, Evaluation, Docs
### Phase 6: Extended Channels (optional)

## Decisions register
| Date | Decision | Reason |
|---|---|---|

## Open questions for the lecturer / myself
-