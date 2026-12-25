import type {
  AdminChannelsHealthResponse,
  AdminLoginResponse,
  AdminSummaryResponse,
  BroadcastDryRunResponse,
  BroadcastExecuteResponse,
  BroadcastHistoryResponse,
  BroadcastNowRequest,
  ChatRequest,
  ChatResponse,
  GameFacetsResponse,
  GameListResponse,
  PortalConfig,
  SortOption,
} from "../types/api";
import { clearAdminToken, getAdminToken, notifyAuthExpired } from "./auth";

export class ApiError extends Error {
  readonly status: number;
  readonly retryAfterSeconds?: number;

  constructor(message: string, status: number, retryAfterSeconds?: number) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.retryAfterSeconds = retryAfterSeconds;
  }
}

function parseRetryAfter(headerValue: string | null): number | undefined {
  if (!headerValue) {
    return undefined;
  }
  const trimmed = headerValue.trim();
  if (/^\d+$/.test(trimmed)) {
    const parsed = Number.parseInt(trimmed, 10);
    return parsed > 0 ? parsed : undefined;
  }
  return undefined;
}

export interface GamesQueryParams {
  store?: string | null;
  category?: string | null;
  sort?: SortOption;
  q?: string | null;
  limit?: number;
  offset?: number;
}

async function parseErrorDetail(response: Response): Promise<string> {
  try {
    const data: unknown = await response.json();
    if (
      data &&
      typeof data === "object" &&
      "detail" in data &&
      typeof (data as { detail: unknown }).detail === "string"
    ) {
      return (data as { detail: string }).detail;
    }
  } catch {
    // Ignore non-JSON error payloads and fall back to a generic safe message.
  }
  return `Request failed (${response.status}). Please try again.`;
}

export async function fetchPortalConfig(signal?: AbortSignal): Promise<PortalConfig> {
  const response = await fetch("/api/portal/config", {
    method: "GET",
    headers: { Accept: "application/json" },
    signal,
  });
  if (!response.ok) {
    throw new ApiError(await parseErrorDetail(response), response.status);
  }
  return (await response.json()) as PortalConfig;
}

export async function fetchGames(
  params: GamesQueryParams,
  signal?: AbortSignal,
): Promise<GameListResponse> {
  const search = new URLSearchParams();
  if (params.store && params.store.trim()) {
    search.set("store", params.store.trim());
  }
  if (params.category && params.category.trim()) {
    search.set("category", params.category.trim());
  }
  if (params.sort) {
    search.set("sort", params.sort);
  }
  if (params.q && params.q.trim()) {
    search.set("q", params.q.trim());
  }
  if (typeof params.limit === "number") {
    search.set("limit", String(params.limit));
  }
  if (typeof params.offset === "number") {
    search.set("offset", String(params.offset));
  }

  const query = search.toString();
  const url = query ? `/api/games?${query}` : "/api/games";
  const response = await fetch(url, {
    method: "GET",
    headers: { Accept: "application/json" },
    signal,
  });
  if (!response.ok) {
    throw new ApiError(await parseErrorDetail(response), response.status);
  }
  return (await response.json()) as GameListResponse;
}

export async function fetchGameFacets(
  params: Pick<GamesQueryParams, "store" | "category" | "q">,
  signal?: AbortSignal,
): Promise<GameFacetsResponse> {
  const search = new URLSearchParams();
  if (params.store && params.store.trim()) {
    search.set("store", params.store.trim());
  }
  if (params.category && params.category.trim()) {
    search.set("category", params.category.trim());
  }
  if (params.q && params.q.trim()) {
    search.set("q", params.q.trim());
  }
  const query = search.toString();
  const url = query ? `/api/games/facets?${query}` : "/api/games/facets";
  const response = await fetch(url, {
    method: "GET",
    headers: { Accept: "application/json" },
    signal,
  });
  if (!response.ok) {
    throw new ApiError(await parseErrorDetail(response), response.status);
  }
  return (await response.json()) as GameFacetsResponse;
}

export async function sendChatMessage(
  payload: ChatRequest,
  signal?: AbortSignal,
): Promise<ChatResponse> {
  const response = await fetch("/api/chat", {
    method: "POST",
    headers: {
      Accept: "application/json",
      "Content-Type": "application/json",
    },
    body: JSON.stringify(payload),
    signal,
  });
  if (!response.ok) {
    const retryAfter =
      response.status === 429 ? parseRetryAfter(response.headers.get("Retry-After")) : undefined;
    throw new ApiError(await parseErrorDetail(response), response.status, retryAfter);
  }
  return (await response.json()) as ChatResponse;
}

export async function adminLogin(
  username: string,
  password: string,
  signal?: AbortSignal,
): Promise<AdminLoginResponse> {
  // Intentionally bypasses adminFetch so invalid-password 401 stays inline.
  const response = await fetch("/api/admin/login", {
    method: "POST",
    headers: {
      Accept: "application/json",
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ username, password }),
    signal,
  });
  if (!response.ok) {
    const retryAfter =
      response.status === 429 ? parseRetryAfter(response.headers.get("Retry-After")) : undefined;
    throw new ApiError(await parseErrorDetail(response), response.status, retryAfter);
  }
  return (await response.json()) as AdminLoginResponse;
}

export async function adminFetch(url: string, init: RequestInit = {}): Promise<Response> {
  const token = getAdminToken();
  const headers = new Headers(init.headers);
  if (!headers.has("Accept")) {
    headers.set("Accept", "application/json");
  }
  if (token) {
    headers.set("Authorization", `Bearer ${token}`);
  }
  const response = await fetch(url, { ...init, headers });
  if (response.status === 401) {
    clearAdminToken();
    notifyAuthExpired();
    throw new ApiError("Your admin session has expired. Please sign in again.", 401);
  }
  return response;
}

export async function fetchAdminSummary(signal?: AbortSignal): Promise<AdminSummaryResponse> {
  const response = await adminFetch("/api/admin/summary", { method: "GET", signal });
  if (!response.ok) {
    throw new ApiError(await parseErrorDetail(response), response.status);
  }
  return (await response.json()) as AdminSummaryResponse;
}

export async function fetchAdminChannelsHealth(
  signal?: AbortSignal,
): Promise<AdminChannelsHealthResponse> {
  const response = await adminFetch("/api/admin/channels/health", { method: "GET", signal });
  if (!response.ok) {
    throw new ApiError(await parseErrorDetail(response), response.status);
  }
  return (await response.json()) as AdminChannelsHealthResponse;
}

export interface BroadcastHistoryParams {
  limit?: number;
  offset?: number;
  channel?: string | null;
  status?: string | null;
}

export async function fetchAdminBroadcasts(
  params: BroadcastHistoryParams = {},
  signal?: AbortSignal,
): Promise<BroadcastHistoryResponse> {
  const search = new URLSearchParams();
  if (typeof params.limit === "number") {
    search.set("limit", String(params.limit));
  }
  if (typeof params.offset === "number") {
    search.set("offset", String(params.offset));
  }
  if (params.channel && params.channel.trim()) {
    search.set("channel", params.channel.trim());
  }
  if (params.status && params.status.trim()) {
    search.set("status", params.status.trim());
  }
  const query = search.toString();
  const url = query ? `/api/admin/broadcasts?${query}` : "/api/admin/broadcasts";
  const response = await adminFetch(url, { method: "GET", signal });
  if (!response.ok) {
    throw new ApiError(await parseErrorDetail(response), response.status);
  }
  return (await response.json()) as BroadcastHistoryResponse;
}

export async function triggerAdminBroadcast(
  payload: BroadcastNowRequest,
  signal?: AbortSignal,
): Promise<BroadcastDryRunResponse | BroadcastExecuteResponse> {
  const response = await adminFetch("/api/admin/broadcast", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
    signal,
  });
  if (!response.ok) {
    throw new ApiError(await parseErrorDetail(response), response.status);
  }
  return (await response.json()) as BroadcastDryRunResponse | BroadcastExecuteResponse;
}
