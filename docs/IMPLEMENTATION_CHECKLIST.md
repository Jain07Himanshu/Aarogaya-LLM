# Aarogya LLM — Implementation Checklist

Track every phase and requirement from the Master Project Instruction. No item may be marked `[x]` until implemented and verified via tests or live execution.

---

## Pre-Implementation Planning
- [x] Inspect supplied pitch deck (4 slides) & branding assets
- [x] Inspect workspace and verify local toolchain (Python 3.14.7, Node 24.21.0, Docker 29.10.1, Compose v5.8.1, Git 2.55.0)
- [x] Verify runtime credential handling (`NVIDIA_API_KEY` via `.env` / process env) and pitch-deck vs. spec conflicts
- [x] Verify NVIDIA API references for `z-ai/glm-5.3-flash` and `stg/nvidia/nemotron-3.5-bolt-e4b` (including separate `BACKUP_MODEL` / `BACKUP_MODEL_PREFIX=stg/` config, non-identical generation defaults, and response/usage schema handling)
- [x] Create `docs/PROJECT_PLAN.md`, `docs/ARCHITECTURE.md`, `docs/TECHNICAL_DECISIONS.md`, `docs/IMPLEMENTATION_CHECKLIST.md`
- [x] Obtain user approval on the plan before starting Phase 1

---

## Phase 1 — Environment and Project Structure
- [x] Initialize Git repository and `.gitignore` (protect `.env`, `*.db`, `node_modules`, `.venv`, `__pycache__`)
- [x] Create directory structure (`backend/`, `frontend/`, `monitoring/`, `scripts/`, `docs/`)
- [x] Create `.env.example` with all required non-secret defaults & placeholders
- [x] Create `requirements.txt` and verify local Python `.venv` with `uv`
- [x] Verify clean imports and package versions

## Phase 2 — NVIDIA Inference Integration & Cost Tracker
- [x] Implement `backend/services/nvidia_client.py` using `openai` SDK with independent per-model endpoint/prefix/parameter resolution (`PRIMARY_MODEL=z-ai/glm-5.3-flash`, `PRIMARY_MODEL_PREFIX=""`; `BACKUP_MODEL=nvidia/nemotron-3.5-bolt-e4b`, `BACKUP_MODEL_PREFIX=stg/` → `stg/nvidia/nemotron-3.5-bolt-e4b`)
- [x] Handle timeouts, `401` auth errors, `429` rate limits, `5xx` provider errors, invalid model IDs
- [x] Parse both models' response schemas (`content`, optional `reasoning_content`/`reasoning`) and provider-reported `usage` (`prompt_tokens`, `completion_tokens`, `total_tokens`) with explicit `tokens_estimated` fallback flag only when absent
- [x] Omit unset per-model generation parameters to preserve NVIDIA's documented defaults initially; apply model-specific overrides (`TEMPERATURE`, `TOP_P`, `MAX_TOKENS`, `TIMEOUT_SECONDS`, `EXTRA_BODY`) only when configured/verified, plus optional streaming TTFT vs. total completion timing
- [x] Implement `backend/observability/cost_tracker.py` + `backend/config/pricing.json` (`"Pricing unavailable"` when absent)
- [x] Run Phase 2 unit tests (`pytest`) — 13/13 passed

## Phase 3 — Backend API
- [x] Implement Flask app factory (`backend/app.py`) with Flask-CORS, request size limits, security headers
- [x] Implement Pydantic V2 schemas for chat, settings, pagination, and fault injection
- [x] Implement SQLite repository (`backend/models/storage.py`) for request metadata, incidents, routing history, settings (no prompt text stored)
- [x] Implement endpoints:
  - [x] `POST /api/chat`
  - [x] `GET /api/health`
  - [x] `GET /api/models`
  - [x] `GET /api/metrics` and `GET /metrics`
  - [x] `GET /api/observability`
  - [x] `GET /api/requests` (paginated + filtered) & `GET /api/requests/<request_id>`
  - [x] `GET /api/incidents`
  - [x] `GET /api/routing/status` & `GET /api/routing/history`
  - [x] `GET /api/settings` & `PUT /api/settings`
- [x] Run Phase 3 API integration tests (`pytest`) — 17/17 total passed

## Phase 4 — Model Router and Health Monitor
- [x] Implement `backend/router/model_router.py` (`PRIMARY_ACTIVE`, `FALLBACK_ACTIVE`, `RECOVERY_CHECK`, `PRIMARY_RESTORED`)
- [x] Implement `backend/health/health_monitor.py` with rolling windows & per-model health metrics
- [x] Implement cooldown timer, bounded retries/backoff, thread-safe `RLock`, flapping protection, backup failure handling
- [x] Implement isolated low-volume recovery probes (never sending user conversation text)
- [x] Run Phase 4 state-machine & concurrency tests (`pytest`) — 21/21 total passed

## Phase 5 — OpenTelemetry Instrumentation
- [x] Implement `backend/observability/tracing.py` (6 spans: `incoming_request`, `model_selection`, `llm_inference`, `token_accounting`, `cost_calculation`, `response_completion`)
- [x] Implement `backend/observability/metrics.py` (all 9 required Prometheus metrics, low-cardinality labels only)
- [x] Implement `backend/observability/logging_config.py` (structured JSON logs + OTLP export + secret/prompt redaction)
- [x] Verify spans, metrics, and log redaction via tests — 22/22 total passed

## Phase 6 — Prometheus, Tempo, and Loki
- [x] Create `monitoring/otel/otel-collector-config.yaml` (OTLP → Tempo traces + Loki `/otlp` logs; no duplicate metrics)
- [x] Create `monitoring/prometheus/prometheus.yml` (scrape `backend:5000/metrics`)
- [x] Create `monitoring/tempo/tempo.yaml`
- [x] Create `monitoring/loki/loki-config.yaml` (`allow_structured_metadata: true`)
- [x] Create `backend/Dockerfile` and `docker-compose.yml` with health checks & volumes (`frontend` service to be added in Phase 8)
- [x] Verify container startup, Prometheus targets `UP`, Tempo trace query, and Loki log query

## Phase 7 — Grafana Dashboards and Alerts
- [x] Provision datasources (`Prometheus`, `Tempo`, `Loki`) with trace-to-log correlation
- [x] Provision 6 Grafana dashboards (Overview, LLM Performance, Model Comparison, Token & Cost Analytics, Error Monitoring, Self-Healing Events)
- [x] Provision 6 Grafana alert rules (high p95 latency, high error rate, primary unhealthy, backup unhealthy, excessive tokens, cost threshold)
- [x] Verify datasources connected, dashboards loaded, and alert rule firing under controlled test conditions

## Phase 8 — React Frontend
- [x] Scaffold Vite + React + TypeScript + Tailwind + Lucide + Recharts
- [x] Implement enterprise dark navy/charcoal theme with teal/orange accents + Aarogya LLM logo
- [x] Implement all 7 pages (Overview Dashboard, AI Chat Playground, Model Management, Self-Healing Center, Request Explorer with Tempo links, Logs & Incidents, Settings)
- [x] Write and run Vitest + React Testing Library component & API integration tests (2/2 passed)
- [x] Verify TypeScript production build (`tsc && vite build`) and add `frontend` service to `docker-compose.yml`

## Phase 9 — Fault Injection and Self-Healing
- [x] Implement dev-only fault-injection wrapper and admin endpoints (`/api/admin/simulate-slowdown`, `/api/admin/simulate-errors`, `/api/admin/reset`)
- [x] Enforce `APP_ENV=production` disablement and `X-Admin-Token` protection
- [x] Verify `simulated=true` distinction across UI, metrics, logs, and traces — 25/25 `pytest` passed

## Phase 10 — Integration Testing & Load Testing
- [x] Pass all 18 required test scenarios (unit + integration + concurrency) via `pytest` (25/25) & `vitest` (2/2)
- [x] Run `scripts/load_test.py` and verify observability pipeline end-to-end (all 7 containers healthy; Prometheus/Tempo/Loki/Grafana verified)

## Phase 11 — Documentation and Final Demo
- [x] Complete `README.md`, `docs/SETUP.md`, `docs/API_REFERENCE.md`, `docs/DEMO_GUIDE.md`, `docs/TROUBLESHOOTING.md`
- [x] Create `scripts/demo.py` and `scripts/reset_demo.py`
- [ ] Run full live 13-step hackathon demo with active `NVIDIA_API_KEY` in local `.env` (awaiting runtime key setup by user)
