# System Architecture & Component Diagram

> Derived from `backend/app/main.py`, `backend/app/core/`, `backend/app/ingestion/`, `backend/app/ai/`, `backend/app/channels/`, `backend/app/broadcast/`, `backend/app/api/`, and `backend/app/scheduler/`.

```mermaid
flowchart TB
    subgraph ExtSources["Permitted Official Data Sources"]
        GP["GamerPower Public API\n(/api/giveaways?platform=pc&type=game)"]
        CS["CheapShark Public API\n(/api/1.0/deals?upperPrice=0)"]
        RSS["Configured Official RSS Feeds\n(RSS_FEEDS via feedparser)"]
    end

    subgraph ClientUI["Frontend & REST Consumers"]
        WebUI["React + Vite + Tailwind SPA\n(Planned, Phase 4: Web Portal & Admin Dashboard)"]
        RestClient["REST / Curl / Eval Clients"]
    end

    subgraph Backend["Single-Process FastAPI Backend (Uvicorn 1 Worker)"]
        direction TB

        subgraph APILayer["FastAPI REST Routers (app/api/)"]
            HealthRouter["health.py\nGET /health, /api/health"]
            GamesRouter["games.py\nGET /api/games, /api/games/{id}"]
            ChatRouter["chat.py\nPOST /api/chat (Rate-Limited)"]
            AdminRouter["admin.py\nGET /api/admin/channels/health (JWT)\n(+ Phase 4 Login/Broadcast/Logs)"]
        end

        subgraph SchedLayer["APScheduler 3.x (app/scheduler/)"]
            Jobs["AsyncIOScheduler (UTC)\ningestion_poll (30m) | game_expiry (15m) | game_broadcast (5m)"]
        end

        subgraph IngestLayer["Ingestion & Dedup (app/ingestion/)"]
            SourceABC["Source ABC (base.py)\nGamerPowerSource | CheapSharkSource | RSSSource"]
            NormDedup["normalizer.py + dedup.py\nIngestionPipeline (pipeline.py)"]
        end

        subgraph AILayer["AI & Guardrails Layer (app/ai/)"]
            Guardrails["guardrails.py + catalog_intent.py + disclaimer.py"]
            SummarizerQA["GameSummarizer (summarizer.py)\nGroundedQA (qa.py)"]
            GeminiWrap["GeminiClient (client.py)\nGeminiRpmLimiter + 429 Cooldown"]
            Fallback["fallback.py\nDeterministic Templates"]
        end

        subgraph BroadcastLayer["Broadcast & Alerts (app/broadcast/)"]
            Dispatcher["BroadcastDispatcher + broadcast_now()\n(asyncio.Lock, 48h/5-cap/3s pacing, backoff)"]
            AdminAlerts["AdminAlertService\n(threshold=3, cooldown=900s)"]
        end

        subgraph ChannelLayer["Pluggable Channels (app/channels/)"]
            ChMgr["ChannelManager + Channel ABC\n(formatting.py HTML/Embed/URL Rules)"]
            TgCh["TelegramChannel\n(PTB v22.8 Polling + Channel + DM)"]
            DcCh["DiscordChannel\n(discord.py v2.7.1 Gateway + Webhook)"]
            ExtCh["MetaChannel / WhatsAppChannel\n(Planned, Phase 6 — Feature-Flagged Off)"]
        end

        subgraph CoreData["Core & Persistence (app/core/, app/models/)"]
            CoreMods["config.py | security.py (Argon2id + JWT)\nlogging.py (SecretRedactingFilter) | rate_limit.py"]
            Repos["repositories.py\nGameRepo | SubscriberRepo | BroadcastLogRepo | AICallLogRepo | AuditLogRepo"]
            DB[("SQLAlchemy 2.x ORM\nSQLite default (MySQL-ready via DATABASE_URL)")]
        end
    end

    subgraph ExtPlatforms["External AI & Messaging Platforms"]
        GeminiAPI["Google Gemini API\n(google-genai SDK, GEMINI_MODEL)"]
        TgAPI["Telegram Bot API\n(Channel Alerts, Commands, Admin Alerts)"]
        DcAPI["Discord API\n(Bot Gateway, Slash Commands, Webhooks)"]
    end

    WebUI -. "HTTP/JSON + CORS\n(Planned, Phase 4)" .-> APILayer
    RestClient --> APILayer

    Jobs --> NormDedup
    Jobs --> Dispatcher
    Jobs --> Repos

    SourceABC --> GP
    SourceABC --> CS
    SourceABC --> RSS
    NormDedup --> SourceABC
    NormDedup --> Repos
    NormDedup --> AdminAlerts

    ChatRouter --> SummarizerQA
    TgCh --> SummarizerQA
    DcCh --> SummarizerQA
    Dispatcher --> SummarizerQA

    SummarizerQA --> Guardrails
    SummarizerQA --> Fallback
    SummarizerQA --> GeminiWrap
    SummarizerQA --> Repos
    GeminiWrap --> GeminiAPI

    Dispatcher --> ChMgr
    Dispatcher --> AdminAlerts
    Dispatcher --> Repos
    AdminAlerts --> TgCh
    AdminAlerts --> Repos

    ChMgr --> TgCh
    ChMgr --> DcCh
    ChMgr -. "Disabled (Phase 6)" .-> ExtCh

    TgCh --> TgAPI
    DcCh --> DcAPI
    TgCh --> Repos
    DcCh --> Repos

    APILayer --> Repos
    APILayer --> CoreMods
    Repos --> DB
```
