"""Global structured JSON HTTP and unhandled exception handlers for Flask."""

from __future__ import annotations

import logging
from typing import Any

from flask import Flask, Response, current_app, jsonify, request
from werkzeug.exceptions import HTTPException

from backend.observability.logging_config import redact_text

_LOGGER = logging.getLogger("aarogya.security.errors")

_HTTP_ERROR_MAP: dict[int, tuple[str, str]] = {
    400: ("bad_request", "The request could not be processed due to invalid syntax or parameters."),
    401: ("unauthorized", "Authentication is required to access this resource."),
    403: ("forbidden", "You do not have permission to access this resource."),
    404: ("not_found", "The requested endpoint or resource was not found."),
    405: ("method_not_allowed", "The HTTP method is not supported for this endpoint."),
    413: ("payload_too_large", "Request payload exceeds configured MAX_CONTENT_LENGTH_BYTES."),
    429: ("rate_limit_exceeded", "Too many requests. Please retry after the rate-limit window resets."),
    500: ("internal_server_error", "An unexpected internal server error occurred."),
}


def json_error_response(
    error_code: str,
    message: str,
    status: int,
    *,
    extra: dict[str, Any] | None = None,
) -> tuple[Response, int]:
    """Build a consistent JSON error payload with safe status/code/message fields."""
    body: dict[str, Any] = {
        "error": error_code,
        "message": redact_text(message),
        "status": status,
    }
    if extra:
        body.update(extra)
    return jsonify(body), status


def _log_internal_exception(exc: Exception) -> None:
    """Log unhandled server exceptions securely without leaking secrets or sending details to clients."""
    exc_type = type(exc).__name__
    path = request.path if request else ""
    method = request.method if request else ""
    msg = f"Unhandled exception ({exc_type}) on {method} {path}"
    _LOGGER.error(msg)
    telemetry = current_app.config.get("TELEMETRY")
    if telemetry is not None and hasattr(telemetry, "log_event"):
        try:
            telemetry.log_event(
                level="ERROR",
                event_type="unhandled_exception",
                status="error",
                message=msg,
                extra={"method": method, "path": path, "exception_type": exc_type},
            )
        except Exception:
            _LOGGER.error("Failed to emit structured telemetry for unhandled exception (%s)", exc_type)


def register_error_handlers(app: Flask) -> None:
    """Register structured JSON error handlers for HTTP errors and unhandled exceptions."""

    def _handle_http_exception(exc: HTTPException) -> tuple[Response, int]:
        code = int(exc.code or 500)
        default_code, default_msg = _HTTP_ERROR_MAP.get(
            code,
            ("http_error", "Request could not be completed."),
        )
        # Use fixed safe messages for 5xx/401/403; allow safe Werkzeug description only for client 4xx if concise.
        safe_message = default_msg
        if code in _HTTP_ERROR_MAP:
            safe_message = _HTTP_ERROR_MAP[code][1]
        return json_error_response(default_code, safe_message, code)

    for status_code in (400, 401, 403, 404, 405, 413, 429, 500):
        app.register_error_handler(status_code, _handle_http_exception)

    app.register_error_handler(HTTPException, _handle_http_exception)

    @app.errorhandler(Exception)
    def _handle_unhandled_exception(exc: Exception) -> tuple[Response, int]:
        if isinstance(exc, HTTPException):
            return _handle_http_exception(exc)
        _log_internal_exception(exc)
        err_code, err_msg = _HTTP_ERROR_MAP[500]
        return json_error_response(err_code, err_msg, 500)
