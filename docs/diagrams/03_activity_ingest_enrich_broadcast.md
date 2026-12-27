# Activity Diagram — Ingest, Reconcile, Enrich, Rank, and Broadcast Flow

> Derived from `backend/app/ingestion/pipeline.py`, `reconciler.py`, `backend/app/core/visibility.py`, `ranking.py`, `backend/app/scheduler/jobs.py`, `backend/app/ai/summarizer.py`, and `backend/app/broadcast/dispatcher.py`.

```mermaid
flowchart TD
    Start(["Start: App Lifespan / Trigger"]) --> DemoGate{"DEMO_MODE=true?"}
    DemoGate -- "Yes" --> DemoOff["Scheduler, Ingestion, Reconcile & Enrichment\nforced OFF (uses freeplay_demo.db)"]
    DemoOff --> ReadRank

    DemoGate -- "No" --> PollStart["30m ingestion_poll:\nIngestionPipeline.run()"]
    PollStart --> FetchAll["Fetch GamerPower (?platform=pc full snapshot),\nCheapShark ($0 deals), RSS feeds concurrently"]
    FetchAll --> SourceCheck{"Source succeeded?"}
    SourceCheck -- "No (SourceFetchError)" --> LogSourceErr["AuditLog (ingestion.source_error)\nAdminAlertService.record_failure()"]
    SourceCheck -- "Yes" --> Normalize["normalize_raw_item()\nTitle/store/URL/UTC end_date & EST->UTC published_date"]
    LogSourceErr --> CollectAll["Aggregate valid NormalizedGame items\n(other sources remain isolated)"]
    Normalize --> CollectAll

    CollectAll --> DedupBatch["deduplicate_batch()\nPriority: gamerpower > cheapshark > rss"]
    DedupBatch --> RssConfirm{"RSS item absent from\nvalid GP snapshot?"}
    RssConfirm -- "Yes" --> SkipRss["Skip & log ingest.skipped_unconfirmed_rss"]
    RssConfirm -- "No" --> UpsertLoop["GameRepository.upsert_game()\nCross-source dedup, never reactivate merged"]
    SkipRss --> Reconcile
    UpsertLoop --> Reconcile["reconcile_snapshots()\nStore reconcile.source_snapshot & rss_published\n2-miss expiry, end_date backfill, >30% AND >10 breaker"]
    Reconcile --> BreakerCheck{"Circuit-breaker\naborted?"}
    BreakerCheck -- "Yes" --> AlertBreaker["AdminAlertService.send_alert()\n(reconcile:circuit_breaker)"]
    BreakerCheck -- "No" --> CheckInserted{"report.inserted > 0?"}
    AlertBreaker --> CheckInserted

    EnrichJob["10m game_enrichment (batch=3):\nlist_ranked_games(sort=newest)"] --> EnrichCheck{"AI configured &\nnot in 429 cooldown?"}
    EnrichCheck -- "Yes" --> EnrichStandalone["GameSummarizer.enrich_game_ids()\nPer-game 10.0s timeout, save AI or fallback"]
    EnrichCheck -- "No" --> EndEnrich(["Skip Enrichment Cycle"])
    EnrichStandalone --> ReadRank

    CheckInserted -- "No" --> ReadRank["Public Read & Ranking Path:\nVisibilityContext + rank_offers(OFFER_RANK_ORDER,\nUTC listed_time, sort/facets)\n-> Web Portal, Bots & Q&A"]
    CheckInserted -- "Yes" --> AcquireLock["5m Broadcast Sweep or Post-Insert Trigger"]

    ManualAdmin["Admin Broadcast Now\n(POST /api/admin/broadcast)"] --> DryRunGate{"dry_run=true?"}
    DryRunGate -- "Yes" --> PreviewOnly["preview_broadcast()\n0 sends, 0 DB writes, 0 AI calls"]
    DryRunGate -- "No (confirm=true)" --> SafetyGate{"DEMO_MODE blocked OR\ndispatcher.is_busy?"}
    SafetyGate -- "Yes" --> Return409(["Return HTTP 409 Conflict"])
    SafetyGate -- "No" --> AcquireLock

    AcquireLock --> QueryPending["list_pending_games_for_channels()\nActive, unexpired, VisibilityContext, 48h/5-cap/oldest-first"]
    QueryPending --> AnyPending{"Any pending\ngame IDs?"}
    AnyPending -- "No" --> EndSweep(["Release Lock & Return Report"])
    AnyPending -- "Yes" --> PreEnrich["Target-only enrich_game_ids()\nPer-game 10.0s timeout (fallback on error/429)"]
    PreEnrich --> DeliverLoop["Sequential per-game delivery (3.0s pacing)\nPre-send VisibilityContext re-check"]
    DeliverLoop --> SendAlert["ChannelManager isolated send_alert()\nBounded retries / Retry-After / immutable sent"]
    SendAlert --> PersistOutcome["Commit BroadcastLog & AuditLog\nUpdate AdminAlertService"]
    PersistOutcome --> MoreGames{"More pending\ngames?"}
    MoreGames -- "Yes" --> DeliverLoop
    MoreGames -- "No" --> EndSweep
```
