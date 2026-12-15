"""Unified TelemetryManager combining tracing, Prometheus metrics, and Loki JSON logging."""

from __future__ import annotations

from contextlib import contextmanager
from typing import Any, Iterator

from opentelemetry.sdk.logs.export import LogRecordExporter
from opentelemetry.sdk.trace.export import SpanExporter
from prometheus_client import CollectorRegistry

from backend.config.settings import AppConfig
from backend.observability.logging_config import StructuredLogger
from backend.observability.metrics import MetricsRecorder
from backend.observability.tracing import ActiveSpanInfo, TracingManager


class TelemetryManager:
    """Facade wired into Flask routes and ModelRouter for complete request observability."""

    def __init__(
        self,
        config: AppConfig,
        *,
        registry: CollectorRegistry | None = None,
        span_exporter: SpanExporter | None = None,
        log_exporter: LogRecordExporter | None = None,
    ) -> None:
        self.metrics = MetricsRecorder(registry=registry)
        self.registry = self.metrics.registry
        self.tracing = TracingManager(
            service_name=config.otel_service_name,
            otlp_endpoint=config.otel_exporter_otlp_endpoint,
            otel_enabled=config.otel_enabled,
            extra_exporter=span_exporter,
        )
        self.logger = StructuredLogger(
            service_name=config.otel_service_name,
            otlp_endpoint=config.otel_exporter_otlp_endpoint,
            otel_enabled=config.otel_enabled,
            extra_exporter=log_exporter,
        )

    def shutdown(self) -> None:
        self.tracing.shutdown()
        self.logger.shutdown()

    def force_flush(self) -> None:
        self.tracing.force_flush()
        self.logger.force_flush()

    @contextmanager
    def start_request_span(self, request_id: str) -> Iterator[ActiveSpanInfo]:
        with self.tracing.start_request_span(request_id=request_id) as span_info:
            yield span_info

    @contextmanager
    def start_child_span(self, name: str, **attributes: Any) -> Iterator[Any]:
        with self.tracing.start_child_span(name, **attributes) as span:
            yield span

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
        self.metrics.record_success(
            model=model,
            role=role,
            duration_seconds=duration_seconds,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            estimated_cost_usd=estimated_cost_usd,
            is_fallback=is_fallback,
            tokens_estimated=tokens_estimated,
            simulated=simulated,
        )

    def record_failure(
        self,
        *,
        model: str,
        error_type: str,
        duration_seconds: float,
        role: str = "primary",
        simulated: bool = False,
    ) -> None:
        self.metrics.record_failure(
            model=model,
            role=role,
            error_type=error_type,
            duration_seconds=duration_seconds,
            simulated=simulated,
        )

    def record_model_switch(self, *, from_model: str, to_model: str, reason: str) -> None:
        self.metrics.record_model_switch(
            from_model=from_model, to_model=to_model, reason=reason
        )

    def update_model_health(self, *, model: str, role: str, healthy: bool) -> None:
        self.metrics.update_model_health(model=model, role=role, healthy=healthy)

    def log_event(self, **kwargs: Any) -> dict[str, Any]:
        return self.logger.log_event(**kwargs)
