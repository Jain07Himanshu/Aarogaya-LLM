"""Phase 9 integration tests: dev-only fault injection, simulated telemetry tagging, and recovery."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

from backend.app import create_app
from backend.config.settings import AppConfig, ModelConfig, RouterConfig
from backend.models.storage import TelemetryStorage
from backend.observability.cost_tracker import CostTracker
from backend.observability.telemetry import TelemetryManager
from backend.router.model_router import ModelRouter
from backend.services.fault_injector import FaultInjector
from backend.services.nvidia_client import NVIDIAInferenceClient


class _FakeClock:
    def __init__(self, initial: float = 1000.0) -> None:
        self.now = initial

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def _build_stack(tmp_path, *, app_env: str = "development"):
    pricing_path = tmp_path / "pricing.json"
    pricing_path.write_text('{"currency": "USD", "models": {}}', encoding="utf-8")

    cfg = AppConfig(
        app_env=app_env,
        enable_fault_injection=True,
        admin_token="admin-secret",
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
            latency_threshold_seconds=0.15,
            error_rate_threshold=0.20,
            cooldown_seconds=30.0,
            recovery_success_count=3,
            rolling_window_size=10,
            min_samples_for_eval=3,
            max_retries=0,
            retry_backoff_seconds=0.0,
        ),
        sqlite_db_path=str(tmp_path / "fi.db"),
        pricing_config_path=str(pricing_path),
        otel_enabled=False,
    )

    def fake_create(**kwargs):
        model_id = kwargs["model"]
        return SimpleNamespace(
            id="chatcmpl-fi",
            choices=[
                SimpleNamespace(
                    finish_reason="stop",
                    message=SimpleNamespace(content=f"OK from {model_id}", reasoning_content=None),
                )
            ],
            usage=SimpleNamespace(prompt_tokens=12, completion_tokens=8, total_tokens=20),
        )

    mock_openai = MagicMock()
    mock_openai.chat.completions.create.side_effect = fake_create

    fault_injector = FaultInjector(enabled=cfg.fault_injection_allowed)
    client = NVIDIAInferenceClient(
        api_key=cfg.nvidia_api_key,
        client_factory=lambda base_url, timeout: mock_openai,
        fault_injector=fault_injector,
    )
    storage = TelemetryStorage(cfg.sqlite_db_path)
    telemetry = TelemetryManager(cfg)
    clock = _FakeClock()
    router = ModelRouter(
        config=cfg,
        inference_client=client,
        storage=storage,
        telemetry=telemetry,
        clock=clock,
        sleeper=lambda _: None,
    )
    app = create_app(
        cfg,
        inference_client=client,
        storage=storage,
        model_router=router,
        telemetry=telemetry,
        cost_tracker=CostTracker(pricing_path),
        fault_injector=fault_injector,
    )
    app.testing = True
    return app, app.test_client(), router, clock, storage, telemetry


def test_fault_injection_blocked_in_production(tmp_path) -> None:
    _, http, _, _, storage, telemetry = _build_stack(tmp_path, app_env="production")
    try:
        res = http.post(
            "/api/admin/simulate-slowdown",
            headers={"X-Admin-Token": "admin-secret"},
            json={"delay_seconds": 1.0},
        )
        assert res.status_code == 403
        assert res.get_json()["error"] == "fault_injection_disabled"
    finally:
        telemetry.shutdown()
        storage.close()


def test_end_to_end_slowdown_fallback_and_recovery_via_api(tmp_path) -> None:
    _, http, router, clock, storage, telemetry = _build_stack(tmp_path)
    headers = {"X-Admin-Token": "admin-secret"}
    try:
        # 1. Inject primary slowdown (0.2s > 0.15s threshold)
        inj = http.post(
            "/api/admin/simulate-slowdown",
            headers=headers,
            json={"delay_seconds": 0.2, "target": "primary"},
        )
        assert inj.status_code == 200

        # 2. Send 3 requests -> tagged simulated=True -> triggers fallback to Nemotron
        for _ in range(3):
            r = http.post("/api/chat", json={"prompt": "Analyze latency"})
            assert r.status_code == 200
            data = r.get_json()
            assert data["simulated"] is True
            assert data["model"] == "nvidia/nemotron-3.5-lightning-30b-a3b"

        status = http.get("/api/routing/status").get_json()
        assert status["state"] == "FALLBACK_ACTIVE"
        assert status["active_model"] == "minimaxai/minimax-m3.1-flash"

        # 3. Subsequent chat request uses backup model with simulated=False
        backup_res = http.post("/api/chat", json={"prompt": "Now on backup"})
        assert backup_res.status_code == 200
        backup_data = backup_res.get_json()
        assert backup_data["model"] == "minimaxai/minimax-m3.1-flash"
        assert backup_data["simulated"] is False

        # 4. While slowdown is still active, recovery probe fails after cooldown
        clock.advance(31.0)
        assert router.tick_recovery()["state"] == "FALLBACK_ACTIVE"

        # 5. Clear fault injection and advance past cooldown -> 3 probes restore primary
        clr = http.post("/api/admin/reset", headers=headers, json={"reset_router": False})
        assert clr.status_code == 200
        clock.advance(31.0)
        router.tick_recovery()
        router.tick_recovery()
        restored = router.tick_recovery()
        assert restored["state"] == "PRIMARY_RESTORED"

        # 6. Verify Prometheus metrics distinguish simulated vs non-simulated requests
        prom_text = http.get("/metrics").get_data(as_text=True)
        assert 'simulated="true"' in prom_text
        assert 'llm_fallback_requests_total' in prom_text
        assert 'llm_model_switch_total' in prom_text
    finally:
        telemetry.shutdown()
        storage.close()


def test_error_injection_and_simulated_error_metrics(tmp_path) -> None:
    _, http, _, _, storage, telemetry = _build_stack(tmp_path)
    headers = {"X-Admin-Token": "admin-secret"}
    try:
        inj = http.post(
            "/api/admin/simulate-errors",
            headers=headers,
            json={"error_rate": 1.0, "http_status": 503, "target": "primary"},
        )
        assert inj.status_code == 200

        for _ in range(3):
            r = http.post("/api/chat", json={"prompt": "Trigger error"})
            assert r.status_code == 503
            assert r.get_json()["simulated"] is True

        assert http.get("/api/routing/status").get_json()["state"] == "FALLBACK_ACTIVE"
        prom_text = http.get("/metrics").get_data(as_text=True)
        assert 'llm_errors_total{error_type="provider_error",model="nvidia/nemotron-3.5-lightning-30b-a3b",simulated="true"} 3.0' in prom_text
    finally:
        telemetry.shutdown()
        storage.close()
