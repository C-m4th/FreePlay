import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { GameItem, PortalConfig } from "../../types/api";
import { HomePage } from "../HomePage";

const AI_LABEL = "AI-assisted response — verify final specs and expiry on the official store page.";

function buildConfig(overrides: Partial<PortalConfig> = {}): PortalConfig {
  return {
    app_name: "FreePlay",
    demo_mode: false,
    ai_configured: true,
    gamerpower_url: "https://www.gamerpower.com",
    telegram_channel_url: "https://t.me/FreePlayAlerts",
    discord_invite_url: null,
    last_checked_at: "2026-12-23T11:30:00Z",
    last_checked_display: "December 23, 2026 11:30 UTC",
    categories: [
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
    ],
    stores: [
      { slug: "steam", label: "Steam" },
      { slug: "epic", label: "Epic" },
      { slug: "gog", label: "GOG" },
      { slug: "itch", label: "itch.io" },
      { slug: "indiegala", label: "IndieGala" },
      { slug: "stove", label: "Stove" },
      { slug: "microsoft", label: "Microsoft Store" },
      { slug: "other", label: "Others" },
    ],
    ...overrides,
  };
}

function buildGame(id: number, overrides: Partial<GameItem> = {}): GameItem {
  return {
    id,
    title: `Demo Title ${id}`,
    store: "steam",
    source: "gamerpower",
    source_id: `gp-${id}`,
    source_attribution: "GamerPower (https://www.gamerpower.com)",
    claim_url: `https://www.gamerpower.com/open/demo-${id}`,
    image_url: null,
    worth: "$9.99",
    genres: ["Action"],
    platforms: ["PC", "Steam"],
    first_seen: "2026-12-22T10:00:00Z",
    updated_at: "2026-12-22T10:00:00Z",
    status: "active",
    offer_category: "full_game_store",
    offer_category_label: "Full game",
    needs_base_game: false,
    store_display: "Steam",
    platform_display: "PC",
    end_date_iso: "2026-12-28T23:59:00Z",
    end_date_display: "December 28, 2026 23:59 UTC",
    summary_display: `Summary for demo game ${id}.`,
    summary_is_fallback: false,
    summary_label: AI_LABEL,
    summary_badge: "AI summary",
    is_gamerpower_attributed: true,
    source_label: "GamerPower",
    ...overrides,
  };
}

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("HomePage", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it("loads config and best-match games, shows demo banner, last checked, and hides unset Discord link", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.startsWith("/api/portal/config")) {
        return jsonResponse(buildConfig({ demo_mode: true, discord_invite_url: null }));
      }
      if (url.startsWith("/api/games/facets")) {
        return jsonResponse({
          total: 2,
          categories: { all: 2, full_games: 2, keys: 0, dlc: 0, playtests: 0, early_trials: 0 },
          stores: {
            all: 2,
            steam: 2,
            epic: 0,
            gog: 0,
            itch: 0,
            indiegala: 0,
            stove: 0,
            microsoft: 0,
            other: 0,
          },
        });
      }
      if (url.startsWith("/api/games")) {
        return jsonResponse({
          items: [buildGame(1), buildGame(2)],
          total: 2,
        });
      }
      throw new Error(`Unexpected URL: ${url}`);
    });
    vi.stubGlobal("fetch", fetchMock);

    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    expect(await screen.findByText("Demo data — not real offers")).toBeInTheDocument();
    expect(await screen.findByText("Demo Title 1")).toBeInTheDocument();
    expect(screen.getByText("Showing 2 of 2 active offers")).toBeInTheDocument();
    expect(screen.getByTitle("December 23, 2026 11:30 UTC")).toBeInTheDocument();

    const gamesCalls = fetchMock.mock.calls.filter(([u]) => String(u).startsWith("/api/games"));
    expect(String(gamesCalls[0][0])).toContain("sort=best");

    // Header hides Admin button; footer carries a subtle Admin link.
    const header = screen.getByRole("banner");
    expect(within(header).queryByRole("link", { name: /Admin/i })).not.toBeInTheDocument();

    // Footer shows GamerPower, Telegram, subtle Admin link; hides unset Discord link.
    const footer = screen.getByRole("contentinfo");
    expect(within(footer).getByRole("link", { name: /GamerPower/i })).toHaveAttribute(
      "href",
      "https://www.gamerpower.com",
    );
    expect(within(footer).getByRole("link", { name: /Telegram Alerts/i })).toHaveAttribute(
      "href",
      "https://t.me/FreePlayAlerts",
    );
    expect(within(footer).getByRole("link", { name: "Admin" })).toHaveAttribute("href", "/admin");
    expect(within(footer).queryByRole("link", { name: /Discord Server/i })).not.toBeInTheDocument();
  });

  it("filters by category tab, store chips (microsoft & other), search, sort, and loads more pages", async () => {
    const user = userEvent.setup();
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.startsWith("/api/portal/config")) {
        return jsonResponse(buildConfig({ discord_invite_url: "https://discord.gg/FreePlayDemo" }));
      }
      if (url.includes("offset=1")) {
        return jsonResponse({ items: [buildGame(2)], total: 2 });
      }
      return jsonResponse({ items: [buildGame(1)], total: 2 });
    });
    vi.stubGlobal("fetch", fetchMock);

    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    expect(await screen.findByText("Demo Title 1")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Discord Server/i })).toHaveAttribute(
      "href",
      "https://discord.gg/FreePlayDemo",
    );

    // Load more pagination appends item 2 without duplicating item 1.
    await user.click(screen.getByRole("button", { name: /Load more/i }));
    expect(await screen.findByText("Demo Title 2")).toBeInTheDocument();
    expect(screen.getByText("Showing 2 of 2 active offers")).toBeInTheDocument();

    const lastGamesUrl = () => {
      const matches = fetchMock.mock.calls
        .map(([u]) => String(u))
        .filter((u) => u.startsWith("/api/games?"));
      return matches[matches.length - 1] ?? "";
    };

    // Category combo tab sends comma-separated categories.
    await user.click(screen.getByRole("tab", { name: "Early access/Trials" }));
    await waitFor(() => {
      expect(lastGamesUrl()).toContain("category=early_access%2Ctrial_temporary");
    });

    // Store chip 'Microsoft Store' and 'Others'
    await user.click(screen.getByRole("button", { name: "Microsoft Store" }));
    await waitFor(() => {
      expect(lastGamesUrl()).toContain("store=microsoft");
    });

    await user.click(screen.getByRole("button", { name: "Others" }));
    await waitFor(() => {
      expect(lastGamesUrl()).toContain("store=other");
    });

    // Sort selector
    await user.selectOptions(screen.getByLabelText("Sort"), "ending");
    await waitFor(() => {
      expect(lastGamesUrl()).toContain("sort=ending");
    });

    // Search form submit
    const searchInput = screen.getByPlaceholderText(/Search title, store, or genre/i);
    await user.type(searchInput, "orbit");
    fireEvent.submit(searchInput.closest("form")!);
    await waitFor(() => {
      expect(lastGamesUrl()).toContain("q=orbit");
    });
  });

  it("opens and closes 'How we sort' popover with Escape", async () => {
    const user = userEvent.setup();
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        if (String(input).startsWith("/api/portal/config")) {
          return jsonResponse(buildConfig());
        }
        if (String(input).startsWith("/api/games/facets")) {
          return jsonResponse({
            total: 0,
            categories: { all: 0, full_games: 0, keys: 0, dlc: 0, playtests: 0, early_trials: 0 },
            stores: {
              all: 0,
              steam: 0,
              epic: 0,
              gog: 0,
              itch: 0,
              indiegala: 0,
              stove: 0,
              microsoft: 0,
              other: 0,
            },
          });
        }
        return jsonResponse({ items: [], total: 0 });
      }),
    );

    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    await screen.findByText("No matching giveaways found");
    const trigger = screen.getByRole("button", { name: "How we sort" });
    await user.click(trigger);
    expect(screen.getByRole("dialog", { name: "How FreePlay sorts offers" })).toBeInTheDocument();
    expect(screen.getByText(/Full games \(direct store\)/i)).toBeInTheDocument();

    await user.keyboard("{Escape}");
    expect(
      screen.queryByRole("dialog", { name: "How FreePlay sorts offers" }),
    ).not.toBeInTheDocument();
  });

  it("shows facet counts on tabs/chips and guided empty-state buttons apply filters", async () => {
    const user = userEvent.setup();
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.startsWith("/api/portal/config")) {
          return jsonResponse(buildConfig());
        }
        if (url.startsWith("/api/games/facets")) {
          return jsonResponse({
            total: 0,
            categories: {
              all: 5,
              full_games: 0,
              keys: 2,
              dlc: 1,
              playtests: 2,
              early_trials: 0,
            },
            stores: {
              all: 10,
              steam: 5,
              epic: 3,
              gog: 0,
              itch: 2,
              indiegala: 0,
              stove: 0,
              microsoft: 0,
              other: 0,
            },
          });
        }
        if (url.includes("category=full_game_key")) {
          return jsonResponse({ items: [buildGame(77, { title: "Steam Key Hero" })], total: 1 });
        }
        return jsonResponse({ items: [], total: 0 });
      }),
    );

    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    expect(await screen.findByRole("tab", { name: "Keys (2)" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Steam (5)" })).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Steam (5)" }));
    await user.click(screen.getByRole("tab", { name: "Full games (0)" }));

    expect(await screen.findByText("Steam has no full games right now.")).toBeInTheDocument();
    const keysBtn = screen.getByRole("button", { name: "View Keys (2)" });
    await user.click(keysBtn);
    expect(await screen.findByText("Steam Key Hero")).toBeInTheDocument();
  });

  it("shows error banner with Retry button when API fails and recovers on retry", async () => {
    const user = userEvent.setup();
    let shouldFail = true;
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        if (String(input).startsWith("/api/portal/config")) {
          return jsonResponse(buildConfig());
        }
        if (String(input).startsWith("/api/games/facets")) {
          return jsonResponse({
            total: 0,
            categories: { all: 0, full_games: 0, keys: 0, dlc: 0, playtests: 0, early_trials: 0 },
            stores: {
              all: 0,
              steam: 0,
              epic: 0,
              gog: 0,
              itch: 0,
              indiegala: 0,
              stove: 0,
              microsoft: 0,
              other: 0,
            },
          });
        }
        if (shouldFail) {
          return jsonResponse({ detail: "Temporary outage" }, 500);
        }
        return jsonResponse({ items: [buildGame(99)], total: 1 });
      }),
    );

    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    expect(await screen.findByRole("alert")).toHaveTextContent("Temporary outage");
    shouldFail = false;
    await user.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("Demo Title 99")).toBeInTheDocument();
  });

  it("refreshes every 120s only while visible without resetting active filters or search", async () => {
    vi.useFakeTimers();
    let hidden = false;
    Object.defineProperty(document, "hidden", {
      configurable: true,
      get: () => hidden,
    });

    let pollCount = 0;
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.startsWith("/api/portal/config")) {
        const hour = pollCount === 0 ? "11:30" : pollCount === 1 ? "11:32" : "11:34";
        return jsonResponse(
          buildConfig({
            last_checked_at: `2026-12-23T${hour}:00Z`,
            last_checked_display: `December 23, 2026 ${hour} UTC`,
          }),
        );
      }
      if (url.startsWith("/api/games/facets")) {
        return jsonResponse({
          total: 1,
          categories: { all: 1, full_games: 1, keys: 0, dlc: 0, playtests: 0, early_trials: 0 },
          stores: {
            all: 1,
            steam: 1,
            epic: 0,
            gog: 0,
            itch: 0,
            indiegala: 0,
            stove: 0,
            microsoft: 0,
            other: 0,
          },
        });
      }
      if (url.startsWith("/api/games")) {
        return jsonResponse({
          items: [
            buildGame(1, { title: pollCount === 0 ? "Orbit One" : `Orbit Refresh ${pollCount}` }),
          ],
          total: 1,
        });
      }
      throw new Error(`Unexpected URL: ${url}`);
    });
    vi.stubGlobal("fetch", fetchMock);

    try {
      render(
        <MemoryRouter>
          <HomePage />
        </MemoryRouter>,
      );

      await act(async () => {
        await vi.advanceTimersByTimeAsync(0);
      });
      expect(screen.getByText("Orbit One")).toBeInTheDocument();
      expect(screen.getByTitle("December 23, 2026 11:30 UTC")).toBeInTheDocument();

      // Apply a store filter and search query before background refreshes run.
      fireEvent.click(screen.getByRole("button", { name: "Steam (1)" }));
      const searchInput = screen.getByPlaceholderText(/Search title, store, or genre/i);
      fireEvent.change(searchInput, { target: { value: "orbit" } });
      fireEvent.submit(searchInput.closest("form")!);
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0);
      });

      const baselineCalls = fetchMock.mock.calls.length;

      // (a) Advance 120s while visible -> refreshes config, games, and facets without resetting state.
      pollCount = 1;
      await act(async () => {
        await vi.advanceTimersByTimeAsync(120_000);
      });
      expect(fetchMock.mock.calls.length).toBe(baselineCalls + 3);
      expect(screen.getByText("Orbit Refresh 1")).toBeInTheDocument();
      expect(screen.getByTitle("December 23, 2026 11:32 UTC")).toBeInTheDocument();
      expect(searchInput).toHaveValue("orbit");
      expect(screen.getByRole("button", { name: "Steam (1)" })).toHaveAttribute(
        "aria-pressed",
        "true",
      );

      const lastGamesCall = fetchMock.mock.calls
        .map(([u]) => String(u))
        .filter((u) => u.startsWith("/api/games?"))
        .pop();
      expect(lastGamesCall).toContain("store=steam");
      expect(lastGamesCall).toContain("q=orbit");

      // (b) Hide tab -> advancing 240s makes 0 refresh calls.
      const callsBeforeHidden = fetchMock.mock.calls.length;
      hidden = true;
      fireEvent(document, new Event("visibilitychange"));
      pollCount = 2;
      await act(async () => {
        await vi.advanceTimersByTimeAsync(240_000);
      });
      expect(fetchMock.mock.calls.length).toBe(callsBeforeHidden);

      // (c) Return visible -> resumes 120s refresh schedule.
      hidden = false;
      fireEvent(document, new Event("visibilitychange"));
      await act(async () => {
        await vi.advanceTimersByTimeAsync(120_000);
      });
      expect(fetchMock.mock.calls.length).toBe(callsBeforeHidden + 3);
      expect(screen.getByText("Orbit Refresh 2")).toBeInTheDocument();
      expect(screen.getByTitle("December 23, 2026 11:34 UTC")).toBeInTheDocument();
    } finally {
      delete (document as { hidden?: boolean }).hidden;
    }
  });
});
