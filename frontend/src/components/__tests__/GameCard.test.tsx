import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { GameItem } from "../../types/api";
import { GameCard } from "../GameCard";

const AI_LABEL = "AI-assisted response — verify final specs and expiry on the official store page.";
const TEMPLATE_LABEL =
  "Summary generated from store data — verify final specs and expiry on the official store page.";

function makeGame(overrides: Partial<GameItem> = {}): GameItem {
  return {
    id: 1,
    title: "Orbit Drift (Steam) Giveaway",
    store: "steam",
    source: "gamerpower",
    source_id: "gp-1",
    source_attribution: "GamerPower (https://www.gamerpower.com)",
    claim_url: "https://www.gamerpower.com/open/orbit-drift",
    image_url: "https://cdn.example.com/orbit.png",
    worth: "$14.99",
    genres: ["Action"],
    platforms: ["PC", "Steam"],
    first_seen: "2026-12-20T10:00:00Z",
    updated_at: "2026-12-20T10:00:00Z",
    status: "active",
    offer_category: "full_game_store",
    offer_category_label: "Full game",
    needs_base_game: false,
    store_display: "Steam",
    platform_display: "PC",
    end_date_iso: "2026-12-26T23:59:00Z",
    end_date_display: "December 26, 2026 23:59 UTC",
    summary_display: "Fast orbital racing with solo time trials and clean controls.",
    summary_is_fallback: false,
    summary_label: AI_LABEL,
    summary_badge: "AI summary",
    is_gamerpower_attributed: true,
    source_label: "GamerPower",
    ...overrides,
  };
}

describe("GameCard", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-12-23T12:00:00Z"));
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("renders AI summary, safe claim button, referrerPolicy, and GamerPower attribution", () => {
    const game = makeGame();
    render(<GameCard game={game} gamerpowerUrl="https://www.gamerpower.com" />);

    expect(screen.getByText("Orbit Drift (Steam) Giveaway")).toBeInTheDocument();
    expect(screen.getByText("Steam")).toBeInTheDocument();
    expect(screen.getByText("PC")).toBeInTheDocument();
    expect(screen.getByText("$14.99")).toBeInTheDocument();
    expect(screen.getByText("AI summary")).toBeInTheDocument();
    expect(screen.getByText(AI_LABEL)).toBeInTheDocument();

    const img = screen.getByAltText("Orbit Drift (Steam) Giveaway");
    expect(img).toHaveAttribute("referrerpolicy", "no-referrer");
    expect(img).toHaveAttribute("loading", "lazy");
    expect(img).toHaveAttribute("decoding", "async");
    expect(screen.queryByRole("button", { name: "Read more" })).not.toBeInTheDocument();

    const claim = screen.getByRole("link", { name: /Claim Now/i });
    expect(claim).toHaveAttribute("href", "https://www.gamerpower.com/open/orbit-drift");
    expect(claim).toHaveAttribute("target", "_blank");
    expect(claim).toHaveAttribute("rel", "noopener noreferrer");

    const gpLink = screen.getByRole("link", { name: "GamerPower" });
    expect(gpLink).toHaveAttribute("href", "https://www.gamerpower.com");
    expect(gpLink).toHaveAttribute("rel", "noopener noreferrer");
  });

  it("falls back to placeholder on image load error", () => {
    const game = makeGame({ image_url: "https://cdn.example.com/broken.png" });
    render(<GameCard game={game} gamerpowerUrl="https://www.gamerpower.com" />);

    const img = screen.getByAltText("Orbit Drift (Steam) Giveaway");
    fireEvent.error(img);

    expect(screen.queryByAltText("Orbit Drift (Steam) Giveaway")).not.toBeInTheDocument();
    expect(screen.getByRole("img", { name: "Steam giveaway placeholder" })).toBeInTheDocument();
  });

  it("renders store-data fallback, DLC base-game badge, Xbox label, and omits redundant platform", () => {
    const game = makeGame({
      title: "Star Pack DLC",
      store_display: "Microsoft Store (Xbox)",
      platform_display: null,
      offer_category: "store_content",
      offer_category_label: "DLC (needs base game)",
      needs_base_game: true,
      summary_display:
        "Free DLC or in-game content on Microsoft Store (Xbox) (base game required).",
      summary_is_fallback: true,
      summary_label: TEMPLATE_LABEL,
      summary_badge: "Store data",
      is_gamerpower_attributed: false,
      source_label: "CheapShark",
      worth: null,
    });
    render(<GameCard game={game} gamerpowerUrl="https://www.gamerpower.com" />);

    expect(screen.getByText("Microsoft Store (Xbox)")).toBeInTheDocument();
    expect(screen.getByText("DLC (needs base game)")).toBeInTheDocument();
    expect(screen.getByText("Store data")).toBeInTheDocument();
    expect(screen.getByText(TEMPLATE_LABEL)).toBeInTheDocument();
    expect(screen.getByText("CheapShark")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "GamerPower" })).not.toBeInTheDocument();
    expect(screen.queryByText("PC")).not.toBeInTheDocument();
  });

  it("renders script tags as plain text and blocks non-https claim links", () => {
    const xssPayload = "<script>alert('xss')</script> Safe Game";
    const game = makeGame({
      title: xssPayload,
      summary_display: "<img src=x onerror=alert(1)> summary text",
      claim_url: "javascript:alert(1)",
    });
    const { container } = render(
      <GameCard game={game} gamerpowerUrl="https://www.gamerpower.com" />,
    );

    expect(screen.getByText(xssPayload)).toBeInTheDocument();
    expect(screen.getByText("<img src=x onerror=alert(1)> summary text")).toBeInTheDocument();
    expect(container.querySelector("script")).toBeNull();
    expect(screen.queryByRole("link", { name: /Claim Now/i })).not.toBeInTheDocument();
    expect(screen.getByText("Link unavailable")).toBeInTheDocument();
  });

  it("clamps long summaries to 4 lines with accessible Read more toggle keeping label visible", () => {
    const longSummary =
      "Explore sprawling floating islands, craft modular skyships from salvaged relics, and team up with friends for cooperative expeditions across changing weather patterns while uncovering ancient ruins and unlocking cosmetic ship liveries over dozens of hours.";
    const game = makeGame({ summary_display: longSummary });
    render(<GameCard game={game} gamerpowerUrl="https://www.gamerpower.com" />);

    const summaryEl = screen.getByText(longSummary);
    expect(summaryEl.className).toContain("line-clamp-4");
    expect(screen.getByText(AI_LABEL)).toBeInTheDocument();

    const toggle = screen.getByRole("button", { name: "Read more" });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(toggle);

    expect(summaryEl.className).not.toContain("line-clamp-4");
    expect(screen.getByRole("button", { name: "Show less" })).toHaveAttribute(
      "aria-expanded",
      "true",
    );
    expect(screen.getByText(AI_LABEL)).toBeInTheDocument();
  });

  it("invokes onAskAboutGame when Ask about this game is clicked", () => {
    const onAsk = vi.fn();
    const game = makeGame();
    render(
      <GameCard game={game} gamerpowerUrl="https://www.gamerpower.com" onAskAboutGame={onAsk} />,
    );

    fireEvent.click(screen.getByRole("button", { name: "Ask about this game" }));
    expect(onAsk).toHaveBeenCalledTimes(1);
    expect(onAsk).toHaveBeenCalledWith(game);
  });
});
