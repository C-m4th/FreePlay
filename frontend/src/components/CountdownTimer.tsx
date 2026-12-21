import { useEffect, useState } from "react";
import { Clock } from "lucide-react";

const DAY_MS = 24 * 60 * 60 * 1000;
const HOUR_MS = 60 * 60 * 1000;
const MINUTE_MS = 60 * 1000;

interface CountdownTimerProps {
  endDateIso: string | null;
  endDateDisplay: string;
}

function formatRemaining(msLeft: number): string {
  if (msLeft <= 0) {
    return "Ended";
  }
  const totalSeconds = Math.floor(msLeft / 1000);
  if (msLeft < DAY_MS) {
    const hours = Math.floor(totalSeconds / 3600);
    const minutes = Math.floor((totalSeconds % 3600) / 60);
    const seconds = totalSeconds % 60;
    const paddedMinutes = String(minutes).padStart(2, "0");
    const paddedSeconds = String(seconds).padStart(2, "0");
    return `${hours}h ${paddedMinutes}m ${paddedSeconds}s left`;
  }
  const days = Math.floor(msLeft / DAY_MS);
  const hours = Math.floor((msLeft % DAY_MS) / HOUR_MS);
  return `${days}d ${hours}h left`;
}

function formatLocalDateTime(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) {
    return iso;
  }
  return new Intl.DateTimeFormat(undefined, {
    dateStyle: "medium",
    timeStyle: "short",
  }).format(date);
}

/**
 * Adaptive live countdown computed from Date.now() on each tick:
 * - Ticks every 1s when under 24 hours remain.
 * - Ticks every 60s when 24 hours or more remain.
 * - Shows "Limited time" when endDateIso is null and "Ended" at zero.
 */
export function CountdownTimer({ endDateIso, endDateDisplay }: CountdownTimerProps) {
  const targetMs = endDateIso ? Date.parse(endDateIso) : Number.NaN;
  const hasValidTarget = Boolean(endDateIso) && Number.isFinite(targetMs);
  const [nowMs, setNowMs] = useState(() => Date.now());
  const isUnderOneDay = hasValidTarget && targetMs - nowMs < DAY_MS;
  const isAlreadyEnded = hasValidTarget && targetMs - nowMs <= 0;

  useEffect(() => {
    if (!hasValidTarget || isAlreadyEnded) {
      return undefined;
    }
    const intervalMs = isUnderOneDay ? 1000 : MINUTE_MS;
    const timer = window.setInterval(() => {
      const tickNow = Date.now();
      setNowMs(tickNow);
      if (tickNow >= targetMs) {
        window.clearInterval(timer);
      }
    }, intervalMs);
    return () => {
      window.clearInterval(timer);
    };
  }, [hasValidTarget, isAlreadyEnded, targetMs, isUnderOneDay]);

  if (!hasValidTarget || !endDateIso) {
    return (
      <div className="flex items-center gap-1.5 text-xs text-slate-300">
        <Clock className="h-3.5 w-3.5 shrink-0 text-slate-400" aria-hidden="true" />
        <span>Limited time</span>
      </div>
    );
  }

  const msLeft = targetMs - nowMs;
  const isEnded = msLeft <= 0;
  const isUrgent = !isEnded && msLeft < DAY_MS;
  const countdownText = formatRemaining(msLeft);
  const localText = formatLocalDateTime(endDateIso);

  const badgeClasses = isEnded
    ? "bg-slate-800 text-slate-400 border-slate-700"
    : isUrgent
      ? "bg-amber-500/15 text-amber-300 border-amber-500/40"
      : "bg-emerald-500/10 text-emerald-300 border-emerald-500/30";

  return (
    <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs">
      <span
        className={`inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 font-medium tabular-nums ${badgeClasses}`}
        aria-label={isEnded ? "Offer ended" : `Ends in ${countdownText}`}
      >
        <Clock className="h-3 w-3 shrink-0" aria-hidden="true" />
        {countdownText}
      </span>
      <time
        dateTime={endDateIso}
        title={endDateDisplay}
        tabIndex={0}
        className="text-slate-400 underline decoration-dotted decoration-slate-600 underline-offset-2 focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400 rounded-sm"
        aria-label={`Ends ${localText} (${endDateDisplay})`}
      >
        {localText}
      </time>
    </div>
  );
}
