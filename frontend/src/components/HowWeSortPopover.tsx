import { useEffect, useId, useRef, useState } from "react";
import { Info, X } from "lucide-react";

const RANK_ORDER_ITEMS = [
  "Full games (direct store)",
  "Keys (third-party key giveaways)",
  "DLC / packs / in-game content",
  "Early access",
  "Playtests / betas",
  "Trials / free weekends",
];

/** Accessible popover explaining FreePlay's backend-configured default ranking order. */
export function HowWeSortPopover() {
  const [open, setOpen] = useState(false);
  const popoverId = useId();
  const containerRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) {
      return undefined;
    }
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setOpen(false);
      }
    };
    const handlePointerDown = (event: MouseEvent) => {
      if (containerRef.current && !containerRef.current.contains(event.target as Node)) {
        setOpen(false);
      }
    };
    document.addEventListener("keydown", handleKeyDown);
    document.addEventListener("mousedown", handlePointerDown);
    return () => {
      document.removeEventListener("keydown", handleKeyDown);
      document.removeEventListener("mousedown", handlePointerDown);
    };
  }, [open]);

  return (
    <div ref={containerRef} className="relative inline-block">
      <button
        type="button"
        onClick={() => setOpen((prev) => !prev)}
        aria-expanded={open}
        aria-controls={popoverId}
        className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-xs font-medium text-slate-300 transition-colors hover:border-slate-600 hover:text-white focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400"
      >
        <Info className="h-3.5 w-3.5 shrink-0 text-emerald-400" aria-hidden="true" />
        How we sort
      </button>

      {open && (
        <div
          id={popoverId}
          role="dialog"
          aria-label="How FreePlay sorts offers"
          className="absolute right-0 z-30 mt-2 w-72 rounded-xl border border-slate-700 bg-slate-900 p-4 text-left text-xs text-slate-300 shadow-xl sm:w-80"
        >
          <div className="mb-2 flex items-center justify-between gap-2">
            <h3 className="text-sm font-semibold text-white">Best match order</h3>
            <button
              type="button"
              onClick={() => setOpen(false)}
              aria-label="Close sort explanation"
              className="rounded-md p-1 text-slate-400 hover:bg-slate-800 hover:text-white focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400"
            >
              <X className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          </div>
          <p className="mb-2 text-slate-400">
            By default, offers are grouped by category in this priority order, with the newest
            listing first (by UTC listed time):
          </p>
          <ol className="list-decimal space-y-1 pl-4 text-slate-200">
            {RANK_ORDER_ITEMS.map((label) => (
              <li key={label}>{label}</li>
            ))}
          </ol>
          <p className="mt-3 text-[11px] leading-snug text-slate-400">
            Expired, stale, suspect, unconfirmed RSS, merged-duplicate, and non-game rows are
            filtered out automatically by the backend.
          </p>
        </div>
      )}
    </div>
  );
}
