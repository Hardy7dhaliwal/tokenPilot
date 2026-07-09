/**
 * Browser-side client for the TokenPilot analytics API.
 *
 * Auth: the API key lives in localStorage. We never store it in a cookie
 * (no need — the dashboard is a static SPA and the user is a developer
 * with their own ``tp_…`` key). The key is sent as ``Authorization:
 * Bearer <key>`` on every request, matching how the gateway auths
 * chat/embeddings calls.
 */

const KEY_STORAGE = "tokenpilot:api-key";
const API_BASE_STORAGE = "tokenpilot:api-base";

export function getApiKey(): string | null {
  if (typeof window === "undefined") return null;
  return window.localStorage.getItem(KEY_STORAGE);
}

export function setApiKey(key: string): void {
  window.localStorage.setItem(KEY_STORAGE, key.trim());
}

export function clearApiKey(): void {
  window.localStorage.removeItem(KEY_STORAGE);
}

/**
 * Base URL for API calls. Empty string means "same origin" — paths like
 * `/v1/analytics/...` then hit the Next.js rewrite (`/v1/:path*` →
 * GATEWAY_URL), which is the default dev/prod setup. A stored value
 * (e.g. `http://localhost:8080`) targets the gateway directly via CORS.
 */
export function getApiBase(): string {
  if (typeof window === "undefined") return "";
  const fromStorage = window.localStorage.getItem(API_BASE_STORAGE);
  return fromStorage && fromStorage.trim() ? fromStorage : "";
}

export function setApiBase(url: string): void {
  window.localStorage.setItem(API_BASE_STORAGE, url.trim().replace(/\/+$/, ""));
}

export class ApiError extends Error {
  status: number;
  constructor(message: string, status: number) {
    super(message);
    this.status = status;
    this.name = "ApiError";
  }
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const key = getApiKey();
  if (!key) {
    throw new ApiError("Missing API key", 401);
  }
  const base = getApiBase();
  const url = `${base}${path}`;
  const headers = new Headers(init.headers);
  headers.set("Authorization", `Bearer ${key}`);
  if (init.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  const res = await fetch(url, { ...init, headers });
  if (res.status === 401) {
    // The stored key is invalid/revoked. Clear it and send the user to
    // the login page — AuthGate only checks on mount, so without this
    // the dashboard would sit on stale errors until a manual refresh.
    clearApiKey();
    if (
      typeof window !== "undefined" &&
      !window.location.pathname.startsWith("/login")
    ) {
      window.location.replace("/login");
    }
  }
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = await res.json();
      if (body?.detail) detail = String(body.detail);
    } catch {
      /* non-JSON error body */
    }
    throw new ApiError(detail, res.status);
  }
  return (await res.json()) as T;
}

// ---------------------------------------------------------------------------
// Types — keep in lockstep with ``gateway/app/schemas/analytics.py``.
// ---------------------------------------------------------------------------

export type Decimal = string;

export interface OverviewResponse {
  days: number;
  total_requests: number;
  total_cost_usd: Decimal;
  total_baseline_usd: Decimal;
  total_savings_usd: Decimal;
  total_savings_routing_usd: Decimal;
  total_savings_cache_usd: Decimal;
  total_savings_compression_usd: Decimal;
  total_input_tokens: number;
  total_output_tokens: number;
  cache_hit_rate: number;
  compression_applied_count: number;
}

export interface TimeseriesDay {
  date: string;
  requests: number;
  cost_total_usd: Decimal;
  cost_baseline_usd: Decimal;
  savings_total_usd: Decimal;
  cache_hits: number;
  cache_misses: number;
}

export interface TopModel {
  model: string;
  requests: number;
  cost_total_usd: Decimal;
  cost_baseline_usd: Decimal;
  input_tokens: number;
  output_tokens: number;
}

export interface TopKey {
  key_prefix: string;
  name: string;
  requests: number;
  cost_total_usd: Decimal;
}

export interface RouterTierBucket {
  tier: number;
  requests: number;
  cost_total_usd: Decimal;
}

// ---------------------------------------------------------------------------
// Endpoint wrappers
// ---------------------------------------------------------------------------

export const api = {
  overview: (days: number) =>
    request<OverviewResponse>(`/v1/analytics/overview?days=${days}`),
  timeseries: (days: number) =>
    request<TimeseriesDay[]>(`/v1/analytics/timeseries?days=${days}`),
  topModels: (days: number, limit = 10) =>
    request<TopModel[]>(
      `/v1/analytics/top/models?days=${days}&limit=${limit}`,
    ),
  topKeys: (days: number) =>
    request<TopKey[]>(`/v1/analytics/top/keys?days=${days}`),
  routerTiers: (days: number) =>
    request<RouterTierBucket[]>(`/v1/analytics/router/tiers?days=${days}`),
};
