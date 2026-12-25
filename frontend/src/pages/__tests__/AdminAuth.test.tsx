import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { RequireAdmin } from "../../components/RequireAdmin";
import { ADMIN_TOKEN_KEY } from "../../lib/auth";
import { AdminDashboardPage } from "../AdminDashboardPage";
import { AdminLoginPage } from "../AdminLoginPage";

function jsonResponse(body: unknown, status = 200, headers: Record<string, string> = {}): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json", ...headers },
  });
}

function renderAdminApp(initialEntry = "/admin") {
  return render(
    <MemoryRouter initialEntries={[initialEntry]}>
      <Routes>
        <Route path="/admin/login" element={<AdminLoginPage />} />
        <Route
          path="/admin"
          element={
            <RequireAdmin>
              <AdminDashboardPage />
            </RequireAdmin>
          }
        />
      </Routes>
    </MemoryRouter>,
  );
}

const SAMPLE_SUMMARY = {
  demo_mode: true,
  demo_allow_live_send: false,
  database_ok: true,
  ai_configured: false,
  scheduler_enabled: false,
  active_games_count: 25,
  pending_broadcast_count: 3,
  enabled_channels: [],
  last_checked_at: "2026-12-25T10:00:00Z",
  last_checked_display: "December 25, 2026 10:00 UTC",
  last_ingestion_at: "2026-12-25T10:00:00Z",
  last_ingestion_display: "December 25, 2026 10:00 UTC",
  last_enrichment_at: "2026-12-25T09:55:00Z",
  last_enrichment_display: "December 25, 2026 09:55 UTC",
  last_broadcast_at: "2026-12-25T09:50:00Z",
  last_broadcast_display: "December 25, 2026 09:50 UTC",
  broadcast_totals: { sent: 40, failed: 3, abandoned: 1 },
};

describe("Admin auth and dashboard", () => {
  beforeEach(() => {
    window.sessionStorage.clear();
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
    window.sessionStorage.clear();
    document.head.querySelectorAll('meta[name="robots"]').forEach((el) => el.remove());
  });

  it("redirects unauthenticated visitors from /admin to /admin/login and sets noindex meta", async () => {
    const view = renderAdminApp("/admin");
    expect(await screen.findByRole("heading", { name: "FreePlay Admin" })).toBeInTheDocument();
    const meta = document.head.querySelector('meta[name="robots"]');
    expect(meta).toHaveAttribute("content", "noindex");

    view.unmount();
    expect(document.head.querySelector('meta[name="robots"]')).toBeNull();
  });

  it("logs in, renders enriched health & paginated broadcast history, and signs out", async () => {
    const user = userEvent.setup();
    const requestedUrls: string[] = [];

    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async (input) => {
        const url = String(input);
        requestedUrls.push(url);
        if (url === "/api/admin/login") {
          return jsonResponse({
            access_token: "jwt-demo-token",
            token_type: "bearer",
            expires_in_minutes: 60,
          });
        }
        if (url === "/api/admin/summary") {
          return jsonResponse(SAMPLE_SUMMARY);
        }
        if (url === "/api/admin/channels/health") {
          return jsonResponse({
            checked_at: "2026-12-25T10:00:00Z",
            channels: [
              {
                name: "telegram",
                enabled: false,
                status: "disabled",
                connected: false,
                mode: "disabled",
                consecutive_failures: 0,
                last_error: null,
              },
            ],
          });
        }
        if (url.startsWith("/api/admin/broadcasts")) {
          const isPageTwo = url.includes("offset=25");
          return jsonResponse({
            total: 26,
            limit: 25,
            offset: isPageTwo ? 25 : 0,
            items: [
              {
                id: isPageTwo ? 26 : 1,
                game_id: isPageTwo ? 99 : 2,
                game_title: isPageTwo
                  ? "Page Two Offer (GOG) Giveaway"
                  : "Meadow Keep (Epic Games) Giveaway",
                store_display: isPageTwo ? "GOG" : "Epic Games Store",
                channel_name: "telegram",
                status: "sent",
                attempts: 1,
                error_message: null,
                sent_at: "2026-12-25T09:50:00Z",
                sent_at_display: "December 25, 2026 09:50 UTC",
              },
            ],
          });
        }
        throw new Error(`Unexpected URL: ${url}`);
      }),
    );

    renderAdminApp("/admin/login");
    await user.type(screen.getByLabelText("Password"), "DemoPass123!");
    await user.click(screen.getByRole("button", { name: "Sign in" }));

    expect(await screen.findByText("FreePlay Admin Dashboard")).toBeInTheDocument();
    expect(document.head.querySelector('meta[name="robots"]')).toHaveAttribute(
      "content",
      "noindex",
    );
    expect(window.sessionStorage.getItem(ADMIN_TOKEN_KEY)).toBe("jwt-demo-token");
    expect(await screen.findByText("Meadow Keep (Epic Games) Giveaway")).toBeInTheDocument();
    expect(screen.getByText("Healthy")).toBeInTheDocument();
    expect(screen.getByText("Off")).toBeInTheDocument();
    expect(screen.getByText("Sent: 40")).toBeInTheDocument();
    expect(screen.getByText("Failed: 3")).toBeInTheDocument();
    expect(screen.getByText("Abandoned: 1")).toBeInTheDocument();
    expect(screen.getByText("Disabled")).toBeInTheDocument();
    expect(screen.getAllByTitle("December 25, 2026 09:50 UTC").length).toBeGreaterThanOrEqual(1);

    await user.click(screen.getByRole("button", { name: "Next" }));
    expect(await screen.findByText("Page Two Offer (GOG) Giveaway")).toBeInTheDocument();
    expect(requestedUrls.some((u) => u.includes("limit=25") && u.includes("offset=25"))).toBe(true);

    await user.click(screen.getByRole("button", { name: "Sign out" }));
    expect(await screen.findByRole("heading", { name: "FreePlay Admin" })).toBeInTheDocument();
    expect(window.sessionStorage.getItem(ADMIN_TOKEN_KEY)).toBeNull();
  });

  it("auto-logs out and shows Session expired notice after a delayed HTTP 401 (fake timers)", async () => {
    vi.useFakeTimers();
    window.sessionStorage.setItem(ADMIN_TOKEN_KEY, "expiring-jwt");
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(
        () =>
          new Promise<Response>((resolve) => {
            setTimeout(() => {
              resolve(jsonResponse({ detail: "Token expired" }, 401));
            }, 5000);
          }),
      ),
    );

    renderAdminApp("/admin");
    expect(screen.getByText("FreePlay Admin Dashboard")).toBeInTheDocument();

    await act(async () => {
      await vi.advanceTimersByTimeAsync(5000);
    });

    vi.useRealTimers();
    await waitFor(() => {
      expect(screen.getByRole("heading", { name: "FreePlay Admin" })).toBeInTheDocument();
    });
    expect(window.sessionStorage.getItem(ADMIN_TOKEN_KEY)).toBeNull();
    expect(screen.getByText(/Session expired/i)).toBeInTheDocument();
  });

  it("shows rate-limit warning on HTTP 429 from login", async () => {
    const user = userEvent.setup();
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async () =>
        jsonResponse({ detail: "Too many attempts" }, 429, { "Retry-After": "45" }),
      ),
    );

    renderAdminApp("/admin/login");
    await user.type(screen.getByLabelText("Password"), "badpass");
    await user.click(screen.getByRole("button", { name: "Sign in" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Too many login attempts. Please wait 45s and try again.",
    );
  });
});
