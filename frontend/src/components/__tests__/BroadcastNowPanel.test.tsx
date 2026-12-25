import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ADMIN_TOKEN_KEY } from "../../lib/auth";
import { BroadcastNowPanel } from "../BroadcastNowPanel";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("BroadcastNowPanel", () => {
  beforeEach(() => {
    window.sessionStorage.setItem(ADMIN_TOKEN_KEY, "valid-jwt");
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    window.sessionStorage.clear();
  });

  it("previews dry-run targets and disables live send when DEMO_MODE blocks sends", async () => {
    const user = userEvent.setup();
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async () =>
        jsonResponse({
          dry_run: true,
          demo_mode: true,
          demo_allow_live_send: false,
          live_send_blocked: true,
          blocked_reason: "Live sends are disabled in DEMO_MODE unless DEMO_ALLOW_LIVE_SEND=true.",
          flood_guard_applied: true,
          max_age_hours: 48,
          limit: 3,
          enabled_channels: [],
          total_games: 2,
          targets: [
            {
              game_id: 1,
              title: "Starward Drift (Steam) Giveaway",
              store_display: "Steam",
              offer_category_label: "Full game",
              channels: ["telegram", "discord"],
            },
            {
              game_id: 2,
              title: "Meadow Keep (Epic Games) Giveaway",
              store_display: "Epic Games Store",
              offer_category_label: "Full game",
              channels: ["telegram", "discord"],
            },
          ],
        }),
      ),
    );

    render(<BroadcastNowPanel onBroadcastComplete={vi.fn()} />);
    expect(screen.getByRole("button", { name: "Send Broadcast Now" })).toBeDisabled();

    await user.click(screen.getByRole("button", { name: "Preview Broadcast (Dry Run)" }));
    expect(await screen.findByText(/Dry-run preview: 2 offers queued/i)).toBeInTheDocument();
    expect(screen.getByText("Starward Drift (Steam) Giveaway")).toBeInTheDocument();
    expect(screen.getByText(/Live sends are disabled in DEMO_MODE/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Send Broadcast Now" })).toBeDisabled();
  });

  it("requires confirmation dialog before sending live broadcast, shows result, and triggers refresh", async () => {
    const user = userEvent.setup();
    const onComplete = vi.fn();
    let callCount = 0;

    const fetchMock = vi.fn<typeof fetch>(async () => {
      callCount += 1;
      if (callCount === 1) {
        return jsonResponse({
          dry_run: true,
          demo_mode: false,
          demo_allow_live_send: false,
          live_send_blocked: false,
          blocked_reason: null,
          flood_guard_applied: false,
          max_age_hours: null,
          limit: null,
          enabled_channels: ["telegram", "discord"],
          total_games: 1,
          targets: [
            {
              game_id: 10,
              title: "Crimson Beacon Steam Key Giveaway",
              store_display: "Steam",
              offer_category_label: "Key",
              channels: ["telegram", "discord"],
            },
          ],
        });
      }
      return jsonResponse({
        dry_run: false,
        override_flood_guard: true,
        report: {
          started_at: "2026-12-25T10:00:00Z",
          finished_at: "2026-12-25T10:00:02Z",
          actor: "admin",
          enabled_channels: ["telegram", "discord"],
          games_considered: 1,
          enriched_count: 0,
          enrichment_error: null,
          sent_count: 2,
          failed_count: 0,
          abandoned_count: 0,
          deferred_count: 0,
          skipped_count: 0,
          retried_abandoned_count: 0,
          outcomes: [],
        },
      });
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<BroadcastNowPanel onBroadcastComplete={onComplete} />);
    await user.click(screen.getByLabelText(/Override flood guard/i));
    expect(screen.getByText(/written to the audit log/i)).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Preview Broadcast (Dry Run)" }));
    const sendBtn = await screen.findByRole("button", { name: "Send Broadcast Now" });
    expect(sendBtn).not.toBeDisabled();

    // Opens confirmation dialog; Escape closes without calling dry_run=false.
    await user.click(sendBtn);
    expect(screen.getByRole("dialog", { name: "Confirm manual broadcast" })).toBeInTheDocument();
    await user.keyboard("{Escape}");
    expect(fetchMock).toHaveBeenCalledTimes(1);

    // Confirm & Send dispatches dry_run=false and triggers dashboard refresh.
    await user.click(sendBtn);
    await user.click(screen.getByRole("button", { name: "Confirm & Send" }));

    expect(await screen.findByText("Broadcast completed")).toBeInTheDocument();
    expect(screen.getByText(/Sent: 2/i)).toBeInTheDocument();
    expect(onComplete).toHaveBeenCalledTimes(1);

    const secondBody = JSON.parse(String(fetchMock.mock.calls[1]?.[1]?.body)) as {
      dry_run: boolean;
      override_flood_guard: boolean;
    };
    expect(secondBody.dry_run).toBe(false);
    expect(secondBody.override_flood_guard).toBe(true);
  });

  it("displays HTTP 409 error notice cleanly if live send is rejected", async () => {
    const user = userEvent.setup();
    let callCount = 0;
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async () => {
        callCount += 1;
        if (callCount === 1) {
          return jsonResponse({
            dry_run: true,
            demo_mode: true,
            demo_allow_live_send: true,
            live_send_blocked: false,
            blocked_reason: null,
            flood_guard_applied: true,
            max_age_hours: 48,
            limit: 3,
            enabled_channels: ["telegram"],
            total_games: 1,
            targets: [
              {
                game_id: 1,
                title: "Starward Drift (Steam) Giveaway",
                store_display: "Steam",
                offer_category_label: "Full game",
                channels: ["telegram"],
              },
            ],
          });
        }
        return jsonResponse({ detail: "Live broadcasts are disabled in DEMO_MODE." }, 409);
      }),
    );

    render(<BroadcastNowPanel onBroadcastComplete={vi.fn()} />);
    await user.click(screen.getByRole("button", { name: "Preview Broadcast (Dry Run)" }));
    await user.click(await screen.findByRole("button", { name: "Send Broadcast Now" }));
    await user.click(screen.getByRole("button", { name: "Confirm & Send" }));

    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent(
        "Live broadcasts are disabled in DEMO_MODE.",
      );
    });
  });
});
