# Aarogya LLM — Architecture & Telemetry Flow Explanation

**Team:** Vada Pav Variables  
**Track:** Grafana Observatory Hackathon — Track 4: Observability for AI (Monitoring an LLM-Powered Application)  
**Source of Truth:** Verified directly against repository files (`backend/`, `frontend/`, `monitoring/`, `docker-compose.yml`, `.env.example`, and automated test suites).

---

## 1. Architectural Overview & Core Separation of Concerns

Aarogya LLM separates **request execution & autonomous self-healing** from **telemetry storage, visualization, and alerting**:

1. **Application & Control Plane (`frontend` + `backend` + `SQLite` + `NVIDIA Build NIM`):**
   - Users interact with the 7-page React + TypeScript console served by Nginx on port `3001` (`frontend/nginx.conf` proxies `/api/` and `/metrics` to `backend:5000`).
   - All LLM requests hit the Flask Doctor API (`backend:5000`), pass through bounded rate limiting, Pydantic V2 validation, and `ModelRouter` circuit-breaker routing, and invoke NVIDIA Build hosted inference (`https://integrate.api.nvidia.com/v1`) via the OpenAI Python SDK.
2. **Observability Pipeline (`OTel Collector` + `Prometheus` + `Tempo` + `Loki` + `Grafana`):**
   - **Metrics (Single Pipeline, Zero Duplication):** Flask exposes `GET /metrics` via `prometheus_client`. Prometheus (`prometheus:9090`) scrapes `backend:5000/metrics` directly every `5s`. OTel Collector does **not** run a metrics pipeline so Prometheus never ingests duplicate counters or histograms.
   - **Traces:** OpenTelemetry `TracerProvider` exports spans via OTLP gRPC (`otel-collector:4317`) to the OpenTelemetry Collector, which exports to Grafana Tempo (`tempo:4317`).
   - **Logs:** `StructuredLogger` writes sanitized JSON logs to stdout **and** ships structured log records via OpenTelemetry `LoggerProvider` (`otel-collector:4317`) using `otlphttp` to Grafana Loki (`http://loki:3100/otlp`).
3. **Grafana (`grafana:3000`) as Read-Only Visualization & Alerting Plane:**
   - Grafana reads Prometheus, Tempo, and Loki via provisioned datasources (`monitoring/grafana/provisioning/datasources/datasources.yaml`), displays 6 provisioned dashboards, and evaluates 6 alert rules (`monitoring/grafana/provisioning/alerting/alerts.yaml`).
   - **Critical Design Rule:** **Grafana does NOT control model switching.** `ModelRouter` inside `backend/router/model_router.py` evaluates rolling-window telemetry synchronously in memory so routing remains sub-millisecond and resilient even if Grafana or Prometheus restarts.

![Aarogya LLM System Architecture](Presentation_Assets/architecture_diagram.png)

---

## 2. Two Distinct Runtime Flows

### A. Inference & Self-Healing Data Flow
1. **Browser → Nginx (`:3001`) → Flask (`:5000`):** `POST /api/chat` enters `backend/routes/api.py`.
2. **Rate Limiting & Validation:** `_enforce_endpoint_rate_limit()` checks `BoundedMemoryRateLimitStore` (`30 req / 60s` per client IP for chat; `TRUSTED_PROXIES` governs forwarded-header handling). `ChatRequest` (Pydantic V2) validates non-empty `prompt` or `messages`, enforcing `MAX_REQUEST_BYTES` (`131072` bytes).
3. **Router Selection (`ModelRouter.route_chat`):** Under `threading.RLock`, selects either:
   - **Primary:** `nvidia/nemotron-3.5-lightning-30b-a3b` (`PRIMARY_MAX_TOKENS=1024`, `PRIMARY_TIMEOUT_SECONDS=30`) when state is `PRIMARY_ACTIVE` or `PRIMARY_RESTORED` (auto-advances to `PRIMARY_ACTIVE`), or
   - **Backup:** `minimaxai/minimax-m3.1-flash` (`BACKUP_MAX_TOKENS=1024`, `BACKUP_TIMEOUT_SECONDS=20`) when state is `FALLBACK_ACTIVE` or `RECOVERY_CHECK`.
4. **URL Allowlist & Inference (`NVIDIAInferenceClient`):** Defense-in-depth `validate_trusted_nvidia_base_url()` ensures `NVIDIA_API_KEY` is only ever sent to `https://integrate.api.nvidia.com/v1` (HTTPS, port `443`, no embedded credentials/query/fragment). In development (`ENABLE_FAULT_INJECTION=true` and `APP_ENV != production`), `FaultInjector` can apply controlled slowdown/errors marked explicitly with `simulated=True`.
5. **Accounting, Persistence & Safe Telemetry:**
   - `CostTracker` computes cost from provider-reported `usage` tokens and explicitly configured USD rates in SQLite / `backend/config/pricing.json` (`"Pricing unavailable"` when null).
   - `TelemetryStore` writes request metadata (`request_id`, `trace_id`, `model`, `duration_ms`, tokens, cost, status, `simulated`) to SQLite (`backend/data/aarogya.db`). **Prompts and model completions are never persisted to SQLite, Prometheus labels, OTel span attributes, or Loki logs.**

### B. Telemetry & Cross-Signal Correlation Flow
1. **Six OpenTelemetry Spans per Chat Request:**
   - `incoming_request` (started in `routes/api.py`)
   - `model_selection` (`ModelRouter`)
   - `llm_inference` (`ModelRouter` — client-side span wrapping NVIDIA NIM API roundtrip; internal NVIDIA GPU execution spans are not exposed by hosted NIM)
   - `token_accounting` (`routes/api.py`)
   - `cost_calculation` (`routes/api.py`)
   - `response_completion` (`routes/api.py`)
   *(Background / cooldown checks emit isolated `recovery_probe` and `backup_health_probe` spans.)*
2. **Prometheus Custom Metrics (`backend/observability/metrics.py`):**
   - Counters: `llm_requests_total`, `llm_input_tokens_total`, `llm_output_tokens_total`, `llm_errors_total`, `llm_estimated_cost_usd_total` (registered as `llm_estimated_cost_usd`), `llm_model_switch_total`, `llm_fallback_requests_total`
   - Histogram: `llm_request_duration_seconds`
   - Gauge: `llm_model_health` (`role="primary" | "backup"`, `1` or `0`)
   - High-cardinality guard: `request_id`, `user_id`, and prompt text are never used as Prometheus labels; they live in Tempo trace attributes and Loki structured logs.
3. **Trace ↔ Log Correlation (`datasources.yaml`):**
   - Frontend Request Explorer & Chat Playground build direct Grafana Explore links (`tempo_trace_url`) using the 32-hex `trace_id`.
   - Grafana Tempo is provisioned with `tracesToLogsV2` (`datasourceUid: loki`) matching `trace_id` / `service_name`.
   - Grafana Loki is provisioned with `derivedFields` regex matching `"trace_id":"([a-f0-9]+)"` (`datasourceUid: tempo`), allowing one-click pivoting in either direction.

![Telemetry and Correlation Pipeline](Presentation_Assets/telemetry_correlation_pipeline.png)

---

## 3. Autonomous Self-Healing State Machine

`ModelRouter` (`backend/router/model_router.py`) and `HealthMonitor` (`backend/health/health_monitor.py`) manage four states inside a thread-safe `threading.RLock`:

| State | Active Target | Entry Trigger | Exit / Recovery Behavior |
| :--- | :--- | :--- | :--- |
| `PRIMARY_ACTIVE` | Primary (`nvidia/nemotron-3.5-lightning-30b-a3b`) | Startup default or completed recovery | Moves to `FALLBACK_ACTIVE` when `MIN_SAMPLES_FOR_EVAL=3` is met and rolling window (`ROLLING_WINDOW_SIZE=20`) shows unhealthy primary (`>=2` errors with `error_rate > 0.20`, OR `>=2` slow samples with `nearest-rank p95 > 5.0s` or `avg > 5.0s`). |
| `FALLBACK_ACTIVE` | Backup (`minimaxai/minimax-m3.1-flash`) | Primary marked unhealthy | Serves all new user requests via Backup (no silent retry of completed requests; transient retry with backoff occurs inside the request before failure only up to `MAX_RETRIES=1`). Once `COOLDOWN_SECONDS=60` elapses, transitions to `RECOVERY_CHECK`. |
| `RECOVERY_CHECK` | Backup serves user chat; isolated probes test Primary | Cooldown (`60s`) elapsed | Sends sanitized probe `"Health probe: respond with OK."` (`max_tokens=16`, plus `chat_template_kwargs: {"enable_thinking": false}` when `"nemotron"` is in model ID). Never leaks user prompts. `RECOVERY_SUCCESS_COUNT=3` consecutive healthy probes → `PRIMARY_RESTORED`; any failed/slow probe → back to `FALLBACK_ACTIVE` (resets cooldown). |
| `PRIMARY_RESTORED` | Primary | `3/3` recovery probes succeeded | Next request or poll advances state cleanly to `PRIMARY_ACTIVE` while preserving audit history in SQLite `routing_history`. |

**Backup Health Protection & Recovery:**
- If Backup also degrades (`error_rate > 0.20` or `p95 > 5.0s`), `llm_model_health{role="backup"}` drops to `0`, a `backup_unhealthy` incident is recorded, and Backup can recover either through `3` consecutive healthy live user calls or isolated `backup_health_probe` ticks after cooldown—without altering primary routing state.

![Self-Healing State Machine](Presentation_Assets/self_healing_state_machine.png)

---

## 4. Persistence, Configuration & Security Architecture

| Layer | Implementation | Verified Guarantee |
| :--- | :--- | :--- |
| **SQLite Persistence (`backend/data/aarogya.db`)** | Tables `requests`, `routing_history`, `incidents`, `runtime_settings` (`runtime_config`, `model_pricing`) | Stores operational metadata and validated runtime config atomically (`BEGIN IMMEDIATE` transaction before updating runtime objects). Corrupted DB rows log `settings_restore_fallback` and fall back to `.env` defaults. Zero prompts/replies/API keys stored. |
| **Admin Authentication** | `X-Admin-Token` verified via `hmac.compare_digest` (`backend/security/auth.py`) | Required for `PUT /api/settings` (all environments) and `/api/admin/*` (`ENABLE_FAULT_INJECTION=true`, disabled in `APP_ENV=production`). Returns structured JSON `401`. |
| **Rate Limiting** | `EndpointRateLimiter` (`BoundedMemoryRateLimitStore`, `OrderedDict` cap `10,000` keys) | `POST /api/chat`: `30/60s`; `PUT /api/settings` & `/api/admin/*`: `10/60s`. Ignores spoofed `X-Forwarded-For` / `X-Real-IP` unless peer matches `TRUSTED_PROXIES`. Single-process memory limitation documented honestly. |
| **URL Allowlist & Redaction** | `validate_trusted_nvidia_base_url()` + `_SECRET_PATTERN` | Restricts inference base URL to `https://integrate.api.nvidia.com/v1` (HTTPS, port `443`, no userinfo). Logger strips secret keys and Bearer/API-key patterns. Frontend holds `X-Admin-Token` in React memory context only (`AdminAuthContext.tsx`). |

---

## 5. Seven-Service Docker Compose Topology

All 7 services share the bridge network `aarogya-net` (`docker-compose.yml`):

| Container | Host Port | Internal Address | Healthcheck | Persistent Volume |
| :--- | :--- | :--- | :--- | :--- |
| `aarogya-frontend` | `3001` → `80` | `frontend:80` | `wget http://127.0.0.1:80/` | — |
| `aarogya-backend` | `5000` → `5000` | `backend:5000` | `python urllib GET /api/health` | `backend-data:/app/backend/data` |
| `aarogya-otel-collector` | `4317`, `4318`, `13133` | `otel-collector:4317` | `tcp/health_check :13133` | — |
| `aarogya-prometheus` | `9090` → `9090` | `prometheus:9090` | `wget http://127.0.0.1:9090/-/healthy` | `prometheus-data:/prometheus` |
| `aarogya-tempo` | `3200` → `3200` | `tempo:3200` | `wget http://127.0.0.1:3200/ready` | `tempo-data:/var/tempo` |
| `aarogya-loki` | `3100` → `3100` | `loki:3100` | `wget http://127.0.0.1:3100/ready` | `loki-data:/loki` |
| `aarogya-grafana` | `3000` → `3000` | `grafana:3000` | `wget http://127.0.0.1:3000/api/health` | `grafana-data:/var/lib/grafana` |
