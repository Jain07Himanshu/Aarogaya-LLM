"""Thread-safe self-healing ModelRouter with circuit breaker, cooldown, and recovery probes."""

from __future__ import annotations

import threading
import time
import uuid
from enum import StrEnum
from typing import Any, Callable

from backend.config.settings import AppConfig, ModelConfig, RouterConfig
from backend.health.health_monitor import HealthMonitor
from backend.models.storage import TelemetryStorage, utc_now_iso
from backend.services.nvidia_client import InferenceError, InferenceResult, NVIDIAInferenceClient


class RoutingState(StrEnum):
    """Supported ModelRouter lifecycle states."""

    PRIMARY_ACTIVE = "PRIMARY_ACTIVE"
    FALLBACK_ACTIVE = "FALLBACK_ACTIVE"
    RECOVERY_CHECK = "RECOVERY_CHECK"
    PRIMARY_RESTORED = "PRIMARY_RESTORED"


_SANITIZED_PROBE_MESSAGES = [
    {"role": "user", "content": "Health probe: respond with OK."}
]


class ModelRouter:
    """Routes inference requests and autonomously heals between primary and backup models."""

    def __init__(
        self,
        *,
        config: AppConfig,
        inference_client: NVIDIAInferenceClient,
        storage: TelemetryStorage,
        telemetry: Any,
        clock: Callable[[], float] = time.monotonic,
        sleeper: Callable[[float], None] = time.sleep,
        enable_background_probes: bool = False,
        probe_interval_seconds: float = 5.0,
    ) -> None:
        self._cfg = config
        self._client = inference_client
        self._storage = storage
        self._telemetry = telemetry
        self._clock = clock
        self._sleeper = sleeper

        self._lock = threading.RLock()
        self._state: RoutingState = RoutingState.PRIMARY_ACTIVE
        self._reason: str = "Primary model healthy"
        self._last_switch_at: str | None = None
        self._cooldown_until: float | None = None
        self._recovery_successes: int = 0
        self._last_probe_at: str | None = None
        self._backup_cooldown_until: float | None = None
        self._backup_recovery_successes: int = 0

        self._health = HealthMonitor(
            config.primary_model.effective_model_id,
            config.backup_model.effective_model_id,
            config.router,
        )
        self._telemetry.update_model_health(
            model=config.primary_model.effective_model_id,
            role="primary",
            healthy=True,
        )
        self._telemetry.update_model_health(
            model=config.backup_model.effective_model_id,
            role="backup",
            healthy=True,
        )

        self._stop_event = threading.Event()
        self._probe_thread: threading.Thread | None = None
        if enable_background_probes:
            self._probe_thread = threading.Thread(
                target=self._background_probe_loop,
                args=(probe_interval_seconds,),
                daemon=True,
                name="aarogya-recovery-probe",
            )
            self._probe_thread.start()

    def stop(self) -> None:
        """Stop background recovery probing thread if running."""
        self._stop_event.set()
        if self._probe_thread and self._probe_thread.is_alive():
            self._probe_thread.join(timeout=2.0)

    def _background_probe_loop(self, interval: float) -> None:
        while not self._stop_event.wait(timeout=interval):
            try:
                self.tick_recovery()
            except Exception:
                continue

    def update_config(self, router_cfg: RouterConfig) -> None:
        with self._lock:
            self._cfg.router = router_cfg
            self.sync_configuration()

    def sync_configuration(self, config: AppConfig | None = None) -> None:
        """Synchronize router and health windows after primary, backup, or router config updates."""
        with self._lock:
            if config is not None:
                self._cfg = config
            p_id = self._cfg.primary_model.effective_model_id
            b_id = self._cfg.backup_model.effective_model_id
            p_changed, b_changed = self._health.update_config(self._cfg.router, p_id, b_id)

            if p_changed:
                self._recovery_successes = 0
                self._cooldown_until = None
                self._telemetry.update_model_health(model=p_id, role="primary", healthy=True)
                if self._state in (RoutingState.FALLBACK_ACTIVE, RoutingState.RECOVERY_CHECK):
                    prev = self._state
                    self._state = RoutingState.PRIMARY_ACTIVE
                    self._reason = f"Primary model updated to {p_id}"
                    self._last_switch_at = utc_now_iso()
                    self._storage.record_routing_event(
                        from_state=prev.value,
                        to_state=RoutingState.PRIMARY_ACTIVE.value,
                        from_model=b_id,
                        to_model=p_id,
                        reason=self._reason,
                        simulated=False,
                    )

            if b_changed:
                self._backup_cooldown_until = None
                self._backup_recovery_successes = 0
                self._telemetry.update_model_health(model=b_id, role="backup", healthy=True)

    def reset(self) -> None:
        """Manually restore PRIMARY_ACTIVE state and clear rolling health windows."""
        with self._lock:
            prev = self._state
            self._state = RoutingState.PRIMARY_ACTIVE
            self._reason = "Manual reset to PRIMARY_ACTIVE"
            self._cooldown_until = None
            self._recovery_successes = 0
            self._backup_cooldown_until = None
            self._backup_recovery_successes = 0
            self._health.reset_all()
            self._telemetry.update_model_health(
                model=self._cfg.primary_model.effective_model_id,
                role="primary",
                healthy=True,
            )
            self._telemetry.update_model_health(
                model=self._cfg.backup_model.effective_model_id,
                role="backup",
                healthy=True,
            )
            if prev != RoutingState.PRIMARY_ACTIVE:
                self._last_switch_at = utc_now_iso()
                self._storage.record_routing_event(
                    from_state=prev.value,
                    to_state=RoutingState.PRIMARY_ACTIVE.value,
                    from_model=self._cfg.backup_model.effective_model_id,
                    to_model=self._cfg.primary_model.effective_model_id,
                    reason=self._reason,
                    simulated=True,
                )

    def _select_target_model(self) -> tuple[ModelConfig, RoutingState]:
        """Select model for a new request without switching mid-flight."""
        with self._lock:
            now = self._clock()
            if self._state == RoutingState.PRIMARY_RESTORED:
                self._state = RoutingState.PRIMARY_ACTIVE
                self._reason = "Primary traffic normalized after restoration"

            if (
                self._state == RoutingState.FALLBACK_ACTIVE
                and self._cooldown_until is not None
                and now >= self._cooldown_until
            ):
                self._transition_to_recovery_check()

            if self._state in (RoutingState.FALLBACK_ACTIVE, RoutingState.RECOVERY_CHECK):
                return self._cfg.backup_model, self._state

            return self._cfg.primary_model, self._state

    def _transition_to_fallback(self, *, reason: str, simulated: bool, request_id: str | None = None, trace_id: str | None = None) -> None:
        with self._lock:
            if self._state == RoutingState.FALLBACK_ACTIVE:
                return
            prev_state = self._state
            self._state = RoutingState.FALLBACK_ACTIVE
            self._reason = reason
            self._last_switch_at = utc_now_iso()
            self._cooldown_until = self._clock() + self._cfg.router.cooldown_seconds
            self._recovery_successes = 0

            p_id = self._cfg.primary_model.effective_model_id
            b_id = self._cfg.backup_model.effective_model_id

            self._telemetry.update_model_health(model=p_id, role="primary", healthy=False)
            self._telemetry.record_model_switch(
                from_model=p_id,
                to_model=b_id,
                reason="fallback",
            )
            self._storage.record_routing_event(
                from_state=prev_state.value,
                to_state=RoutingState.FALLBACK_ACTIVE.value,
                from_model=p_id,
                to_model=b_id,
                reason=reason,
                simulated=simulated,
            )
            self._storage.record_incident(
                severity="warning",
                event_type="model_switch",
                model=b_id,
                request_id=request_id,
                trace_id=trace_id,
                message=f"Automatic fallback activated: {p_id} -> {b_id}. Reason: {reason}",
                simulated=simulated,
            )
            self._telemetry.log_event(
                level="WARNING",
                event_type="fallback_activation",
                request_id=request_id or "",
                trace_id=trace_id or "",
                model=b_id,
                status="FALLBACK_ACTIVE",
                simulated=simulated,
                message=reason,
            )

    def _transition_to_recovery_check(self) -> None:
        with self._lock:
            if self._state != RoutingState.FALLBACK_ACTIVE:
                return
            self._state = RoutingState.RECOVERY_CHECK
            self._recovery_successes = 0
            self._reason = "Cooldown elapsed; probing primary model health"
            self._storage.record_routing_event(
                from_state=RoutingState.FALLBACK_ACTIVE.value,
                to_state=RoutingState.RECOVERY_CHECK.value,
                from_model=self._cfg.backup_model.effective_model_id,
                to_model=self._cfg.primary_model.effective_model_id,
                reason=self._reason,
                simulated=False,
            )

    def _transition_to_primary_restored(self) -> None:
        with self._lock:
            p_id = self._cfg.primary_model.effective_model_id
            b_id = self._cfg.backup_model.effective_model_id
            self._state = RoutingState.PRIMARY_RESTORED
            self._reason = (
                f"Primary model recovered after {self._recovery_successes} "
                f"consecutive healthy probes"
            )
            self._last_switch_at = utc_now_iso()
            self._cooldown_until = None
            self._health.primary.reset()

            self._telemetry.update_model_health(model=p_id, role="primary", healthy=True)
            self._telemetry.record_model_switch(
                from_model=b_id,
                to_model=p_id,
                reason="recovery",
            )
            self._storage.record_routing_event(
                from_state=RoutingState.RECOVERY_CHECK.value,
                to_state=RoutingState.PRIMARY_RESTORED.value,
                from_model=b_id,
                to_model=p_id,
                reason=self._reason,
                simulated=False,
            )
            self._storage.record_incident(
                severity="info",
                event_type="recovery_event",
                model=p_id,
                message=f"Primary model restored: {b_id} -> {p_id}.",
                simulated=False,
            )
            self._telemetry.log_event(
                level="INFO",
                event_type="primary_restoration",
                request_id="",
                trace_id="",
                model=p_id,
                status="PRIMARY_RESTORED",
                message=self._reason,
            )

    def _invoke_with_bounded_retry(
        self,
        model_cfg: ModelConfig,
        messages: list[dict[str, Any]],
        **kwargs: Any,
    ) -> InferenceResult:
        max_retries = self._cfg.router.max_retries
        backoff = self._cfg.router.retry_backoff_seconds
        attempt = 0
        while True:
            try:
                return self._client.chat_completion(model_cfg, messages, **kwargs)
            except InferenceError as exc:
                if not exc.retryable or attempt >= max_retries:
                    raise
                attempt += 1
                if backoff > 0:
                    self._sleeper(backoff * (2 ** (attempt - 1)))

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
        """Select active model, run inference, update rolling health, and transition if needed."""
        with self._telemetry.start_child_span("model_selection", request_id=request_id):
            target_cfg, state_at_dispatch = self._select_target_model()

        try:
            with self._telemetry.start_child_span(
                "llm_inference",
                request_id=request_id,
                model=target_cfg.effective_model_id,
            ):
                result = self._invoke_with_bounded_retry(
                    target_cfg,
                    messages,
                    temperature=temperature,
                    top_p=top_p,
                    max_tokens=max_tokens,
                    stream=stream,
                )

            health_snap = self._health.record_outcome(
                target_cfg.role,
                latency_seconds=result.latency_ms / 1000.0,
                is_error=False,
                simulated=result.simulated,
            )
            self._telemetry.update_model_health(
                model=target_cfg.effective_model_id,
                role=target_cfg.role,
                healthy=health_snap["healthy"],
            )

            if target_cfg.role == "primary" and not health_snap["healthy"]:
                self._transition_to_fallback(
                    reason=health_snap["reason"],
                    simulated=result.simulated,
                    request_id=request_id,
                    trace_id=trace_id,
                )
            elif target_cfg.role == "backup":
                with self._lock:
                    if not health_snap["healthy"] and self._backup_cooldown_until is None:
                        self._backup_cooldown_until = (
                            self._clock() + self._cfg.router.cooldown_seconds
                        )
                        self._backup_recovery_successes = 0
                    elif health_snap["healthy"]:
                        self._backup_cooldown_until = None
                        self._backup_recovery_successes = 0

            return {"result": result, "routing_state": self.get_status()["state"]}

        except InferenceError as exc:
            health_snap = self._health.record_outcome(
                target_cfg.role,
                latency_seconds=exc.latency_ms / 1000.0,
                is_error=True,
                simulated=exc.simulated,
            )
            self._telemetry.update_model_health(
                model=target_cfg.effective_model_id,
                role=target_cfg.role,
                healthy=health_snap["healthy"],
            )

            if target_cfg.role == "primary" and not health_snap["healthy"]:
                self._transition_to_fallback(
                    reason=health_snap["reason"],
                    simulated=exc.simulated,
                    request_id=request_id,
                    trace_id=trace_id,
                )
            elif target_cfg.role == "backup" and not health_snap["healthy"]:
                with self._lock:
                    if self._backup_cooldown_until is None:
                        self._backup_cooldown_until = (
                            self._clock() + self._cfg.router.cooldown_seconds
                        )
                        self._backup_recovery_successes = 0
                self._storage.record_incident(
                    severity="critical",
                    event_type="backup_unhealthy",
                    model=target_cfg.effective_model_id,
                    request_id=request_id,
                    trace_id=trace_id,
                    message=f"Backup model degraded: {health_snap['reason']}",
                    simulated=exc.simulated,
                )
            raise

    def _run_sanitized_probe(
        self, model_cfg: ModelConfig, span_name: str
    ) -> dict[str, Any]:
        """Execute one sanitized low-volume health probe with full telemetry attribution."""
        probe_id = f"probe-{uuid.uuid4()}"
        probe_extra_body: dict[str, Any] | None = None
        if "nemotron" in model_cfg.effective_model_id.lower():
            probe_extra_body = {"chat_template_kwargs": {"enable_thinking": False}}

        with self._telemetry.start_request_span(request_id=probe_id) as span_ctx:
            probe_trace_id = span_ctx.trace_id
            try:
                with self._telemetry.start_child_span(
                    span_name,
                    request_id=probe_id,
                    model=model_cfg.effective_model_id,
                    role=model_cfg.role,
                ):
                    res = self._client.chat_completion(
                        model_cfg,
                        _SANITIZED_PROBE_MESSAGES,
                        max_tokens=16,
                        extra_body=probe_extra_body,
                        is_health_probe=True,
                    )
                latency_s = res.latency_ms / 1000.0
                self._telemetry.record_success(
                    model=model_cfg.effective_model_id,
                    role=model_cfg.role,
                    duration_seconds=latency_s,
                    input_tokens=res.input_tokens,
                    output_tokens=res.output_tokens,
                    estimated_cost_usd=None,
                    is_fallback=False,
                    tokens_estimated=res.tokens_estimated,
                    simulated=res.simulated,
                )
                within_threshold = latency_s <= self._cfg.router.latency_threshold_seconds
                return {
                    "probe_id": probe_id,
                    "trace_id": probe_trace_id,
                    "ok": within_threshold,
                    "is_error": False,
                    "latency_ms": res.latency_ms,
                    "latency_s": latency_s,
                    "simulated": res.simulated,
                    "reason": (
                        ""
                        if within_threshold
                        else (
                            f"Recovery probe latency {latency_s:.2f}s exceeded "
                            f"threshold {self._cfg.router.latency_threshold_seconds:.2f}s"
                        )
                    ),
                }
            except InferenceError as exc:
                latency_s = exc.latency_ms / 1000.0
                self._telemetry.record_failure(
                    model=model_cfg.effective_model_id,
                    role=model_cfg.role,
                    error_type=exc.error_type,
                    duration_seconds=latency_s,
                    simulated=exc.simulated,
                )
                return {
                    "probe_id": probe_id,
                    "trace_id": probe_trace_id,
                    "ok": False,
                    "is_error": True,
                    "latency_ms": exc.latency_ms,
                    "latency_s": latency_s,
                    "simulated": exc.simulated,
                    "reason": f"Recovery probe failed: {exc.message}",
                }

    def _tick_backup_recovery(self) -> None:
        """Probe an unhealthy backup model after cooldown without altering primary routing state."""
        with self._lock:
            if self._health.backup.snapshot()["healthy"]:
                self._backup_cooldown_until = None
                self._backup_recovery_successes = 0
                return
            now = self._clock()
            if self._backup_cooldown_until is None:
                self._backup_cooldown_until = now + self._cfg.router.cooldown_seconds
                return
            if now < self._backup_cooldown_until:
                return
            b_cfg = self._cfg.backup_model

        outcome = self._run_sanitized_probe(b_cfg, "backup_health_probe")

        with self._lock:
            snap = self._health.record_outcome(
                "backup",
                latency_seconds=outcome["latency_s"],
                is_error=not outcome["ok"],
                simulated=outcome["simulated"],
            )
            self._telemetry.update_model_health(
                model=b_cfg.effective_model_id,
                role="backup",
                healthy=snap["healthy"],
            )
            if outcome["ok"]:
                self._backup_recovery_successes += 1
                if snap["healthy"]:
                    self._backup_cooldown_until = None
                    self._backup_recovery_successes = 0
                    self._storage.record_incident(
                        severity="info",
                        event_type="recovery_event",
                        model=b_cfg.effective_model_id,
                        request_id=outcome["probe_id"],
                        trace_id=outcome["trace_id"],
                        message=f"Backup model {b_cfg.effective_model_id} recovered to healthy.",
                        simulated=outcome["simulated"],
                    )
                    self._telemetry.log_event(
                        level="INFO",
                        event_type="backup_recovery",
                        request_id=outcome["probe_id"],
                        trace_id=outcome["trace_id"],
                        model=b_cfg.effective_model_id,
                        status="HEALTHY",
                        duration_ms=outcome["latency_ms"],
                        simulated=outcome["simulated"],
                        message=f"Backup model {b_cfg.effective_model_id} recovered.",
                    )
            else:
                self._backup_recovery_successes = 0
                self._backup_cooldown_until = self._clock() + self._cfg.router.cooldown_seconds
                self._telemetry.log_event(
                    level="WARNING",
                    event_type="backup_probe_failed",
                    request_id=outcome["probe_id"],
                    trace_id=outcome["trace_id"],
                    model=b_cfg.effective_model_id,
                    status="UNHEALTHY",
                    duration_ms=outcome["latency_ms"],
                    simulated=outcome["simulated"],
                    message=outcome["reason"],
                )

    def tick_recovery(self) -> dict[str, Any]:
        """Advance cooldown and run sanitized recovery probes for primary (and degraded backup)."""
        run_primary_probe = False
        with self._lock:
            now = self._clock()
            if self._state == RoutingState.FALLBACK_ACTIVE:
                if self._cooldown_until is not None and now >= self._cooldown_until:
                    self._transition_to_recovery_check()

            if self._state == RoutingState.RECOVERY_CHECK:
                run_primary_probe = True

        if run_primary_probe:
            p_cfg = self._cfg.primary_model
            outcome = self._run_sanitized_probe(p_cfg, "recovery_probe")
            probe_id = outcome["probe_id"]
            probe_trace_id = outcome["trace_id"]
            probe_ok = outcome["ok"]
            probe_reason = outcome["reason"]
            probe_duration_ms = outcome["latency_ms"]
            simulated = outcome["simulated"]

            with self._lock:
                self._last_probe_at = utc_now_iso()
                if self._state == RoutingState.RECOVERY_CHECK:
                    if probe_ok:
                        self._recovery_successes += 1
                        self._reason = (
                            f"Recovery probe {self._recovery_successes}/"
                            f"{self._cfg.router.recovery_success_count} succeeded"
                        )
                        self._telemetry.log_event(
                            level="INFO",
                            event_type="recovery_check",
                            request_id=probe_id,
                            trace_id=probe_trace_id,
                            model=p_cfg.effective_model_id,
                            status="RECOVERY_CHECK",
                            duration_ms=probe_duration_ms,
                            simulated=simulated,
                            message=self._reason,
                        )
                        if self._recovery_successes >= self._cfg.router.recovery_success_count:
                            self._transition_to_primary_restored()
                    else:
                        self._state = RoutingState.FALLBACK_ACTIVE
                        self._recovery_successes = 0
                        self._cooldown_until = self._clock() + self._cfg.router.cooldown_seconds
                        self._reason = f"{probe_reason}; cooldown restarted"
                        self._telemetry.update_model_health(
                            model=p_cfg.effective_model_id,
                            role="primary",
                            healthy=False,
                        )
                        self._storage.record_routing_event(
                            from_state=RoutingState.RECOVERY_CHECK.value,
                            to_state=RoutingState.FALLBACK_ACTIVE.value,
                            from_model=p_cfg.effective_model_id,
                            to_model=self._cfg.backup_model.effective_model_id,
                            reason=self._reason,
                            simulated=simulated,
                        )
                        self._telemetry.log_event(
                            level="WARNING",
                            event_type="recovery_check_failed",
                            request_id=probe_id,
                            trace_id=probe_trace_id,
                            model=p_cfg.effective_model_id,
                            status="FALLBACK_ACTIVE",
                            duration_ms=probe_duration_ms,
                            simulated=simulated,
                            message=self._reason,
                        )

        self._tick_backup_recovery()
        return self.get_status()

    def get_status(self) -> dict[str, Any]:
        with self._lock:
            now = self._clock()
            cooldown_remaining = 0.0
            if self._state == RoutingState.FALLBACK_ACTIVE and self._cooldown_until is not None:
                cooldown_remaining = max(0.0, round(self._cooldown_until - now, 2))

            active_cfg = (
                self._cfg.backup_model
                if self._state in (RoutingState.FALLBACK_ACTIVE, RoutingState.RECOVERY_CHECK)
                else self._cfg.primary_model
            )
            return {
                "state": self._state.value,
                "active_model": active_cfg.effective_model_id,
                "active_role": active_cfg.role,
                "reason": self._reason,
                "last_switch_at": self._last_switch_at,
                "last_probe_at": self._last_probe_at,
                "cooldown_remaining_seconds": cooldown_remaining,
                "recovery_successes": self._recovery_successes,
                "recovery_target": self._cfg.router.recovery_success_count,
                "primary": self._health.primary.snapshot(),
                "backup": self._health.backup.snapshot(),
                "updated_at": utc_now_iso(),
            }
