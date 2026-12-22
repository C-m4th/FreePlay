import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { AlertCircle, Gamepad2, RefreshCw, Search, X } from "lucide-react";
import { fetchGameFacets, fetchGames, fetchPortalConfig } from "../lib/api";
import type {
  GameFacetsResponse,
  GameItem,
  PortalCategoryTab,
  PortalConfig,
  PortalStoreChip,
  SortOption,
} from "../types/api";
import { ChatWidget } from "../components/ChatWidget";
import { Footer } from "../components/Footer";
import { GameCard } from "../components/GameCard";
import { HowWeSortPopover } from "../components/HowWeSortPopover";

const PAGE_SIZE = 18;
const SEARCH_DEBOUNCE_MS = 300;
const SEARCH_MAX_LENGTH = 100;
const AUTO_REFRESH_INTERVAL_MS = 120_000;

const FALLBACK_CATEGORIES: PortalCategoryTab[] = [
  { id: "all", label: "All", categories: [] },
  { id: "full_games", label: "Full games", categories: ["full_game_store"] },
  { id: "keys", label: "Keys", categories: ["full_game_key"] },
  { id: "dlc", label: "DLC", categories: ["store_content"] },
  { id: "playtests", label: "Playtests/Betas", categories: ["playtest_beta"] },
  {
    id: "early_trials",
    label: "Early access/Trials",
    categories: ["early_access", "trial_temporary"],
  },
];

const FALLBACK_STORES: PortalStoreChip[] = [
  { slug: "steam", label: "Steam" },
  { slug: "epic", label: "Epic" },
  { slug: "gog", label: "GOG" },
  { slug: "itch", label: "itch.io" },
  { slug: "indiegala", label: "IndieGala" },
  { slug: "stove", label: "Stove" },
  { slug: "microsoft", label: "Microsoft Store" },
  { slug: "other", label: "Others" },
];

function formatLocalTimestamp(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) {
    return iso;
  }
  return new Intl.DateTimeFormat(undefined, {
    dateStyle: "medium",
    timeStyle: "short",
  }).format(date);
}

function CardSkeleton() {
  return (
    <div
      className="flex h-full animate-pulse flex-col overflow-hidden rounded-xl border border-slate-800 bg-slate-900/70"
      aria-hidden="true"
    >
      <div className="aspect-[16/9] w-full bg-slate-800" />
      <div className="space-y-3 p-4">
        <div className="h-3 w-24 rounded bg-slate-800" />
        <div className="h-5 w-4/5 rounded bg-slate-800" />
        <div className="h-4 w-36 rounded-full bg-slate-800" />
        <div className="h-20 w-full rounded-lg bg-slate-800/80" />
        <div className="flex justify-between pt-2">
          <div className="h-4 w-24 rounded bg-slate-800" />
          <div className="h-9 w-28 rounded-lg bg-slate-800" />
        </div>
      </div>
    </div>
  );
}

interface PageState {
  key: string;
  items: GameItem[];
  total: number;
  error: string | null;
}

export function HomePage() {
  const [config, setConfig] = useState<PortalConfig | null>(null);
  const [selectedTabId, setSelectedTabId] = useState("all");
  const [selectedStore, setSelectedStore] = useState<string | null>(null);
  const [sortOption, setSortOption] = useState<SortOption>("best");
  const [searchInput, setSearchInput] = useState("");
  const [activeQuery, setActiveQuery] = useState("");

  const [pageState, setPageState] = useState<PageState>({
    key: "",
    items: [],
    total: 0,
    error: null,
  });
  const [facets, setFacets] = useState<GameFacetsResponse | null>(null);
  const [loadingMore, setLoadingMore] = useState(false);
  const [reloadTick, setReloadTick] = useState(0);
  const [chatOpen, setChatOpen] = useState(false);
  const [scopedGame, setScopedGame] = useState<GameItem | null>(null);

  const requestCounterRef = useRef(0);
  const loadedCountRef = useRef(PAGE_SIZE);
  const isLoadingRef = useRef(true);

  const categories = config?.categories.length ? config.categories : FALLBACK_CATEGORIES;
  const stores = config?.stores.length ? config.stores : FALLBACK_STORES;
  const activeTab = categories.find((tab) => tab.id === selectedTabId) ?? categories[0];
  const categoryParam = activeTab.categories.length ? activeTab.categories.join(",") : null;
  const currentKey = `${selectedStore ?? ""}|${categoryParam ?? ""}|${sortOption}|${activeQuery}|${reloadTick}`;
  const loading = pageState.key !== currentKey;
  const games = loading ? [] : pageState.items;
  const total = loading ? 0 : pageState.total;
  const error = loading ? null : pageState.error;

  const allowedClaimUrls = useMemo(() => {
    const urls = new Set<string>();
    for (const item of pageState.items) {
      if (item.claim_url) {
        urls.add(item.claim_url);
      }
    }
    if (scopedGame?.claim_url) {
      urls.add(scopedGame.claim_url);
    }
    return urls;
  }, [pageState.items, scopedGame]);

  const handleAskAboutGame = (game: GameItem) => {
    setScopedGame(game);
    setChatOpen(true);
  };

  useEffect(() => {
    loadedCountRef.current = Math.min(50, Math.max(PAGE_SIZE, pageState.items.length));
    isLoadingRef.current = loading;
  }, [pageState.items.length, loading]);

  useEffect(() => {
    let active = true;
    let intervalId: number | null = null;
    let refreshController: AbortController | null = null;

    const clearRefreshTimer = () => {
      if (intervalId !== null) {
        window.clearInterval(intervalId);
        intervalId = null;
      }
    };

    const runSilentRefresh = () => {
      if (!active || document.hidden || isLoadingRef.current) {
        return;
      }
      refreshController?.abort();
      const controller = new AbortController();
      refreshController = controller;
      const reqId = ++requestCounterRef.current;
      const targetKey = currentKey;
      const refreshLimit = loadedCountRef.current;

      fetchPortalConfig(controller.signal)
        .then((data) => {
          if (active) {
            setConfig(data);
          }
        })
        .catch(() => {
          // Keep current config if background refresh fails temporarily.
        });

      Promise.all([
        fetchGames(
          {
            store: selectedStore,
            category: categoryParam,
            sort: sortOption,
            q: activeQuery || null,
            limit: refreshLimit,
            offset: 0,
          },
          controller.signal,
        ),
        fetchGameFacets(
          {
            store: selectedStore,
            category: categoryParam,
            q: activeQuery || null,
          },
          controller.signal,
        ).catch(() => null),
      ])
        .then(([page, facetData]) => {
          if (!active || reqId !== requestCounterRef.current) {
            return;
          }
          setPageState((prev) =>
            prev.key !== targetKey
              ? prev
              : {
                  key: targetKey,
                  items: page.items,
                  total: page.total,
                  error: null,
                },
          );
          if (facetData && facetData.categories && facetData.stores) {
            setFacets(facetData);
          }
        })
        .catch(() => {
          // Preserve currently rendered offers on transient background refresh failures.
        });
    };

    const syncVisibilityTimer = () => {
      clearRefreshTimer();
      if (!document.hidden) {
        intervalId = window.setInterval(runSilentRefresh, AUTO_REFRESH_INTERVAL_MS);
      }
    };

    syncVisibilityTimer();
    document.addEventListener("visibilitychange", syncVisibilityTimer);
    return () => {
      active = false;
      clearRefreshTimer();
      refreshController?.abort();
      document.removeEventListener("visibilitychange", syncVisibilityTimer);
    };
  }, [currentKey, selectedStore, categoryParam, sortOption, activeQuery]);

  useEffect(() => {
    const controller = new AbortController();
    fetchPortalConfig(controller.signal)
      .then((data) => setConfig(data))
      .catch((err: unknown) => {
        if (err instanceof DOMException && err.name === "AbortError") {
          return;
        }
        // Keep safe fallback tabs/stores/attribution URL if config fetch fails temporarily.
      });
    return () => controller.abort();
  }, [reloadTick]);

  useEffect(() => {
    const trimmed = searchInput.trim();
    if (trimmed === activeQuery) {
      return undefined;
    }
    const timeout = window.setTimeout(() => {
      setActiveQuery(trimmed);
    }, SEARCH_DEBOUNCE_MS);
    return () => window.clearTimeout(timeout);
  }, [searchInput, activeQuery]);

  useEffect(() => {
    const controller = new AbortController();
    const reqId = ++requestCounterRef.current;

    Promise.all([
      fetchGames(
        {
          store: selectedStore,
          category: categoryParam,
          sort: sortOption,
          q: activeQuery || null,
          limit: PAGE_SIZE,
          offset: 0,
        },
        controller.signal,
      ),
      fetchGameFacets(
        {
          store: selectedStore,
          category: categoryParam,
          q: activeQuery || null,
        },
        controller.signal,
      ).catch(() => null),
    ])
      .then(([page, facetData]) => {
        if (reqId !== requestCounterRef.current) {
          return;
        }
        setPageState({
          key: currentKey,
          items: page.items,
          total: page.total,
          error: null,
        });
        if (facetData && facetData.categories && facetData.stores) {
          setFacets(facetData);
        }
      })
      .catch((err: unknown) => {
        if (
          reqId !== requestCounterRef.current ||
          (err instanceof DOMException && err.name === "AbortError")
        ) {
          return;
        }
        setPageState({
          key: currentKey,
          items: [],
          total: 0,
          error:
            err instanceof Error
              ? err.message
              : "Could not load giveaways right now. Please try again.",
        });
      });

    return () => controller.abort();
  }, [currentKey, selectedStore, categoryParam, sortOption, activeQuery]);

  const handleLoadMore = async () => {
    if (loading || loadingMore || games.length >= total) {
      return;
    }
    const reqId = requestCounterRef.current;
    const requestedKey = currentKey;
    setLoadingMore(true);
    try {
      const page = await fetchGames({
        store: selectedStore,
        category: categoryParam,
        sort: sortOption,
        q: activeQuery || null,
        limit: PAGE_SIZE,
        offset: games.length,
      });
      if (reqId !== requestCounterRef.current) {
        return;
      }
      setPageState((prev) => {
        if (prev.key !== requestedKey) {
          return prev;
        }
        const seenIds = new Set(prev.items.map((item) => item.id));
        const fresh = page.items.filter((item) => !seenIds.has(item.id));
        return {
          key: requestedKey,
          items: [...prev.items, ...fresh],
          total: page.total,
          error: null,
        };
      });
    } catch (err: unknown) {
      if (reqId !== requestCounterRef.current) {
        return;
      }
      setPageState((prev) =>
        prev.key !== requestedKey
          ? prev
          : {
              ...prev,
              error:
                err instanceof Error
                  ? err.message
                  : "Could not load more giveaways. Please try again.",
            },
      );
    } finally {
      if (reqId === requestCounterRef.current) {
        setLoadingMore(false);
      }
    }
  };

  const handleSearchSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setActiveQuery(searchInput.trim());
  };

  const handleResetFilters = () => {
    setSelectedTabId("all");
    setSelectedStore(null);
    setSortOption("best");
    setSearchInput("");
    setActiveQuery("");
  };

  const hasActiveFilters =
    selectedTabId !== "all" || selectedStore !== null || activeQuery.length > 0;
  const hasMore = games.length < total;
  const gamerpowerUrl = config?.gamerpower_url ?? "https://www.gamerpower.com";
  const activeStoreChip = stores.find((chip) => chip.slug === selectedStore) ?? null;

  const altCategorySuggestions =
    facets && selectedTabId !== "all"
      ? categories.filter(
          (tab) =>
            tab.id !== "all" && tab.id !== activeTab.id && (facets.categories?.[tab.id] ?? 0) > 0,
        )
      : [];
  const altStoreSuggestions =
    facets && selectedStore !== null && altCategorySuggestions.length === 0
      ? stores.filter(
          (chip) => chip.slug !== selectedStore && (facets.stores?.[chip.slug] ?? 0) > 0,
        )
      : [];

  return (
    <div className="flex min-h-screen flex-col bg-slate-950 text-slate-100">
      <header className="border-b border-slate-800 bg-slate-950/95 backdrop-blur-sm">
        <div className="mx-auto flex max-w-7xl flex-col gap-3 px-4 py-4 sm:flex-row sm:items-center sm:justify-between sm:px-6 lg:px-8">
          <div className="flex items-center gap-3">
            <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-emerald-500 text-slate-950 shadow-sm">
              <Gamepad2 className="h-6 w-6" aria-hidden="true" />
            </div>
            <div>
              <h1 className="text-xl font-bold tracking-tight text-white">
                {config?.app_name ?? "FreePlay"}
              </h1>
              <p className="text-xs text-slate-400">
                Verified free PC game giveaways from official APIs
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-3 text-xs">
            <div className="rounded-lg border border-slate-800 bg-slate-900 px-3 py-1.5 text-slate-400">
              <span>Last checked: </span>
              {config?.last_checked_at ? (
                <time
                  dateTime={config.last_checked_at}
                  title={config.last_checked_display ?? config.last_checked_at}
                  tabIndex={0}
                  className="font-medium text-slate-200 underline decoration-dotted decoration-slate-600 underline-offset-2 focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400 rounded-sm"
                >
                  {formatLocalTimestamp(config.last_checked_at)}
                </time>
              ) : (
                <span className="font-medium text-slate-300">Not checked yet</span>
              )}
            </div>
          </div>
        </div>

        {config?.demo_mode && (
          <div
            role="status"
            className="border-t border-amber-500/30 bg-amber-500/15 px-4 py-2 text-center text-xs font-semibold text-amber-200 sm:px-6 lg:px-8"
          >
            Demo data — not real offers
          </div>
        )}
      </header>

      <main className="mx-auto w-full max-w-7xl flex-1 px-4 py-6 sm:px-6 lg:px-8">
        <section aria-label="Filter and sort giveaways" className="space-y-4">
          <div
            role="tablist"
            aria-label="Offer categories"
            className="flex flex-wrap gap-2 border-b border-slate-800 pb-3"
          >
            {categories.map((tab) => {
              const active = tab.id === activeTab.id;
              const count = facets?.categories?.[tab.id];
              return (
                <button
                  key={tab.id}
                  type="button"
                  role="tab"
                  aria-selected={active}
                  onClick={() => setSelectedTabId(tab.id)}
                  className={`rounded-lg px-3.5 py-2 text-sm font-medium transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400 ${
                    active
                      ? "bg-emerald-500 text-slate-950"
                      : "bg-slate-900 text-slate-300 hover:bg-slate-800 hover:text-white"
                  }`}
                >
                  {typeof count === "number" ? `${tab.label} (${count})` : tab.label}
                </button>
              );
            })}
          </div>

          <div className="flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
            <form
              onSubmit={handleSearchSubmit}
              className="relative w-full lg:max-w-md"
              role="search"
              aria-label="Search giveaways"
            >
              <label htmlFor="portal-search" className="sr-only">
                Search free PC game giveaways
              </label>
              <Search
                className="pointer-events-none absolute top-1/2 left-3 h-4 w-4 -translate-y-1/2 text-slate-400"
                aria-hidden="true"
              />
              <input
                id="portal-search"
                type="search"
                value={searchInput}
                maxLength={SEARCH_MAX_LENGTH}
                onChange={(event) => setSearchInput(event.target.value)}
                placeholder="Search title, store, or genre…"
                className="w-full rounded-lg border border-slate-700 bg-slate-900 py-2 pr-9 pl-9 text-sm text-white placeholder:text-slate-500 focus:border-emerald-500 focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400/60"
              />
              {searchInput && (
                <button
                  type="button"
                  onClick={() => {
                    setSearchInput("");
                    setActiveQuery("");
                  }}
                  aria-label="Clear search"
                  className="absolute top-1/2 right-2.5 -translate-y-1/2 rounded p-0.5 text-slate-400 hover:text-white focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400"
                >
                  <X className="h-4 w-4" aria-hidden="true" />
                </button>
              )}
            </form>

            <div className="flex flex-wrap items-center gap-2">
              <label htmlFor="portal-sort" className="text-xs font-medium text-slate-400">
                Sort
              </label>
              <select
                id="portal-sort"
                value={sortOption}
                onChange={(event) => setSortOption(event.target.value as SortOption)}
                className="rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-xs font-medium text-slate-200 focus:border-emerald-500 focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400"
              >
                <option value="best">Best match</option>
                <option value="newest">Newest</option>
                <option value="ending">Ending soon</option>
              </select>
              <HowWeSortPopover />
            </div>
          </div>

          <div
            role="group"
            aria-label="Filter by storefront"
            className="flex flex-wrap items-center gap-2"
          >
            <button
              type="button"
              aria-pressed={selectedStore === null}
              onClick={() => setSelectedStore(null)}
              className={`rounded-full border px-3 py-1 text-xs font-medium transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400 ${
                selectedStore === null
                  ? "border-emerald-500 bg-emerald-500/15 text-emerald-300"
                  : "border-slate-700 bg-slate-900 text-slate-300 hover:border-slate-500 hover:text-white"
              }`}
            >
              {typeof facets?.stores?.all === "number"
                ? `All stores (${facets.stores.all})`
                : "All stores"}
            </button>
            {stores.map((chip) => {
              const active = selectedStore === chip.slug;
              const count = facets?.stores?.[chip.slug];
              return (
                <button
                  key={chip.slug}
                  type="button"
                  aria-pressed={active}
                  onClick={() => setSelectedStore(active ? null : chip.slug)}
                  className={`rounded-full border px-3 py-1 text-xs font-medium transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400 ${
                    active
                      ? "border-emerald-500 bg-emerald-500/15 text-emerald-300"
                      : "border-slate-700 bg-slate-900 text-slate-300 hover:border-slate-500 hover:text-white"
                  }`}
                >
                  {typeof count === "number" ? `${chip.label} (${count})` : chip.label}
                </button>
              );
            })}
          </div>
        </section>

        <div className="mt-6 flex flex-wrap items-center justify-between gap-2 text-xs text-slate-400">
          <p aria-live="polite">
            {loading
              ? "Loading active offers…"
              : `Showing ${games.length} of ${total} active ${total === 1 ? "offer" : "offers"}`}
          </p>
          {hasActiveFilters && (
            <button
              type="button"
              onClick={handleResetFilters}
              className="font-medium text-emerald-400 hover:text-emerald-300 focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400 rounded-sm"
            >
              Reset filters
            </button>
          )}
        </div>

        {error && (
          <div
            role="alert"
            className="mt-6 flex flex-col items-start justify-between gap-3 rounded-xl border border-rose-500/40 bg-rose-500/10 p-4 text-sm text-rose-200 sm:flex-row sm:items-center"
          >
            <div className="flex items-start gap-2.5">
              <AlertCircle className="mt-0.5 h-5 w-5 shrink-0 text-rose-400" aria-hidden="true" />
              <p>{error}</p>
            </div>
            <button
              type="button"
              onClick={() => setReloadTick((tick) => tick + 1)}
              className="inline-flex shrink-0 items-center gap-1.5 rounded-lg border border-rose-400/50 bg-rose-500/20 px-3 py-1.5 text-xs font-semibold text-rose-100 hover:bg-rose-500/30 focus:outline-none focus-visible:ring-2 focus-visible:ring-rose-300"
            >
              <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
              Retry
            </button>
          </div>
        )}

        {loading ? (
          <div className="mt-6 grid grid-cols-1 gap-5 md:grid-cols-2 lg:grid-cols-3">
            {Array.from({ length: 6 }, (_, index) => (
              <CardSkeleton key={index} />
            ))}
          </div>
        ) : games.length === 0 && !error ? (
          <div className="mt-10 rounded-xl border border-slate-800 bg-slate-900/60 px-6 py-12 text-center">
            <Gamepad2 className="mx-auto mb-3 h-10 w-10 text-slate-600" aria-hidden="true" />
            <h2 className="text-base font-semibold text-white">
              {activeStoreChip && activeTab.id !== "all"
                ? `${activeStoreChip.label} has no ${activeTab.label.toLowerCase()} right now.`
                : activeStoreChip
                  ? `${activeStoreChip.label} has no active giveaways right now.`
                  : "No matching giveaways found"}
            </h2>
            {altCategorySuggestions.length > 0 && activeStoreChip ? (
              <div className="mt-3 space-y-3">
                <p className="text-sm text-slate-400">
                  {activeStoreChip.label} has{" "}
                  {altCategorySuggestions
                    .map((tab) => `${facets?.categories[tab.id] ?? 0} in ${tab.label}`)
                    .join(", ")}
                  .
                </p>
                <div className="flex flex-wrap justify-center gap-2">
                  {altCategorySuggestions.map((tab) => (
                    <button
                      key={tab.id}
                      type="button"
                      onClick={() => setSelectedTabId(tab.id)}
                      className="rounded-lg border border-emerald-500/40 bg-emerald-500/15 px-3.5 py-1.5 text-xs font-semibold text-emerald-300 hover:bg-emerald-500/25 focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400"
                    >
                      View {tab.label} ({facets?.categories[tab.id] ?? 0})
                    </button>
                  ))}
                </div>
              </div>
            ) : altStoreSuggestions.length > 0 ? (
              <div className="mt-3 space-y-3">
                <p className="text-sm text-slate-400">
                  Available in other stores:{" "}
                  {altStoreSuggestions
                    .map((chip) => `${facets?.stores[chip.slug] ?? 0} on ${chip.label}`)
                    .join(", ")}
                  .
                </p>
                <div className="flex flex-wrap justify-center gap-2">
                  {altStoreSuggestions.map((chip) => (
                    <button
                      key={chip.slug}
                      type="button"
                      onClick={() => setSelectedStore(chip.slug)}
                      className="rounded-lg border border-emerald-500/40 bg-emerald-500/15 px-3.5 py-1.5 text-xs font-semibold text-emerald-300 hover:bg-emerald-500/25 focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400"
                    >
                      View {chip.label} ({facets?.stores[chip.slug] ?? 0})
                    </button>
                  ))}
                </div>
              </div>
            ) : (
              <p className="mt-1 text-sm text-slate-400">
                {hasActiveFilters
                  ? "Try clearing your search or choosing a different category or storefront."
                  : "There are no active free PC game giveaways listed right now. Please check back later."}
              </p>
            )}
            {hasActiveFilters && (
              <button
                type="button"
                onClick={handleResetFilters}
                className="mt-4 rounded-lg bg-emerald-500 px-4 py-2 text-sm font-semibold text-slate-950 hover:bg-emerald-400 focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-300"
              >
                Show all offers
              </button>
            )}
          </div>
        ) : (
          <>
            <div className="mt-6 grid grid-cols-1 gap-5 md:grid-cols-2 lg:grid-cols-3">
              {games.map((game) => (
                <GameCard
                  key={game.id}
                  game={game}
                  gamerpowerUrl={gamerpowerUrl}
                  onAskAboutGame={handleAskAboutGame}
                />
              ))}
            </div>

            {hasMore && (
              <div className="mt-8 flex justify-center">
                <button
                  type="button"
                  onClick={handleLoadMore}
                  disabled={loadingMore}
                  className="inline-flex items-center gap-2 rounded-lg border border-slate-700 bg-slate-900 px-6 py-2.5 text-sm font-semibold text-white transition-colors hover:border-emerald-500/60 hover:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-60 focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400"
                >
                  {loadingMore ? "Loading more…" : `Load more (${total - games.length} remaining)`}
                </button>
              </div>
            )}
          </>
        )}
      </main>

      <Footer config={config} />

      <ChatWidget
        open={chatOpen}
        onOpenChange={setChatOpen}
        scopedGame={scopedGame}
        onClearScopedGame={() => setScopedGame(null)}
        sampleGameTitle={games[0]?.title ?? null}
        allowedClaimUrls={allowedClaimUrls}
      />
    </div>
  );
}
