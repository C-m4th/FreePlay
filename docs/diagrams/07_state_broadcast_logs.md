# State Diagram — `broadcast_logs` Delivery Lifecycle

> Derived from `backend/app/models/broadcast_log.py`, `backend/app/core/repositories.py` (`BroadcastLogRepository`), `backend/app/core/visibility.py`, `backend/app/broadcast/service.py`, and `backend/app/broadcast/dispatcher.py`.

```mermaid
stateDiagram-v2
    [*] --> Pending: Eligible active offer (VisibilityContext OK,\n48h window or audited override <= 25)

    Pending --> Sent: channel.send_alert() succeeds\nstatus="sent", attempts=real_attempts
    Pending --> Failed: Transient/permanent error (total_attempts < 5)\nOR Retry-After > 30s deferral (attempts_delta=0)
    Pending --> Abandoned: Error exhausts max_total_attempts\n(when max_total_attempts <= max_retries)

    Failed --> Sent: Later sweep send_alert() succeeds\nstatus="sent"
    Failed --> Failed: Later sweep fails (total_attempts < 5)\nOR Retry-After > 30s deferral (attempts_delta=0)
    Failed --> Abandoned: Cumulative total_attempts >= 5\nLogs broadcast.abandoned + AdminAlertService

    Abandoned --> Failed: Manual broadcast_now(retry_abandoned=True, confirm=True)\nreset_abandoned() sets status="failed", attempts=0\nLogs broadcast.retry_abandoned

    Sent --> [*]: Terminal & immutable\nrecord_outcome() and reset_abandoned() never overwrite "sent"
```

## Notes on Pre-Send Gates, Dry-Run Preview & Skips
- **Logical `Pending` vs Persisted Row:** Before the first delivery attempt completes for `(game_id, channel_name)`, no row exists in `broadcast_logs`.
- **Read-Only Dry-Run Preview (`preview_broadcast`):** `POST /api/admin/broadcast` with `dry_run=true` reads pending offers (`include_abandoned=True` when previewing retries) **without** transitioning any row state, writing `audit_logs`, calling Gemini, or sending messages.
- **API Safety Gates (`HTTP 409` / `HTTP 400`):** Live sends require `confirm=true` (`400` otherwise). `DEMO_MODE=true` rejects live sends (`409`) unless `DEMO_ALLOW_LIVE_SEND=true` AND at least one channel is enabled (max `3` games/call). Concurrent manual requests return `409` while `BroadcastDispatcher._lock` is held. Audited flood-guard overrides (`admin.override_flood_guard`) cap `limit <= 25`.
- **Rate-Limit Deferrals (`attempts_delta=0`):** When a channel raises `ChannelRateLimitError` with `retry_after > 30.0s`, the dispatcher records `broadcast.deferred` and leaves `attempts` unchanged.
- **Visibility & Expiry Skips:** Offers failing `VisibilityContext` (`inactive`, `expired_end_date`, `merged_duplicate`, `non_game`, `unconfirmed_rss`, `suspect_past_description`) are skipped (`skipped_expired` for expired items) without creating or advancing attempts.
