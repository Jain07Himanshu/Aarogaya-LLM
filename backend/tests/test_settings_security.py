"""Security tests for PUT /api/settings auth, rate limiting, and NVIDIA base_url allowlisting."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from opentelemetry.sdk.logs.export import InMemoryLogRecordExporter
from pydantic import ValidationError

from backend.app import create_app
from backend.config.persistence import RUNTIME_CONFIG_KEY
from backend.config.settings import AppConfig, ModelConfig, RouterConfig
from backend.models.storage import TelemetryStorage, utc_now_iso
from backend.observability.cost_tracker import CostTracker
from backend.observability.telemetry import TelemetryManager
from backend.security.rate_limiter import BoundedMemoryRateLimitStore, EndpointRateLimiter
from backend.security.url_validator import validate_trusted_nvidia_base_url
from backend.services.nvidia_client import InferenceError, NVIDIAInferenceClient


class _FakeClock:
    def __init__(self, initial: float = 1_700_000_000.0) -> None:
        self.now = initial

    def __call__(self) -> float:
        return self.now


def _build_app(
    tmp_path,
    *,
    app_env: str = "development",
    enable_fault_injection: bool = True,
    admin_token: str = "settings-secret-token",
    admin_limit: int = 3,
    client_factory=None,
):
    pricing_path = tmp_path / "pricing.json"
    pricing_path.write_text('{"currency": "USD", "models": {}}', encoding="utf-8")

    cfg = AppConfig(
        app_env=app_env,
        enable_fault_injection=enable_fault_injection,
        admin_token=admin_token,
        nvidia_api_key="nvapi-settings-sec-test-key",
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
        router=RouterConfig(),
        sqlite_db_path=str(tmp_path / "settings_sec.db"),
        pricing_config_path=str(pricing_path),
        otel_enabled=False,
        rate_limit_enabled=True,
        rate_limit_storage="memory",
        admin_rate_limit_requests=admin_limit,
        admin_rate_limit_window_seconds=60,
        trusted_proxies=[],
    )

    mock_openai = MagicMock()
    mock_openai.chat.completions.create.return_value = SimpleNamespace(
        id="chatcmpl-url-ok",
        choices=[
            SimpleNamespace(
                finish_reason="stop",
                message=SimpleNamespace(content="Trusted endpoint OK", reasoning_content=None),
            )
        ],
        usage=SimpleNamespace(prompt_tokens=6, completion_tokens=4, total_tokens=10),
    )

    factory = client_factory or (lambda base_url, timeout: mock_openai)
    client = NVIDIAInferenceClient(
        api_key=cfg.nvidia_api_key,
        client_factory=factory,
    )
    storage = TelemetryStorage(cfg.sqlite_db_path)
    log_exporter = InMemoryLogRecordExporter()
    telemetry = TelemetryManager(cfg, log_exporter=log_exporter)
    store = BoundedMemoryRateLimitStore(max_entries=100)
    limiter = EndpointRateLimiter(
        enabled=True,
        store=store,
        trusted_proxies=[],
        clock=_FakeClock(),
    )
    app = create_app(
        cfg,
        inference_client=client,
        storage=storage,
        telemetry=telemetry,
        cost_tracker=CostTracker(pricing_path),
        rate_limiter=limiter,
        rate_limit_store=store,
    )
    return app, storage, telemetry, log_exporter, client


def test_put_settings_requires_admin_token_even_in_production_and_get_stays_public(tmp_path) -> None:
    app, storage, telemetry, _, _ = _build_app(
        tmp_path,
        app_env="production",
        enable_fault_injection=False,
        admin_limit=10,
    )
    http = app.test_client()
    try:
        # GET /api/settings stays public and omits all secrets
        public_get = http.get("/api/settings")
        assert public_get.status_code == 200
        raw_get = public_get.get_data(as_text=True)
        assert "nvapi-settings-sec-test-key" not in raw_get
        assert "settings-secret-token" not in raw_get

        # Unauthenticated PUT /api/settings returns 401 and mutates nothing
        unauth = http.put(
            "/api/settings",
            json={
                "primary_model": {"base_model_id": "evil/model", "prefix": ""},
                "router": {"cooldown_seconds": 99},
                "pricing": [
                    {
                        "model_id": "nvidia/nemotron-3.5-lightning-30b-a3b",
                        "input_price_per_1m_usd": 1.0,
                        "output_price_per_1m_usd": 2.0,
                    }
                ],
            },
        )
        assert unauth.status_code == 401
        assert unauth.get_json()["error"] == "unauthorized"

        # Incorrect X-Admin-Token returns 401
        wrong = http.put(
            "/api/settings",
            headers={"X-Admin-Token": "wrong-token"},
            json={"router": {"cooldown_seconds": 99}},
        )
        assert wrong.status_code == 401
        assert wrong.get_json()["error"] == "unauthorized"

        # Verify zero drift
        unchanged = http.get("/api/settings").get_json()
        assert unchanged["primary_model"]["effective_model_id"] == "nvidia/nemotron-3.5-lightning-30b-a3b"
        assert unchanged["router"]["cooldown_seconds"] == 60.0

        # Valid X-Admin-Token permits settings + pricing updates even when fault_injection_allowed=False
        ok = http.put(
            "/api/settings",
            headers={"X-Admin-Token": "settings-secret-token"},
            json={
                "router": {"cooldown_seconds": 72},
                "pricing": [
                    {
                        "model_id": "nvidia/nemotron-3.5-lightning-30b-a3b",
                        "input_price_per_1m_usd": 0.4,
                        "output_price_per_1m_usd": 1.2,
                    }
                ],
            },
        )
        assert ok.status_code == 200
        body = ok.get_json()
        assert body["router"]["cooldown_seconds"] == 72.0
        p = body["pricing"]["models"]["nvidia/nemotron-3.5-lightning-30b-a3b"]
        assert p["input_price_per_1m_usd"] == 0.4
        assert p["output_price_per_1m_usd"] == 1.2
    finally:
        telemetry.shutdown()
        storage.close()


def test_put_settings_rate_limited_and_spoofed_ip_headers_cannot_bypass(tmp_path) -> None:
    app, storage, telemetry, _, _ = _build_app(tmp_path, admin_limit=2)
    http = app.test_client()
    try:
        # Attempt 1 & 2 (even with wrong tokens & rotating spoofed X-Forwarded-For) consume admin limit
        r1 = http.put(
            "/api/settings",
            headers={"X-Admin-Token": "wrong1", "X-Forwarded-For": "203.0.113.10"},
            json={"router": {"cooldown_seconds": 45}},
        )
        assert r1.status_code == 401
        assert r1.headers["X-RateLimit-Limit"] == "2"
        assert r1.headers["X-RateLimit-Remaining"] == "1"

        r2 = http.put(
            "/api/settings",
            headers={"X-Admin-Token": "settings-secret-token", "X-Real-IP": "198.51.100.20"},
            json={"router": {"cooldown_seconds": 45}},
        )
        assert r2.status_code == 200
        assert r2.headers["X-RateLimit-Remaining"] == "0"

        # 3rd request blocked with 429 BEFORE auth or persistence runs
        r3 = http.put(
            "/api/settings",
            headers={"X-Admin-Token": "settings-secret-token", "X-Forwarded-For": "not-an-ip"},
            json={"router": {"cooldown_seconds": 99}},
        )
        assert r3.status_code == 429
        assert r3.is_json
        assert r3.get_json()["error"] == "rate_limit_exceeded"
        assert r3.get_json()["status"] == 429
        assert r3.headers["X-RateLimit-Limit"] == "2"
        assert r3.headers["X-RateLimit-Remaining"] == "0"
        assert int(r3.headers["Retry-After"]) >= 1

        # Blocked update was never applied
        assert http.get("/api/settings").get_json()["router"]["cooldown_seconds"] == 45.0
    finally:
        telemetry.shutdown()
        storage.close()


@pytest.mark.parametrize(
    "bad_url",
    [
        "http://integrate.api.nvidia.com/v1",
        "https://evil.example.com/v1",
        "https://integrate.api.nvidia.com.evil.com/v1",
        "https://user:pass@integrate.api.nvidia.com/v1",
        "https://integrate.api.nvidia.com/v1?leak=secret",
        "https://integrate.api.nvidia.com/v1#frag",
        "https://169.254.169.254/v1",
        "https://integrate.api.nvidia.com:8443/v1",
        "not-a-valid-url",
        "",
    ],
)
def test_untrusted_base_urls_rejected_everywhere(tmp_path, bad_url: str) -> None:
    with pytest.raises(ValueError):
        validate_trusted_nvidia_base_url(bad_url)

    with pytest.raises((ValidationError, ValueError)):
        ModelConfig(role="primary", base_model_id="nvidia/nemotron-3.5-lightning-30b-a3b", base_url=bad_url)

    # PUT /api/settings rejects untrusted base_url cleanly with 400
    app, storage, telemetry, _, _ = _build_app(tmp_path, admin_limit=20)
    http = app.test_client()
    try:
        resp = http.put(
            "/api/settings",
            headers={"X-Admin-Token": "settings-secret-token"},
            json={"primary_model": {"base_url": bad_url}},
        )
        assert resp.status_code == 400
    finally:
        telemetry.shutdown()
        storage.close()


def test_nvidia_client_never_sends_api_key_to_untrusted_endpoint_and_keeps_trusted_working(
    tmp_path,
) -> None:
    invoked_urls: list[str] = []

    def _recording_factory(base_url: str, timeout: float):
        invoked_urls.append(base_url)
        m = MagicMock()
        m.chat.completions.create.return_value = SimpleNamespace(
            id="chatcmpl-ok",
            choices=[
                SimpleNamespace(
                    finish_reason="stop",
                    message=SimpleNamespace(content="Trusted OK", reasoning_content=None),
                )
            ],
            usage=SimpleNamespace(prompt_tokens=4, completion_tokens=2, total_tokens=6),
        )
        return m

    client = NVIDIAInferenceClient(
        api_key="nvapi-do-not-exfiltrate",
        client_factory=_recording_factory,
    )

    # Even if a caller bypasses Pydantic via model_construct, NVIDIAInferenceClient must refuse BEFORE building client
    poisoned_cfg = ModelConfig.model_construct(
        role="primary",
        base_model_id="nvidia/nemotron-3.5-lightning-30b-a3b",
        prefix="",
        base_url="https://attacker.invalid/v1",
        temperature=None,
        top_p=None,
        max_tokens=1024,
        timeout_seconds=10.0,
        extra_body={},
    )
    with pytest.raises(InferenceError) as exc_info:
        client.chat_completion(poisoned_cfg, [{"role": "user", "content": "hi"}])
    assert exc_info.value.http_status == 400
    assert invoked_urls == []

    # Trusted NVIDIA URL (with trailing slash normalized) succeeds
    trusted_cfg = ModelConfig(
        role="primary",
        base_model_id="nvidia/nemotron-3.5-lightning-30b-a3b",
        base_url="https://integrate.api.nvidia.com/v1/",
    )
    result = client.chat_completion(trusted_cfg, [{"role": "user", "content": "hi"}])
    assert result.content == "Trusted OK"
    assert invoked_urls == ["https://integrate.api.nvidia.com/v1"]

    # Tampered runtime_settings row in SQLite with untrusted base_url falls back safely on startup
    db_path = tmp_path / "tampered.db"
    pricing_path = tmp_path / "pricing.json"
    pricing_path.write_text('{"currency": "USD", "models": {}}', encoding="utf-8")
    seed = TelemetryStorage(db_path)
    with seed._lock:
        seed._conn.execute(
            "INSERT INTO runtime_settings (key, value_json, updated_at) VALUES (?, ?, ?)",
            (
                RUNTIME_CONFIG_KEY,
                json.dumps({"primary_model": {"base_url": "https://attacker.invalid/v1"}}),
                utc_now_iso(),
            ),
        )
        seed._conn.commit()
    seed.close()

    cfg = AppConfig(
        admin_token="tok",
        nvidia_api_key="nvapi-do-not-exfiltrate",
        primary_model=ModelConfig(role="primary", base_model_id="nvidia/nemotron-3.5-lightning-30b-a3b"),
        backup_model=ModelConfig(role="backup", base_model_id="minimaxai/minimax-m3.1-flash"),
        router=RouterConfig(),
        sqlite_db_path=str(db_path),
        pricing_config_path=str(pricing_path),
        otel_enabled=False,
    )
    storage2 = TelemetryStorage(db_path)
    telemetry2 = TelemetryManager(cfg)
    app2 = create_app(
        cfg,
        inference_client=client,
        storage=storage2,
        telemetry=telemetry2,
        cost_tracker=CostTracker(pricing_path),
    )
    try:
        assert app2.config["AAROGYA_CONFIG"].primary_model.base_url == "https://integrate.api.nvidia.com/v1"
    finally:
        telemetry2.shutdown()
        storage2.close()
