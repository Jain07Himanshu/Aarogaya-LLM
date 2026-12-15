# Aarogya LLM — API Reference

Base URL: `http://localhost:5000`

All JSON endpoints enforce Pydantic validation, omit API keys/secrets, and emit request-scoped telemetry without storing prompt or conversation text in logs, metrics, or SQLite.

---

## 1. Inference & Chat

### `POST /api/chat`
Send a prompt or OpenAI-style conversation messages through `ModelRouter`.

**Request Body:**
```json
{
  "prompt": "Summarize why p95 latency matters for LLM apps.",
  "temperature": null,
  "max_tokens": null,
  "stream": false
}
```
*(Provide either non-empty `"prompt"` or `"messages": [{"role": "user" | "assistant" | "system", "content": "..."}]`.)*

**Response (`200 OK`):**
```json
{
  "request_id": "uuid",
  "trace_id": "32-hex-otel-trace-id",
  "tempo_trace_url": "http://localhost:3000/explore?...",
  "model": "nvidia/nemotron-3.5-lightning-30b-a3b",
  "base_model_id": "nvidia/nemotron-3.5-lightning-30b-a3b",
  "role": "primary",
  "routing_state": "PRIMARY_ACTIVE",
  "reply": "...",
  "reasoning_present": false,
  "finish_reason": "stop",
  "latency_ms": 420.5,
  "ttft_ms": null,
  "usage": {
    "input_tokens": 18,
    "output_tokens": 42,
    "total_tokens": 60,
    "tokens_estimated": false
  },
  "cost": {
    "pricing_available": false,
    "estimated_cost_usd": null,
    "display": "Pricing unavailable",
    "currency": "USD",
    "source": "NVIDIA Build Hosted NIM",
    "last_verified": "2026-12-15"
  },
  "simulated": false
}
```

---

## 2. Health, Models & Routing

- `GET /api/health` — Backend readiness, `nvidia_api_key_configured` boolean, `app_env`, `active_model`, `routing_state`, and `primary_healthy` / `backup_healthy`.
- `GET /api/models` — Detailed Primary (`nvidia/nemotron-3.5-lightning-30b-a3b`) and Backup (`minimaxai/minimax-m3.1-flash`) configuration, `is_active` state, rolling-window health snapshot, aggregate metrics, and pricing status.
- `GET /api/routing/status` — Current routing state (`PRIMARY_ACTIVE`, `FALLBACK_ACTIVE`, `RECOVERY_CHECK`, `PRIMARY_RESTORED`), `active_model`, `active_role`, `cooldown_remaining_seconds`, `recovery_successes`, `recovery_target`, and primary/backup health snapshots (with nearest-rank `p95_latency_ms`).
- `GET /api/routing/history?limit=50` — Chronological model switch, recovery, and config-sync transitions (`limit` 1–200).

---

## 3. Telemetry, Requests & Incidents

- `GET /metrics` — Prometheus exposition endpoint scraped by Prometheus (`/metrics` every 5s in `prometheus.yml`).
- `GET /api/metrics` — Aggregate JSON `summary` (nearest-rank `p95_latency_ms`), live `routing` status, and chronological `timeseries`.
- `GET /api/observability` — OTel status, `service_name`, `grafana_url`, `tempo_explore_url`, `fault_injection` state, `routing`, and `summary`.
- `GET /api/requests?page=1&page_size=20&model=&status=&time_range=all` — Paginated request metadata (`time_range` supports `all`, `15m`, `1h`, `6h`, `24h`; never stores prompts/replies) with `tempo_trace_url`.
- `GET /api/requests/{request_id}` — Single request record with `tempo_trace_url` (`404` if not found).
- `GET /api/incidents?event_type=&severity=&limit=100` — Structured incidents (`limit` 1–500). Supported `event_type` values include:
  - `model_api_error`
  - `model_switch`
  - `recovery_event`
  - `backup_unhealthy`
  - `settings_updated`
  - `simulated_fault`
  - `simulated_fault_configured`
  - `simulated_fault_reset`

---

## 4. Settings & Persistence

- `GET /api/settings` — Publicly readable non-secret runtime configuration (`app_env`, `fault_injection_allowed`, `nvidia_api_key_configured`, `primary_model`, `backup_model`, `router`, `grafana_url`, and `pricing`).
- `PUT /api/settings` — **Requires header `X-Admin-Token: <ADMIN_TOKEN>`** (verified with `hmac.compare_digest`; returns `401` JSON if missing/invalid, and works in all environments regardless of `ENABLE_FAULT_INJECTION`).
  - Enforces Pydantic validation (finite numbers, non-negative pricing, and strict HTTPS allowlist validation for `base_url` matching `https://integrate.api.nvidia.com/v1`) before any write.
  - Updates are persisted atomically inside a SQLite transaction to the `runtime_settings` table (`runtime_config` and `model_pricing`) **before** updating in-memory config, `ModelRouter`, `HealthMonitor`, and `CostTracker`.
  - If validation or SQLite commit fails, no partial configuration is applied and `PUT /api/settings` returns `400 validation_error` or `500 persistence_error` without exposing database internals.
  - On backend startup, valid persisted settings and pricing are restored automatically; secrets (`NVIDIA_API_KEY`, `ADMIN_TOKEN`) remain environment-only.

---

## 5. Development-Only Fault Injection (Protected)

Requires header `X-Admin-Token: <ADMIN_TOKEN>`, verified using constant-time comparison (`hmac.compare_digest`); empty or unconfigured server tokens fail closed. Automatically returns `403 Forbidden` when `APP_ENV=production` or `ENABLE_FAULT_INJECTION=false` (`401 Unauthorized` if token is missing/invalid).

- `POST /api/admin/simulate-slowdown` — Body: `{"delay_seconds": 6.0, "target": "primary", "duration_requests": null}`
- `POST /api/admin/simulate-errors` — Body: `{"error_rate": 1.0, "http_status": 503, "target": "primary", "duration_requests": null}`
- `POST /api/admin/reset` — Body: `{"reset_router": false}` (clears injected faults; if `reset_router` is `true`, resets router state to `PRIMARY_ACTIVE`).

---

## 6. Structured JSON Errors & Rate Limiting

### Structured JSON Error Format
All HTTP errors (`400`, `401`, `403`, `404`, `405`, `413`, `429`) and unhandled server exceptions (`500`) return JSON rather than HTML error pages and never expose stack traces, API keys, or environment variables:
```json
{
  "error": "rate_limit_exceeded",
  "message": "Rate limit exceeded for chat endpoint. Retry after 12 seconds.",
  "status": 429
}
```

### Rate Limiting (`POST /api/chat`, `PUT /api/settings`, and `/api/admin/*`)
- **Defaults:** `CHAT_RATE_LIMIT_REQUESTS=30` per `CHAT_RATE_LIMIT_WINDOW_SECONDS=60`; `ADMIN_RATE_LIMIT_REQUESTS=10` per `ADMIN_RATE_LIMIT_WINDOW_SECONDS=60`.
- **Headers:** Rate-limited endpoints return `X-RateLimit-Limit`, `X-RateLimit-Remaining`, and `X-RateLimit-Reset` (`429` responses also include `Retry-After`).
- **IP Spoofing Protection:** `X-Forwarded-For` and `X-Real-IP` are ignored by default (`TRUSTED_PROXIES=""`). Only requests arriving from a configured `TRUSTED_PROXIES` IP/CIDR resolve forwarded hops (right-to-left, falling back to the peer IP if malformed).
- **Storage & Limitations:** Default `RATE_LIMIT_STORAGE=memory` uses a thread-safe bounded sliding-window LRU+TTL store (`RATE_LIMIT_MAX_KEYS=10000`). Because counters live in single-process memory, limits reset on container restart and are not shared across multiple horizontal backend replicas without substituting an external shared store (such as Redis).
