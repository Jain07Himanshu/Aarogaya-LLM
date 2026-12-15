# Aarogya LLM — 10-Minute Live Hackathon Demonstration Script

**Team:** Vada Pav Variables  
**Event:** Grafana & Friends Mumbai (Track 4 — Observability for AI)  
**Total Runtime:** **10:00** (exact operational walkthrough against the real Docker Compose stack)  
**Golden Rule:** Never reveal `.env` values, `NVIDIA_API_KEY`, `ADMIN_TOKEN`, or `GRAFANA_ADMIN_PASSWORD` on screen, in terminal output, or aloud. Keep `ADMIN_TOKEN` copied to your clipboard before judges arrive; the UI token input is masked (`type="password"`).

---

## Pre-Demo Preparation Checklist (Do 10 Minutes Before Judges Arrive)

1. **Start Docker Desktop & verify all 7 containers are healthy:**
   ```powershell
   docker compose up -d
   docker compose ps
   ```
   Confirm `aarogya-frontend`, `aarogya-backend`, `aarogya-otel-collector`, `aarogya-prometheus`, `aarogya-tempo`, `aarogya-loki`, and `aarogya-grafana` all show `healthy`.
2. **Reset demo state & warm up primary/backup models cleanly:**
   ```powershell
   .venv\Scripts\python.exe scripts\reset_demo.py
   ```
   Send 1–2 quick warm-up prompts in **AI Chat Playground** so Prometheus, Tempo, Loki, and Overview charts already contain real baseline data without consuming judge time on cold-start latency.
3. **Open two browser tabs side by side (100% zoom, clean presenter profile, clipboard holding `ADMIN_TOKEN`):**
   - **Tab 1:** `http://localhost:3001` (Aarogya LLM Console, on **Overview Dashboard**)
   - **Tab 2:** `http://localhost:3000/dashboards` (Grafana — **Important:** anonymous `Viewer` renders provisioned dashboards cleanly without login, **but Grafana `/explore` (Tempo/Loki) requires signing in!** Sign into Tab 2 as `admin` using your local `GRAFANA_ADMIN_PASSWORD` from `.env` *before* judges arrive so clicking `Open Trace in Tempo` / `Query Loki Logs` opens Explore directly without a `Sign in` prompt.)
4. **Have fallback terminal ready (minimized):**
   ```powershell
   # Automated script backup if needed:
   .venv\Scripts\python.exe scripts\demo.py
   ```

---

## Live 10-Minute Demonstration Sequence

### Part 1 — Introduction & Overview Dashboard (`00:00 – 01:15`, Duration: `1m 15s`)

- **00:00 – 00:40**
  - **Open:** Browser Tab 1 — `http://localhost:3001` (default landing view: **`Overview Dashboard`**).
  - **Action:** Point to the sidebar navigation (`Overview Dashboard`, `AI Chat Playground`, `Model Management`, `Self-Healing Center`, `Request Explorer`, `Logs & Incidents`, `Settings`) and the top status header showing `ROUTING STATE: PRIMARY_ACTIVE`, `Active: nvidia/nemotron-3.5-lightning-30b-a3b`, `Primary: Healthy`, `Backup: Healthy`.
  - **Expected Result:** Four KPI cards (`Total LLM Requests`, `Avg / p95 Latency`, `Token Consumption`, `Estimated Total Cost`) and model health cards reflect live measured counts from `GET /api/metrics`.
  - **Say to Judges:** *"LLM apps fail silently—high tail latency, token blowups, or upstream errors don't show up on CPU/RAM graphs. Aarogya LLM is an observability and autonomous self-healing platform built on OpenTelemetry, Prometheus, Tempo, Loki, and Grafana."*
  - **Technical Concept:** Real-time LLM KPI aggregation separated cleanly from infrastructure metrics; zero fabricated numbers (`Estimated Total Cost` explicitly shows `Pricing unavailable` until verified rates are saved).

- **00:40 – 01:15**
  - **Open:** Same page (`http://localhost:3001`), scroll smoothly to the Recharts panels.
  - **Action:** Hover over data points in **`Latency Over Time (ms)`**, **`Token Consumption Over Time`**, **`Request Volume & Error Rate (Time-Bucketed)`**, **`Cost Over Time (USD)`**, and **`Model Distribution (Requests)`**.
  - **Expected Result:** Tooltips display measured milliseconds, input/output token splits, bucketed error percentages, and per-model request distribution; `Cost Over Time (USD)` explicitly states `Pricing unavailable` when rates are unconfigured.
  - **Say to Judges:** *"Notice we track nearest-rank p95 latency and separate input vs. output tokens—and when NVIDIA NIM prototyping tier has no public USD rate configured, we honestly surface 'Pricing unavailable' rather than inventing fake dollar figures."*
  - **Technical Concept:** Honest cost accounting (`CostTracker`), time-bucketed telemetry, and nearest-rank `p95` percentile calculation.

---

### Part 2 — Live NVIDIA Inference & Request Explorer (`01:15 – 03:00`, Duration: `1m 45s`)

- **01:15 – 02:20**
  - **Open:** Sidebar button **`AI Chat Playground`** (`http://localhost:3001`).
  - **Action:** Point to **`Selected Active Model: nvidia/nemotron-3.5-lightning-30b-a3b (primary)`** and `PRIMARY_ACTIVE`. Click the input box (`placeholder="Ask Aarogya LLM a question..."`), type:
    `Why does p95 latency matter more than average latency for clinical AI assistants? Answer in 2 sentences.`
    Click **`Send`**.
  - **Expected Result:** Loading spinner (`Waiting for NVIDIA model response (nvidia/nemotron-3.5-lightning-30b-a3b)...`) resolves into a real NVIDIA NIM completion. Footer displays measured `Latency: <X> ms`, provider-reported `In: <N> · Out: <M>`, `Cost: Pricing unavailable`, `Req: <short-id>…`, and clickable link `Trace <10-hex>…`.
  - **Say to Judges:** *"This is a live call via the OpenAI SDK to NVIDIA Build's hosted NIM endpoint (`integrate.api.nvidia.com/v1`), routed by our backend `ModelRouter` and instrumented end-to-end with OpenTelemetry."*
  - **Technical Concept:** Real multi-provider/multi-model NVIDIA inference, provider-reported token extraction, and per-request OTel `trace_id` propagation.

- **02:20 – 03:00**
  - **Open:** Sidebar button **`Request Explorer`** (`http://localhost:3001`).
  - **Action:** Click **`Refresh`** if needed, locate the newest row at the top, and click **`Inspect`** in the `Details` column. Point to the filters (`Filter by model`, `Filter by status`, `Filter by time range`, `Rows per page`).
  - **Expected Result:** `Request Details` panel opens showing `Request ID`, `Trace ID`, `Model`, `Role`, `Duration`, `Input / Output Tokens`, `Cost`, `Simulated: false`, and **`Open Trace in Tempo`** link.
  - **Say to Judges:** *"Notice what is NOT stored here or in SQLite: your prompt or the model's answer. We store strict operational metadata and the 32-hex OpenTelemetry trace ID for compliance and debugging."*
  - **Technical Concept:** Privacy-preserving request metadata persistence (`SQLite`) and OTel trace correlation.

---

### Part 3 — Grafana Dashboards, Prometheus, Tempo Traces & Loki Logs (`03:00 – 05:15`, Duration: `2m 15s`)

- **03:00 – 04:05**
  - **Open:** Click **`Open Trace in Tempo`** in `Request Details` (opens Grafana Explore pre-filtered to that exact `trace_id` on datasource **`Tempo`** — `http://localhost:3000/explore?...`).
  - **Action:** Expand the trace waterfall spans in Grafana Explore. Then click **`Logs for this span`** (powered by Grafana `tracesToLogsV2` → datasource **`Loki`**).
  - **Expected Result:**
    - Tempo displays client-side span hierarchy: `incoming_request` → `model_selection` → `llm_inference` → `token_accounting` → `cost_calculation` → `response_completion`.
    - Pivoting to Loki shows structured JSON logs with `service_name="aarogya-doctor-api"`, matching `trace_id`, `request_id`, `model`, `event_type`, `status`, and `duration_ms`—with zero prompt text.
  - **Say to Judges:** *"In one click from a chat request, we jump into Tempo's 6 lifecycle spans—seeing how much time went to `llm_inference` versus our own backend—and pivot straight into correlated Loki structured logs via `trace_id`. To be transparent, `llm_inference` measures our client-side roundtrip; hosted NIM doesn't expose provider-internal GPU spans."*
  - **Technical Concept:** Distributed trace context propagation, `tracesToLogsV2`, and Loki native OTLP structured metadata ingestion (`otel-collector:4317` → `loki:3100/otlp`).

- **04:05 – 05:15**
  - **Open:** Browser Tab 2 (`http://localhost:3000/dashboards`) → folder **`Aarogya LLM`**.
  - **Action:**
    1. Click **`Aarogya LLM - Application Overview`** (`/d/aarogya-overview`) — show `Total Requests`, `Error Rate`, `p95 Latency (s)`, `Primary Health`, `Backup Health`.
    2. Click Dashboards → **`Aarogya LLM - Token & Cost Analytics`** (`/d/aarogya-tokens-cost`) or **`Model Comparison`** (`/d/aarogya-comparison`).
    3. Briefly open **Alerting → Alert rules** in the left Grafana menu and expand **`AarogyaLLM_SelfHealing_Alerts`** to show all 6 provisioned rules (`High LLM p95 Latency`, `Increased LLM Error Rate`, `Primary Model Unhealthy`, `Backup Model Unhealthy`, `Excessive Token Consumption`, `Estimated Cost Threshold Exceeded`).
  - **Expected Result:** Dashboards show live Prometheus metrics (scraped directly from `backend:5000/metrics` every `5s`—zero duplicate OTel metrics pipeline) and Grafana alerts reflect live evaluation states.
  - **Say to Judges:** *"Important architectural boundary: Grafana monitors and fires alerts for operators, but Grafana does NOT drive routing switches. Our Flask backend evaluates rolling health locally in memory so failover works in milliseconds even if Grafana is down."*
  - **Technical Concept:** Single non-duplicate Prometheus scrape pipeline (`backend:5000/metrics`) and strict separation of observability plane vs. control plane.

---

### Part 4 — Autonomous Self-Healing & Failover (`05:15 – 07:30`, Duration: `2m 15s`)

- **05:15 – 06:00**
  - **Open:** Browser Tab 1 (`http://localhost:3001`) → click sidebar **`Self-Healing Center`**.
  - **Action:** Point to the 4-state circuit breaker diagram cards (`PRIMARY_ACTIVE`, `FALLBACK_ACTIVE`, `RECOVERY_CHECK`, `PRIMARY_RESTORED`), `Primary Model Health` (`nvidia/nemotron-3.5-lightning-30b-a3b`), and `Backup Model Health` (`minimaxai/minimax-m3.1-flash`).
  - Under **`Controlled Fault Injection (Development Only)`**, click the password field (`placeholder="X-Admin-Token (memory only)"`), paste your clipboard `ADMIN_TOKEN` (masked dots), and click **`Simulate Primary Slowdown (+6s)`**.
  - **Expected Result:** Status pill displays `Injected +6.0s primary slowdown.` and a **`SIMULATED`** amber badge appears with `Active slowdown: +6s on primary`.
  - **Say to Judges:** *"Our dev-only fault injector wraps the primary client after URL validation and tags every affected trace, metric, incident, and log with `simulated=true`. Let's inject a +6s latency fault—above our 5.0s threshold—without touching one line of config on NVIDIA's side."*
  - **Technical Concept:** Admin-authenticated (`X-Admin-Token` + `hmac.compare_digest`), non-destructive fault wrapper + explicit `simulated=true` attribution.

- **06:00 – 07:05**
  - **Open:** Sidebar **`AI Chat Playground`** (`http://localhost:3001`).
  - **Action:** Send 2 short prompts sequentially (each will take ~6–8s while primary degrades; recall `MIN_SAMPLES_FOR_EVAL=3` and `>= 2` slow samples in `ROLLING_WINDOW_SIZE=20`):
    - Prompt 1: `Give one short metric for LLM reliability.` → click **`Send`**
    - Prompt 2: `Why track error rate separately from latency? 1 sentence.` → click **`Send`**
    - *(If rolling window needs one more sample to cross `MIN_SAMPLES_FOR_EVAL=3` with `>= 2` slow, send Prompt 3: `Define circuit breaker in 1 sentence.`)*
  - As soon as the header flips to **`FALLBACK_ACTIVE`** and **`Selected Active Model: minimaxai/minimax-m3.1-flash (backup)`**, send 1 follow-up prompt:
    - Prompt 4: `Confirm how you help recover degraded LLM pipelines.` → click **`Send`**
  - **Expected Result:**
    - Slow primary replies clearly display the **`SIMULATED`** badge and `Latency: >6000 ms`.
    - Backend health monitor flips to `FALLBACK_ACTIVE` (`minimaxai/minimax-m3.1-flash`).
    - Prompt 4 is immediately served by **`minimaxai/minimax-m3.1-flash · backup`** cleanly with `simulated` absent/false!
  - **Say to Judges:** *"We intentionally never fail over on a single outlier spike. Once the rolling window sees repeated breaches (`>= 2` slow samples with nearest-rank p95 > 5s), `ModelRouter` flips to `FALLBACK_ACTIVE`—and the very next user prompt seamlessly executes on a completely separate real NVIDIA NIM model (`minimaxai/minimax-m3.1-flash`)."*
  - **Technical Concept:** Thread-safe rolling-window hysteresis (`HealthMonitor`), autonomous failover, zero fake fallback models.

- **07:05 – 07:30**
  - **Open:** Sidebar **`Self-Healing Center`** (and quick peek at Tab 2 Grafana **`Aarogya LLM - Self-Healing Events`**, `/d/aarogya-self-healing`).
  - **Action:** Show the orange warning banner **`Automatic Fallback Active — Traffic Routed to minimaxai/minimax-m3.1-flash`**, `Model-Switching History` row `PRIMARY_ACTIVE → FALLBACK_ACTIVE`, and Grafana's `Primary Model Health = 0` / `Total Model Switches` increment + Loki self-healing logs.
  - **Expected Result:** Synchronized state across Flask, React, Prometheus, Grafana, and Loki.

---

### Part 5 — Cooldown, Sanitized Recovery Probes & Primary Restoration (`07:30 – 09:05`, Duration: `1m 35s`)

- **07:30 – 08:15**
  - **Open:** Tab 1 (`http://localhost:3001`) on **`Self-Healing Center`**.
  - **Action:** Click **`Clear Faults`** (`POST /api/admin/reset` with `reset_router: false` — token is still held in React memory context, never localStorage!).
  - **Expected Result:** Green pill confirms `Cleared fault injection (cooldown & recovery probes can now restore primary).` Notice routing stays in `FALLBACK_ACTIVE` while **`Cooldown Remaining`** counts down from `60.0 s`!
  - **Say to Judges:** *"Notice we do NOT snap traffic straight back to primary the moment a fault clears—that causes flapping. Instead, a 60-second cooldown protects stability while the backup model continues serving users."*
  - **Technical Concept:** Anti-flapping cooldown + separation between clearing an upstream fault and trusting primary again.

- **08:15 – 09:05**
  - **Open:** Remain on **`Self-Healing Center`** (watch the 5s auto-poll / click **`Overview`** or stay on **`Self-Healing Center`** while background probe thread runs every 5s).
  - *(Note on timing: Because `COOLDOWN_SECONDS=60`, use those 45–60s productively while explaining the probe design—don't stare silently at a countdown! You can even send 1 quick chat message showing backup still serves users cleanly during cooldown, then watch `RECOVERY_CHECK` light up.)*
  - **Action:** Point to **`Router State Machine`** transitioning `FALLBACK_ACTIVE` → **`RECOVERY_CHECK`** → watch **`Recovery Probe Progress`** tick `1 / 3` → `2 / 3` → `3 / 3 successes` → **`PRIMARY_RESTORED`** → **`PRIMARY_ACTIVE`**. Show **`Model-Switching History`**.
  - **Expected Result:** Green banner confirms **`Primary Model Restored — Traffic Returned to nvidia/nemotron-3.5-lightning-30b-a3b`** and `Primary: Healthy` turns green.
  - **Say to Judges:** *"During `RECOVERY_CHECK`, our background monitor sends an isolated, sanitized probe—`'Health probe: respond with OK.'` with `max_tokens=16` and `enable_thinking: false` for Nemotron—under dedicated `recovery_probe` spans. User prompts are never replayed into health probes. Three consecutive healthy probes restore primary traffic automatically."*
  - **Technical Concept:** Sanitized low-token probes, reasoning-token awareness (`enable_thinking: false`), and automatic `PRIMARY_RESTORED` → `PRIMARY_ACTIVE` transition.

---

### Part 6 — Security Controls, Privacy & Closing (`09:05 – 10:00`, Duration: `0m 55s`)

- **09:05 – 09:35**
  - **Open:** Sidebar **`Settings`** (`http://localhost:3001`), then briefly **`Logs & Incidents`**.
  - **Action:**
    - On **`Settings`**, point to **`NVIDIA API Key Status: Configured via environment`** and the **`Admin Token (required to save — memory only, never stored)`** field. Mention that saving settings persists atomically to SQLite `runtime_settings` and rejects untrusted inference base URLs (`validate_trusted_nvidia_base_url` allowlist: `https://integrate.api.nvidia.com/v1`).
    - On **`Logs & Incidents`**, click the **`Filter by event type`** dropdown to show `settings_updated`, `model_switch`, `recovery_event`, and `simulated_fault_reset`, plus clickable `trace=<id>` links.
  - **Expected Result:** Clean audit trail of security, configuration, fault, and recovery events without exposing credentials or prompt text.

- **09:35 – 10:00**
  - **Open:** Click sidebar **`Overview Dashboard`** for a crisp closing visual of healthy primary telemetry.
  - **Say to Judges:** *"To summarize: Aarogya LLM delivers complete OpenTelemetry metrics, traces, and logs in Grafana—paired with an autonomous, security-hardened backend router that detects degradation, switches to a real backup NVIDIA NIM model, safely verifies recovery, and restores primary traffic automatically. Thank you—we're ready for questions."*

---

## Live Demo Failure & Contingency Playbook

| Potential Issue During Demo | Immediate Fallback Action |
| :--- | :--- |
| **Live NVIDIA API latency naturally exceeds `5.0s` before fault injection** | Acknowledge it honestly! Real upstream NIM latency fluctuates (`4–7s` observed during testing). Explain that this actually proves our real health monitor catches live latency spikes automatically—and click **Clear Faults** / wait for cooldown to show real recovery. |
| **Internet/Wi-Fi drops at venue so NVIDIA NIM calls time out (`100%` error rate)** | Do **not** switch to fake responses. Instead: (1) show pre-verified real traces, Loki logs, and Grafana dashboards already persisted in Docker volumes (`prometheus-data`, `tempo-data`, `loki-data`, `backend-data`), and (2) point out that live timeouts immediately trigger `FALLBACK_ACTIVE` and log real `model_api_error` + `model_switch` incidents! |
| **Rate limit `HTTP 429` hit during rapid demo clicking** | Explain that this demonstrates our working Stage 3A `EndpointRateLimiter` (`30/60s` chat, `10/60s` admin) returning standardized JSON 429 responses rather than letting callers exhaust API quota. Wait briefly for the window to clear. |
| **Grafana Explore trace takes a few seconds to flush** | OpenTelemetry `BatchSpanProcessor` batches exports every few seconds. Wait ~5s and click **Run query** in Grafana Explore (Tempo), or use an earlier request from **Request Explorer**. |
