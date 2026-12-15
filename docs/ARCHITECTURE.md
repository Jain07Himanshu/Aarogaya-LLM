# Aarogya LLM — System Architecture

## 1. High-Level Architecture Diagram

```
+-------------------------------------------------------------------+
|                        USER / OPERATOR                            |
|   Web Browser (React SaaS UI :5173/:3001)  |  Grafana UI (:3000)  |
+----------------------+------------------------------+-------------+
                       | HTTP / REST (JSON)           ^
                       v                              | Queries & Alerts
+---------------------------------------------+       |
|   FLASK BACKEND - AAROGYA DOCTOR API (:5000)|       |
|                                             |       |
|  +---------------------------------------+  |       |
|  | Request Validation (Pydantic V2)      |  |       |
|  | Size limits, CORS, Admin Auth Guard   |  |       |
|  +-------------------+-------------------+  |       |
|                      v                      |       |
|  +---------------------------------------+  |       |
|  | Model Router & Health Monitor         |  |       |
|  | [PRIMARY_ACTIVE -> FALLBACK_ACTIVE    |  |       |
|  |  -> RECOVERY_CHECK -> PRIMARY_RESTORED|  |       |
|  +---------+-------------------+---------+  |       |
|            |                   |            |       |
|   Primary  v                   v  Backup    |       |
|  +------------------+ +------------------+  |       |
|  | Fault Injection  | | NVIDIA Inference |  |       |
|  | Wrapper (DevOnly)| | Client (OpenAI   |  |       |
|  +--------+---------+ | SDK -> NIM API)  |  |       |
|           |           +--------+---------+  |       |
|           +---------+----------+            |       |
|                     | HTTPS                 |       |
|                     v                       |       |
|      https://integrate.api.nvidia.com/v1    |       |
|   (or per-model BASE_URL / prefix override)  |       |
|  PRIMARY: z-ai/glm-5.3-flash                |       |
|  BACKUP:  stg/nvidia/nemotron-3.5-bolt-e4b  |       |
|                                             |       |
|  +---------------------------------------+  |       |
|  | Cost Calculator & Telemetry           |  |       |
|  | - Prometheus /metrics (scrape target) |  |       |
|  | - OTel Tracer + OTLP Log Exporter     |  |       |
|  +-------+-----------------------+-------+  |       |
+----------|-----------------------|----------+       |
           | Scrape (/metrics)     | OTLP gRPC/HTTP   |
           v                       v                  |
    +--------------+      +------------------+        |
    |  Prometheus  |      |  OTel Collector  |        |
    |    (:9090)   |      |  (:4317 / :4318) |        |
    +------+-------+      +---+----------+---+        |
           |                  |          |            |
           |          OTLP    |          | OTLP/HTTP  |
           |          Traces  v          v /otlp Logs |
           |             +--------+  +--------+       |
           |             | Tempo  |  |  Loki  |       |
           |             |(:3200) |  |(:3100) |       |
           |             +---+----+  +---+----+       |
           |                 |           |            |
           +-----------------+-----------+------------+
```

---

## 2. Architectural Principles & Separation of Concerns

1. **Autonomous Self-Healing in Backend:**
   - The `ModelRouter` and `HealthMonitor` live inside the Flask backend (`backend/router/` and `backend/health/`).
   - Routing decisions never depend on Grafana alerts, avoiding external polling latency or circular dependencies.
   - Grafana independently evaluates alert rules over Prometheus metrics to notify operators.
2. **Non-Duplicate Telemetry Pipelines:**
   - **Metrics:** Backend exposes `/metrics` via `prometheus_client` (and internal JSON summary at `/api/metrics`). Prometheus scrapes `backend:5000/metrics` every 5s–10s. OTel Collector does **not** re-export metrics to Prometheus, preventing duplicate series.
   - **Traces:** OpenTelemetry SDK exports spans (`incoming_request` → `model_selection` → `llm_inference` → `token_accounting` → `cost_calculation` → `response_completion`) via OTLP to `otel-collector:4317` → `tempo:4317`.
   - **Logs:** Structured JSON logs (with `trace_id`, `span_id`, `request_id`, `model`, `event_type`, `status`, `duration_ms`) are emitted to stdout and shipped via OTel Logging Handler (`otel-collector:4317`) → `loki:3100/otlp` (Loki 3.x native OTLP ingestion).
3. **Trace-to-Logs & Metrics-to-Traces Correlation:**
   - Every `/api/chat` response returns `request_id` and `trace_id` (32-hex OTel trace ID).
   - Request Explorer in the React UI constructs a direct deep link to Grafana Explore (`Tempo` datasource) pre-populated with `trace_id`.
   - Tempo datasource in Grafana is provisioned with `tracesToLogsV2` pointing to Loki via `trace_id`.

---

## 3. Model Router State Machine

```
                      rolling p95/avg latency > threshold
                      OR error_rate > threshold (min samples met)
  +----------------+ -------------------------------------------> +-----------------+
  | PRIMARY_ACTIVE |                                              | FALLBACK_ACTIVE |
  +----------------+ <------------------------------------------- +-----------------+
          ^               (manual reset only)                              |
          |                                                                | cooldown elapsed
          |                                                                v
  +------------------+  RECOVERY_SUCCESS_COUNT consecutive       +----------------+
  | PRIMARY_RESTORED | <---------------------------------------- | RECOVERY_CHECK |
  +------------------+       healthy isolated probes             +----------------+
          |                                                          |        |
          +--- (automatic transition on next request) -------------->|        | probe fails
                                                                     +--------+
                                                                     (returns to FALLBACK_ACTIVE
                                                                      & resets cooldown)
```

### State Definitions
- **`PRIMARY_ACTIVE`**: All new `/api/chat` requests route to `PRIMARY_MODEL`.
- **`FALLBACK_ACTIVE`**: Primary circuit is open; all new `/api/chat` requests route directly to `BACKUP_MODEL` while a cooldown timer (`COOLDOWN_SECONDS`, default `60s`) runs.
- **`RECOVERY_CHECK`**: Cooldown elapsed. Background or gated low-volume health probes (`max_tokens=16`, benign static prompt — never user conversation data) test `PRIMARY_MODEL`. User chat traffic remains safely on `BACKUP_MODEL` until recovery threshold is met.
- **`PRIMARY_RESTORED`**: `RECOVERY_SUCCESS_COUNT` (default `3`) consecutive probes succeeded. Traffic switches back to `PRIMARY_MODEL` and records a `PRIMARY_RESTORED` event, then normalizes to `PRIMARY_ACTIVE`.

### Reliability Safeguards
- **Thread safety:** All state transitions, rolling windows, and switch history mutations are guarded by `threading.RLock`.
- **Flapping prevention:** Requires a minimum rolling sample count (configurable `MIN_SAMPLES_FOR_EVAL`, default `3`) before triggering fallback so one transient slow request never triggers a switch.
- **Backup failure handling:** If `BACKUP_MODEL` also fails during `FALLBACK_ACTIVE`, the router records backup health degradation, updates `llm_model_health{model="backup"} = 0`, logs a critical incident, and returns a structured `503 Service Unavailable` with error telemetry rather than looping infinitely.
- **No silent cross-model mid-flight retry:** Completed/timed-out requests fail transparently or retry within bounded backoff only where idempotent; fallback applies to subsequent new requests unless configured otherwise.

---

## 4. NVIDIA Model & Request Configuration

Both `PRIMARY_MODEL` and `BACKUP_MODEL` are resolved independently from environment variables so base model IDs, prefixes, endpoints, and generation parameters can be tuned or swapped without code changes:

| Role | Environment Variables | Default Value | Notes |
| :--- | :--- | :--- | :--- |
| **Shared** | `NVIDIA_API_KEY`, `NVIDIA_BASE_URL` | `(env only)`, `https://integrate.api.nvidia.com/v1` | Secret key read from env only; never logged or sent to frontend |
| **Primary ID** | `PRIMARY_MODEL`, `PRIMARY_MODEL_PREFIX`, `PRIMARY_BASE_URL` | `z-ai/glm-5.3-flash`, `""`, `${NVIDIA_BASE_URL}` | Effective wire ID = `z-ai/glm-5.3-flash` |
| **Primary Params** | `PRIMARY_TEMPERATURE`, `PRIMARY_TOP_P`, `PRIMARY_MAX_TOKENS`, `PRIMARY_TIMEOUT_SECONDS`, `PRIMARY_EXTRA_BODY` | *(unset — provider defaults)*, timeout `30`, `{}` | Optional overrides sent only when explicitly configured/verified |
| **Backup ID** | `BACKUP_MODEL`, `BACKUP_MODEL_PREFIX`, `BACKUP_BASE_URL` | `nvidia/nemotron-3.5-bolt-e4b`, `stg/`, `${NVIDIA_BASE_URL}` | Effective wire ID = `stg/nvidia/nemotron-3.5-bolt-e4b` (base ID separately configurable) |
| **Backup Params** | `BACKUP_TEMPERATURE`, `BACKUP_TOP_P`, `BACKUP_MAX_TOKENS`, `BACKUP_TIMEOUT_SECONDS`, `BACKUP_EXTRA_BODY` | *(unset — provider defaults)*, timeout `20`, `{}` | Optional overrides sent only when explicitly configured/verified |

- **Model Identifier & Prefix Resolution:** Effective wire model ID is computed as `{PREFIX}{BASE_MODEL}`. Primary resolves to `z-ai/glm-5.3-flash` (`PRIMARY_MODEL_PREFIX=""`), while Backup resolves to `stg/nvidia/nemotron-3.5-bolt-e4b` (`BACKUP_MODEL_PREFIX="stg/"`, `BACKUP_MODEL="nvidia/nemotron-3.5-bolt-e4b"`).
- **Non-Identical Generation Parameters:** The client does **not** assume identical generation parameters across both models. Unset parameters (`""` / `None`) are omitted from the API payload so each model uses NVIDIA's documented defaults initially; model-specific overrides (e.g., `chat_template_kwargs` via `PRIMARY_EXTRA_BODY` or a larger `PRIMARY_MAX_TOKENS` for reasoning-enabled `z-ai/glm-5.3-flash`) are only sent when explicitly verified and configured.
- **Model-Specific Response & Token Usage Handling:** `nvidia_client.py` defensively inspects each response's `choices[0].message` for standard `content` as well as optional `reasoning_content` / `reasoning` fields (so reasoning-enabled responses are parsed cleanly without leaking raw scratchpads or failing silently if `content` is empty), and parses `usage` (`prompt_tokens`, `completion_tokens`, `total_tokens`, plus optional `completion_tokens_details`) with an explicit `tokens_estimated=True` fallback only when `usage` is omitted by the endpoint.

---

## 5. Storage & Persistence Strategy

Per Section 18 ("Do not introduce a database unless necessary for persistent request history or settings. If persistent storage is required, choose a lightweight option and document why"):
- **Lightweight SQLite (`backend/data/aarogya.db`)** (or bounded in-memory ring buffer + SQLite backing):
  - Stores request metadata (`request_id`, `timestamp`, `model`, `role`, `duration_ms`, `status`, `input_tokens`, `output_tokens`, `tokens_estimated`, `estimated_cost_usd`, `trace_id`, `simulated_fault`), routing switch history, incidents, and non-secret runtime settings.
  - **Privacy:** User prompt text and full assistant replies are **NOT** persisted in SQLite or Loki logs.
  - **Why SQLite:** Zero extra container, standard Python `sqlite3`, survives backend container restarts, supports fast SQL pagination/filtering for Request Explorer and Incidents APIs.

---

## 6. Network & Port Map (Docker Compose)

| Service | Container Hostname | Internal Port(s) | Host Port | Purpose |
| :--- | :--- | :--- | :--- | :--- |
| `frontend` | `aarogya-frontend` | `80` (Nginx) / `5173` (dev) | `3001` | React SaaS Dashboard & Chat UI |
| `backend` | `aarogya-backend` | `5000` | `5000` | Flask API + Model Router + `/metrics` |
| `otel-collector` | `otel-collector` | `4317` (gRPC), `4318` (HTTP) | `4317`, `4318` | OTLP receiver -> Tempo & Loki |
| `prometheus` | `prometheus` | `9090` | `9090` | Metrics storage & alerting TSDB |
| `tempo` | `tempo` | `3200` (HTTP), `4317` (OTLP) | `3200` | Distributed trace storage |
| `loki` | `loki` | `3100` | `3100` | Structured JSON log storage (`/otlp`) |
| `grafana` | `grafana` | `3000` | `3000` | Dashboards, Alerting, Trace/Log UI |
