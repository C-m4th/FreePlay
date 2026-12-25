import { useEffect, useId, useState } from "react";
import { AlertCircle, CheckCircle2, Eye, Loader2, Send, ShieldAlert } from "lucide-react";
import { triggerAdminBroadcast } from "../lib/api";
import type { BroadcastDryRunResponse, BroadcastExecuteResponse } from "../types/api";

interface BroadcastNowPanelProps {
  onBroadcastComplete: () => void;
}

export function BroadcastNowPanel({ onBroadcastComplete }: BroadcastNowPanelProps) {
  const [overrideFloodGuard, setOverrideFloodGuard] = useState(false);
  const [retryAbandoned, setRetryAbandoned] = useState(false);
  const [running, setRunning] = useState(false);
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [preview, setPreview] = useState<BroadcastDryRunResponse | null>(null);
  const [result, setResult] = useState<BroadcastExecuteResponse | null>(null);

  const dialogTitleId = useId();

  useEffect(() => {
    if (!confirmOpen) {
      return undefined;
    }
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        setConfirmOpen(false);
      }
    };
    document.addEventListener("keydown", handleKeyDown);
    return () => document.removeEventListener("keydown", handleKeyDown);
  }, [confirmOpen]);

  const handlePreview = async () => {
    if (running) {
      return;
    }
    setError(null);
    setResult(null);
    setRunning(true);
    try {
      const response = await triggerAdminBroadcast({
        dry_run: true,
        override_flood_guard: overrideFloodGuard,
        retry_abandoned: retryAbandoned,
      });
      if (response.dry_run) {
        setPreview(response);
      }
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Could not preview pending broadcasts.");
    } finally {
      setRunning(false);
    }
  };

  const handleConfirmSend = async () => {
    if (running) {
      return;
    }
    setConfirmOpen(false);
    setError(null);
    setRunning(true);
    try {
      const response = await triggerAdminBroadcast({
        dry_run: false,
        override_flood_guard: overrideFloodGuard,
        retry_abandoned: retryAbandoned,
      });
      if (!response.dry_run) {
        setResult(response);
        setPreview(null);
        onBroadcastComplete();
      }
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Broadcast request failed.");
    } finally {
      setRunning(false);
    }
  };

  const canSend =
    !running && preview !== null && preview.total_games > 0 && !preview.live_send_blocked;

  return (
    <section
      aria-label="Manual Broadcast Now"
      className="space-y-4 rounded-xl border border-slate-800 bg-slate-900/90 p-5"
    >
      <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
        <div>
          <h2 className="text-base font-semibold text-white">Broadcast Now</h2>
          <p className="text-xs text-slate-400">
            Always run a dry-run preview first to inspect which offers would go to which channels.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            disabled={running}
            onClick={() => void handlePreview()}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-950 px-3.5 py-2 text-xs font-semibold text-slate-200 transition-colors hover:border-emerald-500/60 hover:text-white disabled:cursor-not-allowed disabled:opacity-50 focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400"
          >
            {running ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
            ) : (
              <Eye className="h-3.5 w-3.5" aria-hidden="true" />
            )}
            Preview Broadcast (Dry Run)
          </button>

          <button
            type="button"
            disabled={!canSend}
            onClick={() => setConfirmOpen(true)}
            className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-500 px-3.5 py-2 text-xs font-semibold text-slate-950 transition-colors hover:bg-emerald-400 disabled:cursor-not-allowed disabled:opacity-50 focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-300"
          >
            <Send className="h-3.5 w-3.5" aria-hidden="true" />
            Send Broadcast Now
          </button>
        </div>
      </div>

      <div className="flex flex-wrap gap-6 text-xs text-slate-300">
        <label className="inline-flex items-center gap-2">
          <input
            type="checkbox"
            checked={overrideFloodGuard}
            disabled={running}
            onChange={(event) => {
              setOverrideFloodGuard(event.target.checked);
              setPreview(null);
            }}
            className="rounded border-slate-600 bg-slate-950 text-emerald-500 focus:ring-emerald-400"
          />
          <span>Override flood guard (audited)</span>
        </label>

        <label className="inline-flex items-center gap-2">
          <input
            type="checkbox"
            checked={retryAbandoned}
            disabled={running}
            onChange={(event) => {
              setRetryAbandoned(event.target.checked);
              setPreview(null);
            }}
            className="rounded border-slate-600 bg-slate-950 text-emerald-500 focus:ring-emerald-400"
          />
          <span>Retry abandoned deliveries</span>
        </label>
      </div>

      {overrideFloodGuard && (
        <p className="flex items-start gap-2 rounded-lg border border-amber-500/35 bg-amber-500/10 px-3 py-2 text-xs text-amber-200">
          <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-amber-300" aria-hidden="true" />
          <span>
            Overriding the flood guard lifts the 48h age window and per-sweep cap (DEMO_MODE stays
            capped at 3 games/call). Every override is written to the audit log.
          </span>
        </p>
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

      {preview && (
        <div className="space-y-3 rounded-lg border border-slate-800 bg-slate-950/70 p-4">
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
            <span className="font-semibold text-white">
              Dry-run preview: {preview.total_games}{" "}
              {preview.total_games === 1 ? "offer" : "offers"} queued (nothing sent)
            </span>
            <span className="text-slate-400">
              Flood guard: {preview.flood_guard_applied ? "Active" : "Overridden"}
              {preview.limit !== null ? ` · Cap: ${preview.limit}` : ""}
            </span>
          </div>

          {preview.live_send_blocked && preview.blocked_reason && (
            <div
              role="status"
              className="flex items-start gap-2 rounded-lg border border-amber-500/40 bg-amber-500/15 px-3 py-2 text-xs text-amber-200"
            >
              <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-amber-300" aria-hidden="true" />
              <span>{preview.blocked_reason}</span>
            </div>
          )}

          {preview.targets.length === 0 ? (
            <p className="text-xs text-slate-400">
              No pending active offers match the selected rules right now.
            </p>
          ) : (
            <div className="overflow-x-auto">
              <table className="min-w-full divide-y divide-slate-800 text-left text-xs">
                <thead className="text-[11px] font-semibold tracking-wide text-slate-400 uppercase">
                  <tr>
                    <th scope="col" className="py-2 pr-4">
                      Game
                    </th>
                    <th scope="col" className="py-2 pr-4">
                      Store
                    </th>
                    <th scope="col" className="py-2 pr-4">
                      Category
                    </th>
                    <th scope="col" className="py-2">
                      Target channels
                    </th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/70 text-slate-200">
                  {preview.targets.map((target) => (
                    <tr key={target.game_id}>
                      <td className="py-2 pr-4 font-medium text-white">{target.title}</td>
                      <td className="whitespace-nowrap py-2 pr-4 text-slate-300">
                        {target.store_display}
                      </td>
                      <td className="whitespace-nowrap py-2 pr-4 text-slate-300">
                        {target.offer_category_label}
                      </td>
                      <td className="whitespace-nowrap py-2 capitalize text-emerald-300">
                        {target.channels.join(", ")}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}

      {result && (
        <div
          role="status"
          className="space-y-2 rounded-lg border border-emerald-500/35 bg-emerald-500/10 p-4 text-xs text-emerald-100"
        >
          <div className="flex items-center gap-2 font-semibold text-emerald-300">
            <CheckCircle2 className="h-4 w-4 shrink-0" aria-hidden="true" />
            <span>Broadcast completed</span>
          </div>
          <p>
            Considered: {result.report.games_considered} · Sent: {result.report.sent_count} ·
            Failed: {result.report.failed_count} · Deferred: {result.report.deferred_count} ·
            Skipped: {result.report.skipped_count}
          </p>
        </div>
      )}

      {confirmOpen && preview && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4">
          <div
            role="dialog"
            aria-modal="true"
            aria-labelledby={dialogTitleId}
            className="w-full max-w-md space-y-4 rounded-2xl border border-slate-700 bg-slate-900 p-6 shadow-2xl"
          >
            <h3 id={dialogTitleId} className="text-base font-bold text-white">
              Confirm manual broadcast
            </h3>
            <p className="text-sm text-slate-300">
              Send <strong>{preview.total_games}</strong>{" "}
              {preview.total_games === 1 ? "offer" : "offers"} to{" "}
              <strong className="capitalize">{preview.enabled_channels.join(", ")}</strong>?
            </p>
            {overrideFloodGuard && (
              <p className="rounded-lg border border-amber-500/40 bg-amber-500/15 px-3 py-2 text-xs text-amber-200">
                Flood guard override is enabled and will be recorded in the audit log.
              </p>
            )}
            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setConfirmOpen(false)}
                className="rounded-lg border border-slate-700 bg-slate-800 px-4 py-2 text-xs font-semibold text-slate-200 hover:bg-slate-700 focus:outline-none focus-visible:ring-2 focus-visible:ring-slate-400"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={running}
                onClick={() => void handleConfirmSend()}
                className="rounded-lg bg-emerald-500 px-4 py-2 text-xs font-semibold text-slate-950 hover:bg-emerald-400 disabled:cursor-not-allowed disabled:opacity-50 focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-300"
              >
                Confirm &amp; Send
              </button>
            </div>
          </div>
        </div>
      )}
    </section>
  );
}
