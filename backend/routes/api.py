"""Flask HTTP API routes for Aarogya LLM."""

from __future__ import annotations

import logging
import sqlite3
import threading
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from flask import Blueprint, Response, current_app, g, jsonify, request
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import ValidationError

from backend.config.persistence import apply_and_persist_settings
from backend.models.schemas import (
    ChatRequest,
    ErrorSimulationRequest,
    SettingsUpdateRequest,
    SlowdownSimulationRequest,
)
from backend.models.storage import utc_now_iso
from backend.security.auth import verify_admin_token
from backend.security.errors import json_error_response
from backend.security.rate_limiter import RateLimitRule
from backend.services.nvidia_client import InferenceError

api_bp = Blueprint("api", __name__)


@api_bp.before_request
def _enforce_endpoint_rate_limit() -> tuple[Response, int] | None:
    """Apply bounded per-IP rate limiting to chat and administrative endpoints."""
    if request.method == "OPTIONS":
        return None

    cfg = current_app.config.get("AAROGYA_CONFIG")
    rate_limiter = current_app.config.get("RATE_LIMITER")
    if cfg is None or rate_limiter is None:
        return None

    rule: RateLimitRule | None = None
    if request.path == "/api/chat" and request.method == "POST":
        rule = RateLimitRule(
            scope="chat",
            limit=cfg.chat_rate_limit_requests,
            window_seconds=cfg.chat_rate_limit_window_seconds,
        )
    elif (
        request.path == "/api/admin"
        or request.path.startswith("/api/admin/")
        or (request.path == "/api/settings" and request.method == "PUT")
    ):
        rule = RateLimitRule(
            scope="admin",
            limit=cfg.admin_rate_limit_requests,
            window_seconds=cfg.admin_rate_limit_window_seconds,
        )

    if rule is None:
        return None

    decision = rate_limiter.check(
        rule=rule,
        remote_addr=request.remote_addr,
        x_forwarded_for=request.headers.get("X-Forwarded-For"),
        x_real_ip=request.headers.get("X-Real-IP"),
    )
    if decision is None:
        return None

    headers = decision.to_headers()
    g._rate_limit_headers = headers
    if not decision.allowed:
        telemetry = current_app.config.get("TELEMETRY")
        if telemetry is not None and hasattr(telemetry, "log_event"):
            telemetry.log_event(
                level="WARNING",
                event_type="rate_limit_exceeded",
                status="rate_limited",
                message=f"Rate limit exceeded for scope={rule.scope}",
                extra={"scope": rule.scope, "path": request.path, "retry_after_seconds": decision.retry_after_seconds},
            )
        resp, status = json_error_response(
            "rate_limit_exceeded",
            f"Rate limit exceeded for {rule.scope} endpoint. Retry after {decision.retry_after_seconds} seconds.",
            429,
        )
        for header_name, header_value in headers.items():
            resp.headers[header_name] = header_value
        return resp, status
    return None


def _parse_time_range(time_range: str | None) -> str | None:
    if not time_range or time_range == "all":
        return None
    mapping = {
        "15m": timedelta(minutes=15),
        "1h": timedelta(hours=1),
        "6h": timedelta(hours=6),
        "24h": timedelta(hours=24),
        "7d": timedelta(days=7),
    }
    delta = mapping.get(time_range)
    if delta is None:
        return None
    return (datetime.now(timezone.utc) - delta).isoformat()


def _verify_admin_token_header() -> tuple[bool, tuple[Response, int] | None]:
    cfg = current_app.config["AAROGYA_CONFIG"]
    token = request.headers.get("X-Admin-Token")
    if not verify_admin_token(token, cfg.admin_token):
        return False, json_error_response(
            "unauthorized",
            "Valid X-Admin-Token header is required.",
            401,
        )
    return True, None


def _verify_admin_access() -> tuple[bool, tuple[Response, int] | None]:
    cfg = current_app.config["AAROGYA_CONFIG"]
    if not cfg.fault_injection_allowed:
        return False, json_error_response(
            "fault_injection_disabled",
            "Administrative fault-injection endpoints are disabled in production.",
            403,
        )
    return _verify_admin_token_header()


@api_bp.get("/api/health")
def health() -> tuple[Response, int]:
    """Liveness and component readiness summary."""
    cfg = current_app.config["AAROGYA_CONFIG"]
    router = current_app.config["MODEL_ROUTER"]
    routing_status = router.get_status()
    return (
        jsonify(
            {
                "status": "ok",
                "service": cfg.otel_service_name,
                "app_env": cfg.app_env,
                "timestamp": utc_now_iso(),
                "nvidia_api_key_configured": bool(cfg.nvidia_api_key.strip()),
                "routing_state": routing_status["state"],
                "active_model": routing_status["active_model"],
                "primary_healthy": routing_status["primary"]["healthy"],
                "backup_healthy": routing_status["backup"]["healthy"],
            }
        ),
        200,
    )


@api_bp.post("/api/chat")
def chat() -> tuple[Response, int]:
    """Execute a real NVIDIA inference request through the self-healing ModelRouter."""
    raw = request.get_json(silent=True)
    if not isinstance(raw, dict):
        return (
            jsonify({"error": "invalid_json", "message": "Request body must be a JSON object."}),
            400,
        )

    try:
        payload = ChatRequest(**raw)
        messages = payload.resolve_messages()
    except (ValidationError, ValueError) as exc:
        return (
            jsonify({"error": "validation_error", "message": str(exc)}),
            400,
        )

    request_id = str(uuid.uuid4())
    router = current_app.config["MODEL_ROUTER"]
    storage = current_app.config["STORAGE"]
    cost_tracker = current_app.config["COST_TRACKER"]
    telemetry = current_app.config["TELEMETRY"]
    cfg = current_app.config["AAROGYA_CONFIG"]

    with telemetry.start_request_span(request_id=request_id) as span_ctx:
        trace_id = span_ctx.trace_id
        telemetry.log_event(
            level="INFO",
            event_type="incoming_request",
            request_id=request_id,
            trace_id=trace_id,
            status="received",
            message="Incoming /api/chat request",
        )
        try:
            outcome = router.route_and_infer(
                messages=messages,
                request_id=request_id,
                trace_id=trace_id,
                temperature=payload.temperature,
                top_p=payload.top_p,
                max_tokens=payload.max_tokens,
                stream=payload.stream,
            )
            result = outcome["result"]
            routing_state = outcome["routing_state"]

            with telemetry.start_child_span("token_accounting", request_id=request_id):
                input_tokens = result.input_tokens
                output_tokens = result.output_tokens
                total_tokens = result.total_tokens

            with telemetry.start_child_span("cost_calculation", request_id=request_id):
                cost = cost_tracker.calculate_cost(result.model_id, input_tokens, output_tokens)

            with telemetry.start_child_span("response_completion", request_id=request_id):
                storage.record_request(
                    {
                        "request_id": request_id,
                        "timestamp": utc_now_iso(),
                        "model": result.model_id,
                        "role": result.role,
                        "duration_ms": result.latency_ms,
                        "ttft_ms": result.ttft_ms,
                        "status": "success",
                        "http_status": 200,
                        "error_type": None,
                        "input_tokens": input_tokens,
                        "output_tokens": output_tokens,
                        "total_tokens": total_tokens,
                        "tokens_estimated": result.tokens_estimated,
                        "estimated_cost_usd": cost.estimated_cost_usd,
                        "cost_display": cost.display_cost,
                        "trace_id": trace_id,
                        "routing_state": routing_state,
                        "simulated": result.simulated,
                    }
                )
                telemetry.record_success(
                    model=result.model_id,
                    role=result.role,
                    duration_seconds=result.latency_ms / 1000.0,
                    input_tokens=input_tokens,
                    output_tokens=output_tokens,
                    estimated_cost_usd=cost.estimated_cost_usd,
                    is_fallback=(result.role == "backup"),
                    tokens_estimated=result.tokens_estimated,
                    simulated=result.simulated,
                )
                telemetry.log_event(
                    level="INFO",
                    event_type="inference_completion",
                    request_id=request_id,
                    trace_id=trace_id,
                    model=result.model_id,
                    status="success",
                    duration_ms=result.latency_ms,
                    simulated=result.simulated,
                    extra={
                        "input_tokens": input_tokens,
                        "output_tokens": output_tokens,
                        "tokens_estimated": result.tokens_estimated,
                        "cost_display": cost.display_cost,
                    },
                )

            return (
                jsonify(
                    {
                        "request_id": request_id,
                        "trace_id": trace_id,
                        "tempo_trace_url": (
                            f"{cfg.grafana_url}/explore?left="
                            f"%5B%22now-1h%22,%22now%22,%22Tempo%22,"
                            f"%7B%22query%22:%22{trace_id}%22%7D%5D"
                        ),
                        "model": result.model_id,
                        "base_model_id": result.base_model_id,
                        "role": result.role,
                        "routing_state": routing_state,
                        "reply": result.content,
                        "reasoning_present": bool(result.reasoning_content),
                        "finish_reason": result.finish_reason,
                        "latency_ms": result.latency_ms,
                        "ttft_ms": result.ttft_ms,
                        "usage": {
                            "input_tokens": input_tokens,
                            "output_tokens": output_tokens,
                            "total_tokens": total_tokens,
                            "tokens_estimated": result.tokens_estimated,
                        },
                        "cost": {
                            "pricing_available": cost.pricing_available,
                            "estimated_cost_usd": cost.estimated_cost_usd,
                            "display": cost.display_cost,
                            "currency": cost.currency,
                            "source": cost.source,
                            "last_verified": cost.last_verified,
                        },
                        "simulated": result.simulated,
                    }
                ),
                200,
            )

        except InferenceError as exc:
            routing_status = router.get_status()
            duration_ms = getattr(exc, "latency_ms", 0.0)
            storage.record_request(
                {
                    "request_id": request_id,
                    "timestamp": utc_now_iso(),
                    "model": exc.model_id,
                    "role": "backup" if exc.model_id == cfg.backup_model.effective_model_id else "primary",
                    "duration_ms": duration_ms,
                    "status": "error",
                    "http_status": exc.http_status,
                    "error_type": exc.error_type,
                    "input_tokens": 0,
                    "output_tokens": 0,
                    "total_tokens": 0,
                    "tokens_estimated": False,
                    "estimated_cost_usd": None,
                    "cost_display": "Pricing unavailable",
                    "trace_id": trace_id,
                    "routing_state": routing_status["state"],
                    "simulated": exc.simulated,
                }
            )
            storage.record_incident(
                severity="error" if exc.http_status >= 500 else "warning",
                event_type="model_api_error" if not exc.simulated else "simulated_fault",
                model=exc.model_id,
                request_id=request_id,
                trace_id=trace_id,
                message=exc.message,
                simulated=exc.simulated,
                metadata={"error_type": exc.error_type, "http_status": exc.http_status},
            )
            telemetry.record_failure(
                model=exc.model_id,
                error_type=exc.error_type,
                duration_seconds=duration_ms / 1000.0,
                role="backup" if exc.model_id == cfg.backup_model.effective_model_id else "primary",
                simulated=exc.simulated,
            )
            telemetry.log_event(
                level="ERROR",
                event_type="inference_failure",
                request_id=request_id,
                trace_id=trace_id,
                model=exc.model_id,
                status="error",
                duration_ms=duration_ms,
                simulated=exc.simulated,
                message=exc.message,
                extra={"error_type": exc.error_type, "http_status": exc.http_status},
            )
            return (
                jsonify(
                    {
                        "request_id": request_id,
                        "trace_id": trace_id,
                        "error": exc.error_type,
                        "message": exc.message,
                        "model": exc.model_id,
                        "routing_state": routing_status["state"],
                        "simulated": exc.simulated,
                    }
                ),
                exc.http_status,
            )


@api_bp.get("/api/models")
def get_models() -> tuple[Response, int]:
    """Return configured primary & backup models plus live per-model metrics."""
    cfg = current_app.config["AAROGYA_CONFIG"]
    router = current_app.config["MODEL_ROUTER"]
    storage = current_app.config["STORAGE"]
    cost_tracker = current_app.config["COST_TRACKER"]

    routing = router.get_status()
    summary = storage.get_summary_metrics()
    pricing = cost_tracker.get_all_pricing()["models"]

    def _model_entry(model_cfg: Any, health_info: dict[str, Any]) -> dict[str, Any]:
        eff_id = model_cfg.effective_model_id
        stats = summary["models"].get(eff_id, {})
        return {
            **model_cfg.to_public_dict(),
            "is_active": routing["active_model"] == eff_id,
            "health": health_info,
            "metrics": {
                "requests": stats.get("requests", 0),
                "successes": stats.get("successes", 0),
                "failures": stats.get("failures", 0),
                "error_rate": stats.get("error_rate", 0.0),
                "avg_latency_ms": stats.get("avg_latency_ms", 0.0),
                "p95_latency_ms": stats.get("p95_latency_ms", 0.0),
                "input_tokens": stats.get("input_tokens", 0),
                "output_tokens": stats.get("output_tokens", 0),
                "estimated_cost_usd": stats.get("estimated_cost_usd"),
            },
            "pricing": pricing.get(eff_id) or pricing.get(model_cfg.base_model_id),
        }

    return (
        jsonify(
            {
                "active_model": routing["active_model"],
                "routing_state": routing["state"],
                "primary": _model_entry(cfg.primary_model, routing["primary"]),
                "backup": _model_entry(cfg.backup_model, routing["backup"]),
            }
        ),
        200,
    )


@api_bp.get("/api/metrics")
def get_metrics_json() -> tuple[Response, int]:
    """Return real measured aggregate metrics and recent timeseries."""
    storage = current_app.config["STORAGE"]
    router = current_app.config["MODEL_ROUTER"]
    summary = storage.get_summary_metrics()
    timeseries = storage.get_timeseries(limit=100)
    return (
        jsonify(
            {
                "summary": summary,
                "routing": router.get_status(),
                "timeseries": timeseries,
            }
        ),
        200,
    )


@api_bp.get("/metrics")
def prometheus_metrics() -> Response:
    """Prometheus scrape endpoint exposing OpenTelemetry/Prometheus metrics."""
    telemetry = current_app.config["TELEMETRY"]
    return Response(generate_latest(telemetry.registry), mimetype=CONTENT_TYPE_LATEST)


@api_bp.get("/api/observability")
def get_observability() -> tuple[Response, int]:
    """Return observability pipeline links, fault status, and live telemetry summary."""
    cfg = current_app.config["AAROGYA_CONFIG"]
    fault_injector = current_app.config["FAULT_INJECTOR"]
    router = current_app.config["MODEL_ROUTER"]
    storage = current_app.config["STORAGE"]
    return (
        jsonify(
            {
                "otel_enabled": cfg.otel_enabled,
                "service_name": cfg.otel_service_name,
                "grafana_url": cfg.grafana_url,
                "tempo_explore_url": f"{cfg.grafana_url}/explore",
                "fault_injection": fault_injector.status(),
                "routing": router.get_status(),
                "summary": storage.get_summary_metrics(),
            }
        ),
        200,
    )


@api_bp.get("/api/requests")
def list_requests() -> tuple[Response, int]:
    """Paginated request history with model, status, and time_range filters."""
    storage = current_app.config["STORAGE"]
    cfg = current_app.config["AAROGYA_CONFIG"]

    try:
        page = max(1, int(request.args.get("page", "1")))
        page_size = min(100, max(1, int(request.args.get("page_size", "20"))))
    except ValueError:
        return jsonify({"error": "invalid_pagination", "message": "page and page_size must be integers."}), 400

    model = request.args.get("model") or None
    status = request.args.get("status") or None
    since_iso = _parse_time_range(request.args.get("time_range"))
    data = storage.list_requests(
        page=page,
        page_size=page_size,
        model=model,
        status=status,
        since_iso=since_iso,
    )
    for item in data["items"]:
        tid = item["trace_id"]
        item["tempo_trace_url"] = (
            f"{cfg.grafana_url}/explore?left="
            f"%5B%22now-1h%22,%22now%22,%22Tempo%22,"
            f"%7B%22query%22:%22{tid}%22%7D%5D"
        )
    return jsonify(data), 200


@api_bp.get("/api/requests/<request_id>")
def get_request_detail(request_id: str) -> tuple[Response, int]:
    """Retrieve a single request record by ID."""
    storage = current_app.config["STORAGE"]
    cfg = current_app.config["AAROGYA_CONFIG"]
    record = storage.get_request(request_id)
    if record is None:
        return jsonify({"error": "not_found", "message": f"Request '{request_id}' not found."}), 404
    tid = record["trace_id"]
    record["tempo_trace_url"] = (
        f"{cfg.grafana_url}/explore?left="
        f"%5B%22now-1h%22,%22now%22,%22Tempo%22,"
        f"%7B%22query%22:%22{tid}%22%7D%5D"
    )
    return jsonify(record), 200


@api_bp.get("/api/incidents")
def list_incidents() -> tuple[Response, int]:
    """List application errors, API errors, timeouts, model switches, and recovery events."""
    storage = current_app.config["STORAGE"]
    try:
        limit = min(500, max(1, int(request.args.get("limit", "100"))))
    except ValueError:
        return jsonify({"error": "invalid_limit", "message": "limit must be an integer."}), 400
    event_type = request.args.get("event_type") or None
    severity = request.args.get("severity") or None
    items = storage.list_incidents(limit=limit, event_type=event_type, severity=severity)
    return jsonify({"items": items, "total": len(items)}), 200


@api_bp.get("/api/routing/status")
def routing_status() -> tuple[Response, int]:
    """Return live ModelRouter state, health metrics, cooldown, and recovery status."""
    router = current_app.config["MODEL_ROUTER"]
    return jsonify(router.get_status()), 200


@api_bp.get("/api/routing/history")
def routing_history() -> tuple[Response, int]:
    """Return chronological model-switch and recovery events."""
    storage = current_app.config["STORAGE"]
    try:
        limit = min(200, max(1, int(request.args.get("limit", "50"))))
    except ValueError:
        return jsonify({"error": "invalid_limit", "message": "limit must be an integer."}), 400
    items = storage.list_routing_history(limit=limit)
    return jsonify({"items": items, "total": len(items)}), 200


@api_bp.get("/api/settings")
def get_settings() -> tuple[Response, int]:
    """Return non-secret runtime settings and pricing configuration."""
    cfg = current_app.config["AAROGYA_CONFIG"]
    cost_tracker = current_app.config["COST_TRACKER"]
    return (
        jsonify(
            {
                **cfg.to_public_settings(),
                "pricing": cost_tracker.get_all_pricing(),
            }
        ),
        200,
    )


@api_bp.put("/api/settings")
def update_settings() -> tuple[Response, int]:
    """Validate and apply non-secret runtime settings changes (admin-token protected)."""
    ok, err = _verify_admin_token_header()
    if not ok and err is not None:
        return err

    raw = request.get_json(silent=True)
    if not isinstance(raw, dict):
        return jsonify({"error": "invalid_json", "message": "Request body must be a JSON object."}), 400

    try:
        payload = SettingsUpdateRequest(**raw)
    except ValidationError as exc:
        return jsonify({"error": "validation_error", "message": str(exc)}), 400

    cfg = current_app.config["AAROGYA_CONFIG"]
    router = current_app.config["MODEL_ROUTER"]
    cost_tracker = current_app.config["COST_TRACKER"]
    storage = current_app.config["STORAGE"]
    telemetry = current_app.config.get("TELEMETRY")
    settings_lock = current_app.config.get("SETTINGS_LOCK")
    if settings_lock is None:
        settings_lock = threading.RLock()
        current_app.config["SETTINGS_LOCK"] = settings_lock

    try:
        response_payload = apply_and_persist_settings(
            payload=payload,
            cfg=cfg,
            router=router,
            cost_tracker=cost_tracker,
            storage=storage,
            lock=settings_lock,
        )
    except (ValidationError, ValueError) as exc:
        return json_error_response("validation_error", str(exc), 400)
    except sqlite3.Error as exc:
        logging.getLogger("aarogya.routes.api").error(
            "SQLite error while persisting runtime settings (%s)", type(exc).__name__
        )
        if telemetry is not None and hasattr(telemetry, "log_event"):
            telemetry.log_event(
                level="ERROR",
                event_type="settings_persistence_error",
                status="error",
                message=f"Failed to persist runtime configuration ({type(exc).__name__}).",
            )
        return json_error_response(
            "persistence_error",
            "Failed to persist runtime settings safely.",
            500,
        )

    try:
        storage.record_incident(
            severity="info",
            event_type="settings_updated",
            message="Runtime non-secret model/router/pricing configuration updated.",
        )
    except sqlite3.Error:
        logging.getLogger("aarogya.routes.api").warning(
            "Settings persisted, but recording settings_updated incident failed."
        )
    return jsonify(response_payload), 200


@api_bp.post("/api/admin/simulate-slowdown")
def admin_simulate_slowdown() -> tuple[Response, int]:
    """Dev-only endpoint to inject artificial latency."""
    ok, err = _verify_admin_access()
    if not ok and err is not None:
        return err

    raw = request.get_json(silent=True) or {}
    try:
        payload = SlowdownSimulationRequest(**raw)
    except ValidationError as exc:
        return jsonify({"error": "validation_error", "message": str(exc)}), 400

    fault_injector = current_app.config["FAULT_INJECTOR"]
    storage = current_app.config["STORAGE"]
    status = fault_injector.set_slowdown(
        delay_seconds=payload.delay_seconds,
        target=payload.target,
        duration_requests=payload.duration_requests,
    )
    storage.record_incident(
        severity="warning",
        event_type="simulated_fault_configured",
        model=payload.target,
        simulated=True,
        message=(
            f"[SIMULATED] Slowdown configured on {payload.target}: "
            f"+{payload.delay_seconds}s delay."
        ),
        metadata=status,
    )
    return jsonify({"message": "Slowdown simulation enabled", "fault_injection": status}), 200


@api_bp.post("/api/admin/simulate-errors")
def admin_simulate_errors() -> tuple[Response, int]:
    """Dev-only endpoint to inject artificial provider errors."""
    ok, err = _verify_admin_access()
    if not ok and err is not None:
        return err

    raw = request.get_json(silent=True) or {}
    try:
        payload = ErrorSimulationRequest(**raw)
    except ValidationError as exc:
        return jsonify({"error": "validation_error", "message": str(exc)}), 400

    fault_injector = current_app.config["FAULT_INJECTOR"]
    storage = current_app.config["STORAGE"]
    status = fault_injector.set_errors(
        error_rate=payload.error_rate,
        http_status=payload.http_status,
        target=payload.target,
        duration_requests=payload.duration_requests,
    )
    storage.record_incident(
        severity="warning",
        event_type="simulated_fault_configured",
        model=payload.target,
        simulated=True,
        message=(
            f"[SIMULATED] Error injection configured on {payload.target}: "
            f"rate={payload.error_rate:.0%}, status={payload.http_status}."
        ),
        metadata=status,
    )
    return jsonify({"message": "Error simulation enabled", "fault_injection": status}), 200


@api_bp.post("/api/admin/reset")
def admin_reset() -> tuple[Response, int]:
    """Dev-only endpoint to clear fault injections and optionally reset router state."""
    ok, err = _verify_admin_access()
    if not ok and err is not None:
        return err

    fault_injector = current_app.config["FAULT_INJECTOR"]
    router = current_app.config["MODEL_ROUTER"]
    storage = current_app.config["STORAGE"]

    raw = request.get_json(silent=True) or {}
    reset_router = bool(raw.get("reset_router", False))
    fault_status = fault_injector.reset()
    if reset_router:
        router.reset()

    storage.record_incident(
        severity="info",
        event_type="simulated_fault_reset",
        simulated=True,
        message="[SIMULATED] Fault injection cleared" + (" and router reset to PRIMARY_ACTIVE." if reset_router else "."),
    )
    return (
        jsonify(
            {
                "message": "Fault injection reset",
                "fault_injection": fault_status,
                "routing": router.get_status(),
            }
        ),
        200,
    )
