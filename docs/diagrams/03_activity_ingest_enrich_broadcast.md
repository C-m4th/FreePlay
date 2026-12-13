# Activity Diagram — Ingest, Enrich, and Broadcast Flow

> Derived from `backend/app/ingestion/pipeline.py`, `backend/app/scheduler/jobs.py`, `backend/app/ai/summarizer.py`, and `backend/app/broadcast/dispatcher.py`.

```mermaid
flowchart TD
    Start(["Start: Scheduled Poll (30m) or Manual Trigger"]) --> FetchAll["Run IngestionPipeline.run()\nPoll GamerPower, CheapShark, RSS concurrently via asyncio.gather"]
    FetchAll --> SourceCheck{"For each Source:\nFetch succeeded?"}

    SourceCheck -- "No (SourceFetchError)" --> LogSourceErr["Record AuditLog (ingestion.source_error)\nNotify AdminAlertService.record_failure()"]
    SourceCheck -- "Yes" --> Normalize["Run normalize_raw_item()\nClean title, canonical store, strip UTM, parse UTC end_date"]

    LogSourceErr --> CollectAll["Aggregate valid NormalizedGame items\n(other sources remain isolated)"]
    Normalize --> CollectAll

    CollectAll --> DedupBatch["Run deduplicate_batch()\nPriority: gamerpower > cheapshark > rss\nKeys: claim_url_hash, GP slug, (store, normalized_title), generic-store bridge"]
    DedupBatch --> UpsertLoop["GameRepository.upsert_game()\nInsert new games or merge metadata idempotently"]
    UpsertLoop --> CommitPoll["Record AuditLog (ingestion.poll) and commit\nReset AdminAlertService.record_success() for healthy sources"]

    CommitPoll --> CheckInserted{"report.inserted > 0\nor 5m Broadcast Sweep?"}
    CheckInserted -- "No" --> EndNoOp(["End Cycle"])
    CheckInserted -- "Yes" --> AcquireLock["BroadcastDispatcher.dispatch_pending()\nAcquire asyncio.Lock"]

    AcquireLock --> QueryPending["list_pending_games_for_channels()\nActive, unexpired, first_seen >= now-48h, limit=5, oldest-first"]
    QueryPending --> AnyPending{"Any pending\ngame IDs?"}
    AnyPending -- "No" --> EndSweep(["Release Lock & Return Report"])
    AnyPending -- "Yes" --> CheckAI{"Target games need summary\nand Gemini configured\nand no 429 cooldown?"}

    CheckAI -- "No" --> DeliverLoop["Sequential per-game delivery loop\n(3.0s pacing between attempted games)"]
    CheckAI -- "Yes" --> EnrichTarget["GameSummarizer.enrich_game_ids()\nTarget sweep IDs only within 10.0s timeout"]
    EnrichTarget --> EnrichOutcome{"Gemini JSON valid\nwithin RPM & timeout?"}
    EnrichOutcome -- "Yes" --> SaveAISummary["Store ai_summary + ai_genre_tags\n(ai_is_fallback=False) + AICallLog"]
    EnrichOutcome -- "No (Timeout/429/Invalid)" --> SaveFallback["Store deterministic build_fallback_summary()\n(ai_is_fallback=True) + AICallLog"]
    SaveAISummary --> DeliverLoop
    SaveFallback --> DeliverLoop

    DeliverLoop --> ChannelLoop["For each enabled Channel\nin ChannelManager (try/except isolated)"]
    ChannelLoop --> SendAlert["Check active/unexpired & BroadcastLog != sent/abandoned\nFormat HTML/Embed (claim_url + static GamerPower/channel links)\nSend via channel.send_alert() with bounded retry"]
    SendAlert --> PersistOutcome["Commit BroadcastLog (sent / failed / abandoned)\nRecord AuditLog + update AdminAlertService"]
    PersistOutcome --> MoreGames{"More pending\ngames in sweep?"}
    MoreGames -- "Yes" --> DeliverLoop
    MoreGames -- "No" --> EndSweep
```
