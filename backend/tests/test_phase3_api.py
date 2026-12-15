"""Phase 3 integration tests for Flask API endpoints, validation, pagination, and security."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from backend.app import create_app
from backend.config.settings import ModelConfig, RouterConfig, AppConfig
from backend.models.storage import TelemetryStorage
from backend.observability.cost_tracker import CostTracker
from backend.services.nvidia_client import NVIDIAInferenceClient


@pytest.fixture()
def test_client(tmp_path):
    pricing_path = tmp_path / "pricing.json"
    pricing_path.write_text(
        '{"currency": "USD", "models": {"z-ai/glm-5.3-flash": {"input_price_per_1m_usd": null, "output_price_per_1m_usd": null, "source": "NVIDIA Build", "last_verified": "2026-12-15"}}}',
        encoding="utf-8",
    )
    cfg = AppConfig(
        app_env="development",
        enable_fault_injection=True,
        admin_token="secret-admin-token",
        nvidia_api_key="nvapi-test-key",
        primary_model=ModelConfig(role="primary", base_model_id="z-ai/glm-5.3-flash"),
        backup_model=ModelConfig(
            role="backup", base_model_id="nvidia/nemotron-3.5-bolt-e4b"
        ),
        router=RouterConfig(),
        sqlite_db_path=str(tmp_path / "test.db"),
        pricing_config_path=str(pricing_path),
        otel_enabled=False,
    )
    mock_openai = MagicMock()
    mock_openai.chat.completions.create.return_value = SimpleNamespace(
        id="chatcmpl-api-1",
        choices=[
            SimpleNamespace(
                finish_reason="stop",
                message=SimpleNamespace(content="Hello from Aarogya LLM!", reasoning_content=None),
            )
        ],
        usage=SimpleNamespace(prompt_tokens=10, completion_tokens=6, total_tokens=16),
    )
    client = NVIDIAInferenceClient(
        api_key="nvapi-test-key",
        client_factory=lambda base_url, timeout: mock_openai,
    )
    storage = TelemetryStorage(cfg.sqlite_db_path)
    cost_tracker = CostTracker(pricing_path)
    app = create_app(
        cfg,
        inference_client=client,
        storage=storage,
        cost_tracker=cost_tracker,
    )
    app.testing = True
    yield app.test_client()
    storage.close()


def test_health_and_models_endpoints(test_client) -> None:
    health_resp = test_client.get("/api/health")
    assert health_resp.status_code == 200
    h = health_resp.get_json()
    assert h["status"] == "ok"
    assert h["active_model"] == "z-ai/glm-5.3-flash"
    assert h["routing_state"] == "PRIMARY_ACTIVE"

    models_resp = test_client.get("/api/models")
    assert models_resp.status_code == 200
    m = models_resp.get_json()
    assert m["primary"]["effective_model_id"] == "z-ai/glm-5.3-flash"
    assert m["backup"]["effective_model_id"] == "nvidia/nemotron-3.5-bolt-e4b"
    assert "nvidia_api_key" not in str(m)


def test_chat_validation_and_persistence_without_storing_prompt(test_client) -> None:
    bad = test_client.post("/api/chat", json={"prompt": "   "})
    assert bad.status_code == 400

    res = test_client.post("/api/chat", json={"prompt": "My private medical question"})
    assert res.status_code == 200
    body = res.get_json()
    assert body["reply"] == "Hello from Aarogya LLM!"
    assert body["model"] == "z-ai/glm-5.3-flash"
    assert body["usage"]["input_tokens"] == 10
    assert body["usage"]["output_tokens"] == 6
    assert body["cost"]["display"] == "Pricing unavailable"
    assert body["trace_id"]

    req_id = body["request_id"]
    detail = test_client.get(f"/api/requests/{req_id}")
    assert detail.status_code == 200
    detail_json = detail.get_json()
    assert detail_json["request_id"] == req_id
    assert "My private medical question" not in str(detail_json)
    assert "Hello from Aarogya LLM!" not in str(detail_json)


def test_requests_pagination_metrics_and_settings_validation(test_client) -> None:
    for i in range(3):
        r = test_client.post("/api/chat", json={"prompt": f"Prompt {i}"})
        assert r.status_code == 200

    page1 = test_client.get("/api/requests?page=1&page_size=2")
    assert page1.status_code == 200
    p1 = page1.get_json()
    assert len(p1["items"]) == 2
    assert p1["total"] == 3
    assert p1["total_pages"] == 2

    metrics_json = test_client.get("/api/metrics")
    assert metrics_json.status_code == 200
    assert metrics_json.get_json()["summary"]["total_requests"] == 3

    prom = test_client.get("/metrics")
    assert prom.status_code == 200

    obs = test_client.get("/api/observability")
    assert obs.status_code == 200

    settings_get = test_client.get("/api/settings")
    assert settings_get.status_code == 200
    assert "secret-admin-token" not in str(settings_get.get_json())
    assert "nvapi-test-key" not in str(settings_get.get_json())

    bad_settings = test_client.put(
        "/api/settings",
        headers={"X-Admin-Token": "secret-admin-token"},
        json={"router": {"error_rate_threshold": 2.5}},
    )
    assert bad_settings.status_code == 400

    good_settings = test_client.put(
        "/api/settings",
        headers={"X-Admin-Token": "secret-admin-token"},
        json={
            "router": {"cooldown_seconds": 45},
            "pricing": [
                {
                    "model_id": "z-ai/glm-5.3-flash",
                    "input_price_per_1m_usd": 0.25,
                    "output_price_per_1m_usd": 0.75,
                }
            ],
        },
    )
    assert good_settings.status_code == 200
    assert good_settings.get_json()["router"]["cooldown_seconds"] == 45


def test_admin_route_protection(test_client) -> None:
    unauth = test_client.post("/api/admin/simulate-slowdown", json={"delay_seconds": 6.0})
    assert unauth.status_code == 401

    wrong = test_client.post(
        "/api/admin/simulate-slowdown",
        headers={"X-Admin-Token": "wrong"},
        json={"delay_seconds": 6.0},
    )
    assert wrong.status_code == 401

    ok = test_client.post(
        "/api/admin/simulate-slowdown",
        headers={"X-Admin-Token": "secret-admin-token"},
        json={"delay_seconds": 6.0},
    )
    assert ok.status_code == 200

    reset = test_client.post(
        "/api/admin/reset",
        headers={"X-Admin-Token": "secret-admin-token"},
        json={},
    )
    assert reset.status_code == 200
