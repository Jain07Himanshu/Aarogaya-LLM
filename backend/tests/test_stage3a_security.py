"""Stage 3A tests: structured JSON error handling, constant-time admin auth, and rate limiting."""

from __future__ import annotations

import hmac
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from opentelemetry.sdk.logs.export import InMemoryLogRecordExporter

from backend.app import create_app
from backend.config.settings import AppConfig, ModelConfig, RouterConfig
from backend.models.storage import TelemetryStorage
from backend.observability.cost_tracker import CostTracker
from backend.observability.telemetry import TelemetryManager
from backend.security.auth import verify_admin_token
from backend.security.rate_limiter import (
    BoundedMemoryRateLimitStore,
    EndpointRateLimiter,
    resolve_client_ip,
)
from backend.services.nvidia_client import NVIDIAInferenceClient


class _FakeWallClock:
    def __init__(self, initial: float = 1_700_000_000.0) -> None:
        self.now = initial

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def _build_security_app(
    tmp_path,
    *,
    admin_token: str = "stage3a-secret-token",
    chat_limit: int = 3,
    admin_limit: int = 2,
    window_seconds: int = 60,
    max_keys: int = 100,
    trusted_proxies: list[str] | None = None,
    clock: _FakeWallClock | None = None,
    app_env: str = "development",
):
    tmp_path.mkdir(parents=True, exist_ok=True)
    pricing_path = tmp_path / "pricing.json"
    pricing_path.write_text('{"currency": "USD", "models": {}}', encoding="utf-8")

    cfg = AppConfig(
        app_env=app_env,
        enable_fault_injection=True,
        admin_token=admin_token,
        nvidia_api_key="nvapi-secret-for-test-only",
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
        sqlite_db_path=str(tmp_path / "sec.db"),
        pricing_config_path=str(pricing_path),
        otel_enabled=False,
        rate_limit_enabled=True,
        rate_limit_storage="memory",
        rate_limit_max_keys=max_keys,
        chat_rate_limit_requests=chat_limit,
        chat_rate_limit_window_seconds=window_seconds,
        admin_rate_limit_requests=admin_limit,
        admin_rate_limit_window_seconds=window_seconds,
        trusted_proxies=trusted_proxies or [],
    )
    mock_openai = MagicMock()
    mock_openai.chat.completions.create.return_value = SimpleNamespace(
        id="chatcmpl-sec",
        choices=[
            SimpleNamespace(
                finish_reason="stop",
                message=SimpleNamespace(content="Secure OK", reasoning_content=None),
            )
        ],
        usage=SimpleNamespace(prompt_tokens=8, completion_tokens=4, total_tokens=12),
    )
    client = NVIDIAInferenceClient(
        api_key=cfg.nvidia_api_key,
        client_factory=lambda base_url, timeout: mock_openai,
    )
    storage = TelemetryStorage(cfg.sqlite_db_path)
    log_exporter = InMemoryLogRecordExporter()
    telemetry = TelemetryManager(cfg, log_exporter=log_exporter)
    store = BoundedMemoryRateLimitStore(max_entries=max_keys)
    limiter = EndpointRateLimiter(
        enabled=True,
        store=store,
        trusted_proxies=cfg.trusted_proxies,
        clock=clock or _FakeWallClock(),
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
    return app, storage, telemetry, log_exporter, store


def test_handled_and_unhandled_errors_return_structured_json_without_leaks(tmp_path) -> None:
    app, storage, telemetry, log_exporter, _ = _build_security_app(tmp_path)

    @app.get("/api/test-unhandled")
    def _boom():
        raise RuntimeError("boom database_url=postgres://secret nvapi-leakattempt123456")

    app.testing = False
    app.config["PROPAGATE_EXCEPTIONS"] = False
    http = app.test_client()

    try:
        # 404 JSON (not Flask HTML)
        r404 = http.get("/api/does-not-exist")
        assert r404.status_code == 404
        assert r404.is_json
        assert r404.get_json()["error"] == "not_found"
        assert r404.get_json()["status"] == 404
        assert "<html" not in r404.get_data(as_text=True).lower()

        # 405 JSON
        r405 = http.get("/api/chat")
        assert r405.status_code == 405
        assert r405.is_json
        assert r405.get_json()["error"] == "method_not_allowed"
        assert r405.get_json()["status"] == 405

        # 400 JSON
        r400 = http.post("/api/chat", data="not-json", content_type="application/json")
        assert r400.status_code == 400
        assert r400.is_json
        assert r400.get_json()["error"] == "invalid_json"

        # 500 JSON for unhandled exception without leaking exception string, stack trace, or secrets
        r500 = http.get("/api/test-unhandled")
        assert r500.status_code == 500
        assert r500.is_json
        body500 = r500.get_json()
        raw500 = r500.get_data(as_text=True)
        assert body500["error"] == "internal_server_error"
        assert body500["status"] == 500
        assert "Traceback" not in raw500
        assert "postgres://secret" not in raw500
        assert "nvapi-leakattempt" not in raw500
        assert "nvapi-secret-for-test-only" not in raw500

        telemetry.force_flush()
        logs = log_exporter.get_finished_logs()
        assert any(
            "unhandled_exception" in str(rec.log_record.body) for rec in logs
        )
    finally:
        telemetry.shutdown()
        storage.close()


def test_constant_time_admin_token_verification_and_fail_closed_behavior(
    tmp_path, monkeypatch
) -> None:
    calls: list[tuple[bytes, bytes]] = []
    real_compare = hmac.compare_digest

    def spy_compare(a, b):
        calls.append((a, b))
        return real_compare(a, b)

    monkeypatch.setattr("backend.security.auth.hmac.compare_digest", spy_compare)

    assert verify_admin_token("stage3a-secret-token", "stage3a-secret-token") is True
    assert len(calls) == 1
    assert verify_admin_token("wrong-token", "stage3a-secret-token") is False
    assert len(calls) == 2

    # Missing/empty/whitespace configured tokens must fail closed
    assert verify_admin_token("", "") is False
    assert verify_admin_token("anything", "") is False
    assert verify_admin_token("   ", "   ") is False
    assert verify_admin_token(None, "stage3a-secret-token") is False

    # End-to-end admin endpoints reject missing, empty, invalid, and unconfigured server tokens
    app, storage, telemetry, _, _ = _build_security_app(tmp_path, admin_limit=20)
    http = app.test_client()
    try:
        r_missing = http.post("/api/admin/simulate-slowdown", json={"delay_seconds": 6.0})
        assert r_missing.status_code == 401
        assert r_missing.get_json()["error"] == "unauthorized"
        assert "stage3a-secret-token" not in r_missing.get_data(as_text=True)

        r_wrong = http.post(
            "/api/admin/simulate-errors",
            headers={"X-Admin-Token": "bad"},
            json={"error_rate": 1.0},
        )
        assert r_wrong.status_code == 401
        assert r_wrong.get_json()["error"] == "unauthorized"

        r_ok = http.post(
            "/api/admin/reset",
            headers={"X-Admin-Token": "stage3a-secret-token"},
            json={"reset_router": False},
        )
        assert r_ok.status_code == 200
        assert "stage3a-secret-token" not in r_ok.get_data(as_text=True)
    finally:
        telemetry.shutdown()
        storage.close()

    # Empty configured admin_token on server refuses all admin access with 401
    app_empty, storage2, telemetry2, _, _ = _build_security_app(
        tmp_path / "empty_tok", admin_token=""
    )
    http_empty = app_empty.test_client()
    try:
        r_empty = http_empty.post(
            "/api/admin/reset",
            headers={"X-Admin-Token": ""},
            json={"reset_router": False},
        )
        assert r_empty.status_code == 401
        assert r_empty.get_json()["error"] == "unauthorized"
    finally:
        telemetry2.shutdown()
        storage2.close()


def test_chat_and_admin_rate_limits_429_headers_and_window_reset(tmp_path) -> None:
    clock = _FakeWallClock()
    app, storage, telemetry, _, _ = _build_security_app(
        tmp_path, chat_limit=3, admin_limit=2, window_seconds=60, clock=clock
    )
    http = app.test_client()
    try:
        # 3 allowed chat requests with proper headers
        for idx in range(3):
            res = http.post("/api/chat", json={"prompt": f"Hello {idx}"})
            assert res.status_code == 200
            assert res.headers["X-RateLimit-Limit"] == "3"
            assert res.headers["X-RateLimit-Remaining"] == str(2 - idx)
            assert int(res.headers["X-RateLimit-Reset"]) >= int(clock.now)

        # 4th chat request blocked with structured 429 JSON + Retry-After
        blocked = http.post("/api/chat", json={"prompt": "Over limit"})
        assert blocked.status_code == 429
        assert blocked.is_json
        body = blocked.get_json()
        assert body["error"] == "rate_limit_exceeded"
        assert body["status"] == 429
        assert blocked.headers["X-RateLimit-Limit"] == "3"
        assert blocked.headers["X-RateLimit-Remaining"] == "0"
        assert int(blocked.headers["Retry-After"]) >= 1

        # Existing non-rate-limited read endpoints remain functional
        assert http.get("/api/health").status_code == 200
        assert http.get("/api/models").status_code == 200
        assert http.get("/api/metrics").status_code == 200
        assert http.get("/api/requests").status_code == 200

        # Admin scope has independent limit (2/min) shared across /api/admin/* endpoints
        a1 = http.post(
            "/api/admin/simulate-slowdown",
            headers={"X-Admin-Token": "wrong"},
            json={"delay_seconds": 6.0},
        )
        assert a1.status_code == 401
        assert a1.headers["X-RateLimit-Limit"] == "2"
        assert a1.headers["X-RateLimit-Remaining"] == "1"

        a2 = http.post(
            "/api/admin/reset",
            headers={"X-Admin-Token": "stage3a-secret-token"},
            json={"reset_router": False},
        )
        assert a2.status_code == 200
        assert a2.headers["X-RateLimit-Remaining"] == "0"

        a3 = http.post(
            "/api/admin/simulate-errors",
            headers={"X-Admin-Token": "stage3a-secret-token"},
            json={"error_rate": 1.0},
        )
        assert a3.status_code == 429
        assert a3.get_json()["error"] == "rate_limit_exceeded"
        assert int(a3.headers["Retry-After"]) >= 1

        # Advancing clock past window restores both chat and admin quota
        clock.advance(61.0)
        assert http.post("/api/chat", json={"prompt": "Recovered"}).status_code == 200
        assert (
            http.post(
                "/api/admin/reset",
                headers={"X-Admin-Token": "stage3a-secret-token"},
                json={"reset_router": False},
            ).status_code
            == 200
        )
    finally:
        telemetry.shutdown()
        storage.close()


def test_ip_header_spoofing_protection_and_bounded_memory_store(tmp_path) -> None:
    # Unit checks for resolve_client_ip with untrusted vs trusted proxies and malformed headers
    assert (
        resolve_client_ip(
            "127.0.0.1",
            x_forwarded_for="203.0.113.1",
            x_real_ip="203.0.113.2",
            trusted_proxies=(),
        )
        == "127.0.0.1"
    )
    assert (
        resolve_client_ip(
            "198.51.100.77",
            x_forwarded_for="1.2.3.4",
            trusted_proxies=["10.0.0.0/8"],
        )
        == "198.51.100.77"
    )
    assert (
        resolve_client_ip(
            "10.0.0.5",
            x_forwarded_for="1.1.1.1, 198.51.100.42, 10.0.0.2",
            trusted_proxies=["10.0.0.0/8"],
        )
        == "198.51.100.42"
    )
    # Malformed X-Forwarded-For even via trusted proxy cannot bypass or inject arbitrary key strings
    assert (
        resolve_client_ip(
            "10.0.0.5",
            x_forwarded_for="999.999.999.999, <spoof>",
            trusted_proxies=["10.0.0.0/8"],
        )
        == "10.0.0.5"
    )

    # HTTP integration: spoofing X-Forwarded-For / X-Real-IP without trusted_proxies cannot bypass /api/chat limit
    app, storage, telemetry, _, store = _build_security_app(
        tmp_path, chat_limit=2, max_keys=5
    )
    http = app.test_client()
    try:
        r1 = http.post(
            "/api/chat",
            headers={"X-Forwarded-For": "203.0.113.10", "X-Real-IP": "203.0.113.11"},
            json={"prompt": "one"},
        )
        r2 = http.post(
            "/api/chat",
            headers={"X-Forwarded-For": "not-an-ip-at-all", "X-Real-IP": "garbage"},
            json={"prompt": "two"},
        )
        r3 = http.post(
            "/api/chat",
            headers={"X-Forwarded-For": "198.51.100.99"},
            json={"prompt": "three"},
        )
        assert r1.status_code == 200
        assert r2.status_code == 200
        assert r3.status_code == 429
        # Only 1 client bucket stored despite spoofed headers
        assert len(store) == 1
    finally:
        telemetry.shutdown()
        storage.close()

    # Bounded store capacity strictly enforced under many distinct keys
    bounded = BoundedMemoryRateLimitStore(max_entries=5)
    for i in range(40):
        bounded.hit(f"chat:192.0.2.{i}", limit=2, window_seconds=60, now=1000.0 + i)
    assert len(bounded) <= 5
