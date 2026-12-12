# State Diagram — `broadcast_logs` Delivery Lifecycle

> Derived from `backend/app/models/broadcast_log.py`, `backend/app/core/repositories.py` (`BroadcastLogRepository`), and `backend/app/broadcast/dispatcher.py` (`BroadcastDispatcher`).

```mermaid
stateDiagram-v2
    [*] --> Pending: Active, unexpired game within 48h window\n(no broadcast_logs row yet for game_id, channel_name)

    Pending --> Sent: channel.send_alert() succeeds\nstatus="sent", attempts=real_attempts
    Pending --> Failed: Transient or permanent error with total_attempts < 5\nOR rate-limit deferral retry_after > 30s (attempts_delta=0)
    Pending --> Abandoned: Error exhausts max_total_attempts\n(only when max_total_attempts <= max_retries)

    Failed --> Sent: Later sweep send_alert() succeeds\nstatus="sent"
    Failed --> Failed: Later sweep fails with total_attempts < 5\nOR rate-limit deferral retry_after > 30s (attempts_delta=0)
    Failed --> Abandoned: Cumulative total_attempts >= 5\n(BROADCAST_MAX_TOTAL_ATTEMPTS)\nLogs broadcast.abandoned + AdminAlertService

    Abandoned --> Failed: Manual broadcast_now(..., retry_abandoned=True)\nreset_abandoned() sets status="failed", attempts=0, error_message=None\nLogs broadcast.retry_abandoned

    Sent --> [*]: Terminal & immutable\nrecord_outcome() and reset_abandoned() never overwrite "sent"
```

## Notes on Pre-Send Skips & Expiry
- **Logical `Pending` vs Persisted Row:** Before the first delivery outcome is recorded for `(game_id, channel_name)`, no row exists in `broadcast_logs`. `BroadcastLogRepository.list_pending_games_for_channels()` selects active, unexpired games lacking a terminal row (`"sent"` or `"abandoned"`).
- **Rate-Limit Deferrals (`skipped` attempt increment):** When a channel raises `ChannelRateLimitError` with `retry_after > BROADCAST_RETRY_MAX_SECONDS` (`30.0s`), `BroadcastDispatcher` emits `AuditLog(event_type="broadcast.deferred")` and records `status="failed"` with `attempts_delta=0` so rate-limit backpressure never prematurely exhausts the 5-attempt lifetime cap.
- **Game Expiration (`skipped_expired`):** If a game's `status` becomes `"expired"` or `end_date <= now` while in `Pending` or `Failed`, `BroadcastDispatcher` skips delivery (`status="skipped_expired"`) without creating or advancing attempts.
