# Aarogya LLM — Troubleshooting Guide

## 1. `401 Unauthorized` on `/api/chat`
- **Cause:** `NVIDIA_API_KEY` is missing or invalid in `.env`.
- **Fix:** Add a valid key to `.env` (`NVIDIA_API_KEY=nvapi-...`) and restart the backend container (`docker compose up -d backend`).

## 2. `404` or `400` from NVIDIA Endpoint
- **Cause:** Model ID or prefix mismatch for your NVIDIA Build account tier.
- **Fix:** Verify `PRIMARY_MODEL=nvidia/nemotron-3.5-lightning-30b-a3b` and `BACKUP_MODEL=minimaxai/minimax-m3.1-flash` with `PRIMARY_MODEL_PREFIX=` and `BACKUP_MODEL_PREFIX=` in `.env` or **Model Management**.

## 3. Primary Model Fails Recovery Probes Despite Healthy Latency
- **Cause:** Reasoning models (such as Nemotron) can emit thinking tokens that consume small `max_tokens=16` probe budgets unless thinking is disabled for health probes.
- **Fix:** Confirm the backend includes Stage 1+ recovery probe logic (`ModelRouter._run_sanitized_probe` passes `extra_body={"chat_template_kwargs": {"enable_thinking": False}}` when `"nemotron"` is in the effective model ID). If running Docker, rebuild the backend container with `docker compose up -d --build backend`.

## 4. Tempo Search Returns Empty Right After Request
- **Cause:** OpenTelemetry `BatchSpanProcessor` buffers spans briefly before flushing to `otel-collector` → `tempo`.
- **Fix:** Wait 3–5 seconds and refresh Grafana Explore. Confirm `aarogya-otel-collector` and `aarogya-tempo` are healthy via `docker compose ps`.

## 5. Loki Logs Not Appearing
- **Cause:** Loki 3.x requires `limits_config.allow_structured_metadata: true` and schema `v13` (`tsdb`), and OTel Collector exports to `http://loki:3100/otlp`.
- **Fix:** Query `{service_name="aarogya-doctor-api"}` in Grafana Explore → Loki and check `docker compose logs otel-collector`.

## 6. Fault Injection Returns `401` or `403` (or Controls Disabled in UI)
- **`401`:** Missing or mismatched `X-Admin-Token` header compared to `ADMIN_TOKEN` in `.env`.
- **`403` / Disabled Notice:** `APP_ENV=production` or `ENABLE_FAULT_INJECTION=false` disables fault injection by design on both backend and UI.

## 7. Settings Save Validation or Persistence Errors (`400` / `500`)
- **`400` Validation Error:** Invalid numeric thresholds (`latency_threshold_seconds <= 0.1`, `error_rate_threshold` outside `(0, 1]`, `cooldown_seconds < 1`, non-integer `recovery_success_count < 1`), blank model IDs, or non-finite / negative pricing values.
- **`500` Persistence Error:** SQLite could not commit the `runtime_settings` transaction (e.g., disk full or read-only volume). No partial configuration is applied in memory. Check `docker compose logs backend` and volume permissions on `backend-data`.

## 8. Resetting Persisted Runtime Settings Safely
- **Cause:** Customized models, router thresholds, or pricing saved via **Settings** / **Model Management** persist across container restarts in SQLite (`runtime_settings` table inside `/app/backend/data/aarogya.db`).
- **Safe Fix (keeps all request history & incidents):** Delete only the `runtime_settings` entries and restart `backend`:
  ```powershell
  docker compose exec backend python -c "from backend.models.storage import TelemetryStorage; s = TelemetryStorage('/app/backend/data/aarogya.db'); s.delete_runtime_entries(('runtime_config', 'model_pricing')); s.close()"
  docker compose restart backend
  ```

## 9. Windows Docker Volume / Port Issues
- Ensure ports `3000`, `3001`, `3100`, `3200`, `4317`, `4318`, `5000`, `9090` are free.
- Ensure Docker Desktop is running before executing `docker compose up --build -d`.
