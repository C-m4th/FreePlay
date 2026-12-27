# Entity-Relationship Diagram — FreePlay Database Schema

> Derived directly from the SQLAlchemy 2.x models in `backend/app/models/game.py`, `broadcast_log.py`, `ai_call_log.py`, `subscriber.py`, and `audit_log.py`. **Zero DDL changes** were introduced across Phases 3–4.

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
        text min_specs "Text, nullable (unused by official feeds)"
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

## Constraints, Zero-DDL Metadata & Database Portability Notes

| Table | Unique Constraints | Key Indexes | Design & Operational Notes |
| :--- | :--- | :--- | :--- |
| `games` | `uq_game_store_norm_title` (`store`, `normalized_title`), `uq_game_claim_url_hash` (`claim_url_hash`) | `ix_games_status_end_date`, `ix_games_status_store` | SHA-256 `claim_url_hash` (`String(64)`) prevents MySQL InnoDB index-length limits; `UTCDateTime` persists UTC reliably; `min_specs` remains `NULL` because official feeds provide no hardware specs. |
| `broadcast_logs` | `uq_broadcast_game_channel` (`game_id`, `channel_name`) | `game_id`, `channel_name`, `status` | At most one row per `(game, channel)`; `"sent"` is strictly terminal/immutable; `ON DELETE CASCADE` removes logs when a game is deleted. |
| `ai_call_logs` | None | `game_id`, `task_type` | `ON DELETE SET NULL` preserves latency and fallback telemetry even if a game row is later purged. |
| `subscribers` | `uq_subscriber_platform_chat` (`platform`, `chat_id`) | `platform` | `SubscriberRepository` allows only `{"stores", "guild_id", "channel_id"}`; `/unsubscribe` hard-deletes rows immediately. |
| `audit_logs` | None | `event_type` | Immutable trail plus zero-DDL JSON state: `ingestion.*`, `scheduler.expiry`, `reconcile.source_snapshot` (`entry_types_by_id`, `entry_published_by_id`, `slug_to_id`, `confirmed_game_ids`, `miss_counts`), `reconcile.rss_published`, `dedup.duplicate_merged`, `cleanup.non_game_expired`, `ingest.skipped_unconfirmed_rss`, `expired.missing_from_source`, `broadcast.*`, `admin.alert_*`, `admin.login_*`, `admin.override_flood_guard`, `admin.broadcast_triggered`. |

- **Database Engine & Demo Isolation:** MySQL is **design-ready, SQLite is the tested database**. Live data uses `backend/freeplay.db`; `DEMO_MODE=true` uses completely isolated fictional `backend/freeplay_demo.db` (`scripts/seed_demo.py` hard-refuses `freeplay.db`).
- **Retention Future Work:** Automatic scheduled pruning of `reconcile.source_snapshot` (~9.5 KB/poll) and `reconcile.rss_published` rows in `audit_logs` is documented as future work before multi-month hosting.
