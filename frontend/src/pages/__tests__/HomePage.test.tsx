import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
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
    vi.unstubAllGlobals();
  });

  it("loads config and best-match games, shows demo banner, last checked, and hides unset Discord link", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.startsWith("/api/portal/config")) {
        return jsonResponse(buildConfig({ demo_mode: true, discord_invite_url: null }));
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

    // Category combo tab sends comma-separated categories.
    await user.click(screen.getByRole("tab", { name: "Early access/Trials" }));
    await waitFor(() => {
      const last = String(fetchMock.mock.calls[fetchMock.mock.calls.length - 1][0]);
      expect(last).toContain("category=early_access%2Ctrial_temporary");
    });

    // Store chip 'Microsoft Store' and 'Others'
    await user.click(screen.getByRole("button", { name: "Microsoft Store" }));
    await waitFor(() => {
      const last = String(fetchMock.mock.calls[fetchMock.mock.calls.length - 1][0]);
      expect(last).toContain("store=microsoft");
    });

    await user.click(screen.getByRole("button", { name: "Others" }));
    await waitFor(() => {
      const last = String(fetchMock.mock.calls[fetchMock.mock.calls.length - 1][0]);
      expect(last).toContain("store=other");
    });

    // Sort selector
    await user.selectOptions(screen.getByLabelText("Sort"), "ending");
    await waitFor(() => {
      const last = String(fetchMock.mock.calls[fetchMock.mock.calls.length - 1][0]);
      expect(last).toContain("sort=ending");
    });

    // Search form submit
    const searchInput = screen.getByPlaceholderText(/Search title, store, or genre/i);
    await user.type(searchInput, "orbit");
    fireEvent.submit(searchInput.closest("form")!);
    await waitFor(() => {
      const last = String(fetchMock.mock.calls[fetchMock.mock.calls.length - 1][0]);
      expect(last).toContain("q=orbit");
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

  it("shows error banner with Retry button when API fails and recovers on retry", async () => {
    const user = userEvent.setup();
    let shouldFail = true;
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        if (String(input).startsWith("/api/portal/config")) {
          return jsonResponse(buildConfig());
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
});
