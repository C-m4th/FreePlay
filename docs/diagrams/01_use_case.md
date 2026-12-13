# Use-Case Diagram — FreePlay System

> Derived from `backend/app/api/`, `backend/app/channels/`, `backend/app/scheduler/`, and `docs/SRS.md`. Dashed boundaries indicate **Planned, Phase 4** Web Portal and Admin Dashboard use cases.

```mermaid
flowchart LR
    Gamer(["Gamer"])
    Follower(["Community Follower"])
    Admin(["Admin"])
    Scheduler(["APScheduler"])

    subgraph System["FreePlay System Boundary"]
        direction TB

        subgraph CorePublic["Implemented — Public Discovery & Q&A"]
            UC_BrowseAPI(["Query Active Giveaways via REST API"])
            UC_TgCmd(["Telegram Bot (/start, /help, /latest, /steam, /epicgames, /gog)"])
            UC_DiscordCmd(["Discord Bot (/ask, /latest, /steam, /epicgames, /gog, /help)"])
            UC_QA(["Ask Grounded Giveaway Question"])
            UC_Guard(["Validate Input, Guardrails & Grounding"])
            UC_Fallback(["Serve Deterministic Template Fallback"])
        end

        subgraph CoreChannel["Implemented — Channel Alerts & Privacy"]
            UC_ReceiveAlerts(["Receive Channel Giveaway Alerts"])
            UC_Subscribe(["Save Store Preferences via /subscribe"])
            UC_Unsubscribe(["Delete Preferences via /unsubscribe"])
        end

        subgraph CoreOps["Implemented — Ingestion, Broadcast & Ops"]
            UC_Ingest(["Poll Official Sources & Deduplicate"])
            UC_Enrich(["Enrich Target Games with AI Summary"])
            UC_Expire(["Expire Ended Giveaways"])
            UC_Dispatch(["Broadcast Alerts Across Enabled Channels"])
            UC_Health(["Inspect Public & Admin Channel Health"])
            UC_AdminAlert(["Receive Repeated-Failure Telegram Alerts"])
        end

        subgraph PlannedPhase4["Planned, Phase 4 — Web Portal & Admin Dashboard"]
            UC_Portal(["Browse Web Portal Directory & Countdown"])
            UC_ChatWidget(["Use Embedded Web ChatWidget"])
            UC_AdminLogin(["Log In to Admin Dashboard"])
            UC_ManualBroadcast(["Trigger Manual Broadcast Now"])
            UC_ViewLogs(["Inspect Broadcast, Audit & Ingestion Stats"])
        end
    end

    Gamer --> UC_BrowseAPI
    Gamer --> UC_TgCmd
    Gamer --> UC_DiscordCmd
    Gamer --> UC_QA
    Gamer --> UC_Portal
    Gamer --> UC_ChatWidget

    Follower --> UC_ReceiveAlerts
    Follower --> UC_Subscribe
    Follower --> UC_Unsubscribe

    Admin --> UC_Health
    Admin --> UC_AdminAlert
    Admin --> UC_AdminLogin
    Admin --> UC_ManualBroadcast
    Admin --> UC_ViewLogs

    Scheduler --> UC_Ingest
    Scheduler --> UC_Expire
    Scheduler --> UC_Dispatch

    UC_QA -. "<<include>>" .-> UC_Guard
    UC_ChatWidget -. "<<include>>" .-> UC_QA
    UC_Fallback -. "<<extend>> on AI unavailable/error" .-> UC_QA
    UC_Ingest -. "<<include>> on new inserts" .-> UC_Dispatch
    UC_Dispatch -. "<<include>>" .-> UC_Enrich
    UC_Dispatch -. "<<extend>> on threshold=3 failures" .-> UC_AdminAlert
    UC_Ingest -. "<<extend>> on threshold=3 failures" .-> UC_AdminAlert
    UC_ManualBroadcast -. "<<include>>" .-> UC_Dispatch
```
