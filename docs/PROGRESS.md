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
- **Status:** Verified — **PASSES WITH ISSUES** (D1–D6 fixed, 208/208 tests pass, 3-call live smoke test ran; live Gemini calls returned `client_error: 400 INVALID_ARGUMENT` and fell back cleanly)
- **Completed:** Gemini client (typed errors), strict-JSON summarizer (1-retry on invalid JSON/schema, `platform` & `expiry` fields, 2–3 line non-spoiler prompt), grounded Q&A, guardrails (injection, off-topic, strict `claim_url`-only URL allow-list), required disclaimers, deterministic fallback, AI call logging, `POST /api/chat` (rate-limited), `scripts/eval_ai.py` with `--csv` export, `backend/requirements.lock`. Full audit & verification report in `docs/PHASE2_TEST_REPORT.md`.
- **Tests / evidence:**
  - Fresh Python 3.13.17 venv (`requirements.txt` with `opentelemetry-api==1.45.3`): `pip check` clean, **208/208 pytest tests pass** (0 failed, 0 skipped) in `12.00s`.
  - Coverage run (`208 passed` in `15.04s`): `backend/app/ai/` statement coverage **97.3%** (`587/603`); `app/api/chat.py` **90%**; overall `app/` **92%**.
  - Unmocked fallback verified in fresh venv for missing `GEMINI_API_KEY` and TCP-tarpit timeout (`timeout: TimeoutError`).
  - `scripts/eval_ai.py --csv` offline pass **35/35 (`1.0`)**, writes 12-column CSV (last 6 blank for manual store-page verification).
  - Live Gemini smoke test (3 calls against `freeplay.db`, `GEMINI_MODEL=gemini-3.8-flash`): Call 1 summary (`702.8 ms`) and Call 2 Q&A (`453.7 ms`) both returned `client_error: 400 INVALID_ARGUMENT` and fell back cleanly with valid Pydantic output, required disclaimer, and 0 disallowed URLs; Call 3 off-topic (`0.1 ms`) refused without calling Gemini (`blocked:off_topic`). Verified in `ai_call_logs` rows `4–6`.
- **Key decisions (and why):** guardrails run before any model call; model output re-validated (schema, grounding, strict `claim_url`-only filter); fallback reasons logged server-side only; untrusted descriptions sanitized before prompting; `opentelemetry-api==1.45.3` pinned + `requirements.lock` added for deterministic clean-machine installs.
- **Known issues / TODOs:**
  - Investigate `client_error: 400 INVALID_ARGUMENT` on live Gemini calls (verify `GEMINI_API_KEY`, `GEMINI_MODEL=gemini-3.8-flash`, or `GenerateContentConfig` schema payload) and re-run live smoke test once resolved.
  - Consider including the safe API error message (not just code/status) in `GeminiClient` `ClientError` detail for easier debugging.
  - Wire `GameSummarizer.enrich_pending()` into the scheduler in Phase 3.
- **Prerequisites for Phase 3:** Resolve `400 INVALID_ARGUMENT` on live Gemini calls (< 3.0 s avg latency with `is_fallback=False`) and wire `GameSummarizer.enrich_pending()` into the scheduler.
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