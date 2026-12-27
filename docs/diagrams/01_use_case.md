# Use-Case Diagram — FreePlay System

> Derived from `backend/app/`, `frontend/src/`, `scripts/`, and [`docs/SRS.md`](../SRS.md) v1.0.

```mermaid
flowchart LR
    Gamer(["Gamer"])
    Follower(["Community Follower"])
    Admin(["Admin / Evaluator"])
    Scheduler(["APScheduler (UTC)"])

    subgraph System["FreePlay System Boundary"]
        direction TB

        subgraph CorePublic["Implemented — Web Portal, REST Discovery & Bots"]
            UC_Portal(["Browse Web Portal (Filters, Search, Sort, Facets, Countdown, Load More)"])
            UC_ChatWidget(["Use Embedded Web ChatWidget (Slash Commands & claim_urls)"])
            UC_BrowseAPI(["Query Active Giveaways via REST API (/api/games, /facets, /portal/config)"])
            UC_TgCmd(["Telegram Bot (/start, /help, /latest, /steam, /epicgames, /gog)"])
            UC_DiscordCmd(["Discord Bot (/ask, /latest, /steam, /epicgames, /gog, /help)"])
            UC_QA(["Ask Grounded Giveaway Question (0-AI Shortcuts & Specs Notice)"])
            UC_Guard(["Enforce Guardrails, URL Policy & Three-Tier Disclaimers"])
            UC_Fallback(["Serve Deterministic Store-Data Fallback"])
        end

        subgraph CoreChannel["Implemented — Channel Alerts & Privacy"]
            UC_ReceiveAlerts(["Receive Channel Giveaway Alerts (Telegram & Discord)"])
            UC_Subscribe(["Save Store Preferences via /subscribe (IDs Only)"])
            UC_Unsubscribe(["Hard-Delete Preferences via /unsubscribe"])
        end

        subgraph CoreOps["Implemented — Ingestion, Reconciliation, Ranking & Enrichment"]
            UC_Ingest(["Poll Official Sources & Cross-Source Deduplicate"])
            UC_Reconcile(["Reconcile Stale Offers & Apply VisibilityContext"])
            UC_Rank(["Classify & Rank Offers (OFFER_RANK_ORDER & UTC Listed Time)"])
            UC_EnrichJob(["Run Standalone AI Enrichment Job (10m, Batch 3)"])
            UC_Expire(["Expire Ended Giveaways (15m)"])
            UC_Dispatch(["Broadcast Alerts Across Channels (Fault-Isolated)"])
            UC_AdminAlert(["Send Repeated-Failure & Circuit-Breaker Telegram Alerts"])
        end

        subgraph CoreAdmin["Implemented — Admin Dashboard & Offline Demo"]
            UC_AdminLogin(["Log In to Admin Dashboard (Argon2id, HS256 JWT, noindex)"])
            UC_ViewAdmin(["Inspect Summary, Channel Health & Paginated Broadcast History"])
            UC_ManualBroadcast(["Execute Manual Broadcast Now (Dry-Run Preview + Confirm)"])
            UC_DemoMode(["Launch Offline DEMO_MODE (seed_demo.py & run_demo.ps1)"])
        end

        subgraph DeferredOut["Deferred / Not Implemented (Outside Delivered Scope)"]
            UC_MetaWA(["Meta Graph API & WhatsApp Cloud API (Deferred)"])
            UC_EmailAlert(["Email Admin Error Alerts (Not Implemented)"])
            UC_P3UI(["Admin Audit/Stats Dashboard UI (Deferred P3)"])
            UC_HWSpecs(["Live Hardware Specs Q&A (Not Supported)"])
        end
    end

    Gamer --> UC_Portal
    Gamer --> UC_ChatWidget
    Gamer --> UC_BrowseAPI
    Gamer --> UC_TgCmd
    Gamer --> UC_DiscordCmd
    Gamer --> UC_QA

    Follower --> UC_ReceiveAlerts
    Follower --> UC_Subscribe
    Follower --> UC_Unsubscribe

    Admin --> UC_AdminLogin
    Admin --> UC_ViewAdmin
    Admin --> UC_ManualBroadcast
    Admin --> UC_AdminAlert
    Admin --> UC_DemoMode

    Scheduler --> UC_Ingest
    Scheduler --> UC_Expire
    Scheduler --> UC_EnrichJob
    Scheduler --> UC_Dispatch

    UC_Portal -. "uses" .-> UC_Rank
    UC_Portal -. "uses" .-> UC_Reconcile
    UC_ChatWidget -. "includes" .-> UC_QA
    UC_QA -. "includes" .-> UC_Guard
    UC_QA -. "uses" .-> UC_Reconcile
    UC_QA -. "uses" .-> UC_Rank
    UC_Fallback -. "extends on AI unavailable/error" .-> UC_QA
    UC_Ingest -. "includes" .-> UC_Reconcile
    UC_Ingest -. "triggers on insert" .-> UC_Dispatch
    UC_Reconcile -. "extends on circuit-breaker" .-> UC_AdminAlert
    UC_Dispatch -. "extends on threshold=3 failures" .-> UC_AdminAlert
    UC_ManualBroadcast -. "includes" .-> UC_Dispatch
```
