# Aarogya LLM — Comprehensive Judge Q&A Bank

**Team:** Vada Pav Variables | **Event:** Grafana & Friends Mumbai (Track 4: Observability for AI)  
Every technical claim, file path, symbol name, and limitation below is verified against the repository codebase.

---

## Category A — Project Understanding

### A1. What problem does Aarogya LLM solve?
- **Technical Answer:** Traditional APM and host dashboards monitor CPU, RAM, and HTTP 200s, leaving LLM-powered apps blind to silent AI degradation: multi-second tail latency, unexpected token burn, upstream model 429/5xx errors, missing USD cost visibility, and zero automated recovery when a primary model degrades. Aarogya LLM instruments every inference request across Prometheus metrics, Tempo distributed traces, and Loki structured logs while running an autonomous backend circuit-breaker router (`ModelRouter`) that shifts new requests to a backup NVIDIA NIM model and restores primary traffic after verified health probes.
- **Spoken Answer (20–30s):** *"Traditional monitoring tells you CPU is fine while your chatbot is taking 10 seconds to answer or burning tokens silently. Aarogya LLM solves two problems together: it gives engineers full-stack LLM observability in Grafana—metrics, traces, and logs per request—and pairs it with an autonomous backend router that switches to a healthy backup model when the primary degrades, then safely recovers back."*
- **Implementation Evidence:** `README.md`, `backend/router/model_router.py`, `backend/observability/`, `monitoring/grafana/provisioning/`.
- **Honest Limitation:** Client-side telemetry observes request latency, provider-reported token counts, and HTTP failures from our backend perspective; it cannot inspect GPU utilization inside NVIDIA's hosted NIM infrastructure.

### A2. Why is LLM observability necessary beyond ordinary application monitoring?
- **Technical Answer:** LLM inference exhibits non-deterministic response times (e.g., reasoning tokens inflating latency), token-based resource cost (`input_tokens` + `output_tokens`), silent partial-quality or timeout risks, and distinct operational bottlenecks across model selection, upstream provider roundtrip, and token/cost accounting. Tracking `p95` latency and error rates *per model* and correlating each request's `trace_id` across metrics, traces, and logs isolates whether slowness came from backend overhead or the upstream model endpoint.
- **Spoken Answer (20–30s):** *"With LLMs, HTTP 200 doesn't mean healthy—a single reasoning response can spike latency past 8 seconds or triple token usage. Standard APM tracks endpoints, not token splits, per-model p95 latency, or which model served which trace. LLM observability makes model behavior measurable and debuggable per request."*
- **Implementation Evidence:** `backend/routes/api.py` (`incoming_request`, `token_accounting`, `cost_calculation`), `backend/observability/metrics.py`, `monitoring/grafana/provisioning/dashboards/json/model-comparison.json`.
- **Honest Limitation:** Semantic answer quality (hallucination scoring / LLM-as-a-judge) is out of scope in the current version; we focus on operational reliability, latency, errors, tokens, and cost.

### A3. How is this different from ordinary APM or Grafana dashboards?
- **Technical Answer:** Ordinary dashboards are passive—an engineer has to wake up to an alert, inspect logs, and manually redeploy or change model configuration. Aarogya LLM executes **closed-loop autonomous resilience** inside `ModelRouter` while keeping Grafana strictly decoupled as the observability and alerting layer. It also separates real provider errors from dev-only simulated faults (`simulated=true`) and tracks privacy-safe metadata without storing prompts.
- **Spoken Answer (20–30s):** *"Dashboards alone still leave users waiting until a human reacts to an alert. Aarogya LLM connects full Grafana observability with an autonomous in-process circuit breaker: the backend routes around unhealthy primary models in milliseconds, tags simulated test faults cleanly, and uses sanitized probes to restore primary traffic without human intervention."*
- **Implementation Evidence:** `backend/router/model_router.py` (`ModelRouter`), `backend/health/health_monitor.py`, `docs/TECHNICAL_DECISIONS.md` (`TD-01`).
- **Honest Limitation:** Circuit-breaker state is in-process per Flask worker; multi-replica horizontal scaling would require externalizing health state to a shared store (see Category G).

### A4. Who would use this platform?
- **Technical Answer:** AI platform teams, SREs, and full-stack developers operating customer-facing LLM applications (e.g., triage assistants, enterprise copilots, support bots) who need Grafana-native visibility across latency/tokens/errors alongside automatic failover between primary and backup model endpoints.
- **Spoken Answer (20–30s):** *"Any engineering or SRE team running customer-facing AI in production—especially teams already using Prometheus and Grafana—who need SLA protection via automatic model failover, token/cost tracking, and instant trace-to-log debugging."*
- **Implementation Evidence:** 7-page SaaS console (`frontend/src/pages/`), 6 Grafana dashboards (`monitoring/grafana/provisioning/dashboards/json/`), REST API (`docs/API_REFERENCE.md`).
- **Honest Limitation:** Currently pre-configured for OpenAI-compatible NVIDIA NIM endpoints (`https://integrate.api.nvidia.com/v1`); multi-provider routing (OpenAI, Anthropic, Bedrock, Ollama) would extend `NVIDIAInferenceClient`.

---

## Category B — Architecture

### B1. Why did you choose Flask instead of FastAPI or another framework?
- **Technical Answer:** Flask + Flask-CORS gives a lightweight, predictable WSGI core with clean `before_request`/`after_request` hooks, global JSON exception registration (`backend/security/errors.py`), first-class `prometheus_client` exposition (`/metrics`), and deterministic thread synchronization (`threading.RLock` in `ModelRouter`, `SETTINGS_LOCK` in `app.py`) around SQLite transactions and rolling health windows.
- **Spoken Answer (20–30s):** *"Flask kept our backend minimal, deterministic, and easy to instrument cleanly with OpenTelemetry, `prometheus_client`, and Pydantic V2 validation. Since our critical path is synchronous OpenAI SDK calls with thread-safe circuit-breaker locks and transactional SQLite updates, Flask gave us zero async complexity overhead."*
- **Implementation Evidence:** `backend/app.py`, `backend/routes/api.py`, `requirements.txt`.
- **Honest Limitation:** Flask's built-in development server (or threaded single-process WSGI) is intended for single-instance/hackathon concurrency rather than massive high-concurrency async streaming without Gunicorn/WSGI workers.

### B2. Why React and TypeScript with Vite, Tailwind CSS, and Recharts?
- **Technical Answer:** TypeScript enforces strict contract parity with backend Pydantic schemas (`frontend/src/types/api.ts`), Vite provides fast dev/production bundling served behind Nginx (`frontend/nginx.conf`), Tailwind delivers an enterprise dark-navy/teal/amber UI, and Recharts renders time-bucketed latency, token, request/error rate, and cost charts without fabricating missing pricing.
- **Spoken Answer (20–30s):** *"TypeScript catches API contract mismatches at build time, Vite + Nginx gives us a tiny static production container, and Recharts lets us render clear time-bucketed charts across all 7 operator screens while keeping zero secrets in the browser bundle."*
- **Implementation Evidence:** `frontend/src/types/api.ts`, `frontend/src/pages/OverviewPage.tsx`, `frontend/nginx.conf`, `frontend/src/test/App.test.tsx`.
- **Honest Limitation:** The UI currently polls backend endpoints periodically and refreshes after actions rather than maintaining WebSocket push streams.

### B3. Why OpenTelemetry, and how do Prometheus, Tempo, Loki, and Grafana work together?
- **Technical Answer:** OpenTelemetry gives vendor-neutral instrumentation (`opentelemetry-sdk`, `OTLP`) for distributed traces and structured JSON logs without locking us into a proprietary agent. To avoid duplicate metric pipelines (`TD-03`), Flask exposes `/metrics` via `prometheus_client` directly to Prometheus (5s scrape), while OTel Collector receives traces + logs on OTLP `:4317` and routes traces to **Tempo (`:4317`)** and logs via native OTLP HTTP to **Loki (`:3100/otlp`)**. Grafana unifies all three datasources with bidirectional links (`tracesToLogsV2` and Loki `derivedFields` on `trace_id`).
- **Spoken Answer (20–30s):** *"We use one clean pipeline per signal: Prometheus scrapes `/metrics` directly every 5 seconds so there's zero metric duplication, while OpenTelemetry sends traces and structured logs through the OTel Collector to Tempo and Loki. Grafana ties all three together using `trace_id` so one click takes you from a slow metric spike to its Tempo trace and Loki logs."*
- **Implementation Evidence:** `monitoring/otel/otel-collector-config.yaml`, `monitoring/prometheus/prometheus.yml`, `monitoring/grafana/provisioning/datasources/datasources.yaml`, `backend/observability/telemetry.py`.
- **Honest Limitation:** Docker Compose uses local persistent volumes (`prometheus-data`, `tempo-data`, `loki-data`, `grafana-data`) suitable for single-node evaluation, not clustered multi-TB retention.

### B4. What is the role of SQLite, and why didn't you add PostgreSQL or Redis?
- **Technical Answer:** SQLite (`backend/data/aarogya.db`, mounted on `backend-data` Docker volume) persists paginated request metadata (`requests`), routing state transitions (`routing_history`), operational incidents (`incidents`), and transactional runtime settings/pricing (`runtime_settings`) without adding external DB containers. Prompts and completions are explicitly excluded. Memory-bounded rate limiting avoids adding a mandatory Redis dependency (`TD-07`).
- **Spoken Answer (20–30s):** *"SQLite gives us durable request history, incident audit logs, and atomic transactional settings across container restarts with zero extra database infrastructure. Crucially, it only stores metadata and numbers—never user prompts, model replies, or API keys."*
- **Implementation Evidence:** `backend/models/storage.py`, `backend/config/persistence.py`, `docker-compose.yml` (`backend-data`).
- **Honest Limitation:** SQLite + in-memory rate limiting assumes a single backend container; multi-instance horizontal scaling would require migrating to PostgreSQL and Redis.

---

## Category C — LLM Observability

### C1. What exactly do you monitor, and how do you measure latency and tokens?
- **Technical Answer:** We track 9 Prometheus metrics (`llm_requests_total`, `llm_request_duration_seconds`, `llm_input_tokens_total`, `llm_output_tokens_total`, `llm_errors_total`, `llm_estimated_cost_usd_total`, `llm_model_switch_total`, `llm_model_health`, `llm_fallback_requests_total`), 6 OTel request spans, and structured logs. Latency is measured wall-clock via `time.perf_counter()` around actual `NVIDIAInferenceClient.chat_completion()` (separating `ttft_ms` from total completion latency if streaming is used). Token counts come directly from provider `usage` (`prompt_tokens`, `completion_tokens`, `total_tokens`), with any fallback character estimate explicitly marked `tokens_estimated=True`.
- **Spoken Answer (20–30s):** *"We monitor request counts, error rates, nearest-rank p95 and average latency, input/output token counts, model health gauges, switch counters, and cost when pricing is configured. Latency uses wall-clock completion time—not just time-to-first-token—and token numbers come straight from NVIDIA's response `usage` payload."*
- **Implementation Evidence:** `backend/services/nvidia_client.py`, `backend/observability/metrics.py`, `backend/health/health_monitor.py` (`nearest_rank_percentile`).
- **Honest Limitation:** When streaming isn't enabled in chat requests (`stream=false` default), `ttft_ms` is `null`; non-streaming requests report total completion latency.

### C2. How do you correlate a request with its trace and logs, and investigate an LLM failure?
- **Technical Answer:** `routes/api.py` opens the root OTel span `incoming_request`, extracts its 32-hex `trace_id`, propagates that span context through `ModelRouter` (`model_selection`, `llm_inference`) and accounting spans (`token_accounting`, `cost_calculation`, `response_completion`), attaches `trace_id` to the SQLite `requests` record, returns `trace_id` and `tempo_trace_url` in `/api/chat`, and injects `trace_id`/`span_id` into `StructuredLogger` OTLP logs. To investigate a failure: filter **Logs & Incidents** or **Request Explorer** (`status=error`), click **Trace** to inspect Tempo's span status/duration, and click **`Logs for this span`** to read the correlated Loki JSON log (`event_type="model_api_error"` or `"simulated_fault"`).
- **Spoken Answer (20–30s):** *"Every request generates a unique OpenTelemetry `trace_id` returned right in the UI and attached to SQLite, Tempo spans, and Loki JSON logs. If a call fails or spikes, you filter errors in Request Explorer, open its Tempo trace to see whether failure happened in `llm_inference` or locally, and pivot one click into correlated Loki logs."*
- **Implementation Evidence:** `backend/routes/api.py`, `backend/observability/logging_config.py`, `frontend/src/services/api.ts` (`buildTempoTraceUrl`).
- **Honest Limitation:** Trace correlation ends at our outgoing HTTPS client boundary (`llm_inference`); NVIDIA NIM does not return downstream distributed `traceparent` child spans.

### C3. How do you distinguish application latency from provider-side latency, and simulated from real faults?
- **Technical Answer:** Tempo splits `incoming_request` into child spans: `model_selection`, `llm_inference`, `token_accounting`, `cost_calculation`, and `response_completion`. Subtracting `llm_inference` duration from `incoming_request` isolates local backend overhead vs. upstream NIM network+inference wait. Simulated faults inject delay/status exclusively inside `FaultInjector` and stamp `simulated=True` across the API payload, Prometheus labels (`simulated="true"`), SQLite columns, OTel span attributes, and Loki logs—with Grafana's **Error Monitoring** dashboard charting `Real Errors` separately from `Simulated Fault Errors`.
- **Spoken Answer (20–30s):** *"Tempo breaks each request into 6 child spans so we immediately see `llm_inference` versus our own backend `token_accounting` and routing overhead. And simulated faults always stamp `simulated=true` across metrics, traces, logs, and Grafana panels—never masquerading as real provider outages."*
- **Implementation Evidence:** `backend/services/fault_injector.py`, `monitoring/grafana/provisioning/dashboards/json/error-monitoring.json`.
- **Honest Limitation:** Between our backend and NVIDIA NIM, TCP/TLS/internet transit latency is included inside client-side `llm_inference`.

### C4. What does the system do when pricing is unavailable?
- **Technical Answer:** `CostTracker` (`backend/observability/cost_tracker.py` + `backend/config/pricing.json` + SQLite `runtime_settings`) stores explicit `input_price_per_1m_usd` and `output_price_per_1m_usd` per model. Because NVIDIA Build's prototyping tier publishes no per-token USD rate, defaults are `null`. Rather than fabricating `$0.00` or guessing rates, `CostTracker` sets `pricing_available=False`, `estimated_cost_usd=None`, and `display="Pricing unavailable"`, which all UI pages and overview cards render explicitly.
- **Spoken Answer (20–30s):** *"We refuse to invent fake dollar numbers. If explicit per-million-token USD pricing isn't configured for a model—as with NVIDIA's free prototyping tier—the system returns `pricing_available: false` and displays `'Pricing unavailable'` everywhere until an admin configures verified reference rates."*
- **Implementation Evidence:** `backend/config/pricing.json`, `backend/observability/cost_tracker.py`, `frontend/src/pages/OverviewPage.tsx`.
- **Honest Limitation:** Configured prices are always static user-supplied reference USD rates, not real-time billing reconciliation from a cloud invoice API.

---

## Category D — Self-Healing and Model Routing

### D1. How does primary model health monitoring work, and when does fallback trigger?
- **Technical Answer:** `HealthMonitor` (`backend/health/health_monitor.py`) maintains separate thread-safe `ModelHealthWindow` sliding deques (`ROLLING_WINDOW_SIZE=20`) for Primary and Backup. Health evaluation waits until `MIN_SAMPLES_FOR_EVAL=3` samples accumulate. It marks a model unhealthy only on **repeated** degradation: either `error_count >= 2` AND `error_rate > 0.20`, OR `slow_count >= 2` AND (`nearest_rank_p95_s > 5.0` OR `avg_s > 5.0`). When Primary becomes unhealthy from `PRIMARY_ACTIVE`, `ModelRouter` transitions to `FALLBACK_ACTIVE`, increments `llm_model_switch_total`, updates `llm_model_health{role="primary"}=0`, records an incident + `routing_history` entry, and routes **new** incoming requests to Backup (`minimaxai/minimax-m3.1-flash`).
- **Spoken Answer (20–30s):** *"We track rolling windows of the last 20 requests per model, requiring at least 3 samples and at least 2 degraded calls before marking Primary unhealthy—so a single random outlier never triggers failover. Once errors exceed 20% or nearest-rank p95 crosses 5 seconds, `ModelRouter` switches new traffic to MiniMax M3.1 Flash immediately."*
- **Implementation Evidence:** `backend/health/health_monitor.py` (`ModelHealthWindow.evaluate`), `backend/router/model_router.py`.
- **Honest Limitation:** During the first 2 degraded calls before `MIN_SAMPLES_FOR_EVAL=3` and `>=2` breaches are met, traffic still lands on Primary until the rolling threshold triggers.

### D2. Why are cooldown and sanitized recovery probes necessary, and how do you avoid flapping?
- **Technical Answer:** Three safeguards prevent flapping: (1) minimum sample & `>= 2` breach requirement in the rolling window; (2) mandatory `COOLDOWN_SECONDS=60` in `FALLBACK_ACTIVE` before entering `RECOVERY_CHECK`; (3) requiring `RECOVERY_SUCCESS_COUNT=3` consecutive healthy probes (each `< 5.0s` and HTTP success) before transitioning to `PRIMARY_RESTORED` → `PRIMARY_ACTIVE`. If any probe fails or is slow, `ModelRouter` immediately returns to `FALLBACK_ACTIVE` and resets cooldown. Crucially, `_SANITIZED_PROBE_MESSAGES = [{"role": "user", "content": "Health probe: respond with OK."}]` with `max_tokens=16` and `chat_template_kwargs: {"enable_thinking": false}` (for Nemotron) ensures we never replay private user prompts and don't exhaust probe `max_tokens` on reasoning tokens.
- **Spoken Answer (20–30s):** *"Without cooldown and multi-probe confirmation, a flickering upstream API causes rapid model flapping. We hold fallback for a 60-second cooldown, then send lightweight isolated probes (`'Health probe: respond with OK.'`, `max_tokens=16`, thinking disabled for Nemotron)—never replaying user conversations. Only after 3 consecutive healthy probes do we restore primary traffic."*
- **Implementation Evidence:** `backend/router/model_router.py` (`_SANITIZED_PROBE_MESSAGES`, `_run_sanitized_probe`, `_tick_recovery`), `backend/tests/test_phase4_router.py`.
- **Honest Limitation:** Cooldown uses elapsed time (`60s` default); in live demos, real network variance on Nemotron probes can occasionally exceed `5s` and reset cooldown—authentic behavior under real thresholds.

### D3. Does Grafana trigger the fallback?
- **Technical Answer:** **No.** Architectural separation (`TD-01`) ensures Grafana only queries Prometheus/Tempo/Loki and fires alert evaluations (`alerts.yaml`). All routing decisions execute inside the Flask backend's `ModelRouter` using rolling in-memory windows.
- **Spoken Answer (20–30s):** *"No—Grafana is purely our visibility and alerting plane. Routing decisions live inside the Flask backend's `ModelRouter`, so failover executes in sub-millisecond Python time and continues working even if Grafana or Prometheus is offline."*
- **Implementation Evidence:** `backend/router/model_router.py`, `docs/ARCHITECTURE.md`.
- **Honest Limitation:** None — intentional architectural strength.

### D4. What happens if BOTH models fail, or if Backup recovers later?
- **Technical Answer:** First, if Primary fails during an active call and transient retry (`MAX_RETRIES=1`) fails, that error is returned cleanly with full telemetry (`status="error"`, HTTP status preserved) without silently retrying a completed request on a second model (fallback applies to subsequent requests unless already in `FALLBACK_ACTIVE`). If Backup is also marked unhealthy (`llm_model_health{role="backup"}=0`), a `backup_unhealthy` incident is logged and Grafana fires **`Backup Model Unhealthy`**. Later, Backup can recover automatically via `3` consecutive healthy live requests OR isolated `backup_health_probe` checks after cooldown (`_tick_backup_recovery`), without disturbing primary routing state.
- **Spoken Answer (20–30s):** *"If Backup also degrades, we raise a `backup_unhealthy` incident and Grafana's critical alert fires; requests transparently return the structured error with trace ID rather than hanging or fabricating replies. Backup also has its own independent recovery path via successful requests or background probes without triggering unwanted primary switches."*
- **Implementation Evidence:** `backend/router/model_router.py` (`_tick_backup_recovery`), `backend/tests/test_stage1_correctness.py`.
- **Honest Limitation:** With two configured models, simultaneous outage of both upstream models results in structured HTTP errors (no third fallback tier or cached synthetic answers).

---

## Category E — Security and Privacy

### E1. How are admin, settings, and rate-limiting protections enforced?
- **Technical Answer:**
  - `PUT /api/settings` and all `/api/admin/*` routes verify header `X-Admin-Token` using constant-time `hmac.compare_digest` (`backend/security/auth.py`). Fault-injection routes are additionally gated by `ENABLE_FAULT_INJECTION=true` and hard-disabled when `APP_ENV=production`.
  - `EndpointRateLimiter` (`backend/security/rate_limiter.py`) uses `BoundedMemoryRateLimitStore` (`OrderedDict` capped at `10,000` keys) enforcing `30 req/60s` on `POST /api/chat` and `10 req/60s` on `PUT /api/settings` + `/api/admin/*`, returning structured JSON HTTP `429` with `X-RateLimit-*` / `Retry-After` headers.
  - `resolve_client_ip()` ignores `X-Forwarded-For` and `X-Real-IP` spoofing unless `request.remote_addr` matches an explicit CIDR/IP in `TRUSTED_PROXIES`.
- **Spoken Answer (20–30s):** *"Every settings mutation and fault-injection endpoint requires `X-Admin-Token` verified via constant-time `hmac.compare_digest`, plus rate limiting runs ahead of handlers (10/min admin, 30/min chat). We ignore spoofed `X-Forwarded-For` headers by default unless explicit trusted proxy CIDRs are configured."*
- **Implementation Evidence:** `backend/security/auth.py`, `backend/security/rate_limiter.py`, `backend/routes/api.py`, `backend/tests/test_stage3a_security.py`, `backend/tests/test_settings_security.py`.
- **Honest Limitation:** `RATE_LIMIT_STORAGE=memory` is single-process only; multi-container deployments must back rate limiting with Redis and configure `TRUSTED_PROXIES`.

### E2. How are NVIDIA API keys protected, and can someone redirect `base_url` to steal keys?
- **Technical Answer:** `NVIDIA_API_KEY` stays strictly in backend environment variables (`.env`, gitignored), never serialized into API responses, SQLite, frontend bundles, or `StructuredLogger` (which scrubs `_REDACTED_KEYS` and Bearer/API-key regex patterns). Furthermore, `validate_trusted_nvidia_base_url()` (`backend/security/url_validator.py`)—enforced on settings validation AND inside `NVIDIAInferenceClient._get_client()`—restricts inference endpoints to `https://integrate.api.nvidia.com/v1` (HTTPS only, port `443`, no embedded userinfo/query/fragment), preventing SSRF/credential exfiltration.
- **Spoken Answer (20–30s):** *"API keys live strictly on the backend, are scrubbed from logs, and never touch SQLite or React. To stop credential-stealing SSRF attacks via model settings, our URL validator enforces an HTTPS allowlist locked to `integrate.api.nvidia.com/v1`, rejecting arbitrary endpoints before `NVIDIA_API_KEY` can ever leave the server."*
- **Implementation Evidence:** `backend/security/url_validator.py`, `backend/services/nvidia_client.py`, `backend/observability/logging_config.py`, `backend/tests/test_settings_security.py`.
- **Honest Limitation:** Adding another LLM provider host in the future requires intentionally updating the `TRUSTED_NVIDIA_HOSTS` allowlist in code/configuration.

### E3. Are user prompts and completions stored anywhere?
- **Technical Answer:** **No.** SQLite `requests` stores `request_id`, `timestamp`, `model`, `base_model_id`, `role`, `duration_ms`, `ttft_ms`, `status`, `http_status`, `input_tokens`, `output_tokens`, `total_tokens`, `tokens_estimated`, `estimated_cost_usd`, `cost_display`, `trace_id`, `error_type`, `simulated`, and `routing_state`. Neither Prometheus labels, OTel trace attributes, Loki JSON logs, nor SQLite store chat prompt text or generated completions.
- **Spoken Answer (20–30s):** *"No—by design, chat prompts and LLM responses only live transiently in the API call and browser state. SQLite, Tempo spans, Prometheus metrics, and Loki logs never persist prompt content or model replies."*
- **Implementation Evidence:** `backend/models/storage.py`, `backend/routes/api.py`, `backend/observability/logging_config.py`.
- **Honest Limitation:** If an operator later requires prompt-level content auditing or PII inspection, opt-in encrypted storage with explicit retention policy would need to be added.

---

## Category F — Testing and Reliability

### F1. How did you test fallback, recovery, telemetry, and security?
- **Technical Answer:** We maintain an automated test suite spanning **59 backend Pytest tests** across 10 test modules (`test_phase1_env.py` through `test_stage3b_persistence.py`) plus **8 frontend Vitest component/integration tests** (`frontend/src/test/App.test.tsx`), alongside end-to-end Docker runs (`scripts/demo.py`) and live Grafana/Prometheus/Tempo/Loki verification. Coverage includes: mocked primary/backup success, provider 401/404/429/500/timeout handling, nearest-rank `p95` across sample sizes `1, 2, 3, 10+`, Nemotron probe `enable_thinking: false`, concurrent routing thread-safety, SQLite transactional rollback & corrupted-config fallback, constant-time `hmac.compare_digest`, rate limits + IP-spoofing protection, and trusted URL validation.
- **Spoken Answer (20–30s):** *"We verified the system at three layers: 59 backend Pytest tests covering router state transitions, percentile math, SQLite transactions, rate limits, and URL allowlisting; 8 frontend Vitest tests across all 7 React pages; and full live Docker runs driving real NVIDIA calls through Prometheus, Tempo, Loki, and Grafana."*
- **Implementation Evidence:** `backend/tests/*.py`, `frontend/src/test/App.test.tsx`, `scripts/demo.py`.
- **Honest Limitation:** Automated unit tests mock external NVIDIA HTTP calls for determinism, while live NVIDIA inference, container health, and Grafana alerts were verified in live Docker runs (and depend on live NVIDIA NIM availability during live demos).

### F2. What happens when a Docker service becomes unavailable?
- **Technical Answer:** Because `ModelRouter` and `SQLite` reside in `aarogya-backend` and routing never calls Grafana (`TD-01`), chat inference and automatic failover continue uninterrupted even if `grafana`, `prometheus`, `tempo`, or `loki` go down. OTel Collector spans/logs simply drop/buffer without crashing Flask requests. Conversely, `docker-compose.yml` uses explicit healthchecks and `depends_on` conditions so clean restarts bring up dependencies deterministically while preserving persistent Docker volumes (`backend-data`, `prometheus-data`, `tempo-data`, `loki-data`, `grafana-data`).
- **Spoken Answer (20–30s):** *"If Grafana, Prometheus, Tempo, or Loki stops, user inference and automatic model failover keep working uninterrupted because routing lives inside the Flask backend and telemetry exports fail safely without blocking chat responses."*
- **Implementation Evidence:** `docker-compose.yml`, `backend/observability/tracing.py`, `backend/router/model_router.py`.
- **Honest Limitation:** While `otel-collector` is down, new in-flight traces/logs won't reach Tempo/Loki until the collector recovers.

---

## Category G — Scalability and Production Readiness

### G1. What happens with 1,000 concurrent users, and what are the current bottlenecks?
- **Technical Answer:** Bottlenecks in the current architecture: (1) Flask synchronous WSGI workers + single-process `RLock` in `ModelRouter` (`in-memory` rolling windows); (2) single-writer SQLite (`backend/data/aarogya.db`) under heavy concurrent inserts; (3) single-process `BoundedMemoryRateLimitStore`; (4) upstream NVIDIA Build prototyping tier API rate limits.
- **Spoken Answer (20–30s):** *"At 1,000 concurrent users, three single-node choices become bottlenecks: in-memory router windows, in-memory rate limits, and SQLite write concurrency—alongside upstream NVIDIA Build rate limits. Moving routing/rate-limit state to Redis, request telemetry to PostgreSQL or ClickHouse, and running multi-worker Gunicorn/async workers directly solves horizontal scaling."*
- **Implementation Evidence:** `backend/app.py`, `backend/security/rate_limiter.py`, `backend/models/storage.py`.
- **Honest Limitation:** This platform is designed as a single-node Docker Compose architecture for hackathon and single-team workloads.

### G2. How would you add additional LLM providers or deploy this to production?
- **Technical Answer:** To add providers (e.g., Anthropic, AWS Bedrock, local vLLM/Ollama), refactor `NVIDIAInferenceClient` behind a `ProviderAdapter` interface normalizing timeouts, token usage, and `stream` TTFT, then expand `url_validator.py`'s allowlist per verified endpoint and configure per-model USD pricing. For production: run Flask behind Gunicorn + Nginx/ingress TLS, switch `APP_ENV=production` (auto-disabling fault injection), set Redis for shared rate limits & circuit-breaker state, set `TRUSTED_PROXIES`, disable Grafana anonymous viewer (`GF_AUTH_ANONYMOUS_ENABLED=false`), and ship observability data to HA Grafana Mimir / Tempo / Loki clusters.
- **Spoken Answer (20–30s):** *"For multi-provider support, we'd extract an adapter interface from `NVIDIAInferenceClient` with explicit endpoint allowlists. For production deployment, we set `APP_ENV=production` to disable fault injection, put TLS + `TRUSTED_PROXIES` in front of Gunicorn, back state/rate limits with Redis and Postgres, and disable Grafana's local anonymous viewer."*
- **Implementation Evidence:** `backend/services/nvidia_client.py`, `backend/security/url_validator.py`, `docker-compose.yml`, `docs/SETUP.md`.
- **Honest Limitation:** Currently `NVIDIAInferenceClient` assumes OpenAI-compatible `/chat/completions` schemas.

---

## Category H — Tough Judge Challenge Questions (Direct & Honest)

### H1. *"Isn't this just fancy Grafana dashboards with a hardcoded if/else fallback?"*
- **Technical Answer:** No. Our dashboard plane is strictly read-only visualization; underneath it sits a thread-safe 4-state circuit breaker (`PRIMARY_ACTIVE`, `FALLBACK_ACTIVE`, `RECOVERY_CHECK`, `PRIMARY_RESTORED`), sliding-window `nearest_rank_percentile` (`p95`) + error-rate evaluation requiring multiple bad samples before tripping, timed cooldown, isolated sanitized non-user-data probes (`max_tokens=16`, `enable_thinking: false` for Nemotron), independent backup recovery, transactional SQLite runtime settings, constant-time admin security, and correlated Prometheus+Tempo+Loki instrumentation backed by 67 automated tests.
- **Spoken Answer (20–30s):** *"Grafana is only the glass pane—all intelligence runs inside our backend circuit breaker. It computes rolling nearest-rank p95 latency and error rates per model, prevents flapping with multi-sample rules and a 60-second cooldown, runs sanitized recovery probes without touching user prompts, and persists config transactionally in SQLite."*
- **Implementation Evidence:** `backend/router/model_router.py`, `backend/health/health_monitor.py`, `backend/tests/test_phase4_router.py`, `backend/tests/test_stage1_correctness.py`.
- **Honest Limitation:** Threshold tuning (`5.0s`, `20%`, `60s`) defaults are tuned for interactive demo observability and should be calibrated per production SLA via `Settings`.

### H2. *"Can your system tell the difference between an NVIDIA provider outage and your own container losing internet/DNS?"*
- **Technical Answer:** Client-side telemetry captures the error class (`TimeoutError`, `APIConnectionError`, `RateLimitError`, `APIStatusError`) and HTTP status code in `StructuredLogger` and OTel spans (`llm_errors_total{error_type=...}`). However, if the *entire host* loses internet access, **both** Primary (`nemotron-3.5-lightning-30b-a3b`) and Backup (`minimax-m3.1-flash`) share `https://integrate.api.nvidia.com/v1` and will fail together—distinguishing an endpoint-specific NIM outage (only Primary fails while Backup succeeds) from total host/network loss (both fail with connection/DNS errors).
- **Spoken Answer (20–30s):** *"If only the primary model fails while MiniMax succeeds on the same NVIDIA base URL, we know it's model-specific. If the whole machine loses internet, our error telemetry records `connection_error`/`timeout` on both models—so correlated errors across both models tell an SRE immediately that it's a host or network issue, not just one model."*
- **Implementation Evidence:** `backend/services/nvidia_client.py`, `backend/observability/metrics.py` (`error_type` label), `backend/routes/api.py`.
- **Honest Limitation:** Without an out-of-band synthetic internet canary or local fallback model (like Ollama), client-side error inspection distinguishes single-model degradation from shared-egress failure by comparing primary vs. backup failure correlation.

### H3. *"Your fallback model is ALSO on NVIDIA Build (`integrate.api.nvidia.com/v1`). What if NVIDIA Build's gateway goes down completely?"*
- **Technical Answer:** Honest acknowledgment: currently both `PRIMARY_MODEL` (`nvidia/nemotron-3.5-lightning-30b-a3b`) and `BACKUP_MODEL` (`minimaxai/minimax-m3.1-flash`) run against NVIDIA Build's hosted endpoint (`https://integrate.api.nvidia.com/v1`), which protects against **model-specific** slowdowns, rate limits, cold starts, or 5xx errors on one NIM deployment, **not** a total gateway outage across all of `integrate.api.nvidia.com`. Cross-vendor or local-vLLM/Ollama redundancy is the clear next step for gateway-level HA.
- **Spoken Answer (20–30s):** *"That's an honest architectural boundary today: routing across two distinct models on NVIDIA NIM protects us from model-specific stalls, rate limits, or bad NIM deployments—which we actually saw live when an earlier candidate model failed while another succeeded—but not a total `integrate.api.nvidia.com` gateway outage. Adding cross-provider adapters in `NVIDIAInferenceClient` directly closes that gap."*
- **Implementation Evidence:** `.env.example`, `backend/security/url_validator.py`.
- **Honest Limitation:** Single upstream base URL allowlist (`integrate.api.nvidia.com`) limits blast-radius isolation to per-model failures today.

### H4. *"How do we know your demo isn't faking metrics or using simulated fallback?"*
- **Technical Answer:** First, every request in **Chat Playground** displays the exact NVIDIA model ID, provider-reported token counts, and a genuine 32-hex `trace_id` verifiable in Tempo. Second, any fault injected via `/api/admin/simulate-*` carries `simulated=true` end-to-end across SQLite, UI **`SIMULATED`** badges, Prometheus labels, Tempo span attributes, Loki logs, and Grafana's split `Real Errors` vs. `Simulated Fault Errors` panels. Third, fallback calls execute against a completely real second NVIDIA model (`minimaxai/minimax-m3.1-flash`) with zero canned responses.
- **Spoken Answer (20–30s):** *"You can verify it three ways live: our chat replies are real NVIDIA NIM completions with provider-reported token splits; every fault-injected call carries an explicit `simulated=true` badge and Prometheus label separated from real errors in Grafana; and fallback traffic runs live against a real second model—MiniMax M3.1 Flash—never canned mock strings."*
- **Implementation Evidence:** `backend/services/fault_injector.py`, `frontend/src/components/StatusBadges.tsx` (`SimulatedBadge`), `monitoring/grafana/provisioning/dashboards/json/error-monitoring.json`.
- **Honest Limitation:** During a time-boxed 10-minute demo, fault injection is used deliberately to guarantee we can trigger and clear a primary slowdown on cue rather than waiting passively for an organic NVIDIA outage.

### H5. *"Can an attacker change your model URL or settings without authentication, or exhaust your memory rate limiter?"*
- **Technical Answer:** Previously in Stage 3B, `PUT /api/settings` was unauthenticated and allowed base URL updates; during our dedicated Security Remediation pass, we locked `PUT /api/settings` behind `X-Admin-Token` (`hmac.compare_digest`), enforced the `https://integrate.api.nvidia.com/v1` allowlist (`url_validator.py`), put `PUT /api/settings` under the `10/60s` admin rate limiter, and bounded the in-memory IP table with an `OrderedDict` LRU eviction cap of `RATE_LIMIT_MAX_KEYS=10000` (`backend/security/rate_limiter.py`) so spoofed floods cannot OOM the process.
- **Spoken Answer (20–30s):** *"We caught and closed both risks in dedicated security hardening: `PUT /api/settings` requires `X-Admin-Token` checked with `hmac.compare_digest` plus a strict HTTPS allowlist locked to NVIDIA's endpoint, and our rate-limit store uses an `OrderedDict` capped at 10,000 keys with LRU eviction so memory never grows unbounded."*
- **Implementation Evidence:** `backend/security/auth.py`, `backend/security/url_validator.py`, `backend/security/rate_limiter.py`, `backend/tests/test_settings_security.py`.
- **Honest Limitation:** Under a massive DDoS from >10,000 distinct IPs within 60 seconds, LRU eviction drops older IP buckets; edge/WAF rate limiting at Nginx or cloud load balancer is still recommended for public internet exposure.
