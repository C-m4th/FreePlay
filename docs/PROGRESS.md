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
- **Status:** Implemented, awaiting review (not committed/tagged)
- **Completed:** Gemini client (typed errors), strict-JSON summarizer, grounded Q&A, guardrails (injection, off-topic, URL allow-list), disclaimers, deterministic fallback, AI call logging, `POST /api/chat` (rate-limited), `scripts/eval_ai.py`.
- **Tests / evidence:** 178 pytest tests pass; offline eval 35/35 (100%), report in `docs/ai_eval_report.md`. Live Gemini NOT exercised (no key used).
- **Key decisions (and why):** guardrails run before any model call; model output re-validated (schema, grounding, URL filter); fallback reasons logged server-side only; untrusted descriptions sanitized before prompting.
- **Known issues / TODOs:** run `eval_ai.py --live` with a real key; confirm GEMINI_MODEL name in official docs; fallback latency numbers are template-only; wire summarizer into the scheduler in Phase 3.
- **Commit / tag (suggested):** `feat(ai): add Gemini client, guardrails, grounded chat and eval script`
### Phase 3: Telegram + Discord + Dispatcher
### Phase 4: Web Portal + Admin Dashboard
### Phase 5: Testing, Evaluation, Docs
### Phase 6: Extended Channels (optional)

## Decisions register
| Date | Decision | Reason |
|---|---|---|

## Open questions for the lecturer / myself
-