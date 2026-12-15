# Aarogya LLM — Hackathon Pitch, Demo & Judge Preparation Kit

**Team:** Vada Pav Variables (`Pabitra Das` – Leader, `Paran Das`, `Rishikesh Deherkar`, `Himanshu B. Jain`, `Vedika Jain`)  
**Hackathon:** Grafana Observatory Hackathon / Grafana & Friends Mumbai  
**Track:** Track 4 — Observability for AI: Monitoring an LLM-Powered Application

---

## Contents of `presentation/`

| File / Folder | Purpose | Status |
| :--- | :--- | :--- |
| [Architecture_Explanation.md](Architecture_Explanation.md) | Complete engineering breakdown of the control plane, observability pipeline, 4-state `ModelRouter`, SQLite persistence, and security hardening | Ready |
| [10_Minute_Live_Demo_Script.md](10_Minute_Live_Demo_Script.md) | Exact `00:00`–`10:00` live operational walkthrough across the React UI (`:3001`) and Grafana (`:3000`), including pre-demo checklist and contingency fallbacks | Ready |
| [Judge_QA_Question_Bank.md](Judge_QA_Question_Bank.md) | Structured Q&A across Categories A–H (Project, Architecture, Observability, Self-Healing, Security, Testing, Scalability, Tough Judge Challenges), each with technical answer, 20–30s spoken answer, code evidence, and honest limitations | Ready |
| [Aarogya_LLM_Pitch_Deck.pptx](Aarogya_LLM_Pitch_Deck.pptx) | 7-slide Grafana & Friends Mumbai submission deck built on the official organizer template (`official_template_bg.png`) with live React UI + Grafana/Loki screenshots | Ready |
| [Aarogya_LLM_Technical_Appendix.pptx](Aarogya_LLM_Technical_Appendix.pptx) | 10-slide widescreen `16:9` engineering backup deck covering architecture diagrams, state machine, telemetry span lifecycle, 6 Grafana dashboards & 6 alerts, security evidence, live stack gallery, and roadmap | Ready |
| [Presentation_Assets/](Presentation_Assets/) | High-resolution (`1920x1080`) architecture/state-machine/telemetry diagrams, official organizer template background (`official_template_bg.png`), team logo, Stage 4 security screenshots, and 6 live stack captures (`live_overview_dashboard.png`, `live_chat_playground.png`, `live_chat_failover.png`, `live_self_healing_center.png`, `live_grafana_overview.png`, `live_grafana_self_healing.png`) | Ready |

---

## How to Use These Materials Before & During Judging

1. **Before arriving / T-15 minutes:**
   - Follow the Pre-Demo Preparation Checklist in [`10_Minute_Live_Demo_Script.md`](10_Minute_Live_Demo_Script.md): run `docker compose up -d`, confirm `docker compose ps` shows all 7 containers `healthy`, and run `.venv\Scripts\python.exe scripts\reset_demo.py`.
   - Warm up 1–2 prompts in **AI Chat Playground** (`http://localhost:3001`) and keep `http://localhost:3000/dashboards` open in a second tab.
   - Copy your local `ADMIN_TOKEN` (from `.env` — **never** open or display `.env` on projector!) into your clipboard so pasting into the masked `X-Admin-Token` field takes 1 second.
2. **During the pitch & live demo (10:00):**
   - Present the 3–4 slide pitch deck first, then run Parts 1–6 of [`10_Minute_Live_Demo_Script.md`](10_Minute_Live_Demo_Script.md) using exact timestamps (`00:00` → `10:00`).
   - Keep `Aarogya_LLM_Technical_Appendix.pptx` open in PowerPoint for rapid visual reference during Q&A (especially Slide 2 Architecture, Slide 3 Circuit Breaker, Slide 5 Dashboards/Alerts, and Slide 8 Verification Table).
3. **During judge Q&A:**
   - Use the **20–30 second spoken answer** column in [`Judge_QA_Question_Bank.md`](Judge_QA_Question_Bank.md) first, then point directly to the cited file paths, Prometheus metrics, or live Grafana panels if a judge probes deeper.

---

## Security & Truthfulness Checklist for Presenters

- Never display `.env`, `NVIDIA_API_KEY`, `ADMIN_TOKEN`, or `GRAFANA_ADMIN_PASSWORD` on screen.
- Always state clearly that **`POST /api/admin/simulate-*`** injects `simulated=true` test faults, whereas Primary (`nvidia/nemotron-3.5-lightning-30b-a3b`) and Backup (`minimaxai/minimax-m3.1-flash`) execute real hosted NVIDIA NIM inference.
- Always explain honestly that **`Pricing unavailable`** appears until an admin saves verified USD reference rates, and that distributed tracing spans wrap client-side NIM requests rather than provider-internal GPU execution.
