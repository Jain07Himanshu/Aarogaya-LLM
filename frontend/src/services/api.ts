import type {
  ChatResponse,
  FaultInjectionStatus,
  IncidentRecord,
  MetricsResponse,
  ModelsResponse,
  RequestRecord,
  RequestsPageResponse,
  RoutingHistoryEvent,
  RoutingStatus,
  SettingsResponse,
} from "../types/api";

const API_BASE =
  (import.meta.env.VITE_API_BASE_URL as string | undefined)?.replace(/\/$/, "") ?? "";

export const GRAFANA_URL =
  (import.meta.env.VITE_GRAFANA_URL as string | undefined)?.replace(/\/$/, "") ??
  "http://localhost:3000";

export function isValidTraceId(traceId: string | null | undefined): traceId is string {
  if (!traceId) return false;
  const trimmed = traceId.trim();
  return /^[0-9a-f]{16,32}$/i.test(trimmed) && !/^0+$/.test(trimmed);
}

export function buildTempoTraceUrl(
  traceId: string | null | undefined,
  grafanaUrl = GRAFANA_URL
): string | null {
  if (!isValidTraceId(traceId)) return null;
  return (
    `${grafanaUrl}/explore?left=` +
    `%5B%22now-1h%22,%22now%22,%22Tempo%22,%7B%22query%22:%22${encodeURIComponent(
      traceId.trim()
    )}%22%7D%5D`
  );
}

export class ApiError extends Error {
  status: number;
  code: string;
  simulated: boolean;

  constructor(message: string, status: number, code = "api_error", simulated = false) {
    super(message);
    this.status = status;
    this.code = code;
    this.simulated = simulated;
  }
}

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers ?? {}),
    },
  });
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    throw new ApiError(
      data.message || `Request failed with status ${resp.status}`,
      resp.status,
      data.error || "api_error",
      Boolean(data.simulated)
    );
  }
  return data as T;
}

export const api = {
  getHealth: () => requestJson<Record<string, unknown>>("/api/health"),
  getMetrics: () => requestJson<MetricsResponse>("/api/metrics"),
  getModels: () => requestJson<ModelsResponse>("/api/models"),
  getObservability: () =>
    requestJson<{
      fault_injection: FaultInjectionStatus;
      grafana_url: string;
      routing: RoutingStatus;
    }>("/api/observability"),
  getRoutingStatus: () => requestJson<RoutingStatus>("/api/routing/status"),
  getRoutingHistory: (limit = 50) =>
    requestJson<{ items: RoutingHistoryEvent[]; total: number }>(
      `/api/routing/history?limit=${limit}`
    ),
  getRequests: (params: {
    page?: number;
    page_size?: number;
    model?: string;
    status?: string;
    time_range?: string;
  }) => {
    const qs = new URLSearchParams();
    if (params.page) qs.set("page", String(params.page));
    if (params.page_size) qs.set("page_size", String(params.page_size));
    if (params.model) qs.set("model", params.model);
    if (params.status) qs.set("status", params.status);
    if (params.time_range) qs.set("time_range", params.time_range);
    return requestJson<RequestsPageResponse>(`/api/requests?${qs.toString()}`);
  },
  getRequestDetail: (requestId: string) =>
    requestJson<RequestRecord>(`/api/requests/${encodeURIComponent(requestId)}`),
  getIncidents: (params?: { event_type?: string; severity?: string; limit?: number }) => {
    const qs = new URLSearchParams();
    if (params?.event_type) qs.set("event_type", params.event_type);
    if (params?.severity) qs.set("severity", params.severity);
    if (params?.limit) qs.set("limit", String(params.limit));
    return requestJson<{ items: IncidentRecord[]; total: number }>(
      `/api/incidents?${qs.toString()}`
    );
  },
  getSettings: () => requestJson<SettingsResponse>("/api/settings"),
  updateSettings: (payload: Record<string, unknown>, adminToken = "") =>
    requestJson<SettingsResponse>("/api/settings", {
      method: "PUT",
      headers: adminToken ? { "X-Admin-Token": adminToken } : undefined,
      body: JSON.stringify(payload),
    }),
  sendChat: (payload: {
    messages: Array<{ role: "user" | "assistant" | "system"; content: string }>;
    temperature?: number;
    max_tokens?: number;
  }) =>
    requestJson<ChatResponse>("/api/chat", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  simulateSlowdown: (adminToken: string, delaySeconds: number, target = "primary") =>
    requestJson<{ fault_injection: FaultInjectionStatus }>("/api/admin/simulate-slowdown", {
      method: "POST",
      headers: { "X-Admin-Token": adminToken },
      body: JSON.stringify({ delay_seconds: delaySeconds, target }),
    }),
  simulateErrors: (adminToken: string, errorRate: number, httpStatus = 503, target = "primary") =>
    requestJson<{ fault_injection: FaultInjectionStatus }>("/api/admin/simulate-errors", {
      method: "POST",
      headers: { "X-Admin-Token": adminToken },
      body: JSON.stringify({ error_rate: errorRate, http_status: httpStatus, target }),
    }),
  resetFaults: (adminToken: string, resetRouter = false) =>
    requestJson<{ fault_injection: FaultInjectionStatus; routing: RoutingStatus }>(
      "/api/admin/reset",
      {
        method: "POST",
        headers: { "X-Admin-Token": adminToken },
        body: JSON.stringify({ reset_router: resetRouter }),
      }
    ),
};
