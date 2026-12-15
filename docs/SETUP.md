# Aarogya LLM — Setup Guide (Windows & Docker)

## 1. Prerequisites
- **Docker Desktop** (Docker Engine 24+ and Docker Compose v2+)
- **Python 3.12+** (tested on Python 3.14.7 with `uv`)
- **Node.js 20+** and `npm`
- **NVIDIA Build API Key** (`NVIDIA_API_KEY` from `build.nvidia.com`)

---

## 2. Environment Configuration (Windows PowerShell)

1. Copy `.env.example` to `.env`:
   ```powershell
   Copy-Item .env.example .env
   ```
2. Edit `.env` locally (never commit `.env`):
   - Set `NVIDIA_API_KEY=nvapi-...`
   - Keep `NVIDIA_BASE_URL=https://integrate.api.nvidia.com/v1`
   - Default model configuration:
     ```env
     PRIMARY_MODEL=nvidia/nemotron-3.5-lightning-30b-a3b
     PRIMARY_MODEL_PREFIX=
     PRIMARY_MAX_TOKENS=1024
     PRIMARY_TIMEOUT_SECONDS=30

     BACKUP_MODEL=minimaxai/minimax-m3.1-flash
     BACKUP_MODEL_PREFIX=
     BACKUP_MAX_TOKENS=1024
     BACKUP_TIMEOUT_SECONDS=20
     ```
   - Default router thresholds:
     ```env
     LATENCY_THRESHOLD_SECONDS=5.0
     ERROR_RATE_THRESHOLD=0.20
     COOLDOWN_SECONDS=60
     RECOVERY_SUCCESS_COUNT=3
     ROLLING_WINDOW_SIZE=20
     MIN_SAMPLES_FOR_EVAL=3
     MAX_RETRIES=1
     RETRY_BACKOFF_SECONDS=0.5
     ```
   - Set a strong local `ADMIN_TOKEN` for `/api/admin/*` fault-injection routes (`ENABLE_FAULT_INJECTION=true` in development; automatically disabled if `APP_ENV=production`).
   - API rate-limiting and proxy trust defaults (configurable per environment):
     ```env
     RATE_LIMIT_ENABLED=true
     RATE_LIMIT_STORAGE=memory
     RATE_LIMIT_MAX_KEYS=10000
     CHAT_RATE_LIMIT_REQUESTS=30
     CHAT_RATE_LIMIT_WINDOW_SECONDS=60
     ADMIN_RATE_LIMIT_REQUESTS=10
     ADMIN_RATE_LIMIT_WINDOW_SECONDS=60
     TRUSTED_PROXIES=
     ```
     *Note:* `RATE_LIMIT_STORAGE=memory` enforces bounded single-process limits for local development/Docker; multi-replica production deployments require a shared external store (e.g., Redis) and explicit `TRUSTED_PROXIES` CIDRs behind reverse proxies.

---

## 3. Running the Full Stack via Docker Compose

```powershell
# Build and start all 7 services
docker compose up --build -d

# Check container health
docker compose ps

# Follow logs
docker compose logs -f

# Rebuild only backend or frontend after local code edits
docker compose up -d --build backend
docker compose up -d --build frontend

# Stop and remove containers (volumes preserved)
docker compose down
```

### Service Endpoints
| Service | Host URL | Internal Container Address | Notes |
| :--- | :--- | :--- | :--- |
| **Aarogya LLM UI** | `http://localhost:3001` | `frontend:80` | React SaaS Console (Nginx) |
| **Flask Doctor API** | `http://localhost:5000` | `backend:5000` | REST API + `/metrics` |
| **Grafana** | `http://localhost:3000` | `grafana:3000` | Dashboards, Alerts, Explore (`admin` / `$GRAFANA_ADMIN_PASSWORD`) |
| **Prometheus** | `http://localhost:9090` | `prometheus:9090` | Metrics TSDB |
| **Tempo** | `http://localhost:3200` | `tempo:3200` | Distributed Trace API |
| **Loki** | `http://localhost:3100` | `loki:3100` | Structured JSON Logs API |
| **OTel Collector** | `localhost:4317` / `4318` | `otel-collector:4317` | OTLP gRPC / HTTP receiver + healthcheck `:13133` |

---

## 4. Local Development Mode (Without Docker for App Code)

### Backend
```powershell
uv venv .venv
uv pip install --python .venv\Scripts\python.exe -r requirements.txt
.venv\Scripts\python.exe -m backend.app
```

### Frontend
```powershell
npm --prefix frontend install
npm --prefix frontend run dev
```
The Vite dev server runs at `http://localhost:5173` and proxies `/api/*` and `/metrics` to `http://localhost:5000`.

### Automated Verification
```powershell
.venv\Scripts\pytest.exe -v
npm --prefix frontend run test
npm --prefix frontend run build
```

---

## 5. Runtime Persistence, Pricing & Safe Reset

- **Persisted vs. Environment-Only:**
  - **SQLite (`runtime_settings` table in `SQLITE_DB_PATH`, Docker `backend-data` volume):** `runtime_config` (non-secret `primary_model`, `backup_model`, and `router` parameters) and `model_pricing` (per-model USD rates per 1M tokens).
  - **Environment-Only (`.env`):** `NVIDIA_API_KEY`, `ADMIN_TOKEN`, `APP_ENV`, `ENABLE_FAULT_INJECTION`, `CORS_ORIGINS`, `RATE_LIMIT_*`, `TRUSTED_PROXIES`, and storage paths.
- **Startup Restoration:** On backend startup, `restore_persisted_settings()` loads and Pydantic-validates `runtime_config` and `model_pricing` before initializing `ModelRouter`. Corrupted JSON or invalid schemas trigger a sanitized warning (`settings_restore_fallback`) and fall back cleanly to `.env` / `backend/config/pricing.json`.
- **Pricing Configuration:** Unconfigured models remain `Pricing unavailable` (never fabricated). Saving finite, non-negative input/output USD rates per 1M tokens via **Settings** persists them to SQLite so subsequent requests and restarts use those rates.
- **Safe Reset (Preserving Telemetry & Request History):**
  Do **not** delete `aarogya.db` if you want to keep request logs and incidents. Reset only `runtime_settings` back to `.env` and `pricing.json` defaults by running:
  ```powershell
  docker compose exec backend python -c "from backend.models.storage import TelemetryStorage; s = TelemetryStorage('/app/backend/data/aarogya.db'); s.delete_runtime_entries(('runtime_config', 'model_pricing')); s.close()"
  docker compose restart backend
  ```
