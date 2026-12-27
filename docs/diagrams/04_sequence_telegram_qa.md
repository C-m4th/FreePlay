# Sequence Diagrams — Telegram DM & Web Portal ChatWidget Q&A Flows

> Derived from `backend/app/channels/telegram_channel.py`, `backend/app/api/chat.py`, `backend/app/ai/qa.py`, `backend/app/ai/catalog_intent.py`, `backend/app/ai/guardrails.py`, `backend/app/core/visibility.py`, `backend/app/core/ranking.py`, and `frontend/src/components/ChatWidget.tsx`.

## 1. Telegram DM Question Flow

```mermaid
sequenceDiagram
    actor Gamer
    participant TG as TelegramChannel
    participant RL as SlidingWindowRateLimiter
    participant QA as GroundedQA
    participant Repo as GameRepo & VisibilityContext
    participant Gem as GeminiClient (google-genai)
    participant FB as Fallback & Formatter

    Gamer->>TG: Private DM text question
    TG->>RL: allow("telegram:" + chat_id)
    alt Rate limit exceeded (>10 req/min)
        RL-->>TG: False
        TG-->>Gamer: "You're asking questions too quickly..."
    else Allowed
        RL-->>TG: True
        TG->>TG: Check feedback / greeting / vague query shortcuts
        alt Greeting, vague hint, or feedback phrase
            TG-->>Gamer: Instant zero-AI reply (REFUSAL_DISCLAIMER for feedback)
        else Check detect_catalog_intent(include_vague_and_slash=False)
            alt Store or category listing intent
                TG->>Repo: list_ranked_games(store, category, limit=6)
                Repo-->>TG: Visibility-filtered ranked games + total + hidden counts
                TG->>FB: format_telegram_game_list_parts() (<=3900 split, max 3 parts)
                TG-->>Gamer: Multi-part HTML list + FreePlay Alerts footer (0 Gemini calls)
            else Open Q&A routed to GroundedQA
                TG->>QA: answer(session, question)
                QA->>QA: normalize_text() + detect_prompt_injection()
                alt Prompt injection detected
                    QA-->>TG: ChatResult(status="blocked", REFUSAL_DISCLAIMER)
                    TG-->>Gamer: Safe injection refusal (0 Gemini calls)
                else Safe text
                    QA->>Repo: list_ranked_games(limit=200) + top-8 detail selection
                    Repo-->>QA: Ranked catalog index + top-8 metadata
                    QA->>QA: classify_off_topic() (store/platform terms bypass)
                    alt Off-topic or empty catalog
                        QA-->>TG: ChatResult(status="off_topic" or "not_in_metadata")
                        TG-->>Gamer: Safe refusal or empty message
                    else On-topic with context
                        alt Gemini unconfigured OR cooldown OR RPM limit OR AIError
                            QA->>FB: build_fallback_answer(q, games)
                            FB-->>QA: Deterministic template answer (specs -> not_in_metadata)
                            QA-->>TG: ChatResult(is_fallback=True, TEMPLATE_DISCLAIMER)
                        else Gemini call succeeds
                            QA->>Gem: generate_json(QA_SYSTEM_INSTRUCTION, index + 8 details, QAAnswerOutput)
                            Gem-->>QA: Strict JSON (<8s wait_for / >=10s server header)
                            QA->>QA: Validate citations, count check, secret leak & claim_url-only filter
                            alt Validation fails
                                QA->>FB: build_fallback_answer(q, games)
                                QA-->>TG: ChatResult(is_fallback=True, TEMPLATE_DISCLAIMER)
                            else Validated grounded answer
                                QA-->>TG: ChatResult(is_fallback=False, AI_DISCLAIMER)
                            end
                        end
                        TG->>FB: format_telegram_qa_reply() (HTML escape + disclaimer)
                        TG->>Gamer: _safe_reply() (1 transient retry, preview disabled)
                    end
                end
            end
        end
    end
```

## 2. Web Portal `ChatWidget` Q&A Flow

```mermaid
sequenceDiagram
    actor Gamer
    participant UI as ChatWidget (React)
    participant API as POST /api/chat
    participant RL as SlidingWindowRateLimiter
    participant QA as GroundedQA
    participant Repo as GameRepo & VisibilityContext
    participant Gem as GeminiClient / Fallback

    Gamer->>UI: Open dialog (shows one-time specs-unavailable note)\nSubmit question or starter prompt (optional game_id)
    UI->>API: POST /api/chat {question, game_id?}
    API->>RL: allow(client_ip)
    alt Rate limit exceeded (>10/min)
        RL-->>API: False
        API-->>UI: HTTP 429 (Retry-After: 60)
        UI-->>Gamer: Disable submit + live countdown timer
    else Allowed
        RL-->>API: True
        API->>QA: answer(db, question, game_id)
        QA->>QA: Injection -> Feedback -> Web greeting ->\ndetect_catalog_intent(include_vague_and_slash=True)
        alt Pre-AI shortcut or slash command (/latest, /steam, /latest epic)
            QA->>Repo: list_ranked_games(store, category, sort="best", limit=20)
            Repo-->>QA: Ranked visible offers + hidden counts
            QA-->>API: ChatResult (0 Gemini calls, validated claim_urls, "Limited time")
        else Open Q&A (scoped or catalog-wide)
            QA->>Repo: get_by_id(game_id) or list_ranked_games(limit=200)
            Repo-->>QA: Classified metadata + ranked catalog index
            QA->>Gem: Grounded Gemini call or deterministic fallback\n(hardware specs return not_in_metadata)
            Gem-->>QA: ChatResult + exact disclaimer + validated claim_urls
        end
        API-->>UI: HTTP 200 ChatResponse {answer, status, game_ids, is_fallback, disclaimer, claim_urls}
        UI->>UI: Strip duplicated trailing disclaimer\nLinkify ONLY exact response.claim_urls as "Claim link"\nRender badge: AI answer | Store data | Assistant | Guardrail
        UI-->>Gamer: Auto-scroll to newest plain-text reply
    end
```
