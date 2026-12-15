"""Stage 3B tests: persistent runtime settings, pricing, transactions, and startup restoration."""

from __future__ import annotations

import json
import sqlite3
from types import SimpleNamespace
from unittest.mock import MagicMock

from opentelemetry.sdk.logs.export import InMemoryLogRecordExporter

from backend.app import create_app
from backend.config.persistence import MODEL_PRICING_KEY, RUNTIME_CONFIG_KEY
from backend.config.settings import AppConfig, ModelConfig, RouterConfig
from backend.models.storage import TelemetryStorage, utc_now_iso
from backend.observability.cost_tracker import CostTracker
from backend.observability.telemetry import TelemetryManager
from backend.services.nvidia_client import NVIDIAInferenceClient


def _make_base_config(db_path, pricing_path) -> AppConfig:
    return AppConfig(
        app_env="development",
        enable_fault_injection=True,
        admin_token="stage3b-admin-secret",
        nvidia_api_key="nvapi-stage3b-secret",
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
        ),
        sqlite_db_path=str(db_path),
        pricing_config_path=str(pricing_path),
        otel_enabled=False,
    )


def _make_mock_client() -> NVIDIAInferenceClient:
    mock_openai = MagicMock()

    def _create(**kwargs):
        return SimpleNamespace(
            id="chatcmpl-3b",
            choices=[
                SimpleNamespace(
                    finish_reason="stop",
                    message=SimpleNamespace(
                        content=f"Reply from {kwargs['model']}", reasoning_content=None
                    ),
                )
            ],
            usage=SimpleNamespace(prompt_tokens=1000, completion_tokens=500, total_tokens=1500),
        )

    mock_openai.chat.completions.create.side_effect = _create
    return NVIDIAInferenceClient(
        api_key="nvapi-stage3b-secret",
        client_factory=lambda base_url, timeout: mock_openai,
    )


def test_env_defaults_when_no_saved_config_and_full_restart_persistence(tmp_path) -> None:
    db_path = tmp_path / "persist.db"
    pricing_path = tmp_path / "pricing.json"
    pricing_path.write_text(
        json.dumps(
            {
                "currency": "USD",
                "models": {
                    "nvidia/nemotron-3.5-lightning-30b-a3b": {
                        "input_price_per_1m_usd": None,
                        "output_price_per_1m_usd": None,
                        "source": "NVIDIA Build",
                        "last_verified": "2026-12-15",
                    }
                },
            }
        ),
        encoding="utf-8",
    )

    # First boot: empty runtime_settings -> uses env defaults and "Pricing unavailable"
    cfg1 = _make_base_config(db_path, pricing_path)
    storage1 = TelemetryStorage(db_path)
    telemetry1 = TelemetryManager(cfg1)
    app1 = create_app(
        cfg1,
        inference_client=_make_mock_client(),
        storage=storage1,
        telemetry=telemetry1,
        cost_tracker=CostTracker(pricing_path),
    )
    http1 = app1.test_client()
    try:
        s1 = http1.get("/api/settings").get_json()
        assert s1["primary_model"]["effective_model_id"] == "nvidia/nemotron-3.5-lightning-30b-a3b"
        assert s1["router"]["latency_threshold_seconds"] == 5.0

        # Create a chat request before updating settings to verify telemetry history survives
        chat_before = http1.post("/api/chat", json={"prompt": "Initial check"})
        assert chat_before.status_code == 200
        assert chat_before.get_json()["cost"]["display"] == "Pricing unavailable"

        # Update runtime models, router thresholds, and pricing via PUT /api/settings
        upd = http1.put(
            "/api/settings",
            headers={"X-Admin-Token": cfg1.admin_token},
            json={
                "primary_model": {"base_model_id": "custom/primary-persisted", "prefix": ""},
                "backup_model": {"base_model_id": "custom/backup-persisted", "prefix": ""},
                "router": {
                    "latency_threshold_seconds": 8.5,
                    "error_rate_threshold": 0.35,
                    "cooldown_seconds": 90,
                    "recovery_success_count": 4,
                },
                "pricing": [
                    {
                        "model_id": "custom/primary-persisted",
                        "input_price_per_1m_usd": 2.0,
                        "output_price_per_1m_usd": 6.0,
                    },
                    {
                        "model_id": "custom/backup-persisted",
                        "input_price_per_1m_usd": None,
                        "output_price_per_1m_usd": None,
                    },
                ],
            },
        )
        assert upd.status_code == 200
        upd_json = upd.get_json()
        assert upd_json["primary_model"]["effective_model_id"] == "custom/primary-persisted"
        assert upd_json["router"]["cooldown_seconds"] == 90

        # Ensure secrets are NEVER stored in runtime_settings
        raw_runtime = storage1.load_runtime_entry(RUNTIME_CONFIG_KEY) or ""
        assert "nvapi-stage3b-secret" not in raw_runtime
        assert "stage3b-admin-secret" not in raw_runtime
        assert "nvidia_api_key" not in raw_runtime
        assert "admin_token" not in raw_runtime
    finally:
        telemetry1.shutdown()
        storage1.close()

    # Second boot: fresh AppConfig with original env defaults + same SQLite file
    cfg2 = _make_base_config(db_path, pricing_path)
    storage2 = TelemetryStorage(db_path)
    telemetry2 = TelemetryManager(cfg2)
    app2 = create_app(
        cfg2,
        inference_client=_make_mock_client(),
        storage=storage2,
        telemetry=telemetry2,
        cost_tracker=CostTracker(pricing_path),
    )
    http2 = app2.test_client()
    try:
        s2 = http2.get("/api/settings").get_json()
        assert s2["primary_model"]["effective_model_id"] == "custom/primary-persisted"
        assert s2["backup_model"]["effective_model_id"] == "custom/backup-persisted"
        assert s2["router"]["latency_threshold_seconds"] == 8.5
        assert s2["router"]["error_rate_threshold"] == 0.35
        assert s2["router"]["cooldown_seconds"] == 90.0
        assert s2["router"]["recovery_success_count"] == 4

        # Router & HealthMonitor reflect restored model IDs & settings at boot
        routing2 = http2.get("/api/routing/status").get_json()
        assert routing2["active_model"] == "custom/primary-persisted"
        assert routing2["primary"]["model"] == "custom/primary-persisted"
        assert routing2["backup"]["model"] == "custom/backup-persisted"
        assert routing2["recovery_target"] == 4

        # Cost calculation uses reloaded pricing: 1000/1e6 * 2.0 + 500/1e6 * 6.0 = 0.005
        chat_after = http2.post("/api/chat", json={"prompt": "After restart"})
        assert chat_after.status_code == 200
        chat_data = chat_after.get_json()
        assert chat_data["model"] == "custom/primary-persisted"
        assert chat_data["cost"]["pricing_available"] is True
        assert abs(chat_data["cost"]["estimated_cost_usd"] - 0.005) < 1e-8

        # Unconfigured model still preserves "Pricing unavailable"
        backup_cost = app2.config["COST_TRACKER"].calculate_cost("custom/backup-persisted", 500, 500)
        assert backup_cost.pricing_available is False
        assert backup_cost.display_cost == "Pricing unavailable"

        # Existing request history & incidents are preserved across restarts
        reqs = http2.get("/api/requests").get_json()
        assert reqs["total"] == 2
    finally:
        telemetry2.shutdown()
        storage2.close()


def test_invalid_settings_or_pricing_rejected_and_preserves_saved_values(tmp_path) -> None:
    db_path = tmp_path / "invalid.db"
    pricing_path = tmp_path / "pricing.json"
    pricing_path.write_text('{"currency": "USD", "models": {}}', encoding="utf-8")

    cfg = _make_base_config(db_path, pricing_path)
    storage = TelemetryStorage(db_path)
    telemetry = TelemetryManager(cfg)
    app = create_app(
        cfg,
        inference_client=_make_mock_client(),
        storage=storage,
        telemetry=telemetry,
        cost_tracker=CostTracker(pricing_path),
    )
    http = app.test_client()
    try:
        admin_headers = {"X-Admin-Token": cfg.admin_token}
        ok = http.put(
            "/api/settings",
            headers=admin_headers,
            json={
                "router": {"cooldown_seconds": 75},
                "pricing": [
                    {
                        "model_id": "nvidia/nemotron-3.5-lightning-30b-a3b",
                        "input_price_per_1m_usd": 1.25,
                        "output_price_per_1m_usd": 2.5,
                    }
                ],
            },
        )
        assert ok.status_code == 200

        # Invalid router threshold + valid pricing in same request must be rejected completely
        bad_router = http.put(
            "/api/settings",
            headers=admin_headers,
            json={
                "router": {"latency_threshold_seconds": -5},
                "pricing": [
                    {
                        "model_id": "nvidia/nemotron-3.5-lightning-30b-a3b",
                        "input_price_per_1m_usd": 9.9,
                        "output_price_per_1m_usd": 9.9,
                    }
                ],
            },
        )
        assert bad_router.status_code == 400

        # Negative pricing or blank model ID must be rejected
        bad_price = http.put(
            "/api/settings",
            headers=admin_headers,
            json={
                "pricing": [
                    {
                        "model_id": "nvidia/nemotron-3.5-lightning-30b-a3b",
                        "input_price_per_1m_usd": -0.5,
                        "output_price_per_1m_usd": 1.0,
                    }
                ]
            },
        )
        assert bad_price.status_code == 400

        bad_nan = http.put(
            "/api/settings",
            headers=admin_headers,
            data='{"pricing":[{"model_id":"nvidia/nemotron-3.5-lightning-30b-a3b","input_price_per_1m_usd":NaN,"output_price_per_1m_usd":1.0}]}',
            content_type="application/json",
        )
        assert bad_nan.status_code == 400

        # Valid saved settings and pricing must remain intact
        cur = http.get("/api/settings").get_json()
        assert cur["router"]["cooldown_seconds"] == 75.0
        p = cur["pricing"]["models"]["nvidia/nemotron-3.5-lightning-30b-a3b"]
        assert p["input_price_per_1m_usd"] == 1.25
        assert p["output_price_per_1m_usd"] == 2.5
    finally:
        telemetry.shutdown()
        storage.close()


def test_sqlite_transaction_rollback_prevents_partial_persistence_and_state_drift(tmp_path) -> None:
    db_path = tmp_path / "rollback.db"
    pricing_path = tmp_path / "pricing.json"
    pricing_path.write_text('{"currency": "USD", "models": {}}', encoding="utf-8")

    cfg = _make_base_config(db_path, pricing_path)
    storage = TelemetryStorage(db_path)
    telemetry = TelemetryManager(cfg)
    app = create_app(
        cfg,
        inference_client=_make_mock_client(),
        storage=storage,
        telemetry=telemetry,
        cost_tracker=CostTracker(pricing_path),
    )
    http = app.test_client()
    try:
        admin_headers = {"X-Admin-Token": cfg.admin_token}
        # Persist baseline settings first
        base_resp = http.put(
            "/api/settings",
            headers=admin_headers,
            json={
                "router": {"cooldown_seconds": 45},
                "pricing": [
                    {
                        "model_id": "nvidia/nemotron-3.5-lightning-30b-a3b",
                        "input_price_per_1m_usd": 0.5,
                        "output_price_per_1m_usd": 1.5,
                    }
                ],
            },
        )
        assert base_resp.status_code == 200

        # Simulate SQLite failure on the second write inside save_runtime_entries
        real_save = storage.save_runtime_entries

        def _failing_mid_tx(entries: dict) -> None:
            with storage._lock:
                storage._conn.execute("BEGIN")
                # Execute first write, then fail before commit -> rollback must revert it
                first_key = next(iter(entries))
                storage._conn.execute(
                    "INSERT INTO runtime_settings (key, value_json, updated_at) VALUES (?, ?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at",
                    (first_key, json.dumps(entries[first_key]), utc_now_iso()),
                )
                storage._conn.rollback()
                raise sqlite3.OperationalError("simulated disk full at /secret/aarogya.db")

        storage.save_runtime_entries = _failing_mid_tx  # type: ignore[method-assign]
        try:
            fail_resp = http.put(
                "/api/settings",
                headers=admin_headers,
                json={
                    "primary_model": {"base_model_id": "should-not-apply/model", "prefix": ""},
                    "router": {"cooldown_seconds": 120},
                    "pricing": [
                        {
                            "model_id": "nvidia/nemotron-3.5-lightning-30b-a3b",
                            "input_price_per_1m_usd": 99.0,
                            "output_price_per_1m_usd": 99.0,
                        }
                    ],
                },
            )
            assert fail_resp.status_code == 500
            err_body = fail_resp.get_json()
            assert err_body["error"] == "persistence_error"
            assert "/secret/aarogya.db" not in fail_resp.get_data(as_text=True)
        finally:
            storage.save_runtime_entries = real_save  # type: ignore[method-assign]

        # Neither DB nor in-memory Config / Router / HealthMonitor / CostTracker drifted
        cur = http.get("/api/settings").get_json()
        assert cur["primary_model"]["effective_model_id"] == "nvidia/nemotron-3.5-lightning-30b-a3b"
        assert cur["router"]["cooldown_seconds"] == 45.0
        assert (
            cur["pricing"]["models"]["nvidia/nemotron-3.5-lightning-30b-a3b"][
                "input_price_per_1m_usd"
            ]
            == 0.5
        )
        routing = http.get("/api/routing/status").get_json()
        assert routing["primary"]["model"] == "nvidia/nemotron-3.5-lightning-30b-a3b"

        persisted_runtime = json.loads(storage.load_runtime_entry(RUNTIME_CONFIG_KEY) or "{}")
        assert persisted_runtime["router"]["cooldown_seconds"] == 45.0
    finally:
        telemetry.shutdown()
        storage.close()


def test_corrupted_stored_settings_and_pricing_fall_back_safely_with_warning(tmp_path) -> None:
    db_path = tmp_path / "corrupt.db"
    pricing_path = tmp_path / "pricing.json"
    pricing_path.write_text('{"currency": "USD", "models": {}}', encoding="utf-8")

    # Seed corrupted entries directly into runtime_settings (plus an existing request row to ensure preservation)
    seed_storage = TelemetryStorage(db_path)
    seed_storage.record_request(
        {
            "request_id": "req-preserved-1",
            "timestamp": utc_now_iso(),
            "model": "nvidia/nemotron-3.5-lightning-30b-a3b",
            "role": "primary",
            "duration_ms": 120.0,
            "status": "success",
            "http_status": 200,
            "trace_id": "a" * 32,
            "routing_state": "PRIMARY_ACTIVE",
        }
    )
    with seed_storage._lock:
        seed_storage._conn.execute(
            "INSERT INTO runtime_settings (key, value_json, updated_at) VALUES (?, ?, ?)",
            (RUNTIME_CONFIG_KEY, "{not-valid-json", utc_now_iso()),
        )
        seed_storage._conn.execute(
            "INSERT INTO runtime_settings (key, value_json, updated_at) VALUES (?, ?, ?)",
            (
                MODEL_PRICING_KEY,
                json.dumps({"models": {"m": {"input_price_per_1m_usd": -99}}}),
                utc_now_iso(),
            ),
        )
        seed_storage._conn.commit()
    seed_storage.close()

    cfg = _make_base_config(db_path, pricing_path)
    log_exporter = InMemoryLogRecordExporter()
    telemetry = TelemetryManager(cfg, log_exporter=log_exporter)
    storage = TelemetryStorage(db_path)
    app = create_app(
        cfg,
        inference_client=_make_mock_client(),
        storage=storage,
        telemetry=telemetry,
        cost_tracker=CostTracker(pricing_path),
    )
    http = app.test_client()
    try:
        # Startup succeeds using env defaults & Pricing unavailable
        s = http.get("/api/settings").get_json()
        assert s["primary_model"]["effective_model_id"] == "nvidia/nemotron-3.5-lightning-30b-a3b"
        assert s["router"]["cooldown_seconds"] == 60.0
        assert s["pricing"]["models"] == {}

        # Pre-existing request history survived intact
        assert http.get("/api/requests").get_json()["total"] == 1

        # Sanitized fallback warnings were logged
        telemetry.force_flush()
        logs = [str(rec.log_record.body) for rec in log_exporter.get_finished_logs()]
        assert sum("settings_restore_fallback" in body for body in logs) == 2
        assert all("nvapi-stage3b-secret" not in body for body in logs)
    finally:
        telemetry.shutdown()
        storage.close()
