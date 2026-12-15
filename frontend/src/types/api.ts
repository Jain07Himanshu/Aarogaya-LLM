export type RoutingState =
  | "PRIMARY_ACTIVE"
  | "FALLBACK_ACTIVE"
  | "RECOVERY_CHECK"
  | "PRIMARY_RESTORED";

export interface ModelHealthSnapshot {
  model: string;
  healthy: boolean;
  reason: string;
  avg_latency_ms: number;
  p95_latency_ms: number;
  error_rate: number;
  sample_count: number;
}

export interface RoutingStatus {
  state: RoutingState;
  active_model: string;
  active_role: "primary" | "backup";
  reason: string;
  last_switch_at: string | null;
  last_probe_at: string | null;
  cooldown_remaining_seconds: number;
  recovery_successes: number;
  recovery_target: number;
  primary: ModelHealthSnapshot;
  backup: ModelHealthSnapshot;
  updated_at: string;
}

export interface ModelStats {
  model: string;
  role: string;
  requests: number;
  successes: number;
  failures: number;
  error_rate: number;
  avg_latency_ms: number;
  p95_latency_ms: number;
  input_tokens: number;
  output_tokens: number;
  estimated_cost_usd: number | null;
}

export interface MetricsSummary {
  total_requests: number;
  successful_requests: number;
  failed_requests: number;
  error_rate: number;
  avg_latency_ms: number;
  p95_latency_ms: number;
  total_input_tokens: number;
  total_output_tokens: number;
  total_tokens: number;
  estimated_total_cost_usd: number | null;
  models: Record<string, ModelStats>;
}

export interface TimeseriesPoint {
  timestamp: string;
  model: string;
  role: string;
  duration_ms: number;
  status: string;
  is_error: number;
  input_tokens: number;
  output_tokens: number;
  total_tokens: number;
  estimated_cost_usd: number | null;
  simulated: boolean;
}

export interface MetricsResponse {
  summary: MetricsSummary;
  routing: RoutingStatus;
  timeseries: TimeseriesPoint[];
}

export interface ModelConfigPublic {
  role: "primary" | "backup";
  base_model_id: string;
  prefix: string;
  effective_model_id: string;
  base_url: string;
  temperature: number | null;
  top_p: number | null;
  max_tokens: number | null;
  timeout_seconds: number;
  extra_body: Record<string, unknown>;
}

export interface PricingInfo {
  input_price_per_1m_usd: number | null;
  output_price_per_1m_usd: number | null;
  source: string;
  last_verified: string;
  notes?: string;
}

export interface ModelInventoryEntry extends ModelConfigPublic {
  is_active: boolean;
  health: ModelHealthSnapshot;
  metrics: {
    requests: number;
    successes: number;
    failures: number;
    error_rate: number;
    avg_latency_ms: number;
    p95_latency_ms: number;
    input_tokens: number;
    output_tokens: number;
    estimated_cost_usd: number | null;
  };
  pricing: PricingInfo | null;
}

export interface ModelsResponse {
  active_model: string;
  routing_state: RoutingState;
  primary: ModelInventoryEntry;
  backup: ModelInventoryEntry;
}

export interface ChatResponse {
  request_id: string;
  trace_id: string;
  tempo_trace_url: string;
  model: string;
  base_model_id: string;
  role: "primary" | "backup";
  routing_state: RoutingState;
  reply: string;
  reasoning_present: boolean;
  finish_reason: string | null;
  latency_ms: number;
  ttft_ms: number | null;
  usage: {
    input_tokens: number;
    output_tokens: number;
    total_tokens: number;
    tokens_estimated: boolean;
  };
  cost: {
    pricing_available: boolean;
    estimated_cost_usd: number | null;
    display: string;
    currency: string;
    source: string;
    last_verified: string;
  };
  simulated: boolean;
}

export interface RequestRecord {
  request_id: string;
  timestamp: string;
  model: string;
  role: string;
  duration_ms: number;
  ttft_ms: number | null;
  status: string;
  http_status: number;
  error_type: string | null;
  input_tokens: number;
  output_tokens: number;
  total_tokens: number;
  tokens_estimated: boolean;
  estimated_cost_usd: number | null;
  cost_display: string;
  trace_id: string;
  tempo_trace_url: string;
  routing_state: RoutingState;
  simulated: boolean;
}

export interface RequestsPageResponse {
  items: RequestRecord[];
  page: number;
  page_size: number;
  total: number;
  total_pages: number;
}

export interface RoutingHistoryEvent {
  id: number;
  timestamp: string;
  from_state: string;
  to_state: string;
  from_model: string;
  to_model: string;
  reason: string;
  simulated: boolean;
  details: Record<string, unknown>;
}

export interface IncidentRecord {
  id: number;
  timestamp: string;
  severity: string;
  event_type: string;
  model: string | null;
  request_id: string | null;
  trace_id: string | null;
  message: string;
  simulated: boolean;
  metadata: Record<string, unknown>;
}

export interface FaultInjectionStatus {
  enabled: boolean;
  slowdown_active: boolean;
  slowdown_delay_seconds: number;
  slowdown_target: string;
  slowdown_remaining: number | null;
  error_injection_active: boolean;
  error_rate: number;
  error_http_status: number;
  error_target: string;
  error_remaining: number | null;
}

export interface SettingsResponse {
  app_env: string;
  fault_injection_allowed: boolean;
  nvidia_api_key_configured: boolean;
  nvidia_base_url: string;
  primary_model: ModelConfigPublic;
  backup_model: ModelConfigPublic;
  router: {
    latency_threshold_seconds: number;
    error_rate_threshold: number;
    cooldown_seconds: number;
    recovery_success_count: number;
    rolling_window_size: number;
    min_samples_for_eval: number;
    max_retries: number;
    retry_backoff_seconds: number;
  };
  grafana_url: string;
  pricing: {
    currency: string;
    models: Record<string, PricingInfo>;
  };
}
