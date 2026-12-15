"""Development-only controlled fault injection wrapper (never modifies external provider settings)."""

from __future__ import annotations

import random
import threading
from dataclasses import dataclass
from typing import Any


@dataclass
class FaultDecision:
    """Instruction applied to a single inference invocation."""

    simulated: bool = False
    delay_seconds: float = 0.0
    should_fail: bool = False
    error_type: str = "provider_error"
    http_status: int = 503
    error_message: str = ""
    retryable: bool = True


class FaultInjector:
    """Thread-safe controller for simulated slowdowns and error bursts."""

    def __init__(self, enabled: bool = True) -> None:
        self._enabled = enabled
        self._lock = threading.RLock()
        self._slowdown_delay_seconds: float = 0.0
        self._slowdown_target: str = "primary"
        self._slowdown_remaining: int | None = None

        self._error_rate: float = 0.0
        self._error_status: int = 503
        self._error_target: str = "primary"
        self._error_remaining: int | None = None

    @property
    def enabled(self) -> bool:
        return self._enabled

    def set_slowdown(
        self,
        *,
        delay_seconds: float,
        target: str = "primary",
        duration_requests: int | None = None,
    ) -> dict[str, Any]:
        if not self._enabled:
            raise PermissionError("Fault injection is disabled in this environment.")
        with self._lock:
            self._slowdown_delay_seconds = delay_seconds
            self._slowdown_target = target
            self._slowdown_remaining = duration_requests
            return self.status()

    def set_errors(
        self,
        *,
        error_rate: float,
        http_status: int = 503,
        target: str = "primary",
        duration_requests: int | None = None,
    ) -> dict[str, Any]:
        if not self._enabled:
            raise PermissionError("Fault injection is disabled in this environment.")
        with self._lock:
            self._error_rate = error_rate
            self._error_status = http_status
            self._error_target = target
            self._error_remaining = duration_requests
            return self.status()

    def reset(self) -> dict[str, Any]:
        with self._lock:
            self._slowdown_delay_seconds = 0.0
            self._slowdown_remaining = None
            self._error_rate = 0.0
            self._error_remaining = None
            return self.status()

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "enabled": self._enabled,
                "slowdown_active": self._slowdown_delay_seconds > 0,
                "slowdown_delay_seconds": self._slowdown_delay_seconds,
                "slowdown_target": self._slowdown_target,
                "slowdown_remaining": self._slowdown_remaining,
                "error_injection_active": self._error_rate > 0,
                "error_rate": self._error_rate,
                "error_http_status": self._error_status,
                "error_target": self._error_target,
                "error_remaining": self._error_remaining,
            }

    def evaluate(self, role: str, model_id: str, *, is_probe: bool = False) -> FaultDecision:
        if not self._enabled:
            return FaultDecision()

        with self._lock:
            decision = FaultDecision()

            if self._slowdown_delay_seconds > 0 and self._slowdown_target == role:
                decision.simulated = True
                decision.delay_seconds = self._slowdown_delay_seconds
                if not is_probe and self._slowdown_remaining is not None:
                    self._slowdown_remaining -= 1
                    if self._slowdown_remaining <= 0:
                        self._slowdown_delay_seconds = 0.0
                        self._slowdown_remaining = None

            if self._error_rate > 0 and self._error_target == role:
                if random.random() <= self._error_rate:
                    decision.simulated = True
                    decision.should_fail = True
                    decision.http_status = self._error_status
                    decision.error_type = (
                        "rate_limit"
                        if self._error_status == 429
                        else ("timeout" if self._error_status == 504 else "provider_error")
                    )
                    decision.error_message = (
                        f"[SIMULATED FAULT] Injected HTTP {self._error_status} failure on {model_id}."
                    )
                if not is_probe and self._error_remaining is not None:
                    self._error_remaining -= 1
                    if self._error_remaining <= 0:
                        self._error_rate = 0.0
                        self._error_remaining = None

            return decision
