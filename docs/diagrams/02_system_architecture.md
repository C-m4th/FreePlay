# System Architecture & Component Diagram

> Derived from `backend/app/`, `frontend/src/`, and `scripts/`.

```mermaid
flowchart TB
    subgraph ExtSources["Permitted Official Data Sources"]
        GP["GamerPower Public API\n(/api/giveaways?platform=pc)"]
        CS["CheapShark Public API\n(/api/1.0/deals?upperPrice=0)"]
        RSS["Configured Official RSS Feeds\n(RSS_FEEDS via feedparser)"]
    end

    subgraph ClientUI["Frontend & Demo Entrypoints"]
        WebUI["React 19 + Vite 8 + Tailwind 4 SPA\n(HomePage, GameCard, CountdownTimer, ChatWidget,\nAdminLoginPage, RequireAdmin, AdminDashboardPage,\nStatusPanel, BroadcastLogTable, BroadcastNowPanel)"]
        DemoLaunch["Offline Demo Launcher\n(scripts/seed_demo.py + scripts/run_demo.ps1\nfreeplay_demo.db, 6 local SVGs)"]
        RestClient["REST / Ops CLI Clients\n(eval_ai.py, explain_ranking.py, dedup/expire/cleanup)"]
    end

    subgraph Backend["Single-Process FastAPI Backend (Uvicorn 1 Worker)"]
        direction TB

        subgraph APILayer["FastAPI REST Routers + Middleware (app/api/, app/main.py)"]
            Middleware["PORTAL_CSP & Security Headers\nCORS Allowlist | Startup JWT Guard\nSERVE_FRONTEND /assets + 404 HTML Fallback"]
            HealthRouter["health.py\nGET /health, /api/health"]
            PortalRouter["portal.py\nGET /api/portal/config"]
            GamesRouter["games.py\nGET /api/games, /api/games/facets, /api/games/{id}"]
            ChatRouter["chat.py\nPOST /api/chat (Rate-Limited)"]
            AdminRouter["admin.py\nPOST /login | GET /summary | GET /channels/health\nGET /broadcasts | POST /broadcast (dry_run/confirm)"]
        end

        subgraph SchedLayer["APScheduler 3.x UTC (app/scheduler/) — OFF in DEMO_MODE"]
            Jobs["AsyncIOScheduler\ningestion_poll (30m) | game_expiry (15m)\ngame_enrichment (10m, batch 3) | game_broadcast (5m)"]
        end

        subgraph IngestLayer["Ingestion, Dedup & Reconciliation (app/ingestion/)"]
            SourceABC["Source ABC (base.py)\nGamerPowerSource | CheapSharkSource | RSSSource"]
            NormDedup["normalizer.py (UTC EST/EDT) + dedup.py\nreconciler.py + IngestionPipeline (pipeline.py)"]
        end

        subgraph AILayer["AI & Guardrails Layer (app/ai/)"]
            Guardrails["guardrails.py + catalog_intent.py + disclaimer.py"]
            SummarizerQA["GameSummarizer (summarizer.py)\nGroundedQA (qa.py)"]
            GeminiWrap["GeminiClient (client.py)\nGeminiRpmLimiter + 429 Cooldown"]
            Fallback["fallback.py\nDeterministic Templates"]
        end

        subgraph BroadcastLayer["Broadcast & Alerts (app/broadcast/)"]
            Dispatcher["BroadcastDispatcher + preview_broadcast() + broadcast_now()\n(asyncio.Lock, 48h/5-cap/3s pacing, confirm/override/DEMO guards)"]
            AdminAlerts["AdminAlertService\n(threshold=3, cooldown=900s)"]
        end

        subgraph ChannelLayer["Pluggable Channels (app/channels/)"]
            ChMgr["ChannelManager + Channel ABC\n(formatting.py HTML/Embed/URL Rules)"]
            TgCh["TelegramChannel\n(PTB v22.8 Polling + Channel + DM)"]
            DcCh["DiscordChannel\n(discord.py v2.7.1 Gateway + Webhook)"]
            ExtCh["MetaChannel / WhatsAppChannel\n(Deferred — Optional, Outside Delivered Scope)"]
        end

        subgraph CoreData["Core Domain & Persistence (app/core/, app/models/)"]
            CoreMods["config.py (69 vars) | security.py (Argon2id + JWT)\nlogging.py (Redaction) | rate_limit.py (Chat + Login)\nranking.py | visibility.py | display.py"]
            Repos["repositories.py\nGameRepo | SubscriberRepo | BroadcastLogRepo\nAICallLogRepo | AuditLogRepo"]
            DB[("SQLAlchemy 2.x ORM\nSQLite default (freeplay.db / freeplay_demo.db)\nMySQL design-ready (SQLite tested)")]
        end
    end

    subgraph ExtPlatforms["External AI & Messaging Platforms"]
        GeminiAPI["Google Gemini API\n(google-genai SDK, GEMINI_MODEL)"]
        TgAPI["Telegram Bot API\n(Channel Alerts, Commands, Admin Alerts)"]
        DcAPI["Discord API\n(Bot Gateway, Slash Commands, Webhooks)"]
    end

    WebUI --> Middleware
    DemoLaunch --> Middleware
    RestClient --> Middleware
    Middleware --> APILayer

    Jobs --> NormDedup
    Jobs --> SummarizerQA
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

    AdminRouter --> Dispatcher
    Dispatcher --> ChMgr
    Dispatcher --> AdminAlerts
    Dispatcher --> Repos
    AdminAlerts --> TgCh
    AdminAlerts --> Repos

    ChMgr --> TgCh
    ChMgr --> DcCh
    ChMgr -. "Disabled (Deferred)" .-> ExtCh

    TgCh --> TgAPI
    DcCh --> DcAPI
    TgCh --> Repos
    DcCh --> Repos

    APILayer --> Repos
    APILayer --> CoreMods
    Repos --> DB
```
