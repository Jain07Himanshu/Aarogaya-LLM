"""Structured JSON logging with strict secret/prompt redaction and OTLP export to Loki."""

from __future__ import annotations

import json
import logging
import re
import sys
from typing import Any

from opentelemetry.exporter.otlp.proto.grpc.log_exporter import OTLPLogExporter
from opentelemetry.logs import SeverityNumber
from opentelemetry.sdk.logs import LoggerProvider
from opentelemetry.sdk.logs.export import BatchLogRecordProcessor, LogRecordExporter, SimpleLogRecordProcessor
from opentelemetry.sdk.resources import Resource

from backend.models.storage import utc_now_iso

_SECRET_PATTERN = re.compile(
    r"(nvapi-[A-Za-z0-9_-]{6,}|Bearer\s+[A-Za-z0-9._-]+)", re.IGNORECASE
)
_REDACTED_KEYS = frozenset(
    {
        "api_key",
        "nvidia_api_key",
        "authorization",
        "password",
        "admin_token",
        "prompt",
        "messages",
        "reply",
        "content",
    }
)

_LEVEL_TO_SEVERITY = {
    "DEBUG": SeverityNumber.DEBUG,
    "INFO": SeverityNumber.INFO,
    "WARNING": SeverityNumber.WARN,
    "ERROR": SeverityNumber.ERROR,
    "CRITICAL": SeverityNumber.FATAL,
}


def redact_text(value: str) -> str:
    """Strip Bearer tokens or NVIDIA API keys if accidentally present."""
    return _SECRET_PATTERN.sub("[REDACTED]", value)


def sanitize_dict(data: dict[str, Any] | None) -> dict[str, Any]:
    """Recursively remove sensitive keys and redact secret patterns."""
    if not data:
        return {}
    cleaned: dict[str, Any] = {}
    for k, v in data.items():
        if k.lower() in _REDACTED_KEYS:
            cleaned[k] = "[REDACTED]"
        elif isinstance(v, dict):
            cleaned[k] = sanitize_dict(v)
        elif isinstance(v, str):
            cleaned[k] = redact_text(v)
        else:
            cleaned[k] = v
    return cleaned


class StructuredLogger:
    """Emits structured JSON logs to stdout and OTLP collector (for Loki)."""

    def __init__(
        self,
        *,
        service_name: str,
        otlp_endpoint: str,
        otel_enabled: bool = True,
        extra_exporter: LogRecordExporter | None = None,
    ) -> None:
        self._service_name = service_name
        self._py_logger = logging.getLogger(f"aarogya.structured.{id(self)}")
        self._py_logger.setLevel(logging.INFO)
        self._py_logger.propagate = False
        if not self._py_logger.handlers:
            handler = logging.StreamHandler(sys.stdout)
            handler.setFormatter(logging.Formatter("%(message)s"))
            self._py_logger.addHandler(handler)

        resource = Resource.create({"service.name": service_name})
        self._provider = LoggerProvider(resource=resource)
        if extra_exporter is not None:
            self._provider.add_log_record_processor(SimpleLogRecordProcessor(extra_exporter))
        if otel_enabled:
            otlp_log_exporter = OTLPLogExporter(endpoint=otlp_endpoint, insecure=True)
            self._provider.add_log_record_processor(BatchLogRecordProcessor(otlp_log_exporter))
        self._otel_logger = self._provider.get_logger("aarogya.llm")

    def shutdown(self) -> None:
        self._provider.shutdown()

    def force_flush(self) -> None:
        self._provider.force_flush()

    def log_event(
        self,
        *,
        level: str = "INFO",
        event_type: str,
        request_id: str = "",
        trace_id: str = "",
        model: str = "",
        status: str = "",
        duration_ms: float | None = None,
        simulated: bool = False,
        message: str = "",
        extra: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        norm_level = level.upper()
        safe_message = redact_text(message) if message else event_type
        safe_extra = sanitize_dict(extra)

        record = {
            "timestamp": utc_now_iso(),
            "level": norm_level,
            "service": self._service_name,
            "request_id": request_id,
            "trace_id": trace_id,
            "model": model,
            "event_type": event_type,
            "status": status,
            "duration_ms": duration_ms,
            "simulated": simulated,
            "message": safe_message,
            **safe_extra,
        }

        json_line = json.dumps(record, default=str)
        py_level = getattr(logging, norm_level, logging.INFO)
        self._py_logger.log(py_level, json_line)

        attrs: dict[str, Any] = {
            "service": self._service_name,
            "event_type": event_type,
            "request_id": request_id,
            "trace_id": trace_id,
            "model": model,
            "status": status,
            "simulated": simulated,
        }
        if duration_ms is not None:
            attrs["duration_ms"] = float(duration_ms)
        for k, v in safe_extra.items():
            if isinstance(v, (str, int, float, bool)):
                attrs[k] = v

        self._otel_logger.emit(
            severity_number=_LEVEL_TO_SEVERITY.get(norm_level, SeverityNumber.INFO),
            severity_text=norm_level,
            body=json_line,
            attributes=attrs,
            event_name=event_type,
        )
        return record
