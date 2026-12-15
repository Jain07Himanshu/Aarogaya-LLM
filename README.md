# Aarogya LLM — Intelligent AI Observability and Self-Healing Platform

**Team:** Vada Pav Variables (`Pabitra Das` – Leader, `Paran Das`, `Rishikesh Deherkar`, `Himanshu B. Jain`, `Vedika Jain`)  
**Hackathon:** Grafana Observatory Hackathon / Grafana & Friends Mumbai — *Track 4: Observability for AI: Monitoring an LLM-Powered Application*

---

## 1. What Aarogya LLM Does

Traditional infrastructure dashboards monitor CPU and RAM, leaving engineering teams blind to silent LLM failures: multi-second tail latency, unexpected token consumption, upstream HTTP 429/5xx errors, and unattributed AI costs.

**Aarogya LLM** solves both observability and resilience together:
1. **Full-Stack LLM Observability:** Instruments every AI request lifecycle using **OpenTelemetry**, exporting **Prometheus** metrics, **Tempo** distributed traces, and **Loki** structured JSON logs into **Grafana**.
2. **Autonomous Self-Healing:** A thread-safe backend **ModelRouter** monitors rolling nearest-rank `p95` latency and error rates. When the primary model degrades repeatedly, new traffic automatically switches to a real backup NVIDIA NIM model—and restores primary traffic safely after a cooldown and isolated health probes.

---

## 2. System Architecture & Plane Separation

```text
USER (React Console :3001 / Vite Dev :5173)
  |
  v
FLASK BACKEND - AAROGYA DOCTOR API (:5000)
  +---- Security & Validation (Pydantic V2, Bounded Rate Limiter, X-Admin-Token, URL Allowlist)
  +---- Self-Healing ModelRouter + Rolling HealthMonitor (RLock thread-safe)
  |       +---- Primary: nvidia/nemotron-3.5-lightning-30b-a3b  (max_tokens=1024, timeout=30s)
  |       +---- Backup:  minimaxai/minimax-m3.1-flash           (max_tokens=1024, timeout=20s)
  +---- CostTracker (SQLite runtime_settings + backend/config/pricing.json)
  +---- Telemetry Instrumentation
          |---> Prometheus Scrape (/metrics, 5s) --> PROMETHEUS (:9090)
          |---> OTLP Collector (:4317) ------------> TEMPO (:3200) & LOKI (:3100)
                                                       |
                                                       v
                                                  GRAFANA (:3000)  [Visualization & Alerts ONLY]
```

**Core Architectural Principle:** Routing logic runs autonomously inside the Flask backend (`backend/router/model_router.py`). **Grafana never triggers routing changes**; Grafana is strictly the observability, trace/log investigation, and alerting plane so model failover continues working even if Grafana or Prometheus restarts.

---

## 3. Technology Stack

| Layer | Technologies Used |
| :--- | :--- |
| **Frontend** | React 18, TypeScript, Vite, Tailwind CSS, Recharts, Lucide Icons, Nginx (reverse proxy) |
| **Backend** | Python 3.12+ (host verified on Python 3.14.7), Flask, Flask-CORS, Pydantic V2, OpenAI Python SDK (`https://integrate.api.nvidia.com/v1`), SQLite |
| **AI Models** | NVIDIA Build Hosted NIM — Primary: `nvidia/nemotron-3.5-lightning-30b-a3b`, Backup: `minimaxai/minimax-m3.1-flash` |
| **Observability** | OpenTelemetry Python SDK, OpenTelemetry Collector Contrib, Prometheus, Grafana Tempo, Grafana Loki 3.x (`/otlp`), Grafana 11 |
| **Infrastructure** | Docker, Docker Compose (7-container stack with persistent named volumes) |
| **Testing** | Pytest (`59` backend tests), Vitest (`8` frontend tests), concurrent load generator (`scripts/load_test.py`) |

---

## 4. Requirements & Prerequisites

Before running Aarogya LLM locally, install:
1. **Git** (`git --version`)
2. **Docker Desktop** with Docker Engine 24+ and Docker Compose v2+ (`docker compose version`)
3. **NVIDIA Build API Key** — free prototyping key from [build.nvidia.com](https://build.nvidia.com/)
4. **Python 3.12+** (and optionally [`uv`](https://docs.astral.sh/uv/) for faster virtualenvs) — *needed to run tests, helper scripts, or local host mode*
5. **Node.js 20+** and **`npm`** — *only needed if running frontend tests, building locally, or using Vite dev mode*

---

## 5. Step-by-Step Quick Start for Beginners (Windows PowerShell)

### Step 1: Clone the Repository
```powershell
git clone https://github.com/Jain07Himanshu/Aarogaya-LLM.git
cd Aarogaya-LLM
```

### Step 2: Create Your Local `.env` From `.env.example`
> **Never commit `.env` to GitHub.** `.env` is ignored by `.gitignore`; only `.env.example` (which contains safe placeholder values) is committed.

```powershell
Copy-Item .env.example .env
```

Open `.env` in your editor and configure:
1. **NVIDIA API Key** (required for real LLM inference):
   ```env
   NVIDIA_API_KEY=nvapi-your-actual-key-here
   NVIDIA_BASE_URL=https://integrate.api.nvidia.com/v1
   ```
2. **Default Models & Self-Healing Thresholds** (pre-configured in `.env.example`):
   ```env
   PRIMARY_MODEL=nvidia/nemotron-3.5-lightning-30b-a3b
   BACKUP_MODEL=minimaxai/minimax-m3.1-flash
   LATENCY_THRESHOLD_SECONDS=5.0
   ERROR_RATE_THRESHOLD=0.20
   COOLDOWN_SECONDS=60
   RECOVERY_SUCCESS_COUNT=3
   ```
3. **Admin & Grafana Passwords** (replace placeholders for local use):
   ```env
   ADMIN_TOKEN=your-strong-local-admin-token
   GRAFANA_ADMIN_USER=admin
   GRAFANA_ADMIN_PASSWORD=your-local-grafana-password
   ```

### Step 3: Start Docker Desktop & Launch All 7 Containers
Make sure **Docker Desktop** is open and running, then run:
```powershell
# Build backend & frontend images and start all 7 services
docker compose up --build -d

# Wait ~20-30s and confirm all 7 containers show "healthy"
docker compose ps
```

You should see all 7 containers healthy:
- `aarogya-frontend` (`:3001`)
- `aarogya-backend` (`:5000`)
- `aarogya-otel-collector` (`:4317`, `:4318`, `:13133`)
- `aarogya-prometheus` (`:9090`)
- `aarogya-tempo` (`:3200`)
- `aarogya-loki` (`:3100`)
- `aarogya-grafana` (`:3000`)

Useful Docker management commands:
```powershell
# Follow live logs from all containers (Ctrl+C to stop watching)
docker compose logs -f

# Rebuild only backend or frontend after changing code
docker compose up -d --build backend
docker compose up -d --build frontend

# Stop containers cleanly WITHOUT deleting database or Grafana/Prometheus volumes
docker compose down
```

> [!CAUTION]
> **Do NOT run `docker compose down -v`** unless you intentionally want to wipe all stored SQLite history (`backend-data`) and monitoring volumes (`prometheus-data`, `tempo-data`, `loki-data`, `grafana-data`).

---

## 6. Optional: Local Development Mode (Run Python & React Without Rebuilding Docker)

If you want live code reloading for Python or React:
1. **Start only the 5 observability services in Docker:**
   ```powershell
   docker compose up -d otel-collector prometheus tempo loki grafana
   ```
2. **Set up the Python virtual environment and run Flask (`:5000`):**
   ```powershell
   uv venv .venv
   uv pip install --python .venv\Scripts\python.exe -r requirements.txt
   .venv\Scripts\python.exe -m backend.app
   ```
   *(Without `uv`: `python -m venv .venv` → `.venv\Scripts\pip.exe install -r requirements.txt` → `.venv\Scripts\python.exe -m backend.app`)*
3. **Install frontend packages and start Vite (`:5173`):**
   ```powershell
   npm --prefix frontend install
   npm --prefix frontend run dev
   ```

---

## 7. After Launching: How to Generate Traffic & Inspect Data Across Every Tool

### Step A — Generate Real LLM Traffic in Aarogya UI (`http://localhost:3001`)
1. Open **`http://localhost:3001`** *(or `http://localhost:5173` in Vite dev mode)*.
2. Click **AI Chat Playground** in the left sidebar.
3. Send 2–3 prompts (for example: `"Why does p95 latency matter for AI observability?"`). Notice each response shows:
   - Active model (`nvidia/nemotron-3.5-lightning-30b-a3b · primary`)
   - Measured latency (`ms`), provider-reported `In` / `Out` tokens, `Cost` (`Pricing unavailable` until USD rates are configured), `Req` ID, and a clickable **`Trace ...`** link.
4. Explore all 7 pages in the sidebar:
   - **Overview Dashboard:** Real-time KPIs, time-bucketed latency/tokens/request-volume/error-rate/cost charts, and model health cards.
   - **AI Chat Playground:** Live multi-turn NVIDIA inference chat.
   - **Model Management:** Primary/Backup health, per-model `p95` latency & error rates, and protected model switching (`X-Admin-Token` in memory).
   - **Self-Healing Center:** Live 4-state circuit breaker (`PRIMARY_ACTIVE`, `FALLBACK_ACTIVE`, `RECOVERY_CHECK`, `PRIMARY_RESTORED`), `Model-Switching History`, and dev-only controlled fault injection (`Simulate Primary Slowdown (+6s)`, `Simulate Primary Errors (503)`, `Clear Faults`).
   - **Request Explorer:** Filterable, paginated request metadata (`model`, `status`, `time_range`) + **`Inspect`** drawer + **`Open Trace in Tempo`** links (never stores prompt or response text).
   - **Logs & Incidents:** Filterable API errors, model switches, recovery events, config updates, and simulated faults.
   - **Settings:** Runtime threshold & reference USD pricing configuration (saved transactionally to SQLite using your `X-Admin-Token`).

---

### Step B — View Dashboards & Alerts in Grafana (`http://localhost:3000`)
1. Open **`http://localhost:3000/dashboards`**.
   - **Dashboards** load immediately in anonymous `Viewer` mode under folder **`Aarogya LLM`**:
     1. **Application Overview** (`aarogya-overview`)
     2. **LLM Performance** (`aarogya-performance`)
     3. **Model Comparison** (`aarogya-comparison`)
     4. **Token & Cost Analytics** (`aarogya-tokens-cost`)
     5. **Error Monitoring** (`aarogya-errors` — separates `Real Errors` from `Simulated Fault Errors`)
     6. **Self-Healing Events** (`aarogya-self-healing` — model health chart + Loki logs)
2. Click **Alerting → Alert rules** (`AarogyaLLM_SelfHealing_Alerts`) to view the 6 provisioned alert rules (`High LLM p95 Latency`, `Increased LLM Error Rate`, `Primary Model Unhealthy`, `Backup Model Unhealthy`, `Excessive Token Consumption`, `Estimated Cost Threshold Exceeded`).
3. **Important to open Explore (Tempo & Loki):** Grafana's anonymous `Viewer` role does not open `/explore`. Click **Sign in** (top-right) and log in with `GRAFANA_ADMIN_USER` (`admin`) and `GRAFANA_ADMIN_PASSWORD` from your `.env` before opening Tempo or Loki below!

---

### Step C — View Metrics in Prometheus (`http://localhost:9090` or Grafana Explore)
> Prometheus has its own standalone web UI at **`http://localhost:9090`** (no login needed).

1. **Confirm backend scraping:** Open `http://localhost:9090/targets` and verify `aarogya-backend` (`http://backend:5000/metrics`, `5s` interval) shows **`UP`**.
2. **Run queries:** Open `http://localhost:9090/graph` (or **Grafana Explore → Prometheus** in `Code` mode) and execute:
   ```promql
   # Total requests by model, role, status & simulated flag
   sum by (model, role, status, simulated) (llm_requests_total)

   # Global p95 latency in seconds (needs >= 2 scrapes/requests in window)
   histogram_quantile(0.95, sum by (le) (rate(llm_request_duration_seconds_bucket[5m])))

   # Model health gauges (1=Healthy, 0=Unhealthy)
   llm_model_health

   # Combined input + output tokens per model
   sum by (model) (llm_input_tokens_total + llm_output_tokens_total)

   # Real errors vs. simulated fault errors
   sum by (model, error_type, simulated) (llm_errors_total)
   ```

---

### Step D — View Distributed Traces in Tempo (via Grafana Explore)
> `http://localhost:3200` is Tempo's HTTP API only (for example `/ready`); it has **no standalone web UI**. Always inspect Tempo inside **Grafana Explore**.

1. Sign into `http://localhost:3000`, click **Explore** (`http://localhost:3000/explore`), and select **Tempo** in the top-left dropdown *(or click any `Trace` link in the Aarogya UI after signing into Grafana)*.
2. Use the **Search** tab (`Service Name = aarogya-doctor-api` → **Run query**), **TraceID** tab (paste a 32-hex `trace_id`), or **TraceQL** tab:
   ```traceql
   # All traces from Aarogya backend
   {resource.service.name="aarogya-doctor-api"}

   # Slow requests taking > 5 seconds
   {resource.service.name="aarogya-doctor-api" && duration > 5s}

   # Isolated recovery probe spans
   {resource.service.name="aarogya-doctor-api" && name="recovery_probe"}
   ```
3. Click any trace to inspect the 6 request spans (`incoming_request` → `model_selection` → `llm_inference` → `token_accounting` → `cost_calculation` → `response_completion`), and click **Logs for this span** (`tracesToLogsV2`) to jump straight to correlated Loki logs.

---

### Step E — View Structured JSON Logs in Loki (via Grafana Explore)
> `http://localhost:3100` is Loki's HTTP API only (`/ready`); it has **no standalone web UI**. Always inspect Loki inside **Grafana Explore** or the embedded dashboard log panels.

1. Sign into `http://localhost:3000`, click **Explore** (`http://localhost:3000/explore`), and choose **Loki** in the top-left dropdown *(or click **Query Loki Logs** on **Logs & Incidents**)*.
2. Toggle the editor to **Code** (top-right of query panel) and run:
   ```logql
   # All structured JSON logs from backend
   {service_name="aarogya-doctor-api"}

   # Self-healing failover & recovery logs
   {service_name="aarogya-doctor-api"} |~ "fallback_activation|recovery_check|primary_restoration|backup_unhealthy|backup_recovery"

   # Errors & warnings using JSON field parsing
   {service_name="aarogya-doctor-api"} | json | level=~"ERROR|WARNING|CRITICAL"

   # Logs matching a specific trace_id
   {service_name="aarogya-doctor-api"} |= "<paste-32-hex-trace-id>"
   ```
3. Expand any JSON log line and click its **`TraceID`** button (`derivedFields`) to jump back into that trace in **Tempo**.

---

### Step F — Check OpenTelemetry Collector Health (`http://localhost:13133`)
- Open `http://localhost:13133` in a browser or check `docker compose logs otel-collector` to verify OTLP receivers (`4317` gRPC / `4318` HTTP) are accepting traces (exported to Tempo) and logs (exported to `http://loki:3100/otlp`). Prometheus scrapes `/metrics` directly from the backend to prevent duplicate metrics.

---

## 8. Running Helper Scripts & Automated Tests

Set up Python dependencies locally first (if not already installed):
```powershell
uv venv .venv
uv pip install --python .venv\Scripts\python.exe -r requirements.txt
```

### Live Demo, Load Test & Reset Scripts (`scripts/`)
```powershell
# Run automated 13-step live self-healing demo (slowdown -> fallback -> cooldown -> recovery)
.venv\Scripts\python.exe scripts\demo.py

# Run concurrent load test against POST /api/chat
.venv\Scripts\python.exe scripts\load_test.py --requests 12 --concurrency 4

# Reset fault injection & return ModelRouter to PRIMARY_ACTIVE
.venv\Scripts\python.exe scripts\reset_demo.py
```

### Automated Test Suites & Frontend Build
```powershell
# Backend unit, router, observability, persistence & security tests (59 tests)
.venv\Scripts\pytest.exe -v

# Frontend component & API integration tests (8 tests)
npm --prefix frontend install
npm --prefix frontend test -- --run

# Production frontend TypeScript + Vite build
npm --prefix frontend run build
```

---

## 9. Repository Structure & File Guide

```text
aarogya-LLM/
├── .env.example                 # Safe env template (copy to .env locally; NEVER commit .env)
├── docker-compose.yml           # 7-container Compose orchestration + persistent named volumes
├── requirements.txt             # Backend Python dependencies
├── pyproject.toml               # Pytest configuration
├── backend/
│   ├── app.py                   # Flask app factory, CORS, rate-limit setup, settings restore, router startup
│   ├── Dockerfile               # Python 3.12-slim image
│   ├── config/                  # settings.py, persistence.py (SQLite runtime_settings), pricing.json
│   ├── health/                  # health_monitor.py (rolling N=20 windows, nearest-rank p95, backup recovery)
│   ├── models/                  # schemas.py (Pydantic V2), storage.py (SQLite metadata; zero prompt text)
│   ├── observability/           # metrics.py (9 Prometheus metrics), tracing.py, logging_config.py, telemetry.py, cost_tracker.py
│   ├── router/                  # model_router.py (4-state circuit breaker + sanitized probes)
│   ├── routes/                  # api.py (chat, health, models, metrics, requests, incidents, settings, admin)
│   ├── security/                # auth.py (hmac.compare_digest), errors.py, rate_limiter.py, url_validator.py
│   ├── services/                # nvidia_client.py (OpenAI SDK -> NVIDIA NIM), fault_injector.py (dev-only)
│   └── tests/                   # 59 automated Pytest tests across 10 files
├── frontend/
│   ├── Dockerfile & nginx.conf  # Static Vite bundle + reverse proxy (/api, /metrics -> backend:5000)
│   ├── package.json             # React 18, TS, Vite, Tailwind, Recharts, Lucide, Vitest
│   └── src/                     # 7 pages, memory-only AdminAuthContext, typed API client, 8 Vitest tests
├── monitoring/
│   ├── otel/otel-collector-config.yaml  # OTLP traces -> Tempo & logs -> Loki
│   ├── prometheus/prometheus.yml        # Direct 5s scrape of backend:5000/metrics
│   ├── tempo/tempo.yaml                 # Tempo trace store config
│   ├── loki/loki-config.yaml            # Loki 3.x OTLP ingestion & TSDB schema
│   └── grafana/provisioning/            # Datasources (Tempo<->Loki links), 6 dashboards & 6 alert rules
├── scripts/                     # demo.py, load_test.py, reset_demo.py
├── docs/                        # SETUP.md, ARCHITECTURE.md, API_REFERENCE.md, DEMO_GUIDE.md, TROUBLESHOOTING.md, TECHNICAL_DECISIONS.md
└── presentation/                # Pitch deck PPTX, technical appendix PPTX, 10-min live demo script, Q&A bank & assets
```

---

## 10. Quick Troubleshooting for New Setups

| Issue | Fix |
| :--- | :--- |
| **`/api/chat` fails with 401 or invalid API key error** | Verify `NVIDIA_API_KEY` is set inside `.env` (no quotes/spaces), then restart backend: `docker compose up -d --build backend`. |
| **Grafana Explore asks to `Sign in` or redirects** | Anonymous `Viewer` only opens Dashboards. Sign in at `http://localhost:3000` with `GRAFANA_ADMIN_USER` / `GRAFANA_ADMIN_PASSWORD` from `.env`. |
| **Grafana `p95 Latency (s)` shows blank right after startup** | Send at least `2` chat prompts and wait 5–10 seconds so Prometheus `rate(...[5m])` has >= 2 scraped counter increments. |
| **Settings save or fault injection returns `401 Unauthorized`** | Enter the exact `ADMIN_TOKEN` value from `.env` in the masked `X-Admin-Token (memory only)` input. |
| **`npm run dev` / `frontend` dependencies missing** | Run `npm --prefix frontend install` once before `npm --prefix frontend test` or `run dev`. |

---

## 11. Security, Persistence & Known Limitations

- **Zero Secrets / Zero Prompt Storage:** `.env`, API keys, user prompts, and model replies are never committed, logged, added to Prometheus labels, or stored in SQLite (`requests`, `routing_history`, `incidents`, `runtime_settings`).
- **Pricing Honesty:** `backend/config/pricing.json` defaults to `null` (`"Pricing unavailable"`) until an admin configures explicit USD rates per 1M tokens via **Settings**.
- **Known Limitations:**
  - Single-process `BoundedMemoryRateLimitStore`, `ModelRouter` rolling windows, and SQLite assume a single backend container; multi-replica production scaling requires Redis and PostgreSQL/ClickHouse.
  - Both models share `https://integrate.api.nvidia.com/v1`; cross-vendor or local Ollama fallback is a straightforward future extension of `nvidia_client.py`.
  - Tracing covers client-side/backend spans through NVIDIA NIM roundtrips; provider-internal GPU spans are outside hosted API telemetry.

---

## 12. Further Reading & Hackathon Materials

- **Docs:** [Setup Guide](docs/SETUP.md) | [Architecture](docs/ARCHITECTURE.md) | [API Reference](docs/API_REFERENCE.md) | [Demo Guide](docs/DEMO_GUIDE.md) | [Troubleshooting](docs/TROUBLESHOOTING.md) | [Technical Decisions](docs/TECHNICAL_DECISIONS.md)
- **Presentation & Judge Kit:** [Presentation README](presentation/README.md) | [10-Minute Live Demo Script](presentation/10_Minute_Live_Demo_Script.md) | [Judge Q&A Bank](presentation/Judge_QA_Question_Bank.md) | [Pitch Deck](presentation/Aarogya_LLM_Pitch_Deck.pptx) | [Technical Appendix](presentation/Aarogya_LLM_Technical_Appendix.pptx)
