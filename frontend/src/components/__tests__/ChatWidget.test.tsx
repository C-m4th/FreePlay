import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { GameItem } from "../../types/api";
import { ChatWidget } from "../ChatWidget";

const AI_LABEL = "AI-assisted response — verify final specs and expiry on the official store page.";
const TEMPLATE_LABEL =
  "Summary generated from store data — verify final specs and expiry on the official store page.";
const REFUSAL_LABEL =
  "FreePlay assistant — ask about listed free PC game giveaways or check the official store page.";

function buildGame(overrides: Partial<GameItem> = {}): GameItem {
  return {
    id: 42,
    title: "Orbit Drift (Steam) Giveaway",
    store: "steam",
    source: "gamerpower",
    source_id: "gp-42",
    source_attribution: "GamerPower (https://www.gamerpower.com)",
    claim_url: "https://www.gamerpower.com/open/orbit-drift",
    image_url: null,
    worth: "$14.99",
    genres: ["Action"],
    platforms: ["PC"],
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
    summary_display: "Fast space racer.",
    summary_is_fallback: false,
    summary_label: AI_LABEL,
    summary_badge: "AI summary",
    is_gamerpower_attributed: true,
    source_label: "GamerPower",
    ...overrides,
  };
}

function Harness({
  initialOpen = false,
  initialGame = null,
  sampleGameTitle = "Orbit Drift (Steam) Giveaway",
  allowedUrls = new Set(["https://www.gamerpower.com/open/orbit-drift"]),
}: {
  initialOpen?: boolean;
  initialGame?: GameItem | null;
  sampleGameTitle?: string | null;
  allowedUrls?: ReadonlySet<string>;
}) {
  const [open, setOpen] = useState(initialOpen);
  const [scopedGame, setScopedGame] = useState<GameItem | null>(initialGame);
  return (
    <ChatWidget
      open={open}
      onOpenChange={setOpen}
      scopedGame={scopedGame}
      onClearScopedGame={() => setScopedGame(null)}
      sampleGameTitle={sampleGameTitle}
      allowedClaimUrls={allowedUrls}
    />
  );
}

function jsonResponse(body: unknown, status = 200, headers: Record<string, string> = {}): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json", ...headers },
  });
}

describe("ChatWidget", () => {
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it("opens, shows helper line, non-error specs note, starter prompts, and returns focus on Escape and close", async () => {
    const user = userEvent.setup();
    render(<Harness initialGame={buildGame()} />);

    const trigger = screen.getByRole("button", { name: "Ask FreePlay" });
    await user.click(trigger);

    expect(screen.getByRole("dialog", { name: "Ask FreePlay" })).toBeInTheDocument();
    expect(
      screen.getByText(
        "I answer from the listed store data (price, store, end date, category, description).",
      ),
    ).toBeInTheDocument();
    expect(screen.getByText(/do not include technical system requirements/i)).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.getByText("Which full games end soonest?")).toBeInTheDocument();
    expect(
      screen.getByText("Does Orbit Drift (Steam) Giveaway need a base game?"),
    ).toBeInTheDocument();
    expect(screen.getByText(/Asking about:/i)).toHaveTextContent("Orbit Drift (Steam) Giveaway");

    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog", { name: "Ask FreePlay" })).not.toBeInTheDocument();
    expect(trigger).toHaveFocus();

    await user.click(trigger);
    await user.click(screen.getByRole("button", { name: "Close chat" }));
    expect(screen.queryByRole("dialog", { name: "Ask FreePlay" })).not.toBeInTheDocument();
    expect(trigger).toHaveFocus();
  });

  it("clears scoped game chip and sends catalog-wide starter prompt without game_id", async () => {
    const user = userEvent.setup();
    const fetchMock = vi.fn<typeof fetch>(async () =>
      jsonResponse({
        answer: `Ending soonest: Orbit Drift.\n\n${TEMPLATE_LABEL}`,
        status: "answered",
        game_ids: [42],
        is_fallback: true,
        disclaimer: TEMPLATE_LABEL,
      }),
    );
    vi.stubGlobal("fetch", fetchMock);

    render(<Harness initialOpen initialGame={buildGame()} />);
    await user.click(screen.getByRole("button", { name: "Clear selected game" }));
    expect(screen.queryByText(/Asking about:/i)).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Which full games end soonest?" }));
    expect(await screen.findByText("Store data")).toBeInTheDocument();
    expect(screen.getByText(TEMPLATE_LABEL)).toBeInTheDocument();

    const firstCallInit = fetchMock.mock.calls[0]?.[1];
    const body = JSON.parse(String(firstCallInit?.body)) as {
      question: string;
      game_id?: number;
    };
    expect(body.question).toBe("Which full games end soonest?");
    expect(body.game_id).toBeUndefined();
  });

  it("renders plain text safely and linkifies ONLY exact stored claim_url", async () => {
    const user = userEvent.setup();
    const rawAnswer = [
      "Claim at https://www.gamerpower.com/open/orbit-drift.",
      "Do not link https://evil.example/phish or [click](https://evil.example/md).",
      "<script>alert(1)</script>",
      AI_LABEL,
    ].join(" ");
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        jsonResponse({
          answer: rawAnswer,
          status: "answered",
          game_ids: [42],
          is_fallback: false,
          disclaimer: AI_LABEL,
        }),
      ),
    );

    render(<Harness initialOpen initialGame={buildGame()} />);
    await user.click(
      screen.getByRole("button", {
        name: "What is the normal price of Orbit Drift (Steam) Giveaway?",
      }),
    );

    expect(await screen.findByText("AI answer")).toBeInTheDocument();
    const links = screen.getAllByRole("link");
    expect(links).toHaveLength(1);
    expect(links[0]).toHaveTextContent("Claim link");
    expect(links[0]).toHaveAttribute("href", "https://www.gamerpower.com/open/orbit-drift");
    expect(links[0]).toHaveAttribute("target", "_blank");
    expect(links[0]).toHaveAttribute("rel", "noopener noreferrer");
    expect(screen.getByText(/<script>alert\(1\)<\/script>/)).toBeInTheDocument();
    expect(screen.getByText(AI_LABEL)).toBeInTheDocument();
  });

  it("linkifies every exact URL from response claim_urls as Claim link while keeping lookalikes plain text", async () => {
    const user = userEvent.setup();
    const urlA = "https://example.com/demo/game-a";
    const urlB = "https://example.com/demo/game-b";
    const rawAnswer = [
      `1. Game A | Claim: ${urlA}`,
      `2. Game B | Claim: ${urlB}`,
      "Lookalikes: https://example.com/demo/game-a-evil https://example.com/demo/game-b?x=1",
      "https://evil-example.com/demo/game-a [md](https://evil.example/x) <a href='https://evil.example'>x</a>",
      TEMPLATE_LABEL,
    ].join("\n");
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async () =>
        jsonResponse({
          answer: rawAnswer,
          status: "answered",
          game_ids: [1, 2],
          is_fallback: true,
          disclaimer: TEMPLATE_LABEL,
          claim_urls: [urlA, urlB],
        }),
      ),
    );

    render(<Harness initialOpen allowedUrls={new Set()} />);
    await user.type(screen.getByPlaceholderText(/Ask about price/i), "/latest");
    await user.click(screen.getByRole("button", { name: "Send message" }));

    const links = await screen.findAllByRole("link", { name: "Claim link" });
    expect(links).toHaveLength(2);
    expect(links[0]).toHaveAttribute("href", urlA);
    expect(links[1]).toHaveAttribute("href", urlB);
    for (const link of links) {
      expect(link).toHaveAttribute("target", "_blank");
      expect(link).toHaveAttribute("rel", "noopener noreferrer");
    }
    expect(screen.getByText(/game-a-evil/)).toBeInTheDocument();
    expect(screen.getByText(/evil-example\.com/)).toBeInTheDocument();
    expect(screen.getByText(/\[md\]\(https:\/\/evil\.example\/x\)/)).toBeInTheDocument();
    expect(screen.getByText(/<a href='https:\/\/evil\.example'>x<\/a>/)).toBeInTheDocument();
  });

  it("displays Guardrail badge for off_topic/blocked responses", async () => {
    const user = userEvent.setup();
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        jsonResponse({
          answer: `I can only help with free PC game giveaways.\n\n${REFUSAL_LABEL}`,
          status: "off_topic",
          game_ids: [],
          is_fallback: true,
          disclaimer: REFUSAL_LABEL,
        }),
      ),
    );

    render(<Harness initialOpen />);
    await user.type(screen.getByPlaceholderText(/Ask about price/i), "Capital of France?");
    await user.click(screen.getByRole("button", { name: "Send message" }));

    expect(await screen.findByText("Guardrail")).toBeInTheDocument();
    expect(screen.getByText(REFUSAL_LABEL)).toBeInTheDocument();
  });

  it("displays neutral Assistant badge (not Guardrail) for greeting replies", async () => {
    const user = userEvent.setup();
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async () =>
        jsonResponse({
          answer: `Hi! I'm the FreePlay assistant.\n\n${REFUSAL_LABEL}`,
          status: "answered",
          game_ids: [],
          is_fallback: true,
          disclaimer: REFUSAL_LABEL,
        }),
      ),
    );

    render(<Harness initialOpen />);
    await user.type(screen.getByPlaceholderText(/Ask about price/i), "hi");
    await user.click(screen.getByRole("button", { name: "Send message" }));

    expect(await screen.findByText("Assistant")).toBeInTheDocument();
    expect(screen.queryByText("Guardrail")).not.toBeInTheDocument();
    expect(screen.getByText(REFUSAL_LABEL)).toBeInTheDocument();
  });

  it("handles HTTP 429 Retry-After countdown and disables submit until ready", async () => {
    vi.useFakeTimers();
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => jsonResponse({ detail: "Too many requests" }, 429, { "Retry-After": "3" })),
    );

    render(<Harness initialOpen />);
    const input = screen.getByPlaceholderText(/Ask about price/i);
    fireEvent.change(input, { target: { value: "When does it end?" } });
    fireEvent.submit(input.closest("form")!);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });

    expect(screen.getByText(/Please wait 3s and try again/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Send message" })).toBeDisabled();

    await act(async () => {
      await vi.advanceTimersByTimeAsync(3000);
    });

    expect(screen.queryByText(/Please wait/i)).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Send message" })).not.toBeDisabled();
  });

  it("shows error banner on network failure while preserving user input", async () => {
    const user = userEvent.setup();
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => jsonResponse({ detail: "Backend unavailable" }, 500)),
    );

    render(<Harness initialOpen />);
    const input = screen.getByPlaceholderText(/Ask about price/i);
    await user.type(input, "When does it end?");
    await user.click(screen.getByRole("button", { name: "Send message" }));

    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent("Backend unavailable");
    });
    expect(input).toHaveValue("When does it end?");
  });

  it("uses 70vh desktop bottom-right and mobile bottom-sheet layout and supports Clear chat", async () => {
    const user = userEvent.setup();
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async () =>
        jsonResponse({
          answer: `Orbit Drift is $14.99.\n\n${TEMPLATE_LABEL}`,
          status: "answered",
          game_ids: [42],
          is_fallback: true,
          disclaimer: TEMPLATE_LABEL,
          claim_urls: [],
        }),
      ),
    );

    render(<Harness initialOpen initialGame={buildGame()} />);
    const dialog = screen.getByRole("dialog", { name: "Ask FreePlay" });
    expect(dialog.className).toContain("inset-x-0");
    expect(dialog.className).toContain("bottom-0");
    expect(dialog.className).toContain("rounded-t-2xl");
    expect(dialog.className).toContain("70vh");
    expect(dialog.className).toContain("sm:right-6");

    expect(screen.queryByRole("button", { name: "Clear chat" })).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Which full games end soonest?" }));
    expect(await screen.findByText("Orbit Drift is $14.99.")).toBeInTheDocument();

    const clearBtn = screen.getByRole("button", { name: "Clear chat" });
    await user.click(clearBtn);
    expect(screen.queryByText("Orbit Drift is $14.99.")).not.toBeInTheDocument();
    expect(screen.getByText("Which full games end soonest?")).toBeInTheDocument();
    expect(screen.getByPlaceholderText(/Ask about price/i)).toHaveFocus();
  });
});
