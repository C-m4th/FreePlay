# Sequence Diagram — Broadcast Dispatch, Retries & Idempotency

> Derived from `backend/app/broadcast/dispatcher.py` (`BroadcastDispatcher`), `backend/app/broadcast/service.py` (`broadcast_now`), `backend/app/core/repositories.py` (`BroadcastLogRepository`), and `backend/app/broadcast/admin_alerts.py` (`AdminAlertService`).

```mermaid
sequenceDiagram
    participant Trigger as APScheduler or broadcast_now()
    participant Disp as BroadcastDispatcher
    participant DB as BroadcastLog & AuditLog Repo
    participant AI as GameSummarizer
    participant Ch as Enabled Channel (Telegram / Discord)
    participant Alert as AdminAlertService

    Trigger->>Disp: dispatch_pending(actor, retry_abandoned)
    Disp->>Disp: Acquire asyncio.Lock (_lock)

    opt retry_abandoned == True
        Disp->>DB: reset_abandoned() on active unexpired games\n(never touches "sent") + AuditLog(broadcast.retry_abandoned)
    end

    Disp->>DB: list_pending_games_for_channels(48h max age, limit=5, oldest-first)
    DB-->>Disp: pending_game_ids

    opt pending_game_ids not empty and GeminiClient available
        Disp->>AI: enrich_game_ids(pending_game_ids, timeout=10.0s)
        AI-->>Disp: enriched_count (falls back safely on timeout/429/error)
    end

    loop For each game_id in pending_game_ids (3.0s pacing between games)
        loop For each enabled Channel (fault-isolated)
            Disp->>DB: Check Game active/unexpired & BroadcastLog status
            alt Game expired or already "sent" or "abandoned"
                DB-->>Disp: Skip cleanly (skipped_expired / skipped_sent / skipped_abandoned)
            else Eligible for delivery (prior_attempts < 5)
                loop attempt_idx = 1 .. min(3, 5 - prior_attempts)
                    Disp->>DB: Re-verify Game active/unexpired before attempt
                    Disp->>Ch: send_alert(game)
                    alt Success (SendResult)
                        Ch-->>Disp: SendResult(external_message_id)
                        Disp->>DB: record_outcome(status="sent", +attempts) + AuditLog(broadcast.sent)
                        Disp->>Alert: record_success("channel:" + ch.name)
                    else ChannelRateLimitError (retry_after > 30s cap)
                        Ch-->>Disp: ChannelRateLimitError
                        Disp->>DB: AuditLog(broadcast.deferred, counted_attempt=False)
                        Disp->>DB: record_outcome(status="failed", attempts_delta=0)
                    else ChannelRateLimitError (retry_after <= 30s)
                        Ch-->>Disp: ChannelRateLimitError
                        Disp->>DB: AuditLog(broadcast.attempt_failed, counted_attempt=True)
                        Disp->>Disp: sleep(retry_after) then retry
                    else ChannelPermanentError (401/403/400)
                        Ch-->>Disp: ChannelPermanentError
                        Disp->>DB: AuditLog(broadcast.attempt_failed, retryable=False)
                    else ChannelTransientError / Unexpected Exception
                        Ch-->>Disp: Error
                        Disp->>DB: AuditLog(broadcast.attempt_failed, retryable=True)
                        Disp->>Disp: sleep(exponential backoff + jitter, 1s..30s) then retry
                    end
                end
                opt Loop ended without "sent" or non-counting deferral
                    alt total_attempts >= 5 (BROADCAST_MAX_TOTAL_ATTEMPTS)
                        Disp->>DB: record_outcome(status="abandoned") + AuditLog(broadcast.abandoned)
                    else total_attempts < 5
                        Disp->>DB: record_outcome(status="failed")
                    end
                    Disp->>Alert: record_failure("channel:" + ch.name, sanitized_error)
                end
            end
        end
    end

    Note over Trigger,DB: Subsequent sweep sees BroadcastLog.status == "sent"\nand skips with skipped_sent (zero duplicate alerts)
```
