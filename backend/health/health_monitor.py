"""Rolling-window per-model health monitoring for Aarogya LLM."""

from __future__ import annotations

import math
import threading
from collections import deque
from dataclasses import dataclass
from typing import Any

from backend.config.settings import RouterConfig


def nearest_rank_percentile(sorted_values: list[float], percentile: float = 95.0) -> float:
    """Compute nearest-rank percentile on an ascending-sorted sequence."""
    if not sorted_values:
        return 0.0
    n = len(sorted_values)
    idx = max(0, min(n - 1, math.ceil((percentile / 100.0) * n) - 1))
    return sorted_values[idx]


@dataclass
class HealthObservation:
    """Single observed outcome for a model invocation."""

    latency_seconds: float
    is_error: bool
    simulated: bool = False


class ModelHealthWindow:
    """Thread-safe rolling health tracker for one model slot (primary or backup)."""

    def __init__(self, role: str, model_id: str, config: RouterConfig) -> None:
        self.role = role
        self.model_id = model_id
        self._config = config
        self._lock = threading.RLock()
        self._samples: deque[HealthObservation] = deque(maxlen=config.rolling_window_size)
        self._healthy: bool = True
        self._consecutive_healthy: int = 0
        self._last_reason: str = "Healthy"

    def update_config(self, config: RouterConfig, model_id: str | None = None) -> bool:
        with self._lock:
            model_changed = bool(model_id and model_id != self.model_id)
            self._config = config
            if model_changed and model_id is not None:
                self.model_id = model_id
                self.reset()
                return True
            if self._samples.maxlen != config.rolling_window_size:
                self._samples = deque(self._samples, maxlen=config.rolling_window_size)
            return False

    def reset(self) -> None:
        with self._lock:
            self._samples.clear()
            self._healthy = True
            self._consecutive_healthy = 0
            self._last_reason = "Healthy (window reset)"

    def record(self, *, latency_seconds: float, is_error: bool, simulated: bool = False) -> dict[str, Any]:
        with self._lock:
            clean_latency = max(0.0, latency_seconds)
            obs = HealthObservation(
                latency_seconds=clean_latency,
                is_error=is_error,
                simulated=simulated,
            )
            self._samples.append(obs)
            is_healthy_obs = (not is_error) and (
                clean_latency <= self._config.latency_threshold_seconds
            )
            if is_healthy_obs:
                self._consecutive_healthy += 1
            else:
                self._consecutive_healthy = 0

            if (
                self.role == "backup"
                and not self._healthy
                and self._consecutive_healthy >= self._config.recovery_success_count
            ):
                recent_healthy = list(self._samples)[-self._consecutive_healthy :]
                self._samples.clear()
                self._samples.extend(recent_healthy)
                self._healthy = True
                self._last_reason = (
                    f"Backup recovered after {self._consecutive_healthy} "
                    f"consecutive healthy observations"
                )
                return self.snapshot()

            return self.evaluate()

    def evaluate(self) -> dict[str, Any]:
        """Evaluate rolling window health without triggering on one isolated outlier."""
        with self._lock:
            count = len(self._samples)
            if count == 0:
                self._healthy = True
                self._last_reason = "Healthy (no samples yet)"
                return self.snapshot()

            latencies = sorted(s.latency_seconds for s in self._samples)
            avg_s = sum(latencies) / count
            p95_s = nearest_rank_percentile(latencies, 95.0)

            error_count = sum(1 for s in self._samples if s.is_error)
            slow_count = sum(
                1 for s in self._samples if s.latency_seconds > self._config.latency_threshold_seconds
            )
            error_rate = error_count / count

            healthy = True
            reason = "Healthy"

            if count >= self._config.min_samples_for_eval:
                if error_count >= 2 and error_rate > self._config.error_rate_threshold:
                    healthy = False
                    reason = (
                        f"Rolling error rate {error_rate:.0%} exceeded "
                        f"threshold {self._config.error_rate_threshold:.0%} "
                        f"({error_count}/{count} failures)"
                    )
                elif slow_count >= 2 and (
                    avg_s > self._config.latency_threshold_seconds
                    or p95_s > self._config.latency_threshold_seconds
                ):
                    healthy = False
                    reason = (
                        f"Repeated high latency: avg={avg_s:.2f}s, p95={p95_s:.2f}s "
                        f"exceeded threshold {self._config.latency_threshold_seconds:.2f}s "
                        f"({slow_count}/{count} slow)"
                    )

            self._healthy = healthy
            self._last_reason = reason
            return self.snapshot()

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            count = len(self._samples)
            latencies = sorted(s.latency_seconds for s in self._samples)
            avg_ms = (sum(latencies) / count * 1000.0) if count else 0.0
            p95_ms = nearest_rank_percentile(latencies, 95.0) * 1000.0 if count else 0.0
            errors = sum(1 for s in self._samples if s.is_error)
            error_rate = (errors / count) if count else 0.0
            return {
                "model": self.model_id,
                "healthy": self._healthy,
                "reason": self._last_reason,
                "avg_latency_ms": round(avg_ms, 2),
                "p95_latency_ms": round(p95_ms, 2),
                "error_rate": round(error_rate, 4),
                "sample_count": count,
            }


class HealthMonitor:
    """Coordinates independent health tracking for primary and backup models."""

    def __init__(self, primary_model_id: str, backup_model_id: str, config: RouterConfig) -> None:
        self.primary = ModelHealthWindow("primary", primary_model_id, config)
        self.backup = ModelHealthWindow("backup", backup_model_id, config)

    def update_config(
        self, config: RouterConfig, primary_model_id: str, backup_model_id: str
    ) -> tuple[bool, bool]:
        p_changed = self.primary.update_config(config, primary_model_id)
        b_changed = self.backup.update_config(config, backup_model_id)
        return p_changed, b_changed

    def record_outcome(
        self, role: str, *, latency_seconds: float, is_error: bool, simulated: bool = False
    ) -> dict[str, Any]:
        window = self.primary if role == "primary" else self.backup
        return window.record(
            latency_seconds=latency_seconds,
            is_error=is_error,
            simulated=simulated,
        )

    def reset_all(self) -> None:
        self.primary.reset()
        self.backup.reset()
