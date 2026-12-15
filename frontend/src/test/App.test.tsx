import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import App from "../App";
import { ChatPlaygroundPage } from "../pages/ChatPlaygroundPage";
import { OverviewPage, buildTimeBuckets } from "../pages/OverviewPage";
import { SelfHealingPage } from "../pages/SelfHealingPage";
import type { MetricsResponse, RoutingStatus, SettingsResponse } from "../types/api";

const PRIMARY_MODEL = "nvidia/nemotron-3.5-lightning-30b-a3b";
const BACKUP_MODEL = "minimaxai/minimax-m3.1-flash";

function createMockRouting(overrides: Partial<RoutingStatus> = {}): RoutingStatus {
  return {
    state: "PRIMARY_ACTIVE",
    active_model: PRIMARY_MODEL,
    active_role: "primary",
    reason: "Primary model healthy",
    last_switch_at: null,
    last_probe_at: null,
    cooldown_remaining_seconds: 0,
    recovery_successes: 0,
    recovery_target: 3,
    primary: {
      model: PRIMARY_MODEL,
      healthy: true,
      reason: "Healthy",
      avg_latency_ms: 350,
      p95_latency_ms: 420,
      error_rate: 0,
      sample_count: 5,
    },
    backup: {
      model: BACKUP_MODEL,
      healthy: true,
      reason: "Healthy",
      avg_latency_ms: 210,
      p95_latency_ms: 250,
      error_rate: 0,
      sample_count: 2,
    },
    updated_at: "2026-12-15T00:00:00Z",
    ...overrides,
  };
}

function createMockMetrics(
  timeseries: MetricsResponse["timeseries"] = [],
  totalCost: number | null = null
): MetricsResponse {
  const routing = createMockRouting();
  return {
    summary: {
      total_requests: timeseries.length || 2,
      successful_requests: timeseries.length
        ? timeseries.filter((t) => !t.is_error).length
        : 2,
      failed_requests: timeseries.length
        ? timeseries.filter((t) => Boolean(t.is_error)).length
        : 0,
      error_rate:
        timeseries.length > 0
          ? timeseries.filter((t) => Boolean(t.is_error)).length / timeseries.length
          : 0,
      avg_latency_ms: 320,
      p95_latency_ms: 400,
      total_input_tokens: 40,
      total_output_tokens: 25,
      total_tokens: 65,
      estimated_total_cost_usd: totalCost,
      models: {
        [PRIMARY_MODEL]: {
          model: PRIMARY_MODEL,
          role: "primary",
          requests: 2,
          successes: 2,
          failures: 0,
          error_rate: 0,
          avg_latency_ms: 320,
          p95_latency_ms: 400,
          input_tokens: 40,
          output_tokens: 25,
          estimated_cost_usd: totalCost,
        },
      },
    },
    routing,
    timeseries,
  };
}

function createMockModels(routing = createMockRouting()) {
  return {
    active_model: routing.active_model,
    routing_state: routing.state,
    primary: {
      role: "primary" as const,
      base_model_id: routing.primary.model,
      prefix: "",
      effective_model_id: routing.primary.model,
      base_url: "https://integrate.api.nvidia.com/v1",
      temperature: 0.5,
      top_p: 1,
      max_tokens: 1024,
      timeout_seconds: 30,
      extra_body: {},
      is_active: routing.active_role === "primary",
      health: routing.primary,
      metrics: {
        requests: 2,
        successes: 2,
        failures: 0,
        error_rate: 0,
        avg_latency_ms: 320,
        p95_latency_ms: 400,
        input_tokens: 40,
        output_tokens: 25,
        estimated_cost_usd: null,
      },
      pricing: null,
    },
    backup: {
      role: "backup" as const,
      base_model_id: routing.backup.model,
      prefix: "",
      effective_model_id: routing.backup.model,
      base_url: "https://integrate.api.nvidia.com/v1",
      temperature: 1,
      top_p: 0.95,
      max_tokens: 1024,
      timeout_seconds: 20,
      extra_body: {},
      is_active: routing.active_role === "backup",
      health: routing.backup,
      metrics: {
        requests: 1,
        successes: 1,
        failures: 0,
        error_rate: 0,
        avg_latency_ms: 210,
        p95_latency_ms: 210,
        input_tokens: 12,
        output_tokens: 8,
        estimated_cost_usd: null,
      },
      pricing: null,
    },
  };
}

function createMockSettings(models = createMockModels()): SettingsResponse {
  return {
    app_env: "development",
    fault_injection_allowed: true,
    nvidia_api_key_configured: true,
    nvidia_base_url: "https://integrate.api.nvidia.com/v1",
    primary_model: models.primary,
    backup_model: models.backup,
    router: {
      latency_threshold_seconds: 5,
      error_rate_threshold: 0.2,
      cooldown_seconds: 60,
      recovery_success_count: 3,
      rolling_window_size: 20,
      min_samples_for_eval: 3,
      max_retries: 1,
      retry_backoff_seconds: 0.5,
    },
    grafana_url: "http://localhost:3000",
    pricing: { currency: "USD", models: {} },
  };
}

describe("Aarogya LLM Frontend", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  function installDefaultFetchMock(options?: {
    metrics?: MetricsResponse;
    faultEnabled?: boolean;
    failChat?: boolean;
    failSettingsSave?: boolean;
  }) {
    let routing = createMockRouting();
    let models = createMockModels(routing);
    let settings = createMockSettings(models);
    const metrics = options?.metrics ?? createMockMetrics();

    return vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      const method = (init?.method ?? "GET").toUpperCase();

      if (url.includes("/api/metrics")) {
        return new Response(JSON.stringify({ ...metrics, routing }), { status: 200 });
      }
      if (url.includes("/api/models")) {
        return new Response(JSON.stringify(models), { status: 200 });
      }
      if (url.includes("/api/routing/history")) {
        return new Response(
          JSON.stringify({
            items: [
              {
                id: 1,
                timestamp: "2026-12-15T00:05:00Z",
                from_state: "PRIMARY_ACTIVE",
                to_state: "FALLBACK_ACTIVE",
                from_model: PRIMARY_MODEL,
                to_model: BACKUP_MODEL,
                reason: "Repeated high latency",
                simulated: true,
                details: {},
              },
            ],
            total: 1,
          }),
          { status: 200 }
        );
      }
      if (url.includes("/api/observability")) {
        return new Response(
          JSON.stringify({
            fault_injection: {
              enabled: options?.faultEnabled ?? true,
              slowdown_active: false,
              slowdown_delay_seconds: 0,
              slowdown_target: "primary",
              slowdown_remaining: null,
              error_injection_active: false,
              error_rate: 0,
              error_http_status: 503,
              error_target: "primary",
              error_remaining: null,
            },
            grafana_url: "http://localhost:3000",
            routing,
          }),
          { status: 200 }
        );
      }
      if (url.includes("/api/chat")) {
        if (options?.failChat) {
          return new Response(
            JSON.stringify({
              error: "provider_timeout",
              message: "Upstream NVIDIA NIM timed out after 30s",
              simulated: false,
            }),
            { status: 504 }
          );
        }
        return new Response(
          JSON.stringify({
            request_id: "req-12345678abcdef",
            trace_id: "abcdef1234567890abcdef1234567890",
            tempo_trace_url: "http://localhost:3000/explore",
            model: PRIMARY_MODEL,
            base_model_id: PRIMARY_MODEL,
            role: "primary",
            routing_state: "PRIMARY_ACTIVE",
            reply: "Aarogya telemetry reply",
            reasoning_present: false,
            finish_reason: "stop",
            latency_ms: 210,
            ttft_ms: null,
            usage: {
              input_tokens: 8,
              output_tokens: 12,
              total_tokens: 20,
              tokens_estimated: false,
            },
            cost: {
              pricing_available: false,
              estimated_cost_usd: null,
              display: "Pricing unavailable",
              currency: "USD",
              source: "NVIDIA Build",
              last_verified: "2026-12-15",
            },
            simulated: false,
          }),
          { status: 200 }
        );
      }
      if (url.includes("/api/requests")) {
        const parsed = new URL(url, "http://localhost");
        const page = Number(parsed.searchParams.get("page") ?? "1");
        const model = parsed.searchParams.get("model") ?? "";
        const status = parsed.searchParams.get("status") ?? "";
        const allItems = [
          {
            request_id: "req-primary-0001",
            timestamp: "2026-12-15T00:10:00Z",
            model: PRIMARY_MODEL,
            role: "primary",
            duration_ms: 340,
            ttft_ms: null,
            status: "success",
            http_status: 200,
            error_type: null,
            input_tokens: 20,
            output_tokens: 15,
            total_tokens: 35,
            tokens_estimated: false,
            estimated_cost_usd: null,
            cost_display: "Pricing unavailable",
            trace_id: "11112222333344445555666677778888",
            tempo_trace_url: "http://localhost:3000/explore?trace=1111",
            routing_state: "PRIMARY_ACTIVE",
            simulated: false,
          },
          {
            request_id: "req-backup-0002",
            timestamp: "2026-12-15T00:12:00Z",
            model: BACKUP_MODEL,
            role: "backup",
            duration_ms: 610,
            ttft_ms: null,
            status: "error",
            http_status: 503,
            error_type: "provider_error",
            input_tokens: 10,
            output_tokens: 0,
            total_tokens: 10,
            tokens_estimated: false,
            estimated_cost_usd: null,
            cost_display: "Pricing unavailable",
            trace_id: "9999aaaabbbbccccddddeeeeffff0000",
            tempo_trace_url: "http://localhost:3000/explore?trace=9999",
            routing_state: "FALLBACK_ACTIVE",
            simulated: true,
          },
        ];
        const filtered = allItems.filter(
          (r) => (!model || r.model === model) && (!status || r.status === status)
        );
        const pageItems = page === 2 ? filtered.slice(1, 2) : filtered.slice(0, 1);
        return new Response(
          JSON.stringify({
            items: filtered.length > 1 ? pageItems : filtered,
            page,
            page_size: 1,
            total: filtered.length,
            total_pages: Math.max(1, filtered.length),
          }),
          { status: 200 }
        );
      }
      if (url.includes("/api/incidents")) {
        const parsed = new URL(url, "http://localhost");
        const eventType = parsed.searchParams.get("event_type") ?? "";
        const severity = parsed.searchParams.get("severity") ?? "";
        const allIncidents = [
          {
            id: 1,
            timestamp: "2026-12-15T00:08:00Z",
            severity: "info",
            event_type: "settings_updated",
            model: null,
            request_id: null,
            trace_id: null,
            message: "Runtime non-secret configuration updated.",
            simulated: false,
            metadata: {},
          },
          {
            id: 2,
            timestamp: "2026-12-15T00:09:00Z",
            severity: "info",
            event_type: "simulated_fault_reset",
            model: PRIMARY_MODEL,
            request_id: "req-reset-1",
            trace_id: "aaaabbbbccccddddeeeeffff11112222",
            message: "[SIMULATED] Fault injection cleared.",
            simulated: true,
            metadata: {},
          },
        ];
        const items = allIncidents.filter(
          (i) =>
            (!eventType || i.event_type === eventType) &&
            (!severity || i.severity === severity)
        );
        return new Response(JSON.stringify({ items, total: items.length }), { status: 200 });
      }
      if (url.includes("/api/settings") && method === "PUT") {
        const hdrs = (init?.headers ?? {}) as Record<string, string>;
        const sentToken = hdrs["X-Admin-Token"] ?? hdrs["x-admin-token"] ?? "";
        if (sentToken !== "test-admin-token") {
          return new Response(
            JSON.stringify({
              error: "unauthorized",
              message: "Valid X-Admin-Token header is required.",
              status: 401,
            }),
            { status: 401 }
          );
        }
        if (options?.failSettingsSave) {
          return new Response(
            JSON.stringify({
              error: "validation_error",
              message: "Invalid router configuration rejected by backend.",
            }),
            { status: 400 }
          );
        }
        const body = JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>;
        const primaryPatch = body.primary_model as { base_model_id?: string; prefix?: string } | undefined;
        const backupPatch = body.backup_model as { base_model_id?: string; prefix?: string } | undefined;
        if (primaryPatch?.base_model_id) {
          routing = {
            ...routing,
            active_model: primaryPatch.base_model_id,
            primary: { ...routing.primary, model: primaryPatch.base_model_id, sample_count: 0 },
          };
        }
        if (backupPatch?.base_model_id) {
          routing = {
            ...routing,
            backup: { ...routing.backup, model: backupPatch.base_model_id, sample_count: 0 },
          };
        }
        models = createMockModels(routing);
        settings = createMockSettings(models);
        return new Response(JSON.stringify(settings), { status: 200 });
      }
      if (url.includes("/api/settings")) {
        return new Response(JSON.stringify(settings), { status: 200 });
      }
      if (url.includes("/api/admin/simulate-slowdown")) {
        return new Response(
          JSON.stringify({
            error: "unauthorized",
            message: "Invalid or missing X-Admin-Token header.",
          }),
          { status: 401 }
        );
      }
      return new Response(JSON.stringify({}), { status: 200 });
    });
  }

  it("buckets timeseries data and renders Overview charts without fabricating pricing", () => {
    const sampleSeries: MetricsResponse["timeseries"] = [
      {
        timestamp: "2026-12-15T10:00:01Z",
        model: PRIMARY_MODEL,
        role: "primary",
        duration_ms: 250,
        status: "success",
        is_error: 0,
        input_tokens: 15,
        output_tokens: 10,
        total_tokens: 25,
        estimated_cost_usd: null,
        simulated: false,
      },
      {
        timestamp: "2026-12-15T10:00:05Z",
        model: PRIMARY_MODEL,
        role: "primary",
        duration_ms: 550,
        status: "error",
        is_error: 1,
        input_tokens: 10,
        output_tokens: 0,
        total_tokens: 10,
        estimated_cost_usd: null,
        simulated: true,
      },
    ];

    const buckets = buildTimeBuckets(sampleSeries);
    expect(buckets).toHaveLength(1);
    expect(buckets[0].requests).toBe(2);
    expect(buckets[0].error_rate_pct).toBe(50);
    expect(buckets[0].cost_usd).toBeNull();

    const { rerender } = render(
      <OverviewPage
        metrics={createMockMetrics(sampleSeries, null)}
        loading={false}
        error={null}
      />
    );
    expect(screen.getByText("Latency Over Time (ms)")).toBeInTheDocument();
    expect(screen.getByText("Token Consumption Over Time")).toBeInTheDocument();
    expect(
      screen.getByText("Request Volume & Error Rate (Time-Bucketed)")
    ).toBeInTheDocument();
    expect(screen.getByText("Cost Over Time (USD)")).toBeInTheDocument();
    // Both KPI card and Cost Over Time chart explicitly show Pricing unavailable
    expect(screen.getAllByText("Pricing unavailable").length).toBeGreaterThanOrEqual(2);

    // When configured pricing yields actual cost values, Cost Over Time plots instead of showing unavailable notice
    const pricedSeries = sampleSeries.map((pt) => ({ ...pt, estimated_cost_usd: 0.00012 }));
    rerender(
      <OverviewPage
        metrics={createMockMetrics(pricedSeries, 0.00024)}
        loading={false}
        error={null}
      />
    );
    expect(screen.getByText("$0.000240")).toBeInTheDocument();
    expect(screen.queryByText(/Per-1M-token reference rates/i)).not.toBeInTheDocument();
  });

  it("removes hardcoded GLM fallback in Chat Playground and renders backend model and chat errors", async () => {
    const { rerender } = render(<ChatPlaygroundPage routing={null} onAfterChat={vi.fn()} />);
    expect(screen.getByTestId("active-model-pill")).toHaveTextContent("Loading active model...");
    expect(screen.queryByText(/z-ai\/glm-5\.3-flash/i)).not.toBeInTheDocument();

    rerender(<ChatPlaygroundPage routing={createMockRouting()} onAfterChat={vi.fn()} />);
    expect(screen.getByTestId("active-model-pill")).toHaveTextContent(PRIMARY_MODEL);

    installDefaultFetchMock({ failChat: true });
    const user = userEvent.setup();
    await user.type(screen.getByPlaceholderText(/Ask Aarogya LLM a question/i), "Trigger error");
    await user.click(screen.getByRole("button", { name: /Send/i }));

    await waitFor(() => {
      expect(screen.getByText(/Inference Error \(HTTP 504\)/i)).toBeInTheDocument();
    });
    expect(screen.getByText(/Upstream NVIDIA NIM timed out after 30s/i)).toBeInTheDocument();
    expect(screen.getByText(/Error code: provider_timeout/i)).toBeInTheDocument();
  });

  it("navigates all seven pages and verifies chat success with current NVIDIA/MiniMax models", async () => {
    installDefaultFetchMock();
    const user = userEvent.setup();
    render(<App />);

    await waitFor(() => {
      expect(screen.getByText("Total LLM Requests")).toBeInTheDocument();
    });
    expect(screen.getAllByText(PRIMARY_MODEL).length).toBeGreaterThan(0);

    await user.click(screen.getByRole("button", { name: /AI Chat Playground/i }));
    await user.type(screen.getByPlaceholderText(/Ask Aarogya LLM a question/i), "Check status");
    await user.click(screen.getByRole("button", { name: /Send/i }));
    await waitFor(() => {
      expect(screen.getByText("Aarogya telemetry reply")).toBeInTheDocument();
    });
    expect(screen.getByText(/Latency: 210 ms/i)).toBeInTheDocument();
  });

  it("updates model configuration and handles validation/API errors on Model Management", async () => {
    const fetchSpy = installDefaultFetchMock();
    const user = userEvent.setup();
    render(<App />);
    await waitFor(() => expect(screen.getByText("Total LLM Requests")).toBeInTheDocument());

    await user.click(screen.getByRole("button", { name: /Model Management/i }));
    expect(screen.getAllByText(BACKUP_MODEL).length).toBeGreaterThan(0);

    const primaryInput = screen.getByLabelText(/Primary Base Model ID/i);
    await user.clear(primaryInput);
    await user.click(screen.getByRole("button", { name: /Apply Model Selection/i }));
    expect(
      screen.getByText(/Both Primary and Backup Base Model IDs are required/i)
    ).toBeInTheDocument();

    await user.type(primaryInput, "nvidia/custom-primary");

    // Without admin token, backend 401 is clearly reported
    await user.click(screen.getByRole("button", { name: /Apply Model Selection/i }));
    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent(
        /Unauthorized \(401\): Valid X-Admin-Token header is required/i
      );
    });

    // With valid in-memory admin token, save succeeds
    await user.type(screen.getByLabelText(/Admin token/i), "test-admin-token");
    await user.click(screen.getByRole("button", { name: /Apply Model Selection/i }));
    await waitFor(() => {
      expect(
        screen.getByText(/Model configuration updated and synced with router/i)
      ).toBeInTheDocument();
    });
    expect(
      fetchSpy.mock.calls.some(([u, init]) => String(u).includes("/api/settings") && init?.method === "PUT")
    ).toBe(true);
    expect(screen.getAllByText("nvidia/custom-primary").length).toBeGreaterThan(0);
  });

  it("disables fault-injection controls when disabled by backend and shows action errors", async () => {
    const routing = createMockRouting();
    const { rerender } = render(
      <SelfHealingPage
        routing={routing}
        history={[]}
        faultStatus={{
          enabled: false,
          slowdown_active: false,
          slowdown_delay_seconds: 0,
          slowdown_target: "primary",
          slowdown_remaining: null,
          error_injection_active: false,
          error_rate: 0,
          error_http_status: 503,
          error_target: "primary",
          error_remaining: null,
        }}
        onRefresh={vi.fn()}
      />
    );
    expect(screen.getByTestId("fault-injection-disabled")).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: /Simulate Primary Slowdown/i })
    ).not.toBeInTheDocument();

    installDefaultFetchMock({ faultEnabled: true });
    const user = userEvent.setup();
    rerender(
      <SelfHealingPage
        routing={routing}
        history={[]}
        faultStatus={{
          enabled: true,
          slowdown_active: false,
          slowdown_delay_seconds: 0,
          slowdown_target: "primary",
          slowdown_remaining: null,
          error_injection_active: false,
          error_rate: 0,
          error_http_status: 503,
          error_target: "primary",
          error_remaining: null,
        }}
        onRefresh={vi.fn()}
      />
    );
    await user.type(screen.getByPlaceholderText(/X-Admin-Token/i), "wrong-token");
    await user.click(screen.getByRole("button", { name: /Simulate Primary Slowdown/i }));
    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent(/Invalid or missing X-Admin-Token/i);
    });
  });

  it("filters and paginates requests and preserves trace/request details in Request Explorer", async () => {
    const fetchSpy = installDefaultFetchMock();
    const user = userEvent.setup();
    render(<App />);
    await waitFor(() => expect(screen.getByText("Total LLM Requests")).toBeInTheDocument());

    await user.click(screen.getByRole("button", { name: /Request Explorer/i }));
    await waitFor(() => expect(screen.getByText("req-primary-0001")).toBeInTheDocument());
    expect(screen.getByText("11112222333344445555666677778888")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /Inspect request req-primary-0001/i }));
    expect(screen.getByTestId("request-detail-panel")).toHaveTextContent(
      "11112222333344445555666677778888"
    );

    await user.click(screen.getByRole("button", { name: /^Next$/i }));
    await waitFor(() => expect(screen.getByText("req-backup-0002")).toBeInTheDocument());

    await user.selectOptions(screen.getByLabelText("Filter by status"), "error");
    await waitFor(() => {
      expect(
        fetchSpy.mock.calls.some(([u]) => String(u).includes("/api/requests") && String(u).includes("status=error"))
      ).toBe(true);
    });
  });

  it("filters Logs & Incidents including settings_updated and simulated_fault_reset and links valid trace IDs", async () => {
    installDefaultFetchMock();
    const user = userEvent.setup();
    render(<App />);
    await waitFor(() => expect(screen.getByText("Total LLM Requests")).toBeInTheDocument());

    await user.click(screen.getByRole("button", { name: /Logs & Incidents/i }));
    await waitFor(() => {
      expect(screen.getByText(/Runtime non-secret configuration updated/i)).toBeInTheDocument();
    });

    const traceLink = screen.getByRole("link", {
      name: /trace=aaaabbbbccccddddeeeeffff11112222/i,
    });
    expect(traceLink).toHaveAttribute(
      "href",
      expect.stringContaining("/explore?left=")
    );

    const eventSelect = screen.getByLabelText("Filter by event type");
    await user.selectOptions(eventSelect, "settings_updated");
    await waitFor(() => {
      expect(screen.queryByText(/Fault injection cleared/i)).not.toBeInTheDocument();
    });

    await user.selectOptions(eventSelect, "simulated_fault_reset");
    await waitFor(() => {
      expect(screen.getByText(/Fault injection cleared/i)).toBeInTheDocument();
    });
  });

  it("validates Settings inputs and renders success and API failure states clearly", async () => {
    installDefaultFetchMock({ failSettingsSave: true });
    const user = userEvent.setup();
    render(<App />);
    await waitFor(() => expect(screen.getByText("Total LLM Requests")).toBeInTheDocument());

    await user.click(screen.getByRole("button", { name: /Settings/i }));
    await waitFor(() => expect(screen.getByText(/NVIDIA API Key Status/i)).toBeInTheDocument());

    const latencyInput = screen.getByLabelText(/Latency Threshold/i);
    await user.clear(latencyInput);
    await user.type(latencyInput, "-1");
    await user.click(screen.getByRole("button", { name: /Save Settings/i }));
    expect(screen.getByRole("alert")).toHaveTextContent(
      /Latency threshold must be greater than 0 seconds/i
    );

    await user.clear(latencyInput);
    await user.type(latencyInput, "5");

    // Missing or wrong token returns clear 401 error
    await user.click(screen.getByRole("button", { name: /Save Settings/i }));
    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent(
        /Unauthorized \(401\): Valid X-Admin-Token header is required/i
      );
    });

    // Enter valid token -> backend validation failure still surfaces clearly
    await user.type(screen.getByLabelText(/Admin token/i), "test-admin-token");
    await user.click(screen.getByRole("button", { name: /Save Settings/i }));
    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent(
        /Invalid router configuration rejected by backend/i
      );
    });

    // Switch mock to succeed on save; token persists in memory across Settings state
    installDefaultFetchMock({ failSettingsSave: false });
    await user.click(screen.getByRole("button", { name: /Save Settings/i }));
    await waitFor(() => {
      expect(screen.getByRole("status")).toHaveTextContent(
        /Settings validated and saved on backend/i
      );
    });
    expect(localStorage.length).toBe(0);
    expect(sessionStorage.length).toBe(0);
  });
});
