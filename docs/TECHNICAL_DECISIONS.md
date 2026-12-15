# Aarogya LLM — Technical Decisions

This document records key architectural and engineering decisions, alternatives considered, and rationale.

---

### TD-01: Independent Backend Health Monitor vs. Grafana-Driven Routing
- **Decision:** Implement the health monitor and circuit-breaker state machine directly inside the Flask backend (`backend/router/model_router.py`), completely decoupled from Grafana.
- **Rationale:** Master Spec Section 6 overrides the illustrative pitch-deck arrow from Grafana to the API. Backend-local rolling windows provide sub-millisecond routing decisions, thread-safe state transitions, and resilience even if Grafana or Prometheus is restarting. Grafana remains the operator observability & alerting plane.

### TD-02: Standalone 5-Service Observability Stack vs. `grafana/otel-lgtm`
- **Decision:** Use standalone Docker containers for `otel-collector`, `prometheus`, `tempo`, `loki`, and `grafana`.
- **Rationale:** Matches Master Spec Section 12, gives explicit configuration files (`prometheus.yml`, `otel-collector-config.yaml`, `tempo.yaml`, `loki-config.yaml`, Grafana provisioning), supports realistic health checks and volume persistence, and upgrades Loki from "planned" (in the pitch deck) to fully operational.

### TD-03: Single Metrics Pipeline (Direct Prometheus Scrape of `/metrics`)
- **Decision:** Expose Prometheus metrics directly from Flask at `GET /metrics` via `prometheus_client` and have Prometheus scrape `backend:5000/metrics`. Send **traces** and **logs** through the OpenTelemetry Collector (`OTLP`).
- **Rationale:** Satisfies Master Spec Sections 12 & 15 ("Configure Prometheus to scrape the backend metrics endpoint", "Do not create duplicate metric ingestion paths"). Avoids double-counting counters or metric label mismatches between OTel-to-Prometheus translation and native `prometheus_client` histograms/gauges.

### TD-04: Loki 3.x Native OTLP Log Ingestion (`otlphttp`)
- **Decision:** Use OTel Collector's core `otlphttp` exporter targeting `http://loki:3100/otlp` with `allow_structured_metadata: true` in Loki.
- **Rationale:** Loki 3.x supports native OTLP ingestion, preserving `trace_id`, `request_id`, `model`, and `event_type` as structured metadata without deprecated third-party `loki` collector exporters or high-cardinality stream labels.

### TD-05: Real NVIDIA NIM Endpoints via OpenAI Python SDK & Independent Per-Model Config
- **Decision:** Use `openai.OpenAI(base_url=..., api_key=...)` for both `PRIMARY_MODEL` (`z-ai/glm-5.3-flash`, prefix `""`, effective ID `z-ai/glm-5.3-flash`) and `BACKUP_MODEL` (`nvidia/nemotron-3.5-bolt-e4b`, prefix `"stg/"`, effective standalone ID `stg/nvidia/nemotron-3.5-bolt-e4b`), with base model IDs, prefixes, base URLs, and generation parameters independently configurable via environment variables.
- **Rationale:** Satisfies Master Spec Sections 4 & 8 ("no fake fallback model"). `z-ai/glm-5.3-flash` (Z.ai multimodal MoE model for high-capability primary inference) and `stg/nvidia/nemotron-3.5-bolt-e4b` (NVIDIA compact, fast SLM optimized for conversational agents and low-latency responses) align with the pitch deck's *"switch smart to fast model"* USP using real NVIDIA hosted endpoints.
- **Model-Specific Parameters & Response Schema Handling:**
  - *Staging Prefix:* Keeping `BACKUP_MODEL=nvidia/nemotron-3.5-bolt-e4b` and `BACKUP_MODEL_PREFIX=stg/` yields `stg/nvidia/nemotron-3.5-bolt-e4b` on the wire while keeping the base model ID separately configurable (and easy to promote to unprefixed GA by clearing `BACKUP_MODEL_PREFIX`).
  - *Generation Defaults:* We do not assume identical generation parameters across both models. Unset per-model env parameters are omitted from the request payload so NVIDIA's documented defaults apply initially (e.g., avoiding forcing `enable_thinking: false` on GLM-5.3-Flash or modifying both `temperature` and `top_p` simultaneously on Nemotron); model-specific parameters are configured only when verified.
  - *Response & Token Parsing:* `nvidia_client.py` handles both standard `message.content` and dual-channel reasoning outputs (`reasoning_content` / `reasoning` on reasoning-enabled responses such as GLM-5.3-Flash) as well as provider-reported `usage` (`prompt_tokens`, `completion_tokens`, `total_tokens`, and optional `completion_tokens_details`) across streaming and non-streaming modes.

### TD-06: Configurable Reference Pricing (`pricing.json`)
- **Decision:** Store model pricing in an external JSON file (`backend/config/pricing.json`) with `input_price_per_1m_usd`, `output_price_per_1m_usd`, `source`, and `last_verified` metadata.
- **Rationale:** NVIDIA's hosted `build.nvidia.com` prototyping tier uses free rate-limited developer access rather than public per-token billing. Rather than fabricating prices, models without configured prices explicitly report `"Pricing unavailable"`, and any reference/benchmark rates configured by the user are clearly labeled as estimated USD rates with source and verification date.

### TD-07: Lightweight SQLite Persistence for History & Runtime Settings
- **Decision:** Use local SQLite (`backend/data/aarogya.db`) for request metadata, routing switch history, incidents, and validated non-secret settings (excluding prompt/response text).
- **Rationale:** Enables pagination/filtering in Request Explorer and Logs & Incidents across container restarts without introducing a heavy external database server (PostgreSQL/MongoDB), respecting Section 18.

### TD-08: Python 3.12+ Docker Base Image & Pydantic V2
- **Decision:** Pin the backend Docker container to `python:3.12-slim` while keeping host compatibility with Python `3.14.7` by strictly using Pydantic V2 (`pydantic>=2.10`) and never importing `pydantic.v1`.
- **Rationale:** `pydantic.v1` is incompatible with Python 3.14; `python:3.12-slim` ensures fast pre-built Docker wheels for `grpcio` and `pydantic-core` while local tests pass cleanly on the host's Python 3.14.7.

### TD-09: Dev-Only Explicit Fault Injection Wrapper
- **Decision:** Implement fault injection as an explicit wrapper invoked by `NVIDIAInferenceClient` only when `ENABLE_FAULT_INJECTION=true` (disabled when `APP_ENV=production`) and protected by an `X-Admin-Token` header.
- **Rationale:** Never alters external NVIDIA API settings, clearly tags every affected request/metric/log/trace with `simulated=true`, and enables repeatable hackathon demonstrations of latency spikes, error bursts, fallback, and recovery.
