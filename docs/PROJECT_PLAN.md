# Aarogya LLM — Project Plan

**Team:** Vada Pav Variables (Pabitra Das – Leader, Paran Das, Rishikesh Deherkar, Himanshu B. Jain, Vedika Jain)  
**Event:** Grafana Observatory Hackathon — Track 4: Observability for AI: Monitoring an LLM-Powered Application  
**Theme:** Observability and intelligent recovery of LLM-powered applications  

---

## 1. Pitch Deck Alignment & Gap Analysis

### 1.1 Original Pitch Deck Extraction (4 Slides)
| Slide | Key Content Extracted | Status in Original Deck | Target in Final Build |
| :--- | :--- | :--- | :--- |
| **01 – Title & Hook** | Brand: **Aarogya LLM** ("The AI That Needs a Doctor"). Observes latency, tokens, errors, and cost in Grafana, alerts on problems, and automatically switches to a faster/cheaper model when the primary slows down. | Concept | Preserved end-to-end |
| **02 – Problem & USP** | Silent LLM failures (slow replies, runaway tokens, provider errors) missed by CPU/RAM dashboards. **USP:** *"It does not just watch, it heals"* — auto-fallback + cooldown recovery. | Core USP | Core USP implemented in `ModelRouter` |
| **03 – Architecture & Stack** | `Users (chat / load script)` ↔ `LLM Doctor API (Flask + OTel SDK)` → `OTel Collector (OTLP in)` → `Prometheus`, `Tempo`, `Loki (planned)` → `Grafana (dashboards + alerts)` + Heal loop. Stack listed: Grafana, Prometheus, Tempo, Loki (planned), OTel, Python + Flask, Docker Compose, Ollama (planned). | Prototype / Planned items (`Loki`, `Ollama`, single `otel-lgtm` container) | Upgraded to standalone 5-service observability stack + real NVIDIA NIM APIs + React SaaS UI |
| **04 – Dashboard & Demo** | Illustrative `p95 latency (s) during a slowdown` chart (explicitly marked as simulated mock-up). 5-step live demo plan: healthy traffic → inject slowdown → alert + model switch → Tempo slow trace → recovery + cost comparison. | Illustrative mock-up | Real live metrics, real traces, real logs, real NVIDIA inference, repeatable 13-step demo |

### 1.2 Conflicts Identified & Recommended Resolutions
1. **Heal Loop Origin (Grafana vs. Backend Health Monitor):**
   - *Deck (Slide 3):* Draws the heal loop arrow from Grafana back to LLM Doctor API.
   - *Master Spec (Section 6):* Requires the model router to operate independently of Grafana; Grafana is strictly for monitoring, visualization, and alert notifications.
   - *Resolution:* All routing and self-healing decisions run inside the Flask backend's thread-safe `ModelRouter` and rolling-window health monitor. Grafana evaluates alert rules independently for operator visibility.
2. **Observability Packaging (`grafana/otel-lgtm` vs. Standalone Containers):**
   - *Deck (Slide 3):* Mentions single `otel-lgtm` container and marks Loki as planned.
   - *Master Spec (Section 12):* Prefers standalone Prometheus, Grafana, Tempo, Loki, and OpenTelemetry Collector with full Loki structured logging.
   - *Resolution:* Deploy 5 standalone containers via Docker Compose (`otel-collector`, `prometheus`, `tempo`, `loki`, `grafana`) with provisioned datasources, dashboards, and alerts.
3. **LLM Backend (`Ollama planned` / simulated vs. NVIDIA NIM APIs):**
   - *Deck (Slides 3–4):* Lists Ollama (planned) and simulated models/prices.
   - *Master Spec (Sections 4 & 8):* Requires real NVIDIA Build hosted inference APIs (`https://integrate.api.nvidia.com/v1`) via the OpenAI Python SDK with two independently configurable real models (`PRIMARY_MODEL`, `BACKUP_MODEL`).
   - *Resolution:* Use real NVIDIA NIM hosted models via `openai` SDK, keeping simulated slowdowns/errors strictly confined to an explicit dev-only fault-injection wrapper clearly flagged in UI and telemetry.
4. **User Interface (`chat / load script` vs. Enterprise React SaaS Console):**
   - *Deck (Slide 3):* Mentions chat / load script + Grafana.
   - *Master Spec (Section 7):* Specifies a 7-page React + TypeScript + Tailwind + Recharts + Lucide web application.
   - *Resolution:* Build the full 7-page React frontend consuming real backend APIs and linking directly to Grafana/Tempo traces.

---

## 2. Environment & Prerequisite Audit

Verified on host (`c:\Users\Himanshu Jain\aarogya-LLM`) on `2026-12-14`:

| Component | Detected Version / Status | Notes / Action Needed |
| :--- | :--- | :--- |
| **Workspace** | Empty directory | Needs full project scaffolding |
| **Python** | `3.14.7` (`pip 26.2.1`, `uv 0.12.7`) | Use Pydantic V2 only (`pydantic.v1` is incompatible with Python 3.14); verify binary wheels for `grpcio` / `pydantic-core` |
| **Node.js / npm** | `v24.21.0` / `11.19.0` | Compatible with Vite + React + TypeScript |
| **Docker & Compose** | `Docker 29.10.1`, `Compose v5.8.1` | Daemon verified running |
| **Git** | `2.55.0.windows.5` | Needs `git init` and `.gitignore` (never commit `.env`) |
| **`NVIDIA_API_KEY`** | **NOT SET** (runtime env var) | Read strictly from `.env` / process environment at runtime; never hardcoded, logged, or committed |

---

## 3. Phased Implementation Plan

### Phase 1 — Environment and Project Structure
- Initialize Git repo, `.gitignore`, `.env.example`, directory layout (`backend/`, `frontend/`, `monitoring/`, `scripts/`, `docs/`), Python virtual environment via `uv`, and dependency manifests (`requirements.txt`, `frontend/package.json`).
- **Verification:** `git status` clean of secrets, Python venv imports succeed, Node workspace installs cleanly.

### Phase 2 — NVIDIA Inference Integration
- Implement `backend/services/nvidia_client.py` using `openai.OpenAI` targeting NVIDIA's OpenAI-compatible API (`https://integrate.api.nvidia.com/v1` by default, with per-model `PRIMARY_BASE_URL` / `BACKUP_BASE_URL` and `PRIMARY_MODEL_PREFIX` / `BACKUP_MODEL_PREFIX`).
- Configure `PRIMARY_MODEL=z-ai/glm-5.3-flash` (`PRIMARY_MODEL_PREFIX=""`, effective ID `z-ai/glm-5.3-flash`) and `BACKUP_MODEL=nvidia/nemotron-3.5-bolt-e4b` (`BACKUP_MODEL_PREFIX="stg/"`, effective standalone ID `stg/nvidia/nemotron-3.5-bolt-e4b`).
- Do not assume identical generation parameters: omit unset per-model parameters so NVIDIA's documented defaults apply initially, and support independent verified overrides (`TEMPERATURE`, `TOP_P`, `MAX_TOKENS`, `TIMEOUT_SECONDS`, `EXTRA_BODY`) via environment variables.
- Handle both models' response formats (`content`, optional `reasoning_content` / `reasoning`, empty-content edge cases) and provider-reported `usage` (`prompt_tokens`, `completion_tokens`, `total_tokens`, optional `completion_tokens_details`), plus HTTP/SDK error classification (401 auth, 429 rate limit, 5xx provider error, timeout) and optional streaming TTFT + total latency.
- Implement `backend/observability/cost_tracker.py` + `backend/config/pricing.json` distinguishing measured token counts from estimates and returning `"Pricing unavailable"` when rates are not configured.
- **Verification:** Unit tests (mocked SDK responses for both GLM and Nemotron response shapes, error classes, and prefix resolution) and live smoke test against NVIDIA API when runtime environment is configured.

### Phase 3 — Backend API
- Build Flask application factory (`backend/app.py`), Flask-CORS, Pydantic V2 request/config validation, request size limits, security headers, and route blueprints:
  - `POST /api/chat`
  - `GET /api/health`
  - `GET /api/models`
  - `GET /api/metrics` (app JSON summary) and `/metrics` (Prometheus scrape endpoint)
  - `GET /api/observability`
  - `GET /api/requests` (paginated + filtered) and `GET /api/requests/<request_id>`
  - `GET /api/incidents`
  - `GET /api/routing/status` and `GET /api/routing/history`
  - `GET/PUT /api/settings` (non-secret runtime config updates with validation)
- **Verification:** `pytest` API contract & validation tests.

### Phase 4 — Model Router and Health Monitor
- Build `backend/router/model_router.py` and `backend/health/health_monitor.py`.
- Implement thread-safe 4-state machine: `PRIMARY_ACTIVE` → `FALLBACK_ACTIVE` → `RECOVERY_CHECK` → `PRIMARY_RESTORED` (returning to `PRIMARY_ACTIVE`).
- Rolling window evaluation (preventing single-request flapping), configurable thresholds (`LATENCY_THRESHOLD_SECONDS=5`, `ERROR_RATE_THRESHOLD=0.20`, `COOLDOWN_SECONDS=60`, `RECOVERY_SUCCESS_COUNT=3`), bounded retries with exponential backoff (never silently retrying a completed request across models unless safe), and sanitized low-volume recovery probes (never sending user chat history).
- **Verification:** Deterministic unit tests covering all 18 required test scenarios (fallback, cooldown, recovery, backup failure, concurrency).

### Phase 5 — OpenTelemetry Instrumentation
- Build `observability/tracing.py`, `observability/metrics.py`, `observability/logging_config.py`.
- Custom Prometheus metrics (low-cardinality labels only — no `request_id`, `user_id`, or prompt text): `llm_requests_total`, `llm_request_duration_seconds`, `llm_input_tokens_total`, `llm_output_tokens_total`, `llm_errors_total`, `llm_estimated_cost_usd`, `llm_model_switch_total`, `llm_model_health`, `llm_fallback_requests_total`.
- Meaningful trace spans: `incoming_request`, `model_selection`, `llm_inference`, `token_accounting`, `cost_calculation`, `response_completion`.
- Structured JSON logs with trace/span correlation and strict secret/prompt redaction.
- **Verification:** Tests asserting spans, metric increments, and log redaction.

### Phase 6 — Prometheus, Tempo, and Loki (Docker Compose Stack)
- Configure `docker-compose.yml` + `monitoring/otel/otel-collector-config.yaml`, `monitoring/prometheus/prometheus.yml`, `monitoring/tempo/tempo.yaml`, `monitoring/loki/loki-config.yaml`.
- Single, non-duplicate metric pipeline: Backend exposes `/metrics` → Prometheus scrapes `backend:5000/metrics`. OTel Collector receives OTLP (`4317`/`4318`) and exports traces → Tempo (`otlp`) and logs → Loki 3.x native `/otlp` (`otlphttp`).
- **Verification:** `docker compose up --build`, verify Prometheus targets `UP`, Tempo trace ingestion, Loki log ingestion via HTTP API queries.

### Phase 7 — Grafana Dashboards and Alerts
- Provision Grafana datasources (`Prometheus`, `Tempo`, `Loki` with trace-to-logs & metrics-to-traces links) and 6 JSON dashboards:
  1. Application Overview
  2. LLM Performance
  3. Model Comparison
  4. Token and Cost Analytics
  5. Error Monitoring
  6. Self-Healing Events
- Provision 6 Grafana Unified Alert rules (high p95 latency, increased error rate, primary unhealthy, backup unhealthy, excessive tokens, cost threshold exceeded).
- **Verification:** Live queries against Grafana API and controlled fault trigger to verify alert state transition (`Normal` → `Pending` → `Firing`).

### Phase 8 — React Frontend
- Scaffold Vite + React + TypeScript + Tailwind CSS + Lucide + Recharts in `frontend/`.
- Branding: dark navy/charcoal surfaces (`#0B1120`, `#111827`), teal (`#14B8A6`) & orange (`#F97316`) accents, Aarogya LLM logo integration.
- Build all 7 pages: Overview Dashboard, AI Chat Playground, Model Management, Self-Healing Center, Request Explorer (with Tempo trace links), Logs and Incidents, Settings.
- **Verification:** TypeScript build, Vitest + React Testing Library component & API integration tests, live browser verification.

### Phase 9 — Fault Injection and Self-Healing
- Implement explicit dev-only fault-injection middleware (`POST /api/admin/simulate-slowdown`, `POST /api/admin/simulate-errors`, `POST /api/admin/reset`), protected by `X-Admin-Token` and disabled when `APP_ENV=production`.
- Tag injected faults explicitly (`simulated=true`) across API responses, logs, traces, metrics, and UI badges.
- **Verification:** End-to-end fault injection → fallback → recovery verification.

### Phase 10 — Integration Testing & Load Testing
- Execute full `pytest` suite (18 core scenarios), frontend tests, observability pipeline verification, and `scripts/load_test.py`.
- **Verification:** All tests pass after final edits; real telemetry deltas confirmed in Prometheus, Tempo, Loki, and Grafana.

### Phase 11 — Documentation and Final Demo
- Finalize `README.md` (Windows PowerShell + Docker commands), `docs/SETUP.md`, `docs/API_REFERENCE.md`, `docs/DEMO_GUIDE.md`, `docs/TROUBLESHOOTING.md`.
- Build repeatable `scripts/demo.py` and `scripts/reset_demo.py` executing the 13-step hackathon walkthrough.
- **Verification:** Dry-run the complete 13-step live demo end-to-end.

---

## 4. Technical Risks & Mitigations

| Risk | Impact | Mitigation |
| :--- | :--- | :--- |
| **Missing `NVIDIA_API_KEY` or rate limits on free tier** | Blocks live inference & demo | Document `.env` placeholder in `.env.example`; handle `429` gracefully in client, surface rate-limit telemetry, and keep recovery probes low-volume |
| **Python 3.14 wheel availability in host vs. Docker** | Build failures on `grpcio`/`pydantic-core` | Pin Python `3.12-slim` or `3.13-slim` in backend `Dockerfile` while testing compatibility on host Python `3.14.7` with latest wheels |
| **NVIDIA model parameter/usage schema variance** | Crashes or missing token counts | Inspect per-model response defensively; handle absent `usage` by falling back to character/word estimation explicitly flagged `tokens_estimated=True` |
| **Duplicate Prometheus metrics ingestion** | Inflated request/cost counts | Enforce single metric path: Backend `/metrics` scraped by Prometheus; OTel Collector handles Traces + Logs only |
| **Router oscillation ("flapping")** | Frequent unwanted model switches | Rolling window minimum sample count (`min_samples`), consecutive unhealthy checks, cooldown timer, and `RECOVERY_SUCCESS_COUNT=3` hysteresis |
| **Windows Docker networking / CRLF issues** | Container startup or script failure | Force LF line endings via `.gitattributes`, use container service names internally, `localhost` for host access, and test in PowerShell |
