import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { AlertCircle, ArrowLeft, LogOut, RefreshCw, Shield } from "lucide-react";
import { fetchAdminBroadcasts, fetchAdminChannelsHealth, fetchAdminSummary } from "../lib/api";
import { clearAdminToken } from "../lib/auth";
import { useNoIndex } from "../lib/useNoIndex";
import type { AdminSummaryResponse, BroadcastHistoryItem, ChannelHealth } from "../types/api";
import { BroadcastLogTable } from "../components/BroadcastLogTable";
import { BroadcastNowPanel } from "../components/BroadcastNowPanel";
import { StatusPanel } from "../components/StatusPanel";

const PAGE_SIZE = 25;

interface DashboardState {
  key: string;
  summary: AdminSummaryResponse | null;
  channels: ChannelHealth[];
  broadcasts: BroadcastHistoryItem[];
  broadcastTotal: number;
  error: string | null;
}

export function AdminDashboardPage() {
  useNoIndex();
  const navigate = useNavigate();
  const [channelFilter, setChannelFilter] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [offset, setOffset] = useState(0);
  const [reloadTick, setReloadTick] = useState(0);

  const [state, setState] = useState<DashboardState>({
    key: "",
    summary: null,
    channels: [],
    broadcasts: [],
    broadcastTotal: 0,
    error: null,
  });

  const currentKey = `${channelFilter}|${statusFilter}|${offset}|${reloadTick}`;
  const loading = state.key !== currentKey;

  useEffect(() => {
    const controller = new AbortController();
    Promise.all([
      fetchAdminSummary(controller.signal),
      fetchAdminChannelsHealth(controller.signal),
      fetchAdminBroadcasts(
        {
          limit: PAGE_SIZE,
          offset,
          channel: channelFilter || null,
          status: statusFilter || null,
        },
        controller.signal,
      ),
    ])
      .then(([summary, health, history]) => {
        setState({
          key: currentKey,
          summary,
          channels: health.channels,
          broadcasts: history.items,
          broadcastTotal: history.total,
          error: null,
        });
      })
      .catch((err: unknown) => {
        if (err instanceof DOMException && err.name === "AbortError") {
          return;
        }
        setState((prev) => ({
          ...prev,
          key: currentKey,
          error:
            err instanceof Error ? err.message : "Could not load admin dashboard data right now.",
        }));
      });
    return () => controller.abort();
  }, [currentKey, channelFilter, statusFilter, offset]);

  const handleSignOut = () => {
    clearAdminToken();
    navigate("/admin/login", { replace: true });
  };

  return (
    <div className="flex min-h-screen flex-col bg-slate-950 text-slate-100">
      <header className="border-b border-slate-800 bg-slate-950/95">
        <div className="mx-auto flex max-w-7xl flex-col gap-3 px-4 py-4 sm:flex-row sm:items-center sm:justify-between sm:px-6 lg:px-8">
          <div className="flex items-center gap-3">
            <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-emerald-500/15 text-emerald-400">
              <Shield className="h-5 w-5" aria-hidden="true" />
            </div>
            <div>
              <h1 className="text-lg font-bold text-white">FreePlay Admin Dashboard</h1>
              <p className="text-xs text-slate-400">
                Channel readiness, delivery history, and operational overview
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2 text-xs">
            <Link
              to="/"
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 font-medium text-slate-200 hover:border-slate-500 hover:text-white focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400"
            >
              <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
              Portal
            </Link>
            <button
              type="button"
              onClick={() => setReloadTick((tick) => tick + 1)}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 font-medium text-slate-200 hover:border-emerald-500/60 hover:text-white focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400"
            >
              <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
              Refresh
            </button>
            <button
              type="button"
              onClick={handleSignOut}
              className="inline-flex items-center gap-1.5 rounded-lg border border-rose-500/40 bg-rose-500/10 px-3 py-1.5 font-medium text-rose-200 hover:bg-rose-500/20 focus:outline-none focus-visible:ring-2 focus-visible:ring-rose-300"
            >
              <LogOut className="h-3.5 w-3.5" aria-hidden="true" />
              Sign out
            </button>
          </div>
        </div>

        {state.summary?.demo_mode && (
          <div
            role="status"
            className="border-t border-amber-500/30 bg-amber-500/15 px-4 py-2 text-center text-xs font-semibold text-amber-200"
          >
            DEMO_MODE active — live sending is{" "}
            {state.summary.demo_allow_live_send
              ? "allowed (capped at 3 games/call)"
              : "blocked (HTTP 409)"}
          </div>
        )}
      </header>

      <main className="mx-auto w-full max-w-7xl flex-1 space-y-8 px-4 py-6 sm:px-6 lg:px-8">
        {state.error && (
          <div
            role="alert"
            className="flex items-start gap-2.5 rounded-xl border border-rose-500/40 bg-rose-500/10 p-4 text-sm text-rose-200"
          >
            <AlertCircle className="mt-0.5 h-5 w-5 shrink-0 text-rose-400" aria-hidden="true" />
            <p>{state.error}</p>
          </div>
        )}

        {loading && !state.summary ? (
          <div className="space-y-4">
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
              {Array.from({ length: 4 }, (_, idx) => (
                <div
                  key={idx}
                  className="h-24 animate-pulse rounded-xl border border-slate-800 bg-slate-900"
                />
              ))}
            </div>
            <div className="h-48 animate-pulse rounded-xl border border-slate-800 bg-slate-900" />
          </div>
        ) : (
          <>
            <StatusPanel summary={state.summary} channels={state.channels} />
            <BroadcastNowPanel
              demoMode={state.summary?.demo_mode ?? false}
              demoAllowLiveSend={state.summary?.demo_allow_live_send ?? false}
              onBroadcastComplete={() => setReloadTick((tick) => tick + 1)}
            />
            <BroadcastLogTable
              items={state.broadcasts}
              total={state.broadcastTotal}
              limit={PAGE_SIZE}
              offset={offset}
              channelFilter={channelFilter}
              statusFilter={statusFilter}
              onChannelFilterChange={(nextChannel) => {
                setChannelFilter(nextChannel);
                setOffset(0);
              }}
              onStatusFilterChange={(nextStatus) => {
                setStatusFilter(nextStatus);
                setOffset(0);
              }}
              onPageChange={setOffset}
            />
          </>
        )}
      </main>
    </div>
  );
}
