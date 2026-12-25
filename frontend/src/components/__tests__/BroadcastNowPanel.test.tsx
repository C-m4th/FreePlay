import { render, screen, waitFor, within } from "@testing-library/react";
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

  it("shows disabled-live-send notice upfront and renders Nothing has been sent yet preview in DEMO_MODE", async () => {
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
          games_by_channel: { telegram: [1, 2], discord: [1, 2] },
          total_games: 2,
          abandoned_retry_count: 0,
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

    render(<BroadcastNowPanel demoMode demoAllowLiveSend={false} onBroadcastComplete={vi.fn()} />);
    expect(screen.getByText(/only the dry-run preview works/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Send Broadcast Now" })).toBeDisabled();

    await user.click(screen.getByRole("button", { name: "Preview (dry run)" }));
    expect(
      await screen.findByRole("heading", { name: "Nothing has been sent yet" }),
    ).toBeInTheDocument();
    expect(screen.getByText("Starward Drift (Steam) Giveaway")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Send Broadcast Now" })).toBeDisabled();
  });

  it("lists exact games in confirm dialog, disables buttons while running, sends confirm=true, and shows per-channel summary", async () => {
    const user = userEvent.setup();
    const onComplete = vi.fn();
    let callCount = 0;
    const deferred: { resolve: ((res: Response) => void) | null } = { resolve: null };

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
          limit: 10,
          enabled_channels: ["telegram", "discord"],
          games_by_channel: { telegram: [10], discord: [10] },
          total_games: 1,
          abandoned_retry_count: 0,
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
      return new Promise<Response>((resolve) => {
        deferred.resolve = resolve;
      });
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<BroadcastNowPanel onBroadcastComplete={onComplete} />);
    await user.click(screen.getByLabelText(/Override flood guard/i));
    expect(screen.getByText(/written to the audit log/i)).toBeInTheDocument();
    const limitInput = screen.getByLabelText(/Max games/i);
    await user.clear(limitInput);
    await user.type(limitInput, "10");

    await user.click(screen.getByRole("button", { name: "Preview (dry run)" }));
    const sendBtn = await screen.findByRole("button", { name: "Send Broadcast Now" });
    expect(sendBtn).not.toBeDisabled();

    await user.click(sendBtn);
    const dialog = screen.getByRole("dialog", { name: "Confirm manual broadcast" });
    const list = within(dialog).getByRole("list");
    expect(within(list).getByText("Crimson Beacon Steam Key Giveaway")).toBeInTheDocument();
    expect(within(list).getByText("telegram, discord")).toBeInTheDocument();
    await user.keyboard("{Escape}");
    expect(fetchMock).toHaveBeenCalledTimes(1);

    await user.click(sendBtn);
    await user.click(screen.getByRole("button", { name: "Confirm & Send" }));

    // While live request is in flight, buttons remain disabled.
    expect(screen.getByRole("button", { name: "Preview (dry run)" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Send Broadcast Now" })).toBeDisabled();

    deferred.resolve?.(
      jsonResponse({
        dry_run: false,
        override_flood_guard: true,
        report: {
          started_at: "2026-12-25T10:00:00Z",
          finished_at: "2026-12-25T10:00:02Z",
          actor: "admin:admin",
          enabled_channels: ["telegram", "discord"],
          games_considered: 1,
          enriched_count: 0,
          enrichment_error: null,
          sent_count: 1,
          failed_count: 1,
          abandoned_count: 0,
          deferred_count: 0,
          skipped_count: 0,
          retried_abandoned_count: 0,
          outcomes: [],
        },
        channel_summaries: [
          { channel_name: "telegram", sent: 1, failed: 0, abandoned: 0, deferred: 0, skipped: 0 },
          { channel_name: "discord", sent: 0, failed: 1, abandoned: 0, deferred: 0, skipped: 0 },
        ],
      }),
    );

    expect(await screen.findByText("Broadcast completed")).toBeInTheDocument();
    expect(screen.getByText(/Sent: 1 · Failed: 0 · Skipped: 0/i)).toBeInTheDocument();
    expect(screen.getByText(/Sent: 0 · Failed: 1 · Skipped: 0/i)).toBeInTheDocument();
    expect(onComplete).toHaveBeenCalledTimes(1);

    const secondBody = JSON.parse(String(fetchMock.mock.calls[1]?.[1]?.body)) as {
      dry_run: boolean;
      confirm: boolean;
      override_flood_guard: boolean;
      limit: number;
    };
    expect(secondBody.dry_run).toBe(false);
    expect(secondBody.confirm).toBe(true);
    expect(secondBody.override_flood_guard).toBe(true);
    expect(secondBody.limit).toBe(10);
  });

  it("displays HTTP 409 error notice cleanly on concurrent or demo conflict", async () => {
    const user = userEvent.setup();
    let callCount = 0;
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async () => {
        callCount += 1;
        if (callCount === 1) {
          return jsonResponse({
            dry_run: true,
            demo_mode: false,
            demo_allow_live_send: false,
            live_send_blocked: false,
            blocked_reason: null,
            flood_guard_applied: true,
            max_age_hours: 48,
            limit: 5,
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
        return jsonResponse(
          { detail: "A live broadcast is already in progress. Please wait for it to finish." },
          409,
        );
      }),
    );

    render(<BroadcastNowPanel onBroadcastComplete={vi.fn()} />);
    await user.click(screen.getByRole("button", { name: "Preview (dry run)" }));
    await user.click(await screen.findByRole("button", { name: "Send Broadcast Now" }));
    await user.click(screen.getByRole("button", { name: "Confirm & Send" }));

    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent(
        "A live broadcast is already in progress. Please wait for it to finish.",
      );
    });
  });
});
