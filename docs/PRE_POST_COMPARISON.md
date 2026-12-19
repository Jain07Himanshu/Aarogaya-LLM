# PRE vs POST Comparison — Track 4 Observability for AI

- **REPO A (PRE — Challenge Starter Kit):** https://github.com/grafanamumbai/llm-observability-starter
- **REPO B (POST — Team Submission):** https://github.com/Jain07Himanshu/Aarogaya-LLM

> Note: Repo A and Repo B are not a fork-and-fix pair; they address the same Track 4 problem statement from different codebases. Below is the failure-class mapping showing how Repo B addresses the latent runtime faults, observability blind spots, and latency/reliability issues present in Repo A, along with the remaining open gaps.

```text
================================================================================
FINAL VERDICT
================================================================================

Repo A (llm-observability-starter) is a deliberately broken teaching artefact. It
ships six switchable, production-grade failure modes and ZERO of the five required
observability deliverables, so every one of those failures happens invisibly.

Repo B (Aarogaya-LLM) is a different application built for the same Track 4 brief
that removes those failure classes at the architecture level: full request tracing,
bounded-cardinality metrics, redacted structured logs, bounded retries, a real rate
limiter, autonomous model failover, and provisioned dashboards plus alerts.

Repo B still leaves four things unimplemented: tail-based sampling, prompt-version
(v1 vs v2) tracking, metric exemplars, and the Grafana MCP server.

Verdict in one line: Repo A cannot see its own failures; Repo B sees most of them
and fixes them, but not all five deliverables are closed.


================================================================================
0. WHAT THE TWO REPOS ACTUALLY ARE  (read this first)
================================================================================

These are NOT a fork-and-fix pair. They are related by problem statement, not by
code lineage, so a commit-level diff is impossible. What follows is a failure-class
mapping.

+------------------+------------------------------------+-------------------------------+
|                  | Repo A: llm-observability-starter  | Repo B: Aarogaya-LLM          |
+------------------+------------------------------------+-------------------------------+
| Role             | The challenge starter kit          | A team submission for the     |
|                  | handed to teams                    | same challenge                |
| Origin           | grafanamumbai org                  | Jain07Himanshu, team "Vada    |
|                  |                                    | Pav Variables"                |
| Domain           | Customer-support RAG assistant     | Healthcare "Aarogya Doctor"   |
|                  | (/ask, /rag, /agent)               | LLM gateway + self-healing    |
|                  |                                    | router                        |
| Backend          | FastAPI, Python 3.11, uv workspace | Flask, Python 3.12, pip       |
| Frontend         | None (Swagger only)                | React + Vite + Tailwind,      |
|                  |                                    | 7 pages                       |
| LLM              | LLM_MODE=mock offline stub         | Real NVIDIA NIM models        |
|                  | (optional Ollama / OpenAI)         | (primary + backup)            |
| Backend code     | ~1,300 lines (demo + SDK)          | ~7,500 lines                  |
| Test suite       | 49 tests, all pass                 | 59 tests, all pass            |
| Deliverables     | 0 of 5 (it is the "before" state)  | 4 of 5 (see section 3)        |
+------------------+------------------------------------+-------------------------------+

Important: Repo A's own test suite PASSES (49/49). Its bugs are latent and
intentional. They are not crashes and not failing tests. The damage is behavioural
and telemetry-shaped.


================================================================================
1a. REPO A: THE SIX PLANTED RUNTIME FAULTS
================================================================================

All toggled at runtime with POST /admin/chaos  {"profile": "<name>"}
Source file: demo/demo/server.py

+---+-----------------+------------------------------+-----------------+-----------------------------+
| # | Chaos profile   | What breaks                  | Where           | Effect on the system        |
+---+-----------------+------------------------------+-----------------+-----------------------------+
| 1 | slow_rag        | Retrieval sleeps 2.1 s on    | server.py:      | p95 blows past any SLO;     |
|   |                 | every call                   | 152-153         | looks like a model problem  |
|   |                 |                              |                 | but is a retrieval problem  |
| 2 | poor_retrieval  | Retrieval returns one        | server.py:      | Off-topic context gives     |
|   |                 | hard-coded irrelevant doc    | 155-162         | wrong or refusing answers,  |
|   |                 | ("The weather forecast is    |                 | with HTTP 200               |
|   |                 | sunny today")                |                 |                             |
| 3 | rate_limit      | All three endpoints raise    | server.py:      | Burst of 429s; no backoff,  |
|   |                 | bare HTTP 429                | 424, 468, 509   | no Retry-After, no client   |
|   |                 |                              |                 | handling                    |
| 4 | mcp_retry_loop  | Agent calls the MCP tool 3x  | server.py:      | Runaway retries: 3x tokens, |
|   |                 | in an unconditional for loop | 546-555         | 3x tool load, no backoff,   |
|   |                 |                              |                 | no idempotency key, no      |
|   |                 |                              |                 | error check between tries   |
| 5 | silent_bad      | Response "answer" overwritten| server.py:      | Classic silent failure:     |
|   |                 | with empty string, still 200 | 447-448, 492-   | green dashboard, useless    |
|   |                 |                              | 493, 562-563    | answer                      |
| 6 | v2_regression   | Forces prompt_version="v2",  | server.py:      | Cost regression plus        |
|   |                 | a prompt saying "be detailed | 201-209,        | quality regression hidden   |
|   |                 | and repeat relevant          | 278-279         | behind HTTP 200; answer     |
|   |                 | information", and triples    |                 | also replaced by a canned   |
|   |                 | the token count              |                 | "Your request has been      |
|   |                 |                              |                 | processed."                 |
+---+-----------------+------------------------------+-----------------+-----------------------------+


================================================================================
1b. REPO A: DESIGN DEFECTS (the real reason it cannot be observed)
================================================================================

+----+-------------------------------------------+---------------------------------------------+
| #  | Defect                                    | Evidence                                    |
+----+-------------------------------------------+---------------------------------------------+
| 7  | Only /ask has a span. /rag and /agent     | server.py:433 (the only                    |
|    | have zero spans, so retrieval, prompt,    | start_as_current_span), TODO at 476, 517    |
|    | inference and tool never form one trace   |                                             |
| 8  | traceparent is accepted but never used.   | server.py:349, 353, 554                     |
|    | The MCP hop is a trace dead end           |                                             |
| 9  | PII flows in-band by design. Request      | server.py:87-89;                            |
|    | models carry email, phone, pan; the SDK   | sdk/llm_obs/handler.py:65                   |
|    | writes the RAW PROMPT into a span         | (llm_obs.prompt);                           |
|    | attribute; collector has a redaction TODO;| otelcol-config.yaml TODO;                   |
|    | traffic generator deliberately posts PII  | traffic.py FAKE_CUSTOMERS                   |
| 10 | No Prometheus metrics in app code. No RED,| repo-wide grep: no prometheus_client usage  |
|    | no TTFT, no p95/p99, no tokens, no cost,  | anywhere in demo/ or sdk/                   |
|    | no prompt_version, no exemplars. Only the |                                             |
|    | collector scrapes itself                  |                                             |
| 11 | No tail-based sampling. Pipeline is       | otelcol-config.yaml:24-30, 72-77            |
|    | [batch] only, with an ATTENDEE TODO       |                                             |
| 12 | No dashboards, no alert rules. dashboards/| dashboards/provisioning/datasources/        |
|    | holds one datasource YAML and nothing else| otel-lgtm.yaml (only file)                  |
| 13 | No structured logging, no Loki            | repo-wide grep: zero logging setup          |
|    | correlation. Logs never reach Loki with   |                                             |
|    | trace_id                                  |                                             |
| 14 | Retrieval quality is inherently weak:     | server.py:111-180                           |
|    | 128-dim hashing bag-of-words, no stop     |                                             |
|    | words, no stemming, and an "if score > 0" |                                             |
|    | filter that can return ZERO documents;    |                                             |
|    | infer() then still answers confidently    |                                             |
| 15 | Answer quality is unmeasurable. In mock   | server.py:233-269                           |
|    | mode the answer is keyword-matched off the|                                             |
|    | PROMPT STRING, not the retrieved context, |                                             |
|    | so grounding cannot be checked            |                                             |
| 16 | Cost telemetry never reaches the          | sdk/llm_obs/pricing.py vs                   |
|    | endpoints. Pricing lives only in the      | demo/demo/server.py                         |
|    | LangChain callback path, which the FastAPI|                                             |
|    | demo never uses                           |                                             |
| 17 | Mislabeled TTFT. For non-mock modes       | server.py:272, 330-339                      |
|    | ttft_ms is set to TOTAL elapsed time;     |                                             |
|    | simulated_ttft_ms is bound only inside the|                                             |
|    | mock branch                               |                                             |
| 18 | The MCP "service boundary" is fake.       | server.py:26; mcp_tools.py mounted on the   |
|    | MCP_BASE_URL defaults to 127.0.0.1:8000,  | same FastAPI app                            |
|    | the same app, so there is no real         |                                             |
|    | cross-service hop to trace                |                                             |
| 19 | Global mutable chaos state with no lock   | server.py:29, 580-593                       |
+----+-------------------------------------------+---------------------------------------------+


================================================================================
2. REPO B: HOW EACH FAILURE CLASS IS REMOVED
================================================================================

+------------------------------+--------------------------------------------+----------------------------+
| Repo A failure class         | Repo B solution                            | File                       |
+------------------------------+--------------------------------------------+----------------------------+
| 7  No cross-boundary tracing | Full span chain per request:               | observability/tracing.py   |
|                              | incoming_request > model_selection >       |                            |
|                              | llm_inference > token_accounting >         |                            |
|                              | cost_calculation > response_completion;    |                            |
|                              | exceptions recorded with StatusCode.ERROR  |                            |
| 8  Broken trace propagation  | trace_id captured at the root span and     | tracing.py:54-66;          |
|                              | threaded through every log line, every DB  | routes/api.py:272-286      |
|                              | row, the API response, and a ready Grafana |                            |
|                              | Tempo deep link                            |                            |
| 9  PII in spans and logs     | Two layers: (a) the API NEVER COLLECTS     | models/schemas.py:23-45;   |
|                              | email/phone/pan - ChatRequest takes only   | observability/             |
|                              | prompt/messages; (b) sanitize_dict() blanks| logging_config.py:19-67    |
|                              | prompt, messages, reply, content, api_key, |                            |
|                              | authorization, password, admin_token and   |                            |
|                              | regex-redacts nvapi-... and Bearer ...;    |                            |
|                              | prompts and replies are never persisted    |                            |
| 10 No metrics                | 9 Prometheus instruments with BOUNDED      | observability/metrics.py   |
|                              | labels only (model, role, status,          |                            |
|                              | simulated, error_type, estimated) - no     |                            |
|                              | prompt, user_id or trace_id labels;        |                            |
|                              | latency histogram buckets 0.1 s to 30 s    |                            |
| 11 No tail sampling          | NOT SOLVED. Collector pipeline is [batch]  | monitoring/otel/           |
|                              | only                                       | otel-collector-config.yaml |
| 12 No dashboards or alerts   | 6 provisioned dashboards (overview, error  | monitoring/grafana/        |
|                              | monitoring, LLM performance, model         | provisioning/              |
|                              | comparison, self-healing events, token and |                            |
|                              | cost analytics) plus 6 unified alert rules |                            |
|                              | with low-traffic noise guards              |                            |
|                              | (clamp_min(..., 0.001))                    |                            |
| 13 No logs in Loki           | Structured JSON logger to stdout AND OTLP  | logging_config.py;         |
|                              | to loki:3100/otlp, carrying trace_id,      | datasources.yaml           |
|                              | span_id, request_id, model, event_type,    |                            |
|                              | status, duration_ms; Tempo datasource wired|                            |
|                              | with tracesToLogsV2                        |                            |
| 1  slow_rag (2.1 s sleep)    | Rolling nearest-rank p95 plus average      | health/health_monitor.py:  |
|                              | latency evaluation; crossing the threshold | 14-135                     |
|                              | with enough samples trips the router       |                            |
| 2  poor_retrieval            | Not an RAG app, so no retrieval stage. The | -                          |
|                              | equivalent class (bad model output) is     |                            |
|                              | caught only operationally (see section 5)  |                            |
| 3  Blind 429 bursts          | Bounded, thread-safe sliding-window limiter| security/rate_limiter.py   |
|                              | with LRU eviction and TTL pruning,         |                            |
|                              | trusted-proxy-aware client IP resolution,  |                            |
|                              | and X-RateLimit-* plus Retry-After headers |                            |
| 4  Unbounded MCP retries     | SDK called with max_retries=0; retry       | services/                  |
|                              | decisions explicit per error (retryable    | nvidia_client.py:41-50,    |
|                              | flag), status >= 500 only; backup failure  | 154, 260-309;              |
|                              | returns a structured 503 instead of        | docs/ARCHITECTURE.md       |
|                              | looping                                    | section 3                  |
| 5  Silent 200 empty answer   | Partially solved: empty or whitespace      | models/schemas.py;         |
|                              | content rejected at the schema layer,      | routes/api.py:320-345;     |
|                              | finish_reason surfaced, tokens_estimated   | presentation/Judge_QA_     |
|                              | exposed, every failure path records an     | Question_Bank.md A2        |
|                              | incident plus llm_errors_total. SEMANTIC   |                            |
|                              | ungroundedness is explicitly out of scope  |                            |
| 6  v2 cost and quality drift | No prompt versioning exists, so the exact  | metrics.py;                |
|                              | regression cannot recur. The cost-drift    | alerts.yaml:197, 240       |
|                              | signal is covered by llm_estimated_cost_usd|                            |
|                              | plus token counters and a 15-minute cost   |                            |
|                              | alert; latency and error drift by the      |                            |
|                              | router                                     |                            |
| 19 Unlocked global state     | Every state mutation guarded by            | router/model_router.py;    |
|                              | threading.RLock (router, fault injector);  | services/fault_injector.py;|
|                              | SETTINGS_LOCK around SQLite transactions   | app.py                     |
| New: self-healing (A lacks)  | PRIMARY_ACTIVE > FALLBACK_ACTIVE >         | router/model_router.py;    |
|                              | RECOVERY_CHECK > PRIMARY_RESTORED with     | health/health_monitor.py   |
|                              | cooldown, MIN_SAMPLES_FOR_EVAL flapping    |                            |
|                              | guard, sanitised probes (max_tokens=16,    |                            |
|                              | enable_thinking=False for Nemotron)        |                            |
| New: fault separation        | Dev-only FaultInjector, disabled in        | services/fault_injector.py;|
|                              | production via fault_injection_allowed;    | metrics.py                 |
|                              | simulated requests tagged simulated=true   |                            |
|                              | in metrics, logs and SQLite so test traffic|                            |
|                              | never pollutes SLO data                    |                            |
+------------------------------+--------------------------------------------+----------------------------+


================================================================================
3. SCORECARD AGAINST REPO A'S FIVE MANDATORY DELIVERABLES
================================================================================

Source: PROBLEM_STATEMENT.md

+----+----------------------------------------+--------------------------------+--------------------------------+
| #  | Deliverable                            | Repo A                         | Repo B                         |
+----+----------------------------------------+--------------------------------+--------------------------------+
| 1  | Cross-boundary OTel instrumentation    | 1 span on /ask only; /rag and  | Full 6-span chain per request; |
|    | (gen_ai.* semantic conventions)        | /agent bare; traceparent       | trace_id correlated across     |
|    |                                        | dropped                        | metrics, traces and logs       |
| 1b | PII redaction before Tempo and Loki    | Raw prompt written to a span   | PII never collected; prompt    |
|    |                                        | attribute; no redaction        | and reply fields redacted;     |
|    |                                        | processor                      | secrets regex-stripped; no     |
|    |                                        |                                | prompt persisted               |
| 2  | Bounded-cardinality RED, latency,      | None                           | RED plus latency histogram     |
|    | token and cost metrics, with exemplars |                                | plus tokens plus USD cost,     |
|    |                                        |                                | bounded labels - BUT NO        |
|    |                                        |                                | EXEMPLARS                      |
| 2b | prompt_version (v1 vs v2) metric       | Absent (v2 exists only as a    | ABSENT - no prompt versioning  |
|    |                                        | chaos fault)                   | at all                         |
| 3  | Quality-aware tail sampling            | TODO placeholder               | MISSING - batch only           |
| 4  | Silent-failure and drift detection     | No dashboards, no alerts       | 6 dashboards plus 6 alert      |
|    | plus Grafana alerting                  |                                | rules with noise guards; drift |
|    |                                        |                                | detection is operational       |
|    |                                        |                                | (latency, error, cost), not    |
|    |                                        |                                | semantic                       |
| 5  | mcp-grafana setup plus live fault      | Documented as "configure it    | MISSING - no MCP server        |
|    | triage                                 | yourself"                      | anywhere in the repo           |
+----+----------------------------------------+--------------------------------+--------------------------------+


================================================================================
4. VERIFICATION I RAN
================================================================================

+----------------------+------------------------------------+------------------------------------+
| Check                | Repo A                             | Repo B                             |
+----------------------+------------------------------------+------------------------------------+
| Clone                | OK                                 | OK                                 |
| Test suite           | 49 passed in 4.07 s (needed        | 59 passed in 1.88 s (needed        |
|                      | langchain-core, opentelemetry-sdk; | flask-cors, openai,                |
|                      | run with PYTHONPATH=sdk:demo:.)    | opentelemetry-instrumentation-     |
|                      |                                    | flask)                             |
| Metrics in app code  | none found                         | 9 instruments                      |
| Dashboards           | 0                                  | 6                                  |
| Alert rules          | 0                                  | 6                                  |
| Tail sampling        | TODO                               | not implemented                    |
| MCP server           | TODO (docs only)                   | not present                        |
+----------------------+------------------------------------+------------------------------------+

Both suites pass. The difference is coverage of the fault paths, not pass/fail.
Repo A has no test that exercises slow_rag, poor_retrieval, rate_limit,
mcp_retry_loop, silent_bad or v2_regression. Repo B has dedicated tests for fault
injection, the router state machine, security, persistence and correctness
(test_phase9_fault_injection.py, test_phase4_router.py, test_stage3a_security.py,
test_stage3b_persistence.py).


================================================================================
5. HONEST LIMITATIONS OF REPO B
================================================================================

1. No tail-based sampling. Deliverable 3 is untouched - a real gap if judged
   strictly.
2. No prompt_version metric or A/B prompt tracking. The v2 regression class cannot
   be measured because there are no prompt versions to compare.
3. No exemplars. The Prometheus datasource has no exemplarTraceIdDestinations, so
   metric-to-trace jumps are manual.
4. No mcp-grafana setup. Deliverable 5 is absent from the repo.
5. Semantic quality is out of scope. Empty and failed answers are caught; an
   HTTP 200 with a fluent but wrong answer is not. Repo B says so itself: "Semantic
   answer quality (hallucination scoring / LLM-as-a-judge) is out of scope in the
   current version."
6. Circuit-breaker state is in-process per Flask worker. Multi-replica scaling
   would need a shared store; Repo B flags this too.
7. Single provider. The client is hard-wired to OpenAI-compatible NVIDIA NIM
   endpoints.

================================================================================
END
================================================================================
```
