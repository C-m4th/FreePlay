# Sequence Diagram — Admin Broadcast Now & Dispatcher Retries

> Derived from `frontend/src/components/BroadcastNowPanel.tsx`, `backend/app/api/admin.py`, `backend/app/broadcast/service.py`, `backend/app/broadcast/dispatcher.py`, `backend/app/core/visibility.py`, and `backend/app/broadcast/admin_alerts.py`.

```mermaid
sequenceDiagram
    actor Admin
    participant UI as BroadcastNowPanel
    participant API as POST /api/admin/broadcast
    participant Svc as preview_broadcast / broadcast_now
    participant Disp as BroadcastDispatcher
    participant DB as Game, Visibility, BroadcastLog & AuditLog
    participant AI as GameSummarizer
    participant Ch as Enabled Channel (Telegram / Discord)
    participant Alert as AdminAlertService

    opt Manual Admin Broadcast Now
        Admin->>UI: Click "Preview (dry run)"
        UI->>API: POST /api/admin/broadcast {dry_run: true, ...}
        API->>Svc: preview_broadcast()
        Svc->>DB: Read pending active games (include_abandoned if requested)
        DB-->>Svc: Read-only target list & games_by_channel
        Svc-->>API: BroadcastDryRunResponse (0 sends, 0 writes, 0 AI calls)
        API-->>UI: HTTP 200 ("Nothing has been sent yet")

        Admin->>UI: Open confirmation modal -> confirm exact games/channels
        UI->>API: POST /api/admin/broadcast {dry_run: false, confirm: true, ...}
        alt Missing confirm=true or invalid override params
            API-->>UI: HTTP 400 Bad Request
        else DEMO_MODE blocked OR dispatcher.is_busy
            API-->>UI: HTTP 409 Conflict
        else Allowed (DEMO_MODE capped at 3; override capped at 25)
            opt override_flood_guard == true
                API->>DB: AuditLog(admin.override_flood_guard, actor="admin:user")
            end
            API->>Svc: broadcast_now(actor="admin:user", fail_if_busy=True)
            Svc->>Disp: dispatch_pending()
        end
    end

    Note over Disp,DB: Also entered directly by 5m APScheduler job & post-insert trigger
    Disp->>Disp: Acquire asyncio.Lock (_lock)

    opt retry_abandoned == True
        Disp->>DB: reset_abandoned() on active unexpired games\n(never touches "sent") + AuditLog(broadcast.retry_abandoned)
    end

    Disp->>DB: list_pending_games_for_channels(48h max age, limit, oldest-first)
    DB-->>Disp: pending_game_ids

    opt pending_game_ids not empty and GeminiClient available
        Disp->>AI: enrich_game_ids(pending_game_ids, per-game timeout=10.0s)
        AI-->>Disp: enriched_count (falls back safely on timeout/429/error)
    end

    loop For each game_id in pending_game_ids (3.0s pacing between games)
        loop For each enabled Channel (fault-isolated)
            Disp->>DB: VisibilityContext check (non_game / unconfirmed / suspect / expired)\n& BroadcastLog status check
            alt Ineligible, expired, "sent", or "abandoned"
                DB-->>Disp: Skip cleanly (skipped_expired / skipped_sent / skipped_abandoned)
            else Eligible (prior_attempts < 5)
                loop attempt_idx = 1 .. min(3, 5 - prior_attempts)
                    Disp->>DB: Re-verify active/unexpired before attempt
                    Disp->>Ch: send_alert(game)
                    alt Success (SendResult)
                        Ch-->>Disp: SendResult(external_message_id)
                        Disp->>DB: record_outcome("sent", +attempts) + AuditLog(broadcast.sent)
                        Disp->>Alert: record_success("channel:" + ch.name)
                    else ChannelRateLimitError (retry_after > 30s)
                        Ch-->>Disp: RateLimited
                        Disp->>DB: AuditLog(broadcast.deferred) + record_outcome("failed", attempts_delta=0)
                    else ChannelRateLimitError (retry_after <= 30s)
                        Ch-->>Disp: RateLimited
                        Disp->>DB: AuditLog(broadcast.attempt_failed) + sleep(retry_after)
                    else ChannelPermanentError (401/403/400)
                        Ch-->>Disp: PermanentError
                        Disp->>DB: AuditLog(broadcast.attempt_failed, retryable=False)
                    else ChannelTransientError / Exception
                        Ch-->>Disp: Error
                        Disp->>DB: AuditLog(broadcast.attempt_failed) + sleep(backoff + jitter, 1s..30s)
                    end
                end
                opt Ended without "sent" or non-counting deferral
                    alt total_attempts >= 5
                        Disp->>DB: record_outcome("abandoned") + AuditLog(broadcast.abandoned)
                    else total_attempts < 5
                        Disp->>DB: record_outcome("failed")
                    end
                    Disp->>Alert: record_failure("channel:" + ch.name, sanitized_error)
                end
            end
        end
    end

    opt Triggered via Admin API
        API->>DB: AuditLog(admin.broadcast_triggered)
        API-->>UI: HTTP 200 BroadcastExecuteResponse (report + channel_summaries)
        UI-->>Admin: Refresh StatusPanel/history & display per-channel counts
    end
```
