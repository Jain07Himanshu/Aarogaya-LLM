"""Flask application factory for Aarogya LLM Doctor API."""
# Reference: PRE/POST Track 4 comparison vs grafanamumbai/llm-observability-starter -> docs/PRE_POST_COMPARISON.md

from __future__ import annotations

import threading
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Iterator

from flask import Flask, g
from flask_cors import CORS
from prometheus_client import CollectorRegistry

from backend.config.persistence import restore_persisted_settings
from backend.config.settings import AppConfig, load_config
from backend.models.storage import TelemetryStorage, utc_now_iso
from backend.observability.cost_tracker import CostTracker
from backend.routes.api import api_bp
from backend.security.errors import register_error_handlers
from backend.security.rate_limiter import (
    EndpointRateLimiter,
    RateLimitStore,
    create_rate_limit_store,
)
from backend.services.fault_injector import FaultInjector
from backend.services.nvidia_client import NVIDIAInferenceClient


@dataclass
class _FallbackSpanContext:
    trace_id: str


class _DefaultTelemetry:
    """Lightweight telemetry adapter used until Phase 5 OpenTelemetry modules are wired."""

    def __init__(self) -> None:
        self.registry = CollectorRegistry(auto_describe=True)

    @contextmanager
    def start_request_span(self, request_id: str) -> Iterator[_FallbackSpanContext]:
        yield _FallbackSpanContext(trace_id=uuid.uuid4().hex)

    @contextmanager
    def start_child_span(self, name: str, **attrs: Any) -> Iterator[None]:
        yield None

    def record_success(self, **kwargs: Any) -> None:
        return None

    def record_failure(self, **kwargs: Any) -> None:
        return None

    def record_model_switch(self, **kwargs: Any) -> None:
        return None

    def update_model_health(self, **kwargs: Any) -> None:
        return None

    def log_event(self, **kwargs: Any) -> None:
        return None


class _DefaultRouter:
    """Basic primary-model router used in Phase 3 before Phase 4 HealthMonitor is wired."""

    def __init__(self, cfg: AppConfig, client: NVIDIAInferenceClient) -> None:
        self._cfg = cfg
        self._client = client

    def route_and_infer(
        self,
        *,
        messages: list[dict[str, Any]],
        request_id: str,
        trace_id: str,
        temperature: float | None = None,
        top_p: float | None = None,
        max_tokens: int | None = None,
        stream: bool = False,
    ) -> dict[str, Any]:
        result = self._client.chat_completion(
            self._cfg.primary_model,
            messages,
            temperature=temperature,
            top_p=top_p,
            max_tokens=max_tokens,
            stream=stream,
        )
        return {"result": result, "routing_state": "PRIMARY_ACTIVE"}

    def get_status(self) -> dict[str, Any]:
        return {
            "state": "PRIMARY_ACTIVE",
            "active_model": self._cfg.primary_model.effective_model_id,
            "active_role": "primary",
            "reason": "Primary model active",
            "last_switch_at": None,
            "cooldown_remaining_seconds": 0.0,
            "recovery_successes": 0,
            "recovery_target": self._cfg.router.recovery_success_count,
            "primary": {
                "model": self._cfg.primary_model.effective_model_id,
                "healthy": True,
                "avg_latency_ms": 0.0,
                "p95_latency_ms": 0.0,
                "error_rate": 0.0,
                "sample_count": 0,
            },
            "backup": {
                "model": self._cfg.backup_model.effective_model_id,
                "healthy": True,
                "avg_latency_ms": 0.0,
                "p95_latency_ms": 0.0,
                "error_rate": 0.0,
                "sample_count": 0,
            },
            "updated_at": utc_now_iso(),
        }

    def update_config(self, router_cfg: Any) -> None:
        self._cfg.router = router_cfg

    def reset(self) -> None:
        return None


def create_app(
    config: AppConfig | None = None,
    *,
    inference_client: NVIDIAInferenceClient | None = None,
    storage: TelemetryStorage | None = None,
    model_router: Any | None = None,
    telemetry: Any | None = None,
    cost_tracker: CostTracker | None = None,
    fault_injector: FaultInjector | None = None,
    rate_limiter: EndpointRateLimiter | None = None,
    rate_limit_store: RateLimitStore | None = None,
    enable_background_probes: bool = False,
) -> Flask:
    """Create and configure the Flask application instance."""
    cfg = config or load_config()
    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = cfg.max_content_length_bytes

    CORS(app, resources={r"/api/*": {"origins": cfg.cors_origins}})

    resolved_fault_injector = fault_injector or FaultInjector(enabled=cfg.fault_injection_allowed)
    resolved_client = inference_client or NVIDIAInferenceClient(
        api_key=cfg.nvidia_api_key,
        fault_injector=resolved_fault_injector,
        allowed_base_urls=(cfg.nvidia_base_url,),
    )
    resolved_client.set_fault_injector(resolved_fault_injector)
    resolved_storage = storage or TelemetryStorage(cfg.sqlite_db_path)
    resolved_cost_tracker = cost_tracker or CostTracker(cfg.pricing_config_path)

    if telemetry is None:
        try:
            from backend.observability.telemetry import TelemetryManager  # noqa: PLC0415

            resolved_telemetry = TelemetryManager(cfg)
        except ImportError:
            resolved_telemetry = _DefaultTelemetry()
    else:
        resolved_telemetry = telemetry

    restore_persisted_settings(
        cfg=cfg,
        storage=resolved_storage,
        cost_tracker=resolved_cost_tracker,
        telemetry=resolved_telemetry,
    )

    if model_router is None:
        try:
            from backend.router.model_router import ModelRouter  # noqa: PLC0415

            resolved_router = ModelRouter(
                config=cfg,
                inference_client=resolved_client,
                storage=resolved_storage,
                telemetry=resolved_telemetry,
                enable_background_probes=enable_background_probes,
            )
        except ImportError:
            resolved_router = _DefaultRouter(cfg, resolved_client)
    else:
        resolved_router = model_router

    app.config["AAROGYA_CONFIG"] = cfg
    app.config["INFERENCE_CLIENT"] = resolved_client
    app.config["STORAGE"] = resolved_storage
    app.config["COST_TRACKER"] = resolved_cost_tracker
    app.config["TELEMETRY"] = resolved_telemetry
    app.config["FAULT_INJECTOR"] = resolved_fault_injector
    app.config["MODEL_ROUTER"] = resolved_router
    app.config["SETTINGS_LOCK"] = threading.RLock()
    resolved_rl_store = (
        rate_limit_store
        if rate_limit_store is not None
        else create_rate_limit_store(
            cfg.rate_limit_storage,
            max_entries=cfg.rate_limit_max_keys,
        )
    )
    app.config["RATE_LIMITER"] = (
        rate_limiter
        if rate_limiter is not None
        else EndpointRateLimiter(
            enabled=cfg.rate_limit_enabled,
            store=resolved_rl_store,
            trusted_proxies=cfg.trusted_proxies,
        )
    )

    app.register_blueprint(api_bp)
    register_error_handlers(app)

    @app.after_request
    def _security_headers(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Cache-Control"] = "no-store"
        rate_headers = getattr(g, "_rate_limit_headers", None)
        if isinstance(rate_headers, dict):
            for header_name, header_value in rate_headers.items():
                response.headers.setdefault(header_name, header_value)
        return response

    return app


if __name__ == "__main__":
    application = create_app(enable_background_probes=True)
    cfg = application.config["AAROGYA_CONFIG"]
    application.run(host=cfg.flask_host, port=cfg.flask_port, threaded=True)
