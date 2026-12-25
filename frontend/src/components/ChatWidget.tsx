import { useEffect, useId, useRef, useState, type FormEvent } from "react";
import {
  AlertCircle,
  Database,
  Info,
  Loader2,
  MessageSquare,
  Send,
  ShieldAlert,
  Sparkles,
  X,
} from "lucide-react";
import { ApiError, sendChatMessage } from "../lib/api";
import { stripTrailingDisclaimer, tokenizeAllowedClaimUrls } from "../lib/text";
import type { ChatStatus, GameItem } from "../types/api";

const MAX_QUESTION_LENGTH = 500;

interface ChatWidgetProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  scopedGame: GameItem | null;
  onClearScopedGame: () => void;
  sampleGameTitle?: string | null;
  allowedClaimUrls: ReadonlySet<string>;
}

interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  text: string;
  status?: ChatStatus;
  isFallback?: boolean;
  disclaimer?: string;
  claimUrls?: string[];
}

interface StarterPrompt {
  label: string;
  question: string;
  catalogWide?: boolean;
}

function PlainAnswerText({
  text,
  allowedClaimUrls,
}: {
  text: string;
  allowedClaimUrls: ReadonlySet<string>;
}) {
  const segments = tokenizeAllowedClaimUrls(text, allowedClaimUrls);
  return (
    <p className="whitespace-pre-wrap break-words text-sm leading-relaxed text-slate-200">
      {segments.map((segment, index) =>
        segment.kind === "link" ? (
          <a
            key={`${segment.href}-${index}`}
            href={segment.href}
            target="_blank"
            rel="noopener noreferrer"
            className="font-medium text-emerald-400 underline decoration-emerald-500/50 underline-offset-2 hover:text-emerald-300 focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400 rounded-sm"
          >
            Claim link
          </a>
        ) : (
          <span key={index}>{segment.value}</span>
        ),
      )}
    </p>
  );
}

function ReplyBadge({
  status,
  isFallback,
  disclaimer,
}: {
  status?: ChatStatus;
  isFallback?: boolean;
  disclaimer?: string;
}) {
  if (status === "blocked" || status === "off_topic") {
    return (
      <span className="inline-flex items-center gap-1 rounded-full border border-amber-500/40 bg-amber-500/15 px-2 py-0.5 text-[11px] font-medium text-amber-200">
        <ShieldAlert className="h-3 w-3 shrink-0" aria-hidden="true" />
        Guardrail
      </span>
    );
  }
  if (status === "answered" && isFallback && disclaimer?.startsWith("FreePlay assistant")) {
    return (
      <span className="inline-flex items-center gap-1 rounded-full border border-sky-500/35 bg-sky-500/10 px-2 py-0.5 text-[11px] font-medium text-sky-200">
        <MessageSquare className="h-3 w-3 shrink-0" aria-hidden="true" />
        Assistant
      </span>
    );
  }
  if (isFallback) {
    return (
      <span className="inline-flex items-center gap-1 rounded-full border border-slate-600/80 bg-slate-800/90 px-2 py-0.5 text-[11px] font-medium text-slate-300">
        <Database className="h-3 w-3 shrink-0" aria-hidden="true" />
        Store data
      </span>
    );
  }
  return (
    <span className="inline-flex items-center gap-1 rounded-full border border-emerald-500/40 bg-emerald-500/15 px-2 py-0.5 text-[11px] font-medium text-emerald-300">
      <Sparkles className="h-3 w-3 shrink-0" aria-hidden="true" />
      AI answer
    </span>
  );
}

export function ChatWidget({
  open,
  onOpenChange,
  scopedGame,
  onClearScopedGame,
  sampleGameTitle,
  allowedClaimUrls,
}: ChatWidgetProps) {
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState("");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [retrySeconds, setRetrySeconds] = useState(0);

  const dialogId = useId();
  const titleId = useId();
  const inputId = useId();
  const triggerRef = useRef<HTMLButtonElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const scrollContainerRef = useRef<HTMLDivElement>(null);
  const endRef = useRef<HTMLDivElement>(null);
  const wasOpenRef = useRef(false);
  const msgCounterRef = useRef(0);

  useEffect(() => {
    if (open) {
      wasOpenRef.current = true;
      inputRef.current?.focus();
      return;
    }
    if (wasOpenRef.current) {
      wasOpenRef.current = false;
      triggerRef.current?.focus();
    }
  }, [open]);

  useEffect(() => {
    if (!open) {
      return undefined;
    }
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        onOpenChange(false);
      }
    };
    document.addEventListener("keydown", handleKeyDown);
    return () => document.removeEventListener("keydown", handleKeyDown);
  }, [open, onOpenChange]);

  useEffect(() => {
    if (retrySeconds <= 0) {
      return undefined;
    }
    const timer = window.setInterval(() => {
      setRetrySeconds((prev) => (prev <= 1 ? 0 : prev - 1));
    }, 1000);
    return () => window.clearInterval(timer);
  }, [retrySeconds]);

  useEffect(() => {
    const container = scrollContainerRef.current;
    if (container) {
      container.scrollTop = container.scrollHeight;
    }
    endRef.current?.scrollIntoView?.({ block: "end" });
  }, [messages.length, sending]);

  const targetTitle = scopedGame?.title ?? sampleGameTitle ?? "this game";
  const starterPrompts: StarterPrompt[] = [
    {
      label: "Which full games end soonest?",
      question: "Which full games end soonest?",
      catalogWide: true,
    },
    {
      label: `What is the normal price of ${targetTitle}?`,
      question: `What is the normal price of ${targetTitle}?`,
    },
    {
      label: `Is ${targetTitle} a full game or DLC?`,
      question: `Is ${targetTitle} a full game or DLC?`,
    },
    {
      label: `Does ${targetTitle} need a base game?`,
      question: `Does ${targetTitle} need a base game?`,
    },
    {
      label: `When does ${targetTitle} end?`,
      question: `When does ${targetTitle} end?`,
    },
  ];

  const submitQuestion = async (rawText: string, options?: { catalogWide?: boolean }) => {
    const question = rawText.trim();
    if (!question || sending || retrySeconds > 0) {
      return;
    }
    setError(null);
    setSending(true);
    const userId = `u-${++msgCounterRef.current}`;
    setMessages((prev) => [...prev, { id: userId, role: "user", text: question }]);

    const gameId = options?.catalogWide ? undefined : (scopedGame?.id ?? undefined);
    try {
      const response = await sendChatMessage({
        question,
        ...(gameId !== undefined ? { game_id: gameId } : {}),
      });
      const assistantId = `a-${++msgCounterRef.current}`;
      const bodyText = stripTrailingDisclaimer(response.answer, response.disclaimer);
      setMessages((prev) => [
        ...prev,
        {
          id: assistantId,
          role: "assistant",
          text: bodyText,
          status: response.status,
          isFallback: response.is_fallback,
          disclaimer: response.disclaimer,
          claimUrls: Array.isArray(response.claim_urls) ? response.claim_urls : undefined,
        },
      ]);
      setInput("");
    } catch (err: unknown) {
      if (err instanceof ApiError && err.status === 429) {
        setRetrySeconds(err.retryAfterSeconds ?? 60);
        setError(null);
      } else {
        setError(
          err instanceof Error
            ? err.message
            : "Could not reach the assistant right now. Please try again.",
        );
      }
    } finally {
      setSending(false);
    }
  };

  const handleClearChat = () => {
    if (sending) {
      return;
    }
    setMessages([]);
    setError(null);
    inputRef.current?.focus();
  };

  const handleSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    void submitQuestion(input);
  };

  const isDisabled = sending || retrySeconds > 0;

  return (
    <>
      <button
        ref={triggerRef}
        type="button"
        aria-expanded={open}
        aria-controls={dialogId}
        onClick={() => onOpenChange(!open)}
        className="fixed right-4 bottom-4 z-40 inline-flex items-center gap-2 rounded-full bg-emerald-500 px-4 py-3 text-sm font-semibold text-slate-950 shadow-lg shadow-slate-950/50 transition-colors hover:bg-emerald-400 focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-300 focus-visible:ring-offset-2 focus-visible:ring-offset-slate-950 sm:right-6 sm:bottom-6"
      >
        <MessageSquare className="h-4 w-4 shrink-0" aria-hidden="true" />
        <span>Ask FreePlay</span>
      </button>

      {open && (
        <section
          id={dialogId}
          role="dialog"
          aria-modal="false"
          aria-labelledby={titleId}
          className="fixed inset-x-0 bottom-0 z-50 flex max-h-[80vh] flex-col overflow-hidden rounded-t-2xl border-t border-slate-700 bg-slate-950 shadow-2xl shadow-black/60 sm:inset-x-auto sm:right-6 sm:bottom-20 sm:max-h-[min(70vh,calc(100vh-9rem))] sm:w-[25rem] sm:rounded-2xl sm:border"
        >
          <div className="flex items-center justify-between gap-2 border-b border-slate-800 bg-slate-900 px-4 py-3">
            <div className="min-w-0">
              <h2 id={titleId} className="text-sm font-semibold text-white">
                Ask FreePlay
              </h2>
              <p className="text-[11px] text-slate-400">Grounded giveaway Q&amp;A</p>
            </div>
            <div className="flex shrink-0 items-center gap-1.5">
              {messages.length > 0 && (
                <button
                  type="button"
                  onClick={handleClearChat}
                  disabled={sending}
                  className="rounded-lg border border-slate-700 bg-slate-800/80 px-2.5 py-1 text-[11px] font-medium text-slate-300 transition-colors hover:border-slate-500 hover:text-white disabled:cursor-not-allowed disabled:opacity-50 focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400"
                >
                  Clear chat
                </button>
              )}
              <button
                type="button"
                onClick={() => onOpenChange(false)}
                aria-label="Close chat"
                className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-800 hover:text-white focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400"
              >
                <X className="h-4 w-4" aria-hidden="true" />
              </button>
            </div>
          </div>

          {scopedGame && (
            <div className="flex items-center justify-between gap-2 border-b border-slate-800 bg-emerald-500/10 px-4 py-2 text-xs text-emerald-200">
              <span className="truncate">
                Asking about: <strong className="font-semibold">{scopedGame.title}</strong>
              </span>
              <button
                type="button"
                onClick={onClearScopedGame}
                aria-label="Clear selected game"
                className="shrink-0 rounded p-0.5 text-emerald-300 hover:bg-emerald-500/20 hover:text-white focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400"
              >
                <X className="h-3.5 w-3.5" aria-hidden="true" />
              </button>
            </div>
          )}

          <div ref={scrollContainerRef} className="flex-1 space-y-3 overflow-y-auto px-4 py-3">
            <div className="flex items-start gap-2 rounded-lg border border-slate-800 bg-slate-900/80 px-3 py-2 text-[11px] leading-relaxed text-slate-400">
              <Info className="mt-0.5 h-3.5 w-3.5 shrink-0 text-slate-500" aria-hidden="true" />
              <p>
                Official giveaway feeds do not include technical system requirements (CPU, GPU, or
                RAM). If asked, I will let you know that those specs are unavailable here.
              </p>
            </div>

            {messages.length === 0 && (
              <div className="space-y-2">
                <p className="text-[11px] font-medium text-slate-400">Try asking:</p>
                <div className="flex flex-wrap gap-1.5">
                  {starterPrompts.map((prompt) => (
                    <button
                      key={prompt.label}
                      type="button"
                      disabled={isDisabled}
                      onClick={() =>
                        void submitQuestion(prompt.question, { catalogWide: prompt.catalogWide })
                      }
                      className="rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-left text-xs text-slate-200 transition-colors hover:border-emerald-500/50 hover:bg-slate-800 hover:text-white disabled:cursor-not-allowed disabled:opacity-50 focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400"
                    >
                      {prompt.label}
                    </button>
                  ))}
                </div>
              </div>
            )}

            <div aria-live="polite" className="space-y-3">
              {messages.map((message) =>
                message.role === "user" ? (
                  <div key={message.id} className="flex justify-end">
                    <div className="max-w-[85%] rounded-2xl rounded-br-sm bg-emerald-500 px-3.5 py-2 text-sm font-medium text-slate-950">
                      {message.text}
                    </div>
                  </div>
                ) : (
                  <div
                    key={message.id}
                    className="space-y-2 rounded-2xl rounded-bl-sm border border-slate-800 bg-slate-900 px-3.5 py-2.5"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <ReplyBadge
                        status={message.status}
                        isFallback={message.isFallback}
                        disclaimer={message.disclaimer}
                      />
                    </div>
                    <PlainAnswerText
                      text={message.text}
                      allowedClaimUrls={
                        Array.isArray(message.claimUrls)
                          ? new Set(message.claimUrls)
                          : allowedClaimUrls
                      }
                    />
                    {message.disclaimer && (
                      <p className="border-t border-slate-800 pt-1.5 text-[11px] leading-snug text-slate-500">
                        {message.disclaimer}
                      </p>
                    )}
                  </div>
                ),
              )}

              {sending && (
                <div className="inline-flex items-center gap-2 rounded-xl border border-slate-800 bg-slate-900 px-3 py-2 text-xs text-slate-300">
                  <Loader2
                    className="h-3.5 w-3.5 animate-spin text-emerald-400"
                    aria-hidden="true"
                  />
                  <span>Checking listed giveaway data…</span>
                </div>
              )}
            </div>
            <div ref={endRef} />
          </div>

          <div className="space-y-2 border-t border-slate-800 bg-slate-900/95 px-4 py-3">
            {retrySeconds > 0 && (
              <div
                role="status"
                className="flex items-center gap-2 rounded-lg border border-amber-500/40 bg-amber-500/15 px-3 py-2 text-xs text-amber-200"
              >
                <AlertCircle className="h-4 w-4 shrink-0 text-amber-300" aria-hidden="true" />
                <span>
                  Too many questions right now. Please wait {retrySeconds}s and try again.
                </span>
              </div>
            )}

            {error && (
              <div
                role="alert"
                className="flex items-start gap-2 rounded-lg border border-rose-500/40 bg-rose-500/10 px-3 py-2 text-xs text-rose-200"
              >
                <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-rose-400" aria-hidden="true" />
                <span>{error}</span>
              </div>
            )}

            <form onSubmit={handleSubmit} className="flex items-center gap-2">
              <label htmlFor={inputId} className="sr-only">
                Ask a question about free PC game giveaways
              </label>
              <input
                ref={inputRef}
                id={inputId}
                type="text"
                value={input}
                maxLength={MAX_QUESTION_LENGTH}
                onChange={(event) => setInput(event.target.value)}
                placeholder="Ask about price, store, end date…"
                disabled={isDisabled}
                className="min-w-0 flex-1 rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white placeholder:text-slate-500 focus:border-emerald-500 focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400/60 disabled:cursor-not-allowed disabled:opacity-60"
              />
              <button
                type="submit"
                disabled={isDisabled || !input.trim()}
                aria-label="Send message"
                className="inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-emerald-500 text-slate-950 transition-colors hover:bg-emerald-400 disabled:cursor-not-allowed disabled:opacity-50 focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-300"
              >
                <Send className="h-4 w-4" aria-hidden="true" />
              </button>
            </form>

            <p className="text-[11px] leading-snug text-slate-500">
              I answer from the listed store data (price, store, end date, category, description).
            </p>
          </div>
        </section>
      )}
    </>
  );
}
