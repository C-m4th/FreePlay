# FreePlay Mermaid Diagrams

Architecture, behavioral, data-model, and state diagrams derived directly from the FreePlay codebase (`backend/app/`) and project specification (`docs/SRS.md`).

| # | File | Diagram Type | Scope & Source Modules |
| :--- | :--- | :--- | :--- |
| 1 | [01_use_case.md](01_use_case.md) | Use-Case (`flowchart LR`) | Actors (`Gamer`, `Community Follower`, `Admin`, `APScheduler`) and implemented vs. `Planned, Phase 4` use cases |
| 2 | [02_system_architecture.md](02_system_architecture.md) | System Architecture (`flowchart TB`) | Monorepo components, plugin ABCs (`Source`, `Channel`), FastAPI `lifespan`, external APIs, and `Planned, Phase 4` / `Phase 6` boundaries |
| 3 | [03_activity_ingest_enrich_broadcast.md](03_activity_ingest_enrich_broadcast.md) | Activity (`flowchart TD`) | End-to-end `IngestionPipeline -> GameRepository -> run_broadcast_job -> enrich_game_ids -> BroadcastDispatcher` flow |
| 4 | [04_sequence_telegram_qa.md](04_sequence_telegram_qa.md) | Sequence (`sequenceDiagram`) | Telegram DM question through rate limiter, zero-AI shortcuts, `GroundedQA`, `GeminiClient`, guardrails, fallback, and `_safe_reply` |
| 5 | [05_sequence_broadcast_retry.md](05_sequence_broadcast_retry.md) | Sequence (`sequenceDiagram`) | `BroadcastDispatcher.dispatch_pending` lock, retries, `Retry-After` deferral, backoff + jitter, permanent abandonment, and `"sent"` idempotency |
| 6 | [06_er_database_schema.md](06_er_database_schema.md) | ER Diagram (`erDiagram`) | Exact SQLAlchemy 2.x tables, columns, unique constraints, indexes, and foreign-key cascades (`backend/app/models/`) |
| 7 | [07_state_broadcast_logs.md](07_state_broadcast_logs.md) | State Diagram (`stateDiagram-v2`) | `BroadcastLog` lifecycle (`Pending`, `Failed`, `Abandoned`, `Sent`) including `retry_abandoned` and `skipped_expired` |
