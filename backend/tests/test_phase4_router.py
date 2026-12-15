"""Phase 4 unit and concurrency tests for HealthMonitor and ModelRouter."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest

from backend.app import _DefaultTelemetry
from backend.config.settings import AppConfig, ModelConfig, RouterConfig
from backend.models.storage import TelemetryStorage
from backend.router.model_router import ModelRouter, RoutingState
from backend.services.nvidia_client import InferenceError, InferenceResult


class _FakeClock:
    def __init__(self, initial: float = 100.0) -> None:
        self.now = initial

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class _StubClient:
    """Deterministic stub client simulating latencies, failures, and recording probes."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.behavior: dict[str, dict[str, Any]] = {
            "primary": {"latency_ms": 200.0, "fail": False},
            "backup": {"latency_ms": 120.0, "fail": False},
        }

    def chat_completion(
        self,
        model_cfg: ModelConfig,
        messages: list[dict[str, Any]],
        **kwargs: Any,
    ) -> InferenceResult:
        is_probe = bool(kwargs.get("is_health_probe", False))
        self.calls.append(
            {
                "role": model_cfg.role,
                "model": model_cfg.effective_model_id,
                "messages": messages,
                "is_probe": is_probe,
                "max_tokens": kwargs.get("max_tokens"),
                "extra_body": kwargs.get("extra_body"),
            }
        )
        spec = self.behavior[model_cfg.role]
        if spec.get("fail"):
            raise InferenceError(
                f"Simulated failure on {model_cfg.effective_model_id}",
                error_type=spec.get("error_type", "provider_error"),
                http_status=spec.get("http_status", 503),
                model_id=model_cfg.effective_model_id,
                retryable=spec.get("retryable", False),
                latency_ms=spec["latency_ms"],
            )
        return InferenceResult(
            model_id=model_cfg.effective_model_id,
            base_model_id=model_cfg.base_model_id,
            role=model_cfg.role,
            content=f"Reply from {model_cfg.effective_model_id}",
            reasoning_content=None,
            finish_reason="stop",
            input_tokens=10,
            output_tokens=5,
            total_tokens=15,
            tokens_estimated=False,
            latency_ms=spec["latency_ms"],
        )


def _make_router(tmp_path) -> tuple[ModelRouter, _StubClient, _FakeClock, TelemetryStorage]:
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
            rolling_window_size=10,
            min_samples_for_eval=3,
            max_retries=0,
            retry_backoff_seconds=0.0,
        ),
        sqlite_db_path=str(tmp_path / "router.db"),
    )
    stub = _StubClient()
    clock = _FakeClock()
    storage = TelemetryStorage(cfg.sqlite_db_path)
    router = ModelRouter(
        config=cfg,
        inference_client=stub,  # type: ignore[arg-type]
        storage=storage,
        telemetry=_DefaultTelemetry(),
        clock=clock,
        sleeper=lambda _: None,
    )
    return router, stub, clock, storage


def test_isolated_slow_request_does_not_trigger_fallback(tmp_path) -> None:
    router, stub, _, storage = _make_router(tmp_path)
    try:
        # 2 fast + 1 isolated slow (>5s)
        stub.behavior["primary"]["latency_ms"] = 400.0
        router.route_and_infer(messages=[{"role": "user", "content": "1"}], request_id="r1", trace_id="t1")
        router.route_and_infer(messages=[{"role": "user", "content": "2"}], request_id="r2", trace_id="t2")

        stub.behavior["primary"]["latency_ms"] = 6500.0
        router.route_and_infer(messages=[{"role": "user", "content": "3"}], request_id="r3", trace_id="t3")

        status = router.get_status()
        assert status["state"] == RoutingState.PRIMARY_ACTIVE.value
        assert status["active_model"] == "nvidia/nemotron-3.5-lightning-30b-a3b"
    finally:
        storage.close()


def test_repeated_slowdown_triggers_fallback_cooldown_and_recovery(tmp_path) -> None:
    router, stub, clock, storage = _make_router(tmp_path)
    try:
        # Repeated primary slowdown (> 5s)
        stub.behavior["primary"]["latency_ms"] = 6000.0
        for i in range(3):
            router.route_and_infer(
                messages=[{"role": "user", "content": f"private user text {i}"}],
                request_id=f"slow-{i}",
                trace_id=f"t-{i}",
            )

        assert router.get_status()["state"] == RoutingState.FALLBACK_ACTIVE.value
        assert router.get_status()["active_model"] == "minimaxai/minimax-m3.1-flash"

        # New request uses backup model
        out = router.route_and_infer(
            messages=[{"role": "user", "content": "Next question"}],
            request_id="req-bk-1",
            trace_id="t-bk-1",
        )
        assert out["result"].model_id == "minimaxai/minimax-m3.1-flash"

        # Before cooldown expires, tick_recovery remains FALLBACK_ACTIVE
        clock.advance(30.0)
        assert router.tick_recovery()["state"] == RoutingState.FALLBACK_ACTIVE.value

        # Advance past 60s cooldown, but primary is STILL slow -> probe fails & resets cooldown
        clock.advance(35.0)
        res_fail_probe = router.tick_recovery()
        assert res_fail_probe["state"] == RoutingState.FALLBACK_ACTIVE.value
        assert res_fail_probe["cooldown_remaining_seconds"] == 60.0
        assert res_fail_probe["primary"]["healthy"] is False

        # Primary becomes healthy; advance past cooldown again
        stub.behavior["primary"]["latency_ms"] = 300.0
        clock.advance(61.0)

        # 1st and 2nd probes keep user traffic on backup during RECOVERY_CHECK
        s1 = router.tick_recovery()
        assert s1["state"] == RoutingState.RECOVERY_CHECK.value
        assert s1["recovery_successes"] == 1
        assert s1["primary"]["healthy"] is False
        s2 = router.tick_recovery()
        assert s2["state"] == RoutingState.RECOVERY_CHECK.value
        assert s2["recovery_successes"] == 2
        assert s2["primary"]["healthy"] is False

        # 3rd probe triggers PRIMARY_RESTORED
        s3 = router.tick_recovery()
        assert s3["state"] == RoutingState.PRIMARY_RESTORED.value
        assert s3["active_model"] == "nvidia/nemotron-3.5-lightning-30b-a3b"
        assert s3["primary"]["healthy"] is True

        # Verify probes never carried user private conversation and disabled thinking only on probes
        user_calls = [c for c in stub.calls if not c["is_probe"]]
        for uc in user_calls:
            assert uc["extra_body"] is None

        probe_calls = [c for c in stub.calls if c["is_probe"]]
        assert len(probe_calls) == 4
        for pc in probe_calls:
            assert "private user text" not in str(pc["messages"])
            assert pc["max_tokens"] == 16
            assert pc["extra_body"] == {"chat_template_kwargs": {"enable_thinking": False}}

        # Next user request normalizes state to PRIMARY_ACTIVE
        restored_out = router.route_and_infer(
            messages=[{"role": "user", "content": "Back on primary"}],
            request_id="req-restored",
            trace_id="t-restored",
        )
        assert restored_out["result"].model_id == "nvidia/nemotron-3.5-lightning-30b-a3b"
        assert restored_out["routing_state"] == RoutingState.PRIMARY_ACTIVE.value
    finally:
        storage.close()


def test_error_burst_triggers_fallback_and_backup_failure_raises_cleanly(tmp_path) -> None:
    router, stub, _, storage = _make_router(tmp_path)
    try:
        stub.behavior["primary"] = {"latency_ms": 100.0, "fail": True, "http_status": 503}
        for i in range(3):
            with pytest.raises(InferenceError):
                router.route_and_infer(
                    messages=[{"role": "user", "content": "err"}],
                    request_id=f"e-{i}",
                    trace_id=f"te-{i}",
                )

        assert router.get_status()["state"] == RoutingState.FALLBACK_ACTIVE.value

        # Now make backup fail as well -> raises cleanly and marks backup unhealthy
        stub.behavior["backup"] = {"latency_ms": 100.0, "fail": True, "http_status": 502}
        for i in range(3):
            with pytest.raises(InferenceError) as exc_info:
                router.route_and_infer(
                    messages=[{"role": "user", "content": "bk-err"}],
                    request_id=f"be-{i}",
                    trace_id=f"tbe-{i}",
                )
            assert exc_info.value.model_id == "minimaxai/minimax-m3.1-flash"

        status = router.get_status()
        assert status["backup"]["healthy"] is False
        incidents = storage.list_incidents(event_type="backup_unhealthy")
        assert len(incidents) >= 1
    finally:
        storage.close()


def test_concurrent_requests_thread_safety(tmp_path) -> None:
    router, _, _, storage = _make_router(tmp_path)
    try:
        def worker(idx: int) -> str:
            res = router.route_and_infer(
                messages=[{"role": "user", "content": f"Concurrent {idx}"}],
                request_id=f"c-{idx}",
                trace_id=f"tc-{idx}",
            )
            return res["result"].model_id

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(worker, range(24)))

        assert len(results) == 24
        assert all(m == "nvidia/nemotron-3.5-lightning-30b-a3b" for m in results)
        assert router.get_status()["primary"]["sample_count"] == 10
    finally:
        storage.close()


def test_nemotron_recovery_probe_failure_and_telemetry_attribution(tmp_path) -> None:
    from opentelemetry.sdk.logs.export import InMemoryLogRecordExporter
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
    from prometheus_client import generate_latest

    from backend.observability.telemetry import TelemetryManager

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
            rolling_window_size=10,
            min_samples_for_eval=3,
            max_retries=0,
            retry_backoff_seconds=0.0,
        ),
        sqlite_db_path=str(tmp_path / "probe_tel.db"),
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
        # Trigger fallback via primary errors
        stub.behavior["primary"] = {"latency_ms": 100.0, "fail": True, "http_status": 503}
        for i in range(3):
            with pytest.raises(InferenceError):
                router.route_and_infer(
                    messages=[{"role": "user", "content": f"q{i}"}],
                    request_id=f"r-{i}",
                    trace_id=f"t-{i}",
                )
        assert router.get_status()["state"] == RoutingState.FALLBACK_ACTIVE.value

        # Advance past cooldown; 1st probe fails -> must NOT mark primary healthy
        clock.advance(61.0)
        st_fail = router.tick_recovery()
        assert st_fail["state"] == RoutingState.FALLBACK_ACTIVE.value
        assert st_fail["recovery_successes"] == 0
        assert st_fail["primary"]["healthy"] is False

        # Recover primary, advance cooldown, run 3 probes -> PRIMARY_RESTORED
        stub.behavior["primary"] = {"latency_ms": 250.0, "fail": False}
        clock.advance(61.0)
        for _ in range(3):
            router.tick_recovery()
        assert router.get_status()["state"] == RoutingState.PRIMARY_RESTORED.value

        telemetry.force_flush()

        # Verify trace spans for recovery probes exist with primary model attribute
        probe_spans = [s for s in span_exporter.get_finished_spans() if s.name == "recovery_probe"]
        assert len(probe_spans) == 4
        for sp in probe_spans:
            assert sp.attributes["model"] == "nvidia/nemotron-3.5-lightning-30b-a3b"
            assert sp.attributes["role"] == "primary"

        # Verify logs carry non-empty trace_id and primary model attribution
        log_bodies = [str(lr.log_record.body) for lr in log_exporter.get_finished_logs()]
        probe_logs = [b for b in log_bodies if "recovery_check" in b]
        assert len(probe_logs) == 4
        for pl in probe_logs:
            assert "nvidia/nemotron-3.5-lightning-30b-a3b" in pl
            assert '"trace_id": ""' not in pl

        # Verify Prometheus metrics attribute probes and errors to primary model
        prom_text = generate_latest(telemetry.registry).decode("utf-8")
        assert 'llm_errors_total{error_type="provider_error",model="nvidia/nemotron-3.5-lightning-30b-a3b",simulated="false"} 1.0' in prom_text
        assert 'llm_requests_total{model="nvidia/nemotron-3.5-lightning-30b-a3b",role="primary",simulated="false",status="success"} 3.0' in prom_text
    finally:
        telemetry.shutdown()
        storage.close()
