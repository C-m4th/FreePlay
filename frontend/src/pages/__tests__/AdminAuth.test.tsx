import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AdminGuard } from "../../components/AdminGuard";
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
            <AdminGuard>
              <AdminDashboardPage />
            </AdminGuard>
          }
        />
      </Routes>
    </MemoryRouter>,
  );
}

describe("Admin auth and dashboard", () => {
  beforeEach(() => {
    window.sessionStorage.clear();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    window.sessionStorage.clear();
  });

  it("redirects unauthenticated visitors from /admin to /admin/login", async () => {
    renderAdminApp("/admin");
    expect(await screen.findByRole("heading", { name: "FreePlay Admin" })).toBeInTheDocument();
  });

  it("logs in, stores token in sessionStorage, renders health and broadcast history, and signs out", async () => {
    const user = userEvent.setup();
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async (input) => {
        const url = String(input);
        if (url === "/api/admin/login") {
          return jsonResponse({
            access_token: "jwt-demo-token",
            token_type: "bearer",
            expires_in_minutes: 60,
          });
        }
        if (url === "/api/admin/summary") {
          return jsonResponse({
            demo_mode: true,
            demo_allow_live_send: false,
            database_ok: true,
            ai_configured: false,
            active_games_count: 25,
            pending_broadcast_count: 3,
            enabled_channels: [],
            last_checked_at: "2026-12-25T10:00:00Z",
            last_checked_display: "December 25, 2026 10:00 UTC",
          });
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
          return jsonResponse({
            total: 1,
            items: [
              {
                id: 1,
                game_id: 2,
                game_title: "Meadow Keep (Epic Games) Giveaway",
                store_display: "Epic Games Store",
                channel_name: "telegram",
                status: "sent",
                attempts: 1,
                error_message: null,
                sent_at: "2026-12-25T09:50:00Z",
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
    expect(window.sessionStorage.getItem(ADMIN_TOKEN_KEY)).toBe("jwt-demo-token");
    expect(await screen.findByText("Meadow Keep (Epic Games) Giveaway")).toBeInTheDocument();
    expect(screen.getByText("Healthy")).toBeInTheDocument();
    expect(screen.getByText("Disabled")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Sign out" }));
    expect(await screen.findByRole("heading", { name: "FreePlay Admin" })).toBeInTheDocument();
    expect(window.sessionStorage.getItem(ADMIN_TOKEN_KEY)).toBeNull();
  });

  it("auto-logs out and shows expired notice on HTTP 401 from protected endpoint", async () => {
    window.sessionStorage.setItem(ADMIN_TOKEN_KEY, "expired-jwt");
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async () => jsonResponse({ detail: "Token expired" }, 401)),
    );

    renderAdminApp("/admin");
    await waitFor(() => {
      expect(screen.getByRole("heading", { name: "FreePlay Admin" })).toBeInTheDocument();
    });
    expect(window.sessionStorage.getItem(ADMIN_TOKEN_KEY)).toBeNull();
    expect(screen.getByText(/Your session expired/i)).toBeInTheDocument();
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
