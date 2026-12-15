"""OpenTelemetry distributed tracing setup and request lifecycle spans."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Iterator

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SimpleSpanProcessor, SpanExporter
from opentelemetry.trace import Status, StatusCode


@dataclass
class ActiveSpanInfo:
    """Metadata exposed from the active root request span."""

    trace_id: str
    span_id: str


class TracingManager:
    """Manages OpenTelemetry TracerProvider and Aarogya LLM lifecycle spans."""

    def __init__(
        self,
        *,
        service_name: str,
        otlp_endpoint: str,
        otel_enabled: bool = True,
        extra_exporter: SpanExporter | None = None,
    ) -> None:
        resource = Resource.create({"service.name": service_name})
        self._provider = TracerProvider(resource=resource)

        if extra_exporter is not None:
            self._provider.add_span_processor(SimpleSpanProcessor(extra_exporter))
        if otel_enabled:
            otlp_exporter = OTLPSpanExporter(endpoint=otlp_endpoint, insecure=True)
            self._provider.add_span_processor(BatchSpanProcessor(otlp_exporter))

        self._tracer = self._provider.get_tracer("aarogya.llm")

    def shutdown(self) -> None:
        self._provider.shutdown()

    def force_flush(self) -> None:
        self._provider.force_flush()

    @contextmanager
    def start_request_span(self, request_id: str) -> Iterator[ActiveSpanInfo]:
        """Start the root 'incoming_request' span and yield its 32-hex trace_id."""
        with self._tracer.start_as_current_span("incoming_request") as span:
            span.set_attribute("request.id", request_id)
            ctx = span.get_span_context()
            trace_id = format(ctx.trace_id, "032x")
            span_id = format(ctx.span_id, "016x")
            try:
                yield ActiveSpanInfo(trace_id=trace_id, span_id=span_id)
            except Exception as exc:
                span.record_exception(exc)
                span.set_status(Status(StatusCode.ERROR, str(exc)))
                raise

    @contextmanager
    def start_child_span(self, name: str, **attributes: Any) -> Iterator[Any]:
        """Start a child span such as model_selection, llm_inference, token_accounting, etc."""
        with self._tracer.start_as_current_span(name) as span:
            for k, v in attributes.items():
                if v is not None:
                    span.set_attribute(k, v)
            try:
                yield span
            except Exception as exc:
                span.record_exception(exc)
                span.set_status(Status(StatusCode.ERROR, str(exc)))
                raise

    @staticmethod
    def current_ids() -> tuple[str, str]:
        """Return current active (trace_id, span_id) hex strings."""
        span = trace.get_current_span()
        ctx = span.get_span_context()
        if not ctx or not ctx.is_valid:
            return "0" * 32, "0" * 16
        return format(ctx.trace_id, "032x"), format(ctx.span_id, "016x")
