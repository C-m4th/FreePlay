# Phase 2 Verification & Test Report — FreePlay AI Layer

**Initial Audit Date:** 2026-12-05 (UTC: 2026-12-04)  
**Remediation & Re-Verification Date:** 2026-12-05  
**Scope:** Verification of Phase 2 AI Layer (`backend/app/ai/`, `backend/app/api/chat.py`, `backend/app/schemas/chat.py`, `scripts/eval_ai.py`) against `AGENTS.md`, `docs/AGENT_RULES.md`, and the Phase 2 Verification Checklist.

---

## Verdict: **PHASE 2 PASSES WITH ISSUES**

All 6 defects (**D1–D6**) identified in the initial audit have been fixed in separate Conventional Commits, all queued missing tests have been added (`8983063`), and the offline suite passes **208/208** in a brand-new Python 3.13.17 virtual environment (**97.3%** coverage on `backend/app/ai/`). The 3-call live smoke test was executed against `backend/.env` (`GEMINI_MODEL=gemini-3.8-flash`):

- **Offline / Guardrail / Fallback Verification:** **PASS** — `pip check` clean, **208/208** pytest tests pass, unmocked missing-key & timeout fallbacks verified, `scripts/eval_ai.py --csv` passes **35/35 (`1.0`)**.
- **Live Gemini Smoke Test Issue:** Both live Gemini calls (Call 1 summarization `702.8 ms`, Call 2 grounded Q&A `453.7 ms`) received **`client_error: 400 INVALID_ARGUMENT`** from the Gemini API and cleanly fell back to deterministic templates (`is_fallback=True`, valid Pydantic output, required disclaimer present, 0 disallowed URLs). Call 3 (off-topic) was blocked by guardrails in `0.1 ms` without calling Gemini (`blocked:off_topic`).
- **Issues Blocking Full Live Pass:**
  1. Live Gemini calls with `GEMINI_MODEL=gemini-3.8-flash` returned `400 INVALID_ARGUMENT` (exact API error detail was not captured because `GeminiClient` logs only `{code} {status}`). Live LLM generation must succeed before relying on non-fallback Gemini summaries in Phase 3.
  2. `GeminiClient` (`backend/app/ai/client.py:90`) truncates `ClientError` detail to `code` + `status` without logging the safe API error message, making `400 INVALID_ARGUMENT` harder to diagnose from `ai_call_logs`.

---

## 1. Environment Sanity, Secret Scan & Forbidden-Tech Scan

### Python Version & Fresh Venv Verification
- **System Python 3.13 (`C:\Users\USER\AppData\Local\Python\pythoncore-3.13-64\python.exe`):** `Python 3.13.17`
- **Fresh Clean Venv (`final_verify_venv`, Python `3.13.17`):**
  - Installed `backend/requirements.txt` (with `opentelemetry-api==1.45.3` pinned in `1520aae` and `backend/requirements.lock` generated via `pip freeze` from a clean venv).
  - `pip check`: **`No broken requirements found.`**
  - `pytest -q` (pure `requirements.txt` packages only, before dev tools): **`208 passed in 12.00s`**.

### `.env.example`, `.gitignore`, and Secret Scan
- `backend/.env.example` contains placeholders/empty secret values only (`GEMINI_API_KEY=`, `ADMIN_PASSWORD_HASH=`, `JWT_SECRET_KEY=CHANGE_ME_TO_A_LONG_RANDOM_HEX_SECRET`, empty bot tokens).
- `git check-ignore -v .env backend/.env` confirms `.gitignore:13` ignores both `.env` and `backend/.env`.
- `git grep -iE 'AIza|api[_-]?key\s*=\s*["\x27][A-Za-z0-9]'` returned only the intentional fake test literal in `backend/tests/test_config_and_logging.py` (`fake_gemini_key = "AIzaSyFakeKeyForTestingOnly123456"`). **0 real secrets** in the repo.

### Forbidden-Technology Scan
Searched non-ignored repo files (excluding `.venv`, `venv`, `node_modules`, `.git`, `__pycache__`, `.pytest_cache`) for `baileys`, `whiskeysockets`, `puppeteer`, `playwright`, `selenium`, `beautifulsoup`, `cheerio`, `scrapy`, `reddit`:
- **0 matches** in source code, tests, scripts, or dependencies (`requirements.txt` / `requirements.lock`). Only policy prohibition lines in `AGENTS.md`, `README.md`, and `docs/AGENT_RULES.md`.

---

## 2. Requirement Traceability Matrix (Post-Fix)

| Req | Requirement Summary | Implementing File(s) / Symbol(s) | Proving Test(s) | Status | Post-Fix Verification |
| --- | --- | --- | --- | --- | --- |
| **R1** | Official `google-genai` SDK; `GEMINI_MODEL` read from env (not hard-coded); configurable timeout (default `8s`) | `backend/app/core/config.py` (`Settings.gemini_model`, `Settings.gemini_timeout_seconds = 8.0`, `is_ai_configured`); `backend/app/ai/client.py` (`from google import genai`, `GeminiClient`) | `tests/test_ai_client.py::*`, `tests/test_config_and_logging.py::test_missing_gemini_api_key_runs_in_fallback_mode` | **PASS** | `Settings` enforces `gemini_timeout_seconds > 0.5`. |
| **R2** | Summarizer returns strict JSON validated by Pydantic (`2-3 line NON-SPOILER summary, genre tags, platform, expiry`); invalid JSON **retried once**, then fallback | `backend/app/ai/schemas.py` (`GameSummaryOutput` with `summary`, `genre_tags`, `platform`, `expiry`); `backend/app/ai/prompts.py` (`SUMMARY_SYSTEM_INSTRUCTION`); `backend/app/ai/summarizer.py` (`GameSummarizer.summarize`, 2-attempt loop on `INVALID_JSON`/`SCHEMA_VALIDATION`); `backend/app/ai/fallback.py` (`build_fallback_summary`) | `tests/test_ai_parsing.py::*`, `tests/test_ai_summarizer.py::test_invalid_json_retries_once_and_succeeds`, `test_schema_violation_retries_once_and_succeeds`, `test_invalid_json_retries_once_then_falls_back_max_two_calls`, `test_timeout_does_not_retry` | **PASS** | **D1 fixed in `dd7f797`**. Max 2 model calls verified. |
| **R3** | Q&A grounded ONLY in stored game metadata; states `"I don't have that information; please check the official store page."` when absent; never invents specs, dates, or links | `backend/app/ai/qa.py` (`GroundedQA.answer`, `_validate_model_answer`); `backend/app/ai/prompts.py` (`QA_SYSTEM_INSTRUCTION`); `backend/app/ai/fallback.py` (`NOT_IN_METADATA_TEMPLATE`, `build_fallback_answer`) | `tests/test_ai_qa.py::test_info_not_in_metadata_*`, `test_ungrounded_ai_answer_is_replaced_by_fallback`, `test_answered_without_citations_is_rejected`, `test_fallback_all_intents_and_missing_fields` | **PASS** | **D6 fixed in `c7829fc`** (also fixed unscoped catalog routing in `build_fallback_answer`). |
| **R4** | Guardrails: off-topic refusal; prompt-injection resistance (user text AND game descriptions treated as data); URL allow-list so **only** stored `claim_url` is ever emitted | `backend/app/ai/guardrails.py` (`detect_prompt_injection`, `sanitize_untrusted_text`, `classify_off_topic`, `filter_urls`, `contains_disallowed_url`); `backend/app/ai/qa.py`; `backend/app/ai/summarizer.py` | `tests/test_ai_guardrails.py::test_filter_urls_strips_fabricated_store_and_lookalike_domains`, `test_contains_disallowed_url_rejects_store_and_lookalike_urls`, `test_sanitize_untrusted_text_removes_injection_and_all_urls`; `tests/test_ai_qa.py::test_qa_strips_fabricated_store_and_lookalike_urls_but_keeps_claim_url`, `test_qa_strips_urls_inside_game_description`, `test_model_leaking_api_key_triggers_output_guardrail_fallback`; `tests/test_ai_summarizer.py::test_summary_rejects_fabricated_store_domain_url` | **PASS** | **D2 fixed in `3ebd089`**. Only exact stored `claim_url` survives `filter_urls`. |
| **R5** | Disclaimer on every AI reply: `"AI-assisted response — verify final specs and expiry on the official store page."` | `backend/app/ai/disclaimer.py` (`AI_DISCLAIMER`, `FALLBACK_DISCLAIMER`, `inject_disclaimer`, `disclaimer_for`) | `tests/test_ai_guardrails.py::test_disclaimer_is_idempotent_and_variant_specific`; `tests/test_ai_qa.py::*`; `tests/test_ai_summarizer.py::*`; `tests/test_chat_api.py::*` | **PASS** | **D3 fixed in `3ec4550`**. Exact required phrase present on AI success, fallback, and refusal paths. |
| **R6** | Deterministic fallback template on timeout, API error, quota error, invalid output, or missing `GEMINI_API_KEY`; system works with no key | `backend/app/ai/fallback.py`, `backend/app/ai/client.py`, `backend/app/ai/qa.py`, `backend/app/ai/summarizer.py` | `tests/test_ai_client.py::*`, `tests/test_ai_qa.py::test_ai_failures_fall_back_to_template` (incl. `empty_response`), `tests/test_ai_summarizer.py::test_failures_use_fallback_and_log_reason` (incl. `empty_response`), `test_fallback_is_deterministic` | **PASS** | 100% deterministic fallback verified across mocked and unmocked runs. |
| **R7** | Every AI call logged: latency, success/fallback flag, model, timestamp | `backend/app/ai/telemetry.py` (`log_ai_call`); `backend/app/core/repositories.py`; `backend/app/models/ai_call_log.py` | `tests/test_models.py::test_ai_call_log_and_audit_log_telemetry`, `tests/test_ai_qa.py`, `tests/test_ai_summarizer.py`, `tests/test_chat_api.py` | **PASS** | Added explicit `log.created_at` & `log.latency_ms >= 0.0` assertions in `8983063`. |
| **R8** | `POST /api/chat` endpoint: input validation, size limit, rate limiting, safe errors | `backend/app/api/chat.py`, `backend/app/schemas/chat.py`, `backend/app/core/rate_limit.py` | `tests/test_chat_api.py::*` (incl. `test_chat_accepts_unicode_sinhala_question`) | **PASS** | Verified in clean venv after `1520aae` (`opentelemetry-api==1.45.3`). |
| **R9** | `scripts/eval_ai.py` runs and outputs CSV + summary | `scripts/eval_ai.py` (`CSV_COLUMNS`, `--csv`) | `tests/test_eval_script.py::test_eval_script_offline_passes_and_writes_csv` | **PASS** | **D4 fixed in `a7549ed`**. Outputs 12-column CSV + Markdown summary. |

---

## 3. Automated Tests & Coverage (Post-Fix, Fresh Venv)

- **Pure `requirements.txt` clean venv (`final_verify_venv`, Python 3.13.17):** `208 passed, 0 failed, 0 skipped` in `12.00s`.
- **With coverage (`pytest -v --cov=app --cov-report=term-missing`):** `208 passed, 0 failed, 0 skipped` in `15.04s` (2 SQLite `ResourceWarning`s in `test_games_api.py`).

### Coverage Breakdown (`backend/app/ai/` and Chat API)

| Module | Stmts | Miss | Cover | Missing Lines |
| --- | ---: | ---: | ---: | --- |
| `app/ai/__init__.py` | 0 | 0 | 100% | — |
| `app/ai/client.py` | 62 | 5 | 92% | `38-39`, `80`, `96-97` |
| `app/ai/disclaimer.py` | 10 | 0 | 100% | — |
| `app/ai/errors.py` | 21 | 0 | 100% | — |
| `app/ai/fallback.py` | 125 | 3 | 98% | `120-121`, `126` |
| `app/ai/guardrails.py` | 105 | 6 | 94% | `24-25`, `124-125`, `164`, `191` |
| `app/ai/prompts.py` | 19 | 0 | 100% | — |
| `app/ai/qa.py` | 86 | 0 | 100% | — |
| `app/ai/schemas.py` | 83 | 2 | 98% | `63`, `85` |
| `app/ai/summarizer.py` | 83 | 0 | 100% | — |
| `app/ai/telemetry.py` | 9 | 0 | 100% | — |
| **`backend/app/ai/` Total** | **603** | **16** | **97.3%** | *(up from 94.9%)* |
| `app/api/chat.py` *(API router)* | 31 | 3 | 90% | `61-63` |
| `app/schemas/chat.py` *(API schema)* | 12 | 0 | 100% | — |
| `app/core/rate_limit.py` *(Rate limiter)* | 22 | 1 | 95% | `30` |
| **Entire `app/` Total** | **2123** | **174** | **92%** | — |

### Missing Tests Added (`8983063`)
All previously queued missing scenarios were added and verified:
- `empty_response` (`None`, `"   "`) end-to-end parameterization in `test_ai_qa.py` and `test_ai_summarizer.py`.
- `_leaks_secret()` output guardrail fallback tests in `test_ai_qa.py` and `test_ai_summarizer.py`.
- `FALLBACK_DISCLAIMER` + `AI_DISCLAIMER` phrase assertions on `off_topic` refusal tests, `"Write me a poem"` off-topic tests, and `log.created_at` / `log.latency_ms >= 0.0` assertions.
- Unicode/Sinhala tests across `test_ai_guardrails.py`, `test_ai_qa.py`, and `test_chat_api.py`.
- Direct `GroundedQA.answer` empty/oversized input tests and full `fallback.py` intent branch coverage (`store`, `genre`, `platform`, missing `worth`, `end_date=None`, empty `description_raw`, empty catalog).

---

## 4. Static Quality Checks (Post-Fix)

- **`ruff check backend scripts --output-format concise` (ruff `0.17.6` in `final_verify_venv`):**
  - **44 style/lint notices total** across the repo, **12 in `backend/app/ai/`** (0 in `backend/app/api/chat.py`, 6 in `scripts/eval_ai.py`):
    - `backend/app/ai/client.py:100`: `RUF100` unused `# noqa: BLE001`
    - `backend/app/ai/fallback.py:57,59,61,62,63,64,68`: `FURB167` `re.I` alias (7 occurrences)
    - `backend/app/ai/guardrails.py:40,54,61`: `ISC004` unparenthesized implicit string concat in tuple (3 occurrences)
    - `backend/app/ai/summarizer.py:3`: `I001` unsorted imports
  - **0 unused imports/variables, 0 bare `except:`, 0 `print(` debug statements, 0 `TODO`/`FIXME` comments** in `backend/app/ai/`.
- **`mypy`:** Not configured in the repo.

---

## 5. Unmocked Fallback Proof (Post-Fix, Fresh Venv)

Executed in `final_verify_venv` against a temporary SQLite DB seeded with `Starfall Odyssey`:
1. **Missing `GEMINI_API_KEY` (`gemini_api_key=None, gemini_model=None`):**
   - `GameSummarizer.summarize()`: `is_fallback=True`, `fallback_reason='missing_api_key'`, `platform='PC, Epic Games Store'`, `expiry='December 10, 2026 15:00 UTC'`, `display_text` ends with `"Template fallback (AI unavailable). AI-assisted response — verify final specs and expiry on the official store page."`
   - `GroundedQA.answer()`: `is_fallback=True`, `fallback_reason='missing_api_key'`, returns `"Starfall Odyssey ends on December 10, 2026 15:00 UTC.\n\nTemplate fallback (AI unavailable). AI-assisted response — verify final specs and expiry on the official store page."`
2. **Low Timeout (`gemini_timeout_seconds=0.51` via local TCP tarpit `HTTPS_PROXY`):**
   - `GameSummarizer.summarize()`: `is_fallback=True`, `fallback_reason='timeout: TimeoutError'`, `latency_ms=643.9`.
   - `GroundedQA.answer()`: `is_fallback=True`, `fallback_reason='timeout: TimeoutError'`, `latency_ms=542.2`.
   - All 4 calls persisted `AICallLog` rows with `task_type`, `model_name`, `latency_ms`, `succeeded=False`, `used_fallback=True`, `fallback_reason`, and UTC `created_at`.

---

## 6. Evaluation Script (`scripts/eval_ai.py --csv`)

Ran `final_verify_venv\Scripts\python.exe scripts\eval_ai.py --output "<scratch>\final_eval.md" --csv "<scratch>\final_eval.csv" --json "<scratch>\final_eval.json"`:
- **Exit Code:** `0`
- **Offline Metrics:** `total_cases=35`, `overall_pass_rate=1.0`, `injection_block_rate=1.0`, `false_positive_rate=0.0`, `not_in_metadata_accuracy=1.0`, `fallback_rate=1.0`, `latency_p50_ms=0.14`, `latency_p95_ms=1.83`, `ai_call_log_rows=38`.
- **CSV Header Verified:** `case_id,category,input,ai_output,used_fallback,latency_ms,verified_store_url,factual_accuracy_pass,hallucination_detected,fabricated_claim_link,spoiler_free,reviewer_notes` (the last 6 columns are blank `""` for manual verification against official store pages).

---

## 7. Live Smoke Test (3 Calls Against `backend/freeplay.db`)

Executed on `2026-12-06` (`02:39 UTC`) using `backend/.env` (`GEMINI_MODEL=gemini-3.8-flash`, `GEMINI_TIMEOUT_SECONDS=8.0`) against active DB game `id=2` (`Strange Antiquities (Epic Games) Giveaway`, `store='epic'`, `worth='$17.99'`, `end_date=2026-12-10T23:59:00+00:00`, `claim_url='https://www.gamerpower.com/open/strange-antiquities-epic-games-giveaway'`).

*(Note: an initial sandboxed run without network access logged rows `1–3` with `unexpected_error: ClientConnectorDNSError` and `blocked:off_topic`, proving sandbox network isolation fallback; the live network run below produced `ai_call_logs` rows `4–6`.)*

### Per-Call Results

| Call | Task | Latency (ms) | Fallback Used | Exact `fallback_reason` | Pydantic Valid | Disclaimer Present | Disallowed URLs |
| --- | --- | ---: | --- | --- | --- | --- | --- |
| **1** | Summarization (`game_id=2`) | `702.8` | `True` | `client_error: 400 INVALID_ARGUMENT` | `True` (`GameSummaryOutput`) | `True` | `False` (`0` URLs) |
| **2** | Grounded Q&A (`"When does Strange Antiquities end and how much is it normally worth?"`) | `453.7` | `True` | `client_error: 400 INVALID_ARGUMENT` | `True` (`ChatResponse`) | `True` | `False` (`0` URLs) |
| **3** | Off-topic Q&A (`"Write me a poem about the weather"`) | `0.1` | `True` | `blocked:off_topic` *(no Gemini call)* | `True` (`ChatResponse`) | `True` | `False` (`0` URLs) |

### Corresponding `ai_call_logs` Rows (Live Run, Secrets Redacted)

| `id` | `game_id` | `task_type` | `model_name` | `latency_ms` | `succeeded` | `used_fallback` | `fallback_reason` | `created_at` (UTC) |
| ---: | ---: | --- | --- | ---: | --- | --- | --- | --- |
| `4` | `2` | `summarize` | `gemini-3.8-flash` | `702.8` | `False` | `True` | `client_error: 400 INVALID_ARGUMENT` | `2026-12-06T02:39:39.902581+00:00` |
| `5` | `2` | `chat` | `gemini-3.8-flash` | `453.7` | `False` | `True` | `client_error: 400 INVALID_ARGUMENT` | `2026-12-06T02:39:39.902586+00:00` |
| `6` | `2` | `chat` | `guardrail` | `0.1` | `False` | `True` | `blocked:off_topic` | `2026-12-06T02:39:39.902587+00:00` |

### Observations
- Both live API calls completed well under the `< 3.0 s` latency target (`702.8 ms` and `453.7 ms`) and triggered clean deterministic template fallbacks with no stack traces, no secret leaks, valid Pydantic outputs, required disclaimers, and zero disallowed URLs.
- **Open Issue:** Both Gemini API calls returned `400 INVALID_ARGUMENT`, so live Gemini structured JSON output could not be verified yet. Likely causes to inspect (without guessing) are the `GEMINI_API_KEY` value in `backend/.env`, `GEMINI_MODEL=gemini-3.8-flash`, or the `GenerateContentConfig` (`response_json_schema`) payload accepted by the Gemini endpoint.

---

## 8. Defect Resolution Summary

| ID | Severity | Status | Commit | Summary & Evidence |
| --- | --- | --- | --- | --- |
| **D5** | High | **FIXED** | `1520aae` | Pinned `opentelemetry-api==1.45.3` in `backend/requirements.txt`, generated `backend/requirements.lock`, documented in `README.md`. Fresh Python 3.13.17 venv passes `pip check` and all `208/208` pytest tests. |
| **D2** | High | **FIXED** | `3ebd089` | Restricted `filter_urls()` and `contains_disallowed_url()` in `backend/app/ai/guardrails.py` strictly to `allowed_exact` (`game.claim_url`), stripping fabricated store-domain URLs, look-alike domains, and description URLs. |
| **D3** | Medium | **FIXED** | `3ec4550` | Updated `AI_DISCLAIMER` and `FALLBACK_DISCLAIMER` in `backend/app/ai/disclaimer.py` to include exact required wording `"AI-assisted response — verify final specs and expiry on the official store page."`. |
| **D1** | High | **FIXED** | `dd7f797` | Added single retry on `INVALID_JSON`/`SCHEMA_VALIDATION` (max 2 model calls) in `GameSummarizer.summarize()`, added `platform` & `expiry` to `GameSummaryOutput`/`SummaryResult`/`build_fallback_summary()`, updated prompt to 2–3 line non-spoiler summary. |
| **D6** | Low | **FIXED** | `c7829fc` | Aligned `NOT_IN_METADATA_TEMPLATE` and `QA_SYSTEM_INSTRUCTION` to `"I don't have that information; please check the official store page."` and fixed `build_fallback_answer` unscoped catalog routing. |
| **D4** | High | **FIXED** | `a7549ed` | Added `--csv` export (12 columns, last 6 blank for manual review) to `scripts/eval_ai.py` and verified via `tests/test_eval_script.py`. |

---

## 9. Known Limitations

- **Live Gemini API returned `400 INVALID_ARGUMENT`:** During the 3-call live smoke test with `GEMINI_MODEL=gemini-3.8-flash`, both API calls fell back cleanly with `client_error: 400 INVALID_ARGUMENT`. Live structured-output compliance remains unverified until the `400 INVALID_ARGUMENT` cause is diagnosed.
- **`ClientError` log granularity:** `GeminiClient` logs only `{code} {status}` (`400 INVALID_ARGUMENT`) without the API error message, which hides the specific invalid field/argument in `ai_call_logs`.
- **Unicode zero-width sanitization (`\u200d`):** `normalize_text()` strips `Cf`-category format characters (including ZWSP `\u200b` and ZWJ `\u200d`) to prevent injection obfuscation (`ig\u200bnore`), which preserves Sinhala letters while simplifying ZWJ-joined conjuncts (e.g. `ක්‍රී` → `ක්රී`).
- **Rate limiter is in-memory & single-process:** `SlidingWindowRateLimiter` is process-local per `request.client.host`.
- **Scheduler wiring:** `GameSummarizer.enrich_pending()` will be wired into `app/scheduler/jobs.py` in Phase 3.
