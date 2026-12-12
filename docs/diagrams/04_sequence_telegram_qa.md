# Sequence Diagram — Telegram DM Question Flow

> Derived from `backend/app/channels/telegram_channel.py` (`handle_dm_question`), `backend/app/ai/qa.py` (`GroundedQA.answer`), `backend/app/ai/guardrails.py`, `backend/app/ai/client.py`, `backend/app/ai/fallback.py`, and `backend/app/channels/formatting.py`.

```mermaid
sequenceDiagram
    actor Gamer
    participant TG as TelegramChannel
    participant RL as SlidingWindowRateLimiter
    participant QA as GroundedQA
    participant DB as SQLite/SQLAlchemy
    participant Gem as GeminiClient (google-genai)
    participant FB as Fallback & Formatter

    Gamer->>TG: Private DM text question
    TG->>RL: allow("telegram:" + chat_id)
    alt Rate limit exceeded (>10 req/min)
        RL-->>TG: False
        TG-->>Gamer: "You're asking questions too quickly..."
    else Allowed
        RL-->>TG: True
        TG->>TG: Check match_feedback_phrase / match_friendly_greeting / match_vague_catalog_query
        alt Greeting, vague hint, or feedback phrase
            TG-->>Gamer: Instant zero-AI reply (REFUSAL_DISCLAIMER for feedback)
        else Check detect_catalog_intent(question)
            alt Store or general catalog listing intent
                TG->>DB: GameRepository.list_games(store, active_only=True, limit=6)
                DB-->>TG: Matching games + total count
                TG->>FB: format_telegram_game_list_parts() (<=3900 split, max 3 parts, FreePlay Alerts footer)
                TG-->>Gamer: Multi-part HTML list (0 Gemini calls)
            else Open Q&A routed to GroundedQA
                TG->>QA: answer(session, question)
                QA->>QA: normalize_text() + detect_prompt_injection()
                alt Prompt injection detected
                    QA->>DB: Record AICallLog (model="guardrail", reason="blocked:prompt_injection")
                    QA-->>TG: ChatResult(status="blocked", REFUSAL_DISCLAIMER)
                    TG-->>Gamer: Safe injection refusal (0 Gemini calls)
                else Safe text
                    QA->>DB: list_all_active(limit=200) + _select_relevant_games(limit=8)
                    DB-->>QA: Active index + top-8 detail games
                    QA->>QA: classify_off_topic() (store/platform terms short-circuit False)
                    alt Off-topic or no active games
                        QA->>DB: Record AICallLog (guardrail)
                        QA-->>TG: ChatResult(status="off_topic" or "not_in_metadata")
                        TG-->>Gamer: Refusal or no-context message
                    else On-topic with context
                        alt Gemini unconfigured OR 429 cooldown OR RPM limit OR AIError
                            QA->>FB: build_fallback_answer(q, games)
                            FB-->>QA: Deterministic template answer
                            QA->>DB: Record AICallLog (used_fallback=True, fallback_reason)
                            QA-->>TG: ChatResult(is_fallback=True, TEMPLATE_DISCLAIMER)
                        else Gemini call succeeds
                            QA->>Gem: generate_json(QA_SYSTEM_INSTRUCTION, index + 8 metadata, QAAnswerOutput)
                            Gem-->>QA: Strict JSON response (<8s client wait_for / >=10s server header)
                            QA->>QA: parse_strict_json() + _validate_model_answer()\n(output injection, citations, _has_mismatched_count, claim_url-only filter)
                            alt Validation fails (ungrounded / count mismatch / key leak)
                                QA->>FB: build_fallback_answer(q, games)
                                QA->>DB: Record AICallLog (used_fallback=True, reason="ungrounded_answer" or "output_guardrail")
                                QA-->>TG: ChatResult(is_fallback=True, TEMPLATE_DISCLAIMER)
                            else Validated grounded answer
                                QA->>DB: Record AICallLog (succeeded=True, latency_ms)
                                QA-->>TG: ChatResult(is_fallback=False, AI_DISCLAIMER)
                            end
                        end
                        TG->>FB: format_telegram_qa_reply() (HTML escape + claim_url filter + disclaimer)
                        TG->>Gamer: _safe_reply() (1 transient retry, preview disabled)
                    end
                end
            end
        end
    end
```
