# Aarogya LLM — Live Hackathon Demo Guide

Follow this repeatable 13-step walkthrough (automated in `scripts/demo.py` or interactively via the React UI + Grafana).

## Pre-Demo Reset
Ensure `.env` has a valid `NVIDIA_API_KEY`, the stack is running (`docker compose up -d`), and state is clean:
```powershell
.venv\Scripts\python.exe scripts\reset_demo.py
```

## Automated Run
```powershell
.venv\Scripts\python.exe scripts\demo.py
```

## Step-by-Step Interactive Walkthrough

1. **Start Stack:** Verify `docker compose ps` shows all 7 containers `healthy`. Open UI (`http://localhost:3001`) and Grafana (`http://localhost:3000`).
2. **Healthy Primary Traffic:** Send 2–3 prompts in **AI Chat Playground** (`nvidia/nemotron-3.5-lightning-30b-a3b`).
3. **Inspect Live Telemetry:** Show **Overview Dashboard** (time-bucketed Request Volume & Error Rate, Latency, Token Consumption, Cost Over Time / `Pricing unavailable` when unconfigured) and Grafana **Application Overview** / **Token & Cost Analytics**.
4. **Inject Slowdown:** In **Self-Healing Center** (or `POST /api/admin/simulate-slowdown`), enter `X-Admin-Token` and inject a `+6.0s` delay on `primary` (`simulated=true`).
5. **Observe Anomaly & Alert:** Send 3 requests. Observe latency spiking above `5s` and Grafana **High LLM p95 Latency** / **Primary Model Unhealthy** alerts.
6. **Backend Health Monitor Detection:** Rolling window evaluates repeated slow samples (`>= 3` samples, `>= 2` slow with nearest-rank `p95` or avg above `5.0s`).
7. **Automatic Fallback:** `ModelRouter` transitions `PRIMARY_ACTIVE` → `FALLBACK_ACTIVE`, switching new traffic to `minimaxai/minimax-m3.1-flash`.
8. **Verify Backup Serving:** Send a new chat prompt; confirm reply is served quickly by `minimaxai/minimax-m3.1-flash`.
9. **Investigate Tempo Trace:** In **Request Explorer** (or **Logs & Incidents**), click a request's **Trace** link to open Grafana Tempo and inspect `incoming_request` → `llm_inference` span duration and correlated Loki logs.
10. **Clear Injected Slowdown:** Click **Clear Faults** (or `POST /api/admin/reset` with `reset_router: false`), recording a `simulated_fault_reset` event.
11. **Cooldown & Recovery Probes:** Wait for cooldown (`60s` default) → `RECOVERY_CHECK` → 3 sanitized low-volume probes (`"Health probe: respond with OK."`, `max_tokens=16`, with `chat_template_kwargs: {"enable_thinking": false}` for Nemotron) succeed cleanly under `recovery_probe` spans.
12. **Automatic Restoration:** Router transitions `RECOVERY_CHECK` → `PRIMARY_RESTORED` → `PRIMARY_ACTIVE` (`nvidia/nemotron-3.5-lightning-30b-a3b`).
13. **Compare Models:** Open **Model Management** and Grafana **Model Comparison** to compare latency, error rate, token consumption, and cost across both models.
