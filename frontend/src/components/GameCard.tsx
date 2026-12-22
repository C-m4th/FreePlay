import { useState } from "react";
import {
  AlertTriangle,
  Database,
  ExternalLink,
  Gamepad2,
  MessageSquare,
  Sparkles,
} from "lucide-react";
import type { GameItem } from "../types/api";
import { isSafeHttpsUrl, isSafeImageSrc } from "../lib/urls";
import { CountdownTimer } from "./CountdownTimer";

interface GameCardProps {
  game: GameItem;
  gamerpowerUrl: string;
  onAskAboutGame?: (game: GameItem) => void;
}

function BannerFallback({ storeDisplay }: { storeDisplay: string }) {
  return (
    <div
      className="flex h-full w-full flex-col items-center justify-center gap-2 bg-gradient-to-br from-slate-800 via-slate-900 to-emerald-950/60 px-4 text-center"
      role="img"
      aria-label={`${storeDisplay} giveaway placeholder`}
    >
      <Gamepad2 className="h-10 w-10 text-emerald-400/70" aria-hidden="true" />
      <span className="text-xs font-medium tracking-wide text-slate-400 uppercase">
        {storeDisplay}
      </span>
    </div>
  );
}

/**
 * Displays one giveaway purely from backend-computed GameRead display fields.
 * Zero HTML injection, strict HTTPS claim links, and local SVG image fallback.
 */
const LONG_SUMMARY_THRESHOLD = 200;

export function GameCard({ game, gamerpowerUrl, onAskAboutGame }: GameCardProps) {
  const [imageFailed, setImageFailed] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const safeImageUrl = !imageFailed && isSafeImageSrc(game.image_url) ? game.image_url : null;
  const safeClaimUrl = isSafeHttpsUrl(game.claim_url) ? game.claim_url : null;
  const safeGamerpowerUrl = isSafeHttpsUrl(gamerpowerUrl)
    ? gamerpowerUrl
    : "https://www.gamerpower.com";
  const isLongSummary = game.summary_display.length > LONG_SUMMARY_THRESHOLD;

  const categoryBadgeClasses = game.needs_base_game
    ? "border-amber-500/40 bg-amber-500/15 text-amber-200"
    : "border-slate-700 bg-slate-800 text-slate-200";

  const summaryBadgeClasses = game.summary_is_fallback
    ? "border-slate-600/80 bg-slate-800/90 text-slate-300"
    : "border-emerald-500/40 bg-emerald-500/15 text-emerald-300";

  return (
    <article className="flex h-full flex-col overflow-hidden rounded-xl border border-slate-800 bg-slate-900/90 shadow-sm transition-colors hover:border-slate-700">
      <div className="relative aspect-[16/9] w-full overflow-hidden bg-slate-800">
        {safeImageUrl ? (
          <img
            src={safeImageUrl}
            alt={game.title}
            loading="lazy"
            decoding="async"
            referrerPolicy="no-referrer"
            onError={() => setImageFailed(true)}
            className="h-full w-full object-cover"
          />
        ) : (
          <BannerFallback storeDisplay={game.store_display} />
        )}
        <div className="pointer-events-none absolute top-2.5 left-2.5 flex flex-wrap gap-1.5">
          <span
            className={`inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-xs font-medium backdrop-blur-sm ${categoryBadgeClasses}`}
          >
            {game.needs_base_game && (
              <AlertTriangle className="h-3 w-3 shrink-0" aria-hidden="true" />
            )}
            {game.offer_category_label}
          </span>
        </div>
        {game.worth && (
          <span className="absolute top-2.5 right-2.5 rounded-md border border-slate-700/80 bg-slate-950/85 px-2 py-0.5 text-xs font-semibold text-emerald-300 backdrop-blur-sm">
            {game.worth}
          </span>
        )}
      </div>

      <div className="flex flex-1 flex-col gap-3 p-4">
        <div className="space-y-1.5">
          <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-slate-400">
            <span className="font-semibold text-slate-200">{game.store_display}</span>
            {game.platform_display && (
              <>
                <span aria-hidden="true">·</span>
                <span>{game.platform_display}</span>
              </>
            )}
          </div>
          <h2 className="text-base leading-snug font-semibold text-white">{game.title}</h2>
        </div>

        <CountdownTimer endDateIso={game.end_date_iso} endDateDisplay={game.end_date_display} />

        <div className="space-y-2 rounded-lg border border-slate-800/90 bg-slate-950/60 p-3">
          <div className="flex items-center justify-between gap-2">
            <span
              className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] font-medium ${summaryBadgeClasses}`}
            >
              {game.summary_is_fallback ? (
                <Database className="h-3 w-3 shrink-0" aria-hidden="true" />
              ) : (
                <Sparkles className="h-3 w-3 shrink-0" aria-hidden="true" />
              )}
              {game.summary_badge}
            </span>
          </div>
          <p
            className={`text-sm leading-relaxed text-slate-300 ${
              isLongSummary && !expanded ? "line-clamp-4" : ""
            }`}
          >
            {game.summary_display}
          </p>
          {isLongSummary && (
            <button
              type="button"
              aria-expanded={expanded}
              onClick={() => setExpanded((prev) => !prev)}
              className="text-xs font-medium text-emerald-400 underline-offset-2 hover:text-emerald-300 hover:underline focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400 rounded-sm"
            >
              {expanded ? "Show less" : "Read more"}
            </button>
          )}
          <p className="text-[11px] leading-snug text-slate-500">{game.summary_label}</p>
        </div>

        <div className="mt-auto space-y-2.5 pt-1">
          <div className="flex items-center justify-between gap-3">
            <div className="text-xs text-slate-400">
              <span>Source: </span>
              {game.is_gamerpower_attributed ? (
                <a
                  href={safeGamerpowerUrl}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="font-medium text-emerald-400 underline decoration-emerald-500/40 underline-offset-2 hover:text-emerald-300 focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400 rounded-sm"
                >
                  GamerPower
                </a>
              ) : (
                <span className="font-medium text-slate-300">{game.source_label}</span>
              )}
            </div>

            {safeClaimUrl ? (
              <a
                href={safeClaimUrl}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex shrink-0 items-center gap-1.5 rounded-lg bg-emerald-500 px-3.5 py-2 text-sm font-semibold text-slate-950 transition-colors hover:bg-emerald-400 focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-300 focus-visible:ring-offset-2 focus-visible:ring-offset-slate-900"
              >
                Claim Now
                <ExternalLink className="h-3.5 w-3.5" aria-hidden="true" />
              </a>
            ) : (
              <span className="inline-flex shrink-0 items-center rounded-lg border border-slate-700 bg-slate-800 px-3 py-2 text-xs font-medium text-slate-400">
                Link unavailable
              </span>
            )}
          </div>

          {onAskAboutGame && (
            <button
              type="button"
              onClick={() => onAskAboutGame(game)}
              className="inline-flex w-full items-center justify-center gap-1.5 rounded-lg border border-slate-700 bg-slate-800/70 px-3 py-1.5 text-xs font-medium text-slate-200 transition-colors hover:border-emerald-500/50 hover:bg-slate-800 hover:text-white focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400"
            >
              <MessageSquare className="h-3.5 w-3.5 text-emerald-400" aria-hidden="true" />
              Ask about this game
            </button>
          )}
        </div>
      </div>
    </article>
  );
}
