# Entity-Relationship Diagram — FreePlay Database Schema

> Derived directly from the real SQLAlchemy 2.x models in `backend/app/models/game.py`, `broadcast_log.py`, `ai_call_log.py`, `subscriber.py`, and `audit_log.py`.

```mermaid
erDiagram
    games {
        int id PK "autoincrement"
        string title "String(255), NOT NULL"
        string normalized_title UK "String(255), indexed, UK(store, normalized_title)"
        string store UK "String(64), indexed, UK(store, normalized_title)"
        string source "String(64), NOT NULL"
        string source_id "String(128), NOT NULL"
        string source_attribution "String(255), nullable"
        text claim_url "Text, NOT NULL"
        string claim_url_hash UK "String(64) SHA-256 hex, indexed, UNIQUE"
        text image_url "Text, nullable"
        text description_raw "Text, NOT NULL, default empty"
        datetime end_date "UTCDateTime, nullable, indexed"
        string worth "String(32), nullable"
        json genres "JSON list of strings, NOT NULL"
        json platforms "JSON list of strings, NOT NULL"
        text min_specs "Text, nullable"
        text ai_summary "Text, nullable"
        json ai_genre_tags "JSON list of strings, NOT NULL"
        boolean ai_is_fallback "Boolean, NOT NULL, default False"
        datetime first_seen "UTCDateTime, NOT NULL"
        datetime updated_at "UTCDateTime, NOT NULL"
        string status "String(32), indexed, default active"
    }

    broadcast_logs {
        int id PK "autoincrement"
        int game_id FK,UK "FK -> games.id ON DELETE CASCADE, UK(game_id, channel_name)"
        string channel_name UK "String(64), indexed, UK(game_id, channel_name)"
        string status "String(32), indexed (sent, failed, abandoned)"
        int attempts "Integer, NOT NULL, default 1"
        text error_message "Text, sanitized nullable"
        datetime sent_at "UTCDateTime, NOT NULL"
    }

    ai_call_logs {
        int id PK "autoincrement"
        int game_id FK "FK -> games.id ON DELETE SET NULL, nullable, indexed"
        string task_type "String(32), indexed (summarize, chat)"
        string model_name "String(128), NOT NULL"
        float latency_ms "Float, NOT NULL"
        boolean succeeded "Boolean, NOT NULL"
        boolean used_fallback "Boolean, NOT NULL, default False"
        string fallback_reason "String(255), sanitized nullable"
        datetime created_at "UTCDateTime, NOT NULL"
    }

    subscribers {
        int id PK "autoincrement"
        string platform UK "String(32), indexed, UK(platform, chat_id)"
        string chat_id UK "String(128), UK(platform, chat_id)"
        json preferences "JSON dict (only stores, guild_id, channel_id)"
        datetime created_at "UTCDateTime, NOT NULL"
    }

    audit_logs {
        int id PK "autoincrement"
        string event_type "String(64), indexed"
        string actor "String(128), NOT NULL"
        text message "Text, NOT NULL"
        json details "JSON dict, nullable"
        datetime created_at "UTCDateTime, NOT NULL"
    }

    games ||--o{ broadcast_logs : "tracks delivery (ON DELETE CASCADE)"
    games |o--o{ ai_call_logs : "records AI telemetry (ON DELETE SET NULL)"
```

## Constraints, Indexes & Storage Notes

| Table | Unique Constraints | Composite / Key Indexes | Privacy & Integrity Design |
| :--- | :--- | :--- | :--- |
| `games` | `uq_game_store_norm_title` (`store`, `normalized_title`), `uq_game_claim_url_hash` (`claim_url_hash`) | `ix_games_status_end_date` (`status`, `end_date`), `ix_games_status_store` (`status`, `store`) | SHA-256 `claim_url_hash` (`String(64)`) prevents MySQL InnoDB index-length errors on long URLs; `UTCDateTime` stores naive UTC on SQLite and rehydrates aware UTC in Python. |
| `broadcast_logs` | `uq_broadcast_game_channel` (`game_id`, `channel_name`) | `game_id`, `channel_name`, `status` | Guarantees at most one row per `(game, channel)`; `ON DELETE CASCADE` removes delivery logs if a game row is deleted. |
| `ai_call_logs` | None | `game_id`, `task_type` | `ON DELETE SET NULL` preserves latency and fallback telemetry even if a game row is later purged. |
| `subscribers` | `uq_subscriber_platform_chat` (`platform`, `chat_id`) | `platform` | `SubscriberRepository` strips all non-ID/PII keys (`_ALLOWED_PREFERENCE_KEYS = {"stores", "guild_id", "channel_id"}`); `/unsubscribe` immediately hard-deletes rows. |
| `audit_logs` | None | `event_type` | Immutable operational trail (`ingestion.*`, `scheduler.expiry`, `broadcast.*`, `admin.alert_*`). |
