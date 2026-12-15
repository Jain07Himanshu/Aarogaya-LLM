"""Phase 5 tests: OpenTelemetry spans, Prometheus metrics, and structured JSON log redaction."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

from opentelemetry.sdk.logs.export import InMemoryLogRecordExporter
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from backend.app import create_app
from backend.config.settings import AppConfig, ModelConfig, RouterConfig
from backend.models.storage import TelemetryStorage
from backend.observability.cost_tracker import CostTracker
from backend.observability.telemetry import TelemetryManager
from backend.services.nvidia_client import NVIDIAInferenceClient


def test_spans_metrics_and_log_redaction(tmp_path) -> None:
    pricing_path = tmp_path / "pricing.json"
    pricing_path.write_text(
        '{"currency": "USD", "models": {"z-ai/glm-5.3-flash": {"input_price_per_1m_usd": 0.5, "output_price_per_1m_usd": 1.0, "source": "Test", "last_verified": "2026-12-15"}}}',
        encoding="utf-8",
    )
    cfg = AppConfig(
        nvidia_api_key="nvapi-super-secret-value-12345",
        primary_model=ModelConfig(role="primary", base_model_id="z-ai/glm-5.3-flash"),
        backup_model=ModelConfig(
            role="backup", base_model_id="nvidia/nemotron-3.5-bolt-e4b"
        ),
        router=RouterConfig(max_retries=0),
        sqlite_db_path=str(tmp_path / "obs.db"),
        pricing_config_path=str(pricing_path),
        otel_enabled=False,
    )

    span_exporter = InMemorySpanExporter()
    log_exporter = InMemoryLogRecordExporter()
    telemetry = TelemetryManager(
        cfg,
        span_exporter=span_exporter,
        log_exporter=log_exporter,
    )

    mock_openai = MagicMock()
    mock_openai.chat.completions.create.return_value = SimpleNamespace(
        id="chatcmpl-obs-1",
        choices=[
            SimpleNamespace(
                finish_reason="stop",
                message=SimpleNamespace(content="Observability active.", reasoning_content=None),
            )
        ],
        usage=SimpleNamespace(prompt_tokens=100, completion_tokens=50, total_tokens=150),
    )
    client = NVIDIAInferenceClient(
        api_key=cfg.nvidia_api_key,
        client_factory=lambda base_url, timeout: mock_openai,
    )
    storage = TelemetryStorage(cfg.sqlite_db_path)
    cost_tracker = CostTracker(pricing_path)

    app = create_app(
        cfg,
        inference_client=client,
        storage=storage,
        telemetry=telemetry,
        cost_tracker=cost_tracker,
    )
    app.testing = True
    http = app.test_client()

    try:
        res = http.post("/api/chat", json={"prompt": "Confidential patient symptom XYZ"})
        assert res.status_code == 200
        body = res.get_json()
        trace_id = body["trace_id"]
        assert len(trace_id) == 32

        telemetry.force_flush()

        # Verify all 6 lifecycle spans were emitted
        span_names = [s.name for s in span_exporter.get_finished_spans()]
        for expected_span in (
            "incoming_request",
            "model_selection",
            "llm_inference",
            "token_accounting",
            "cost_calculation",
            "response_completion",
        ):
            assert expected_span in span_names

        # Verify Prometheus /metrics output contains all 9 required metrics and low-cardinality labels
        prom_text = http.get("/metrics").get_data(as_text=True)
        for metric_name in (
            "llm_requests_total",
            "llm_request_duration_seconds",
            "llm_input_tokens_total",
            "llm_output_tokens_total",
            "llm_errors_total",
            "llm_estimated_cost_usd",
            "llm_model_switch_total",
            "llm_model_health",
            "llm_fallback_requests_total",
        ):
            assert metric_name in prom_text

        assert body["request_id"] not in prom_text
        assert "Confidential patient symptom XYZ" not in prom_text

        # Verify logs exported and secrets/prompts redacted
        telemetry.log_event(
            level="ERROR",
            event_type="security_test",
            request_id=body["request_id"],
            trace_id=trace_id,
            message="Auth header Bearer abc.def.ghi and nvapi-secret-key-999",
            extra={"prompt": "Secret prompt", "authorization": "Bearer xyz"},
        )
        telemetry.force_flush()
        logs = log_exporter.get_finished_logs()
        assert len(logs) >= 2
        all_bodies = "\n".join(str(item.log_record.body) for item in logs)
        assert "nvapi-super-secret-value-12345" not in all_bodies
        assert "nvapi-secret-key-999" not in all_bodies
        assert "Bearer abc.def.ghi" not in all_bodies
        assert "Secret prompt" not in all_bodies
        assert "Confidential patient symptom XYZ" not in all_bodies
        assert "[REDACTED]" in all_bodies
    finally:
        telemetry.shutdown()
        storage.close()
