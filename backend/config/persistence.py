"""Non-secret runtime settings and pricing persistence with atomic rollback and safe startup fallback."""

from __future__ import annotations

import json
import logging
import threading
from typing import Any

from pydantic import ValidationError

from backend.config.settings import AppConfig, ModelConfig, RouterConfig
from backend.models.schemas import SettingsUpdateRequest
from backend.models.storage import TelemetryStorage
from backend.observability.cost_tracker import CostTracker

_LOGGER = logging.getLogger("aarogya.config.persistence")

RUNTIME_CONFIG_KEY = "runtime_config"
MODEL_PRICING_KEY = "model_pricing"

_PERSISTED_MODEL_FIELDS = (
    "base_model_id",
    "prefix",
    "base_url",
    "temperature",
    "top_p",
    "max_tokens",
    "timeout_seconds",
)


def extract_persistable_runtime_config(cfg: AppConfig) -> dict[str, Any]:
    """Extract only non-secret runtime model and router configuration for SQLite storage."""
    return {
        "primary_model": {
            field: getattr(cfg.primary_model, field) for field in _PERSISTED_MODEL_FIELDS
        },
        "backup_model": {
            field: getattr(cfg.backup_model, field) for field in _PERSISTED_MODEL_FIELDS
        },
        "router": cfg.router.model_dump(),
    }


def _emit_restore_warning(telemetry: Any, message: str, *, key: str) -> None:
    _LOGGER.warning("%s (key=%s)", message, key)
    if telemetry is not None and hasattr(telemetry, "log_event"):
        try:
            telemetry.log_event(
                level="WARNING",
                event_type="settings_restore_fallback",
                status="fallback_defaults",
                message=message,
                extra={"settings_key": key},
            )
        except Exception:
            _LOGGER.warning("Failed to log settings_restore_fallback telemetry event.")


def restore_persisted_settings(
    *,
    cfg: AppConfig,
    storage: TelemetryStorage,
    cost_tracker: CostTracker,
    telemetry: Any = None,
) -> None:
    """Safely load persisted runtime settings and pricing from SQLite at startup.

    Corrupted JSON or schema violations log a sanitized warning and preserve validated env defaults.
    """
    raw_runtime = storage.load_runtime_entry(RUNTIME_CONFIG_KEY)
    if raw_runtime is not None:
        try:
            parsed = json.loads(raw_runtime)
            if not isinstance(parsed, dict):
                raise ValueError("Persisted runtime configuration must be a JSON object.")

            p_patch = parsed.get("primary_model") or {}
            b_patch = parsed.get("backup_model") or {}
            r_patch = parsed.get("router") or {}
            if not isinstance(p_patch, dict) or not isinstance(b_patch, dict) or not isinstance(r_patch, dict):
                raise ValueError("Persisted runtime configuration sections must be JSON objects.")

            candidate_primary = ModelConfig(
                **{
                    **cfg.primary_model.model_dump(),
                    **{k: v for k, v in p_patch.items() if k in _PERSISTED_MODEL_FIELDS},
                    "role": "primary",
                }
            )
            candidate_backup = ModelConfig(
                **{
                    **cfg.backup_model.model_dump(),
                    **{k: v for k, v in b_patch.items() if k in _PERSISTED_MODEL_FIELDS},
                    "role": "backup",
                }
            )
            candidate_router = RouterConfig(**{**cfg.router.model_dump(), **r_patch})

            cfg.primary_model = candidate_primary
            cfg.backup_model = candidate_backup
            cfg.router = candidate_router
        except (json.JSONDecodeError, ValidationError, ValueError, TypeError) as exc:
            _emit_restore_warning(
                telemetry,
                f"Corrupted persisted runtime settings ({type(exc).__name__}); falling back to environment defaults.",
                key=RUNTIME_CONFIG_KEY,
            )

    raw_pricing = storage.load_runtime_entry(MODEL_PRICING_KEY)
    if raw_pricing is not None:
        try:
            parsed_pricing = json.loads(raw_pricing)
            cost_tracker.load_persisted_pricing(parsed_pricing)
        except (json.JSONDecodeError, ValidationError, ValueError, TypeError) as exc:
            _emit_restore_warning(
                telemetry,
                f"Corrupted persisted model pricing ({type(exc).__name__}); falling back to default pricing config.",
                key=MODEL_PRICING_KEY,
            )


def apply_and_persist_settings(
    *,
    payload: SettingsUpdateRequest,
    cfg: AppConfig,
    router: Any,
    cost_tracker: CostTracker,
    storage: TelemetryStorage,
    lock: threading.RLock,
) -> dict[str, Any]:
    """Validate, atomically persist to SQLite, and apply runtime settings and pricing updates."""
    with lock:
        # 1. Build validated candidates in memory without mutating live runtime state.
        candidate_primary = cfg.primary_model.model_copy(deep=True)
        if payload.primary_model:
            p_updates = payload.primary_model.model_dump(exclude_none=True)
            candidate_primary = ModelConfig(
                **{**candidate_primary.model_dump(), **p_updates, "role": "primary"}
            )

        candidate_backup = cfg.backup_model.model_copy(deep=True)
        if payload.backup_model:
            b_updates = payload.backup_model.model_dump(exclude_none=True)
            candidate_backup = ModelConfig(
                **{**candidate_backup.model_dump(), **b_updates, "role": "backup"}
            )

        candidate_router = cfg.router.model_copy(deep=True)
        if payload.router:
            r_updates = payload.router.model_dump(exclude_none=True)
            candidate_router = RouterConfig(**{**candidate_router.model_dump(), **r_updates})

        candidate_pricing = None
        if payload.pricing is not None:
            candidate_pricing = cost_tracker.build_merged_pricing(payload.pricing)

        # 2. Persist changed sections atomically in SQLite BEFORE applying in-memory state.
        db_entries: dict[str, dict[str, Any]] = {}
        runtime_changed = bool(payload.primary_model or payload.backup_model or payload.router)
        if runtime_changed:
            db_entries[RUNTIME_CONFIG_KEY] = {
                "primary_model": {
                    field: getattr(candidate_primary, field) for field in _PERSISTED_MODEL_FIELDS
                },
                "backup_model": {
                    field: getattr(candidate_backup, field) for field in _PERSISTED_MODEL_FIELDS
                },
                "router": candidate_router.model_dump(),
            }
        if candidate_pricing is not None:
            db_entries[MODEL_PRICING_KEY] = cost_tracker.serialize_pricing_entries(candidate_pricing)

        storage.save_runtime_entries(db_entries)

        # 3. Commit succeeded: apply configuration to live runtime components atomically.
        cfg.primary_model = candidate_primary
        cfg.backup_model = candidate_backup
        cfg.router = candidate_router

        if runtime_changed:
            if hasattr(router, "sync_configuration"):
                router.sync_configuration(cfg)
            else:
                router.update_config(cfg.router)

        if candidate_pricing is not None:
            cost_tracker.apply_pricing_snapshot(candidate_pricing)

        return {**cfg.to_public_settings(), "pricing": cost_tracker.get_all_pricing()}
