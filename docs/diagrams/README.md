# FreePlay Mermaid Diagrams

Architecture, behavioral, data-model, and state diagrams derived directly from the FreePlay Phase 0–4 codebase (`backend/app/`, `frontend/src/`, `scripts/`) and [`docs/SRS.md`](../SRS.md) v1.0.

| # | File | Diagram Type | Scope & Source Modules |
| :--- | :--- | :--- | :--- |
| 1 | [01_use_case.md](01_use_case.md) | Use-Case (`flowchart LR`) | Actors (`Gamer`, `Community Follower`, `Admin / Evaluator`, `APScheduler`) and implemented Phase 0–4 vs. deferred/out-of-scope use cases |
| 2 | [02_system_architecture.md](02_system_architecture.md) | System Architecture (`flowchart TB`) | Monorepo components, React SPA + FastAPI serving, `DEMO_MODE` launcher, 4 scheduler jobs, plugin ABCs (`Source`, `Channel`), `VisibilityContext`, ranking, security/CSP, and deferred channels |
| 3 | [03_activity_ingest_enrich_broadcast.md](03_activity_ingest_enrich_broadcast.md) | Activity (`flowchart TD`) | End-to-end ingestion, single-call GamerPower snapshot, RSS confirmation, dedup, stale-offer reconciliation, standalone enrichment job (`10m`), ranked read path, and broadcast dispatch |
| 4 | [04_sequence_telegram_qa.md](04_sequence_telegram_qa.md) | Sequence (`sequenceDiagram`) | Two diagrams: (1) Telegram DM Q&A flow and (2) Web Portal `ChatWidget` Q&A flow with `VisibilityContext`, ranking, shortcuts/slash commands, guardrails, fallback, and `claim_urls` |
| 5 | [05_sequence_broadcast_retry.md](05_sequence_broadcast_retry.md) | Sequence (`sequenceDiagram`) | Admin manual `Broadcast Now` (`dry_run` preview, `confirm=true`, `DEMO_MODE` / concurrent `409` gates, override audit) plus `BroadcastDispatcher` retries, backoff, abandonment, and `"sent"` idempotency |
| 6 | [06_er_database_schema.md](06_er_database_schema.md) | ER Diagram (`erDiagram`) | Exact SQLAlchemy 2.x tables, columns, unique constraints, indexes, foreign-key cascades (`backend/app/models/`), zero-DDL `audit_logs` payloads, and `freeplay.db` vs `freeplay_demo.db` notes |
| 7 | [07_state_broadcast_logs.md](07_state_broadcast_logs.md) | State Diagram (`stateDiagram-v2`) | `BroadcastLog` lifecycle (`Pending`, `Failed`, `Abandoned`, `Sent`) plus read-only `preview_broadcast`, `DEMO_MODE` / concurrent `409` gates, and `VisibilityContext` pre-send skips |
