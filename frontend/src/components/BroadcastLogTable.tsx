import type { BroadcastHistoryItem } from "../types/api";

interface BroadcastLogTableProps {
  items: BroadcastHistoryItem[];
  total: number;
  channelFilter: string;
  statusFilter: string;
  onChannelFilterChange: (channel: string) => void;
  onStatusFilterChange: (status: string) => void;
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

function statusClasses(status: string): string {
  if (status === "sent") {
    return "border-emerald-500/40 bg-emerald-500/15 text-emerald-300";
  }
  if (status === "abandoned") {
    return "border-rose-500/40 bg-rose-500/15 text-rose-200";
  }
  return "border-amber-500/40 bg-amber-500/15 text-amber-200";
}

export function BroadcastLogTable({
  items,
  total,
  channelFilter,
  statusFilter,
  onChannelFilterChange,
  onStatusFilterChange,
}: BroadcastLogTableProps) {
  return (
    <section aria-label="Broadcast delivery history" className="space-y-3">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h2 className="text-base font-semibold text-white">Broadcast history</h2>
          <p className="text-xs text-slate-400">
            Showing {items.length} of {total} delivery {total === 1 ? "record" : "records"}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2 text-xs">
          <label htmlFor="log-channel-filter" className="text-slate-400">
            Channel
          </label>
          <select
            id="log-channel-filter"
            value={channelFilter}
            onChange={(event) => onChannelFilterChange(event.target.value)}
            className="rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-slate-200 focus:border-emerald-500 focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400"
          >
            <option value="">All channels</option>
            <option value="telegram">Telegram</option>
            <option value="discord">Discord</option>
          </select>

          <label htmlFor="log-status-filter" className="text-slate-400">
            Status
          </label>
          <select
            id="log-status-filter"
            value={statusFilter}
            onChange={(event) => onStatusFilterChange(event.target.value)}
            className="rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-slate-200 focus:border-emerald-500 focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400"
          >
            <option value="">All statuses</option>
            <option value="sent">Sent</option>
            <option value="failed">Failed</option>
            <option value="abandoned">Abandoned</option>
          </select>
        </div>
      </div>

      <div className="overflow-x-auto rounded-xl border border-slate-800 bg-slate-900/90">
        {items.length === 0 ? (
          <p className="px-4 py-8 text-center text-sm text-slate-400">
            No broadcast records match the selected filters.
          </p>
        ) : (
          <table className="min-w-full divide-y divide-slate-800 text-left text-xs">
            <thead className="bg-slate-950/70 text-[11px] font-semibold tracking-wide text-slate-400 uppercase">
              <tr>
                <th scope="col" className="px-4 py-3">
                  Game
                </th>
                <th scope="col" className="px-4 py-3">
                  Store
                </th>
                <th scope="col" className="px-4 py-3">
                  Channel
                </th>
                <th scope="col" className="px-4 py-3">
                  Status
                </th>
                <th scope="col" className="px-4 py-3">
                  Attempts
                </th>
                <th scope="col" className="px-4 py-3">
                  Updated
                </th>
                <th scope="col" className="px-4 py-3">
                  Error
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/80 text-slate-200">
              {items.map((row) => (
                <tr key={row.id} className="hover:bg-slate-800/40">
                  <td className="max-w-xs truncate px-4 py-3 font-medium text-white">
                    {row.game_title}
                  </td>
                  <td className="whitespace-nowrap px-4 py-3 text-slate-300">
                    {row.store_display}
                  </td>
                  <td className="whitespace-nowrap px-4 py-3 capitalize">{row.channel_name}</td>
                  <td className="whitespace-nowrap px-4 py-3">
                    <span
                      className={`inline-flex rounded-full border px-2 py-0.5 text-[11px] font-medium capitalize ${statusClasses(row.status)}`}
                    >
                      {row.status}
                    </span>
                  </td>
                  <td className="whitespace-nowrap px-4 py-3">{row.attempts}</td>
                  <td className="whitespace-nowrap px-4 py-3 text-slate-300">
                    <time dateTime={row.sent_at} title={row.sent_at}>
                      {formatLocalDateTime(row.sent_at)}
                    </time>
                  </td>
                  <td className="max-w-xs truncate px-4 py-3 text-rose-200/90">
                    {row.error_message ?? "—"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </section>
  );
}
