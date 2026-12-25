import {
  Activity,
  AlertTriangle,
  CheckCircle2,
  Clock,
  Database,
  MinusCircle,
  Radio,
  Sparkles,
} from "lucide-react";
import type { AdminSummaryResponse, ChannelHealth } from "../types/api";

interface StatusPanelProps {
  summary: AdminSummaryResponse | null;
  channels: ChannelHealth[];
}

function formatLocalTimestamp(iso: string | null | undefined): string {
  if (!iso) {
    return "Never";
  }
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) {
    return iso;
  }
  return new Intl.DateTimeFormat(undefined, {
    dateStyle: "medium",
    timeStyle: "short",
  }).format(parsed);
}

function channelBadge(status: ChannelHealth["status"]) {
  if (status === "ok") {
    return {
      label: "Online",
      classes: "border-emerald-500/40 bg-emerald-500/15 text-emerald-300",
      icon: <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />,
    };
  }
  if (status === "degraded") {
    return {
      label: "Degraded",
      classes: "border-rose-500/40 bg-rose-500/15 text-rose-200",
      icon: <AlertTriangle className="h-3.5 w-3.5" aria-hidden="true" />,
    };
  }
  return {
    label: "Disabled",
    classes: "border-slate-700 bg-slate-800 text-slate-300",
    icon: <MinusCircle className="h-3.5 w-3.5" aria-hidden="true" />,
  };
}

export function StatusPanel({ summary, channels }: StatusPanelProps) {
  const sentTotal = summary?.broadcast_totals.sent ?? 0;
  const failedTotal = summary?.broadcast_totals.failed ?? 0;
  const abandonedTotal = summary?.broadcast_totals.abandoned ?? 0;

  return (
    <section aria-label="System and channel health" className="space-y-4">
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-6">
        <div className="rounded-xl border border-slate-800 bg-slate-900/90 p-4">
          <div className="flex items-center gap-2 text-xs font-medium text-slate-400">
            <Database className="h-4 w-4 text-emerald-400" aria-hidden="true" />
            <span>Database</span>
          </div>
          <p className="mt-2 text-lg font-bold text-white">
            {summary?.database_ok ? "Healthy" : "Unavailable"}
          </p>
        </div>

        <div className="rounded-xl border border-slate-800 bg-slate-900/90 p-4">
          <div className="flex items-center gap-2 text-xs font-medium text-slate-400">
            <Sparkles className="h-4 w-4 text-sky-400" aria-hidden="true" />
            <span>Gemini AI</span>
          </div>
          <p className="mt-2 text-lg font-bold text-white">
            {summary?.ai_configured ? "Configured" : "Fallback mode"}
          </p>
        </div>

        <div className="rounded-xl border border-slate-800 bg-slate-900/90 p-4">
          <div className="flex items-center gap-2 text-xs font-medium text-slate-400">
            <Clock className="h-4 w-4 text-violet-400" aria-hidden="true" />
            <span>Scheduler</span>
          </div>
          <p className="mt-2 text-lg font-bold text-white">
            {summary?.scheduler_enabled ? "On" : "Off"}
          </p>
        </div>

        <div className="rounded-xl border border-slate-800 bg-slate-900/90 p-4">
          <div className="flex items-center gap-2 text-xs font-medium text-slate-400">
            <Activity className="h-4 w-4 text-emerald-400" aria-hidden="true" />
            <span>Active offers</span>
          </div>
          <p className="mt-2 text-lg font-bold text-white">{summary?.active_games_count ?? 0}</p>
        </div>

        <div className="rounded-xl border border-slate-800 bg-slate-900/90 p-4">
          <div className="flex items-center gap-2 text-xs font-medium text-slate-400">
            <Radio className="h-4 w-4 text-amber-400" aria-hidden="true" />
            <span>Pending queue</span>
          </div>
          <p className="mt-2 text-lg font-bold text-white">
            {summary?.pending_broadcast_count ?? 0}
          </p>
        </div>

        <div className="rounded-xl border border-slate-800 bg-slate-900/90 p-4">
          <p className="text-xs font-medium text-slate-400">Broadcast totals</p>
          <p className="mt-2 text-xs font-semibold text-slate-200">
            <span className="text-emerald-300">Sent: {sentTotal}</span>
            <span className="text-slate-500"> · </span>
            <span className="text-amber-300">Failed: {failedTotal}</span>
            <span className="text-slate-500"> · </span>
            <span className="text-rose-300">Abandoned: {abandonedTotal}</span>
          </p>
        </div>
      </div>

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
        <div className="rounded-xl border border-slate-800 bg-slate-900/70 px-4 py-3 text-xs">
          <span className="text-slate-400">Last ingestion: </span>
          {summary?.last_ingestion_at ? (
            <time
              dateTime={summary.last_ingestion_at}
              title={summary.last_ingestion_display ?? summary.last_ingestion_at}
              className="font-medium text-slate-100"
            >
              {formatLocalTimestamp(summary.last_ingestion_at)}
            </time>
          ) : (
            <span className="font-medium text-slate-300">Never</span>
          )}
        </div>

        <div className="rounded-xl border border-slate-800 bg-slate-900/70 px-4 py-3 text-xs">
          <span className="text-slate-400">Last enrichment: </span>
          {summary?.last_enrichment_at ? (
            <time
              dateTime={summary.last_enrichment_at}
              title={summary.last_enrichment_display ?? summary.last_enrichment_at}
              className="font-medium text-slate-100"
            >
              {formatLocalTimestamp(summary.last_enrichment_at)}
            </time>
          ) : (
            <span className="font-medium text-slate-300">Never</span>
          )}
        </div>

        <div className="rounded-xl border border-slate-800 bg-slate-900/70 px-4 py-3 text-xs">
          <span className="text-slate-400">Last broadcast: </span>
          {summary?.last_broadcast_at ? (
            <time
              dateTime={summary.last_broadcast_at}
              title={summary.last_broadcast_display ?? summary.last_broadcast_at}
              className="font-medium text-slate-100"
            >
              {formatLocalTimestamp(summary.last_broadcast_at)}
            </time>
          ) : (
            <span className="font-medium text-slate-300">Never</span>
          )}
        </div>
      </div>

      <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
        {channels.length === 0 ? (
          <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4 text-sm text-slate-400 md:col-span-2">
            No channel health records reported.
          </div>
        ) : (
          channels.map((channel) => {
            const badge = channelBadge(channel.status);
            return (
              <div
                key={channel.name}
                className="space-y-2 rounded-xl border border-slate-800 bg-slate-900/90 p-4"
              >
                <div className="flex items-center justify-between gap-2">
                  <h3 className="text-sm font-semibold text-white capitalize">{channel.name}</h3>
                  <span
                    className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-xs font-medium ${badge.classes}`}
                  >
                    {badge.icon}
                    {badge.label}
                  </span>
                </div>
                <dl className="grid grid-cols-2 gap-2 text-xs text-slate-400">
                  <div>
                    <dt className="text-slate-500">Mode</dt>
                    <dd className="font-medium text-slate-200">{channel.mode}</dd>
                  </div>
                  <div>
                    <dt className="text-slate-500">Consecutive failures</dt>
                    <dd className="font-medium text-slate-200">{channel.consecutive_failures}</dd>
                  </div>
                </dl>
                {channel.last_error && (
                  <p className="rounded-lg border border-rose-500/30 bg-rose-500/10 px-2.5 py-1.5 text-xs text-rose-200">
                    {channel.last_error}
                  </p>
                )}
              </div>
            );
          })
        )}
      </div>
    </section>
  );
}
