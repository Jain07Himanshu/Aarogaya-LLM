"""Prometheus metrics instrumentation with strictly low-cardinality labels."""

from __future__ import annotations

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram


class MetricsRecorder:
    """Encapsulates all custom Aarogya LLM Prometheus metrics."""

    def __init__(self, registry: CollectorRegistry | None = None) -> None:
        self.registry = registry or CollectorRegistry(auto_describe=True)

        self.llm_requests_total = Counter(
            "llm_requests_total",
            "Total number of LLM inference requests processed",
            ["model", "role", "status", "simulated"],
            registry=self.registry,
        )
        self.llm_request_duration_seconds = Histogram(
            "llm_request_duration_seconds",
            "LLM inference request duration in seconds",
            ["model", "role", "status", "simulated"],
            buckets=(0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 7.5, 10.0, 15.0, 30.0),
            registry=self.registry,
        )
        self.llm_input_tokens_total = Counter(
            "llm_input_tokens_total",
            "Cumulative input tokens consumed across LLM calls",
            ["model", "role", "estimated"],
            registry=self.registry,
        )
        self.llm_output_tokens_total = Counter(
            "llm_output_tokens_total",
            "Cumulative output tokens generated across LLM calls",
            ["model", "role", "estimated"],
            registry=self.registry,
        )
        self.llm_errors_total = Counter(
            "llm_errors_total",
            "Total number of LLM inference errors",
            ["model", "error_type", "simulated"],
            registry=self.registry,
        )
        self.llm_estimated_cost_usd = Counter(
            "llm_estimated_cost_usd",
            "Cumulative estimated inference cost in USD (when pricing configured)",
            ["model", "role"],
            registry=self.registry,
        )
        self.llm_model_switch_total = Counter(
            "llm_model_switch_total",
            "Total number of automatic or manual model switch events",
            ["from_model", "to_model", "reason"],
            registry=self.registry,
        )
        self.llm_model_health = Gauge(
            "llm_model_health",
            "Current health state of each configured model (1=healthy, 0=unhealthy)",
            ["model", "role"],
            registry=self.registry,
        )
        self.llm_fallback_requests_total = Counter(
            "llm_fallback_requests_total",
            "Total number of requests served by the backup model",
            ["model", "simulated"],
            registry=self.registry,
        )

    def record_success(
        self,
        *,
        model: str,
        role: str,
        duration_seconds: float,
        input_tokens: int,
        output_tokens: int,
        estimated_cost_usd: float | None,
        is_fallback: bool,
        tokens_estimated: bool = False,
        simulated: bool = False,
    ) -> None:
        sim_str = "true" if simulated else "false"
        est_str = "true" if tokens_estimated else "false"
        self.llm_requests_total.labels(
            model=model, role=role, status="success", simulated=sim_str
        ).inc()
        self.llm_request_duration_seconds.labels(
            model=model, role=role, status="success", simulated=sim_str
        ).observe(max(0.0, duration_seconds))
        self.llm_input_tokens_total.labels(
            model=model, role=role, estimated=est_str
        ).inc(max(0, input_tokens))
        self.llm_output_tokens_total.labels(
            model=model, role=role, estimated=est_str
        ).inc(max(0, output_tokens))
        if estimated_cost_usd is not None and estimated_cost_usd > 0:
            self.llm_estimated_cost_usd.labels(model=model, role=role).inc(estimated_cost_usd)
        if is_fallback:
            self.llm_fallback_requests_total.labels(model=model, simulated=sim_str).inc()

    def record_failure(
        self,
        *,
        model: str,
        role: str,
        error_type: str,
        duration_seconds: float,
        simulated: bool = False,
    ) -> None:
        sim_str = "true" if simulated else "false"
        self.llm_requests_total.labels(
            model=model, role=role, status="error", simulated=sim_str
        ).inc()
        self.llm_request_duration_seconds.labels(
            model=model, role=role, status="error", simulated=sim_str
        ).observe(max(0.0, duration_seconds))
        self.llm_errors_total.labels(
            model=model, error_type=error_type, simulated=sim_str
        ).inc()

    def record_model_switch(self, *, from_model: str, to_model: str, reason: str) -> None:
        self.llm_model_switch_total.labels(
            from_model=from_model, to_model=to_model, reason=reason
        ).inc()

    def update_model_health(self, *, model: str, role: str, healthy: bool) -> None:
        self.llm_model_health.labels(model=model, role=role).set(1.0 if healthy else 0.0)
