"""Stage 1 regression tests: nearest-rank p95, model config sync, and backup health recovery."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from opentelemetry.sdk.logs.export import InMemoryLogRecordExporter
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from prometheus_client import generate_latest

from backend.app import _DefaultTelemetry, create_app
from backend.config.settings import AppConfig, ModelConfig, RouterConfig
from backend.health.health_monitor import ModelHealthWindow, nearest_rank_percentile
from backend.models.storage import TelemetryStorage, utc_now_iso
from backend.observability.cost_tracker import CostTracker
from backend.observability.telemetry import TelemetryManager
from backend.router.model_router import ModelRouter, RoutingState
from backend.services.nvidia_client import InferenceError, InferenceResult, NVIDIAInferenceClient


class _FakeClock:
    def __init__(self, initial: float = 500.0) -> None:
        self.now = initial

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        ([], 0.0),
        ([100.0], 100.0),
        ([100.0, 500.0], 500.0),
        ([100.0, 300.0, 900.0], 900.0),
        ([float(i * 100) for i in range(1, 11)], 1000.0),
        ([float(i * 10) for i in range(1, 21)], 190.0),
        ([float(i) for i in range(1, 101)], 95.0),
    ],
)
def test_nearest_rank_p95_across_sample_sizes(values: list[float], expected: float) -> None:
    assert nearest_rank_percentile(values, 95.0) == expected


def test_storage_and_health_window_p95_consistency(tmp_path) -> None:
    cfg = RouterConfig(rolling_window_size=100, min_samples_for_eval=3)
    window = ModelHealthWindow("primary", "nvidia/nemotron-3.5-lightning-30b-a3b", cfg)
    storage = TelemetryStorage(tmp_path / "p95.db")
    try:
        # 2 samples: [200ms, 800ms] -> p95 must be 800ms (not min 200ms)
        for idx, ms in enumerate((200.0, 800.0)):
            window.record(latency_seconds=ms / 1000.0, is_error=False)
            storage.record_request(
                {
                    "request_id": f"r-{idx}",
                    "timestamp": utc_now_iso(),
                    "model": "nvidia/nemotron-3.5-lightning-30b-a3b",
                    "role": "primary",
                    "duration_ms": ms,
                    "status": "success",
                    "http_status": 200,
                    "trace_id": "a" * 32,
                    "routing_state": "PRIMARY_ACTIVE",
                }
            )
        assert window.snapshot()["p95_latency_ms"] == 800.0
        summary = storage.get_summary_metrics()
        assert summary["p95_latency_ms"] == 800.0
        assert summary["models"]["nvidia/nemotron-3.5-lightning-30b-a3b"]["p95_latency_ms"] == 800.0

        # 3rd sample [400ms] -> sorted [200, 400, 800] -> nearest-rank p95 still 800ms
        window.record(latency_seconds=0.4, is_error=False)
        storage.record_request(
            {
                "request_id": "r-2",
                "timestamp": utc_now_iso(),
                "model": "nvidia/nemotron-3.5-lightning-30b-a3b",
                "role": "primary",
                "duration_ms": 400.0,
                "status": "success",
                "http_status": 200,
                "trace_id": "b" * 32,
                "routing_state": "PRIMARY_ACTIVE",
            }
        )
        assert window.snapshot()["p95_latency_ms"] == 800.0
        assert storage.get_summary_metrics()["p95_latency_ms"] == 800.0

        # Add 17 more samples (total 20: 100..2000ms step 100) -> 19th sorted value = 1900ms
        window.reset()
        storage2 = TelemetryStorage(tmp_path / "p95_20.db")
        try:
            for i in range(1, 21):
                ms = float(i * 100)
                window.record(latency_seconds=ms / 1000.0, is_error=False)
                storage2.record_request(
                    {
                        "request_id": f"r20-{i}",
                        "timestamp": utc_now_iso(),
                        "model": "m1",
                        "role": "primary",
                        "duration_ms": ms,
                        "status": "success",
                        "http_status": 200,
                        "trace_id": "c" * 32,
                        "routing_state": "PRIMARY_ACTIVE",
                    }
                )
            assert window.snapshot()["p95_latency_ms"] == 1900.0
            assert storage2.get_summary_metrics()["p95_latency_ms"] == 1900.0
        finally:
            storage2.close()
    finally:
        storage.close()


def test_put_settings_syncs_model_router_and_resets_stale_windows(tmp_path) -> None:
    pricing_path = tmp_path / "pricing.json"
    pricing_path.write_text('{"currency": "USD", "models": {}}', encoding="utf-8")

    cfg = AppConfig(
        nvidia_api_key="nvapi-test",
        primary_model=ModelConfig(
            role="primary",
            base_model_id="nvidia/nemotron-3.5-lightning-30b-a3b",
            max_tokens=1024,
        ),
        backup_model=ModelConfig(
            role="backup",
            base_model_id="minimaxai/minimax-m3.1-flash",
            max_tokens=1024,
        ),
        router=RouterConfig(
            latency_threshold_seconds=5.0,
            min_samples_for_eval=3,
            max_retries=0,
            retry_backoff_seconds=0.0,
        ),
        sqlite_db_path=str(tmp_path / "sync.db"),
        pricing_config_path=str(pricing_path),
        otel_enabled=False,
    )
    mock_openai = MagicMock()
    mock_openai.chat.completions.create.return_value = SimpleNamespace(
        id="chatcmpl-sync",
        choices=[
            SimpleNamespace(
                finish_reason="stop",
                message=SimpleNamespace(content="OK", reasoning_content=None),
            )
        ],
        usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5, total_tokens=15),
    )
    client = NVIDIAInferenceClient(
        api_key="nvapi-test",
        client_factory=lambda base_url, timeout: mock_openai,
    )
    storage = TelemetryStorage(cfg.sqlite_db_path)
    telemetry = TelemetryManager(cfg)
    app = create_app(
        cfg,
        inference_client=client,
        storage=storage,
        telemetry=telemetry,
        cost_tracker=CostTracker(pricing_path),
    )
    app.testing = True
    http = app.test_client()

    try:
        # Populate 2 samples on initial primary model
        assert http.post("/api/chat", json={"prompt": "1"}).status_code == 200
        assert http.post("/api/chat", json={"prompt": "2"}).status_code == 200
        before = http.get("/api/routing/status").get_json()
        assert before["primary"]["sample_count"] == 2

        # Update ONLY primary_model (omit router block)
        upd1 = http.put(
            "/api/settings",
            headers={"X-Admin-Token": cfg.admin_token},
            json={"primary_model": {"base_model_id": "custom/primary-v2", "prefix": ""}},
        )
        assert upd1.status_code == 200

        st1 = http.get("/api/routing/status").get_json()
        assert st1["primary"]["model"] == "custom/primary-v2"
        assert st1["primary"]["sample_count"] == 0
        assert st1["primary"]["healthy"] is True
        assert st1["active_model"] == "custom/primary-v2"
        assert st1["active_role"] == "primary"
        assert st1["backup"]["model"] == "minimaxai/minimax-m3.1-flash"

        # Update ONLY backup_model
        upd2 = http.put(
            "/api/settings",
            headers={"X-Admin-Token": cfg.admin_token},
            json={"backup_model": {"base_model_id": "custom/backup-v2", "prefix": ""}},
        )
        assert upd2.status_code == 200

        st2 = http.get("/api/routing/status").get_json()
        assert st2["backup"]["model"] == "custom/backup-v2"
        assert st2["backup"]["sample_count"] == 0
        assert st2["backup"]["healthy"] is True
        assert st2["primary"]["model"] == "custom/primary-v2"

        prom_text = http.get("/metrics").get_data(as_text=True)
        assert 'llm_model_health{model="custom/primary-v2",role="primary"} 1.0' in prom_text
        assert 'llm_model_health{model="custom/backup-v2",role="backup"} 1.0' in prom_text
    finally:
        telemetry.shutdown()
        storage.close()


def test_backup_health_recovers_via_live_traffic_and_cooldown_probes(tmp_path) -> None:
    class _StubClient:
        def __init__(self) -> None:
            self.calls: list[dict] = []
            self.behavior = {
                "primary": {"latency_ms": 200.0, "fail": False},
                "backup": {"latency_ms": 6500.0, "fail": False},
            }

        def chat_completion(self, model_cfg: ModelConfig, messages: list[dict], **kwargs) -> InferenceResult:
            self.calls.append(
                {"role": model_cfg.role, "is_probe": bool(kwargs.get("is_health_probe", False))}
            )
            spec = self.behavior[model_cfg.role]
            if spec["fail"]:
                raise InferenceError(
                    "Simulated backup failure",
                    error_type="provider_error",
                    http_status=503,
                    model_id=model_cfg.effective_model_id,
                    latency_ms=spec["latency_ms"],
                )
            return InferenceResult(
                model_id=model_cfg.effective_model_id,
                base_model_id=model_cfg.base_model_id,
                role=model_cfg.role,
                content="OK",
                reasoning_content=None,
                finish_reason="stop",
                input_tokens=10,
                output_tokens=4,
                total_tokens=14,
                tokens_estimated=False,
                latency_ms=spec["latency_ms"],
            )

    cfg = AppConfig(
        nvidia_api_key="nvapi-test",
        primary_model=ModelConfig(
            role="primary",
            base_model_id="nvidia/nemotron-3.5-lightning-30b-a3b",
            max_tokens=1024,
        ),
        backup_model=ModelConfig(
            role="backup",
            base_model_id="minimaxai/minimax-m3.1-flash",
            max_tokens=1024,
        ),
        router=RouterConfig(
            latency_threshold_seconds=5.0,
            error_rate_threshold=0.20,
            cooldown_seconds=60.0,
            recovery_success_count=3,
            rolling_window_size=20,
            min_samples_for_eval=3,
            max_retries=0,
            retry_backoff_seconds=0.0,
        ),
        sqlite_db_path=str(tmp_path / "bk_rec.db"),
        otel_enabled=False,
    )
    span_exporter = InMemorySpanExporter()
    log_exporter = InMemoryLogRecordExporter()
    telemetry = TelemetryManager(cfg, span_exporter=span_exporter, log_exporter=log_exporter)
    stub = _StubClient()
    clock = _FakeClock()
    storage = TelemetryStorage(cfg.sqlite_db_path)
    router = ModelRouter(
        config=cfg,
        inference_client=stub,  # type: ignore[arg-type]
        storage=storage,
        telemetry=telemetry,
        clock=clock,
        sleeper=lambda _: None,
    )
    try:
        # 1. Trip primary into fallback
        stub.behavior["primary"] = {"latency_ms": 6500.0, "fail": False}
        for i in range(3):
            router.route_and_infer(messages=[{"role": "user", "content": "p"}], request_id=f"p-{i}", trace_id=f"tp-{i}")
        assert router.get_status()["state"] == RoutingState.FALLBACK_ACTIVE.value

        # 2. Backup experiences 3 slow requests -> backup marked unhealthy
        stub.behavior["backup"] = {"latency_ms": 7000.0, "fail": False}
        for i in range(3):
            router.route_and_infer(messages=[{"role": "user", "content": "b"}], request_id=f"b-{i}", trace_id=f"tb-{i}")
        assert router.get_status()["backup"]["healthy"] is False

        # 3. Backup recovers via 3 consecutive fast live requests (even inside 20-sample window)
        stub.behavior["backup"] = {"latency_ms": 300.0, "fail": False}
        for i in range(3):
            router.route_and_infer(messages=[{"role": "user", "content": "bf"}], request_id=f"bf-{i}", trace_id=f"tbf-{i}")
        assert router.get_status()["backup"]["healthy"] is True

        # 4. Now make backup unhealthy again, then restore primary to PRIMARY_ACTIVE
        stub.behavior["backup"] = {"latency_ms": 100.0, "fail": True}
        for i in range(3):
            with pytest.raises(InferenceError):
                router.route_and_infer(messages=[{"role": "user", "content": "be"}], request_id=f"be-{i}", trace_id=f"tbe-{i}")
        assert router.get_status()["backup"]["healthy"] is False

        stub.behavior["primary"] = {"latency_ms": 200.0, "fail": False}
        clock.advance(61.0)
        for _ in range(3):
            router.tick_recovery()
        assert router.get_status()["state"] == RoutingState.PRIMARY_RESTORED.value

        # Normalize to PRIMARY_ACTIVE
        router.route_and_infer(messages=[{"role": "user", "content": "ok"}], request_id="ok-1", trace_id="tok-1")
        assert router.get_status()["state"] == RoutingState.PRIMARY_ACTIVE.value
        assert router.get_status()["backup"]["healthy"] is False

        # Step 4's clock advance already triggered 1 failing backup probe and restarted backup cooldown.
        # 5. Before backup cooldown expires, tick_recovery does NOT send another backup probe.
        calls_before = len(stub.calls)
        router.tick_recovery()
        assert len(stub.calls) == calls_before

        # 6. After cooldown, failing backup probe keeps backup unhealthy and restarts cooldown
        clock.advance(61.0)
        router.tick_recovery()
        assert router.get_status()["backup"]["healthy"] is False
        calls_after_fail = len(stub.calls)
        router.tick_recovery()  # immediately again -> must be gated by restarted cooldown
        assert len(stub.calls) == calls_after_fail

        # 7. Backup becomes healthy; after cooldown, 3 probes restore backup health without altering PRIMARY_ACTIVE
        stub.behavior["backup"] = {"latency_ms": 250.0, "fail": False}
        for _ in range(3):
            clock.advance(61.0)
            router.tick_recovery()

        final_status = router.get_status()
        assert final_status["state"] == RoutingState.PRIMARY_ACTIVE.value
        assert final_status["backup"]["healthy"] is True

        telemetry.force_flush()
        bk_spans = [s for s in span_exporter.get_finished_spans() if s.name == "backup_health_probe"]
        # 1 failing probe in step 4 + 1 failing probe in step 6 + 3 succeeding probes in step 7
        assert len(bk_spans) == 5
        for sp in bk_spans:
            assert sp.attributes["model"] == "minimaxai/minimax-m3.1-flash"
            assert sp.attributes["role"] == "backup"

        prom_text = generate_latest(telemetry.registry).decode("utf-8")
        assert 'llm_model_health{model="minimaxai/minimax-m3.1-flash",role="backup"} 1.0' in prom_text
    finally:
        telemetry.shutdown()
        storage.close()
