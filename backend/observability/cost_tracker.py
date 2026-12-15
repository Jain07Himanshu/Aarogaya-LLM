"""Token cost estimation tracker with explicit pricing-unavailable handling."""

from __future__ import annotations

import json
import threading
from datetime import date
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class ModelPricing(BaseModel):
    """Per-model USD pricing rates per 1M input/output tokens."""

    model_config = ConfigDict(allow_inf_nan=False)

    input_price_per_1m_usd: float | None = Field(default=None, ge=0.0, le=1000.0)
    output_price_per_1m_usd: float | None = Field(default=None, ge=0.0, le=1000.0)
    source: str = Field(default="Unconfigured")
    last_verified: str = Field(default="")
    notes: str = Field(default="")


class CostResult(BaseModel):
    """Result of an inference cost calculation."""

    model_id: str
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    total_tokens: int = Field(ge=0)
    pricing_available: bool
    estimated_cost_usd: float | None = None
    display_cost: str
    currency: str = "USD"
    source: str = ""
    last_verified: str = ""


class CostTracker:
    """Thread-safe cost calculator backed by configurable pricing.json."""

    def __init__(self, pricing_path: str | Path) -> None:
        self._path = Path(pricing_path)
        self._lock = threading.RLock()
        self._currency = "USD"
        self._models: dict[str, ModelPricing] = {}
        self.reload()

    def reload(self) -> None:
        """Load pricing configuration from disk."""
        with self._lock:
            if not self._path.exists():
                self._models = {}
                return
            data = json.loads(self._path.read_text(encoding="utf-8"))
            self._currency = data.get("currency", "USD")
            raw_models = data.get("models", {})
            self._models = {
                model_id: ModelPricing(**entry)
                for model_id, entry in raw_models.items()
            }

    def _resolve_pricing(self, model_id: str) -> ModelPricing | None:
        if model_id in self._models:
            return self._models[model_id]
        for prefix in ("stg/", "staging/"):
            if model_id.startswith(prefix):
                base_id = model_id[len(prefix):]
                if base_id in self._models:
                    return self._models[base_id]
        return None

    def get_all_pricing(self) -> dict[str, Any]:
        """Return all configured model pricing entries."""
        with self._lock:
            return {
                "currency": self._currency,
                "models": {k: v.model_dump() for k, v in self._models.items()},
            }

    def build_merged_pricing(
        self, updates: list[Any]
    ) -> dict[str, ModelPricing]:
        """Validate and return a candidate full pricing map without mutating live state."""
        with self._lock:
            candidate = {k: v.model_copy(deep=True) for k, v in self._models.items()}
            today = date.today().isoformat()
            for item in updates:
                model_id = str(item.model_id).strip()
                if not model_id:
                    raise ValueError("Pricing model_id must not be blank.")
                candidate[model_id] = ModelPricing(
                    input_price_per_1m_usd=item.input_price_per_1m_usd,
                    output_price_per_1m_usd=item.output_price_per_1m_usd,
                    source=item.source,
                    last_verified=today,
                    notes="Configured via runtime settings.",
                )
            return candidate

    def apply_pricing_snapshot(self, snapshot: dict[str, ModelPricing]) -> None:
        """Atomically swap in a pre-validated pricing map."""
        with self._lock:
            self._models = {k: v.model_copy(deep=True) for k, v in snapshot.items()}

    def serialize_pricing_entries(self, snapshot: dict[str, ModelPricing]) -> dict[str, Any]:
        """Serialize a validated pricing snapshot into JSON-safe dict form."""
        return {
            "currency": self._currency,
            "models": {k: v.model_dump() for k, v in snapshot.items()},
        }

    def load_persisted_pricing(self, payload: dict[str, Any]) -> None:
        """Validate and overlay persisted pricing entries onto defaults without partial writes."""
        if not isinstance(payload, dict):
            raise ValueError("Persisted pricing payload must be a JSON object.")
        raw_models = payload.get("models")
        if not isinstance(raw_models, dict):
            raise ValueError("Persisted pricing payload must contain a 'models' object.")
        validated: dict[str, ModelPricing] = {}
        for model_id, entry in raw_models.items():
            clean_id = str(model_id).strip()
            if not clean_id or not isinstance(entry, dict):
                raise ValueError("Invalid model pricing entry in persisted store.")
            validated[clean_id] = ModelPricing(**entry)
        with self._lock:
            self._models.update(validated)

    def update_model_pricing(
        self,
        model_id: str,
        input_price_per_1m_usd: float | None,
        output_price_per_1m_usd: float | None,
        source: str = "User-configured reference rate",
        persist: bool = False,
    ) -> ModelPricing:
        """Update pricing for a model in memory and optionally persist to disk."""
        with self._lock:
            entry = ModelPricing(
                input_price_per_1m_usd=input_price_per_1m_usd,
                output_price_per_1m_usd=output_price_per_1m_usd,
                source=source,
                last_verified=date.today().isoformat(),
                notes="Configured via runtime settings.",
            )
            self._models[model_id] = entry
            if persist:
                payload = {
                    "currency": self._currency,
                    "pricing_policy": "Explicit reference pricing only; never fabricate NVIDIA NIM per-token rates.",
                    "models": {k: v.model_dump() for k, v in self._models.items()},
                }
                self._path.parent.mkdir(parents=True, exist_ok=True)
                self._path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            return entry

    def calculate_cost(
        self,
        model_id: str,
        input_tokens: int,
        output_tokens: int,
    ) -> CostResult:
        """Calculate estimated USD cost or return 'Pricing unavailable'."""
        total_tokens = max(0, input_tokens) + max(0, output_tokens)
        with self._lock:
            pricing = self._resolve_pricing(model_id)
            if (
                pricing is None
                or pricing.input_price_per_1m_usd is None
                or pricing.output_price_per_1m_usd is None
            ):
                return CostResult(
                    model_id=model_id,
                    input_tokens=input_tokens,
                    output_tokens=output_tokens,
                    total_tokens=total_tokens,
                    pricing_available=False,
                    estimated_cost_usd=None,
                    display_cost="Pricing unavailable",
                    currency=self._currency,
                    source=pricing.source if pricing else "No pricing configured",
                    last_verified=pricing.last_verified if pricing else "",
                )

            cost_usd = (
                (input_tokens / 1_000_000.0) * pricing.input_price_per_1m_usd
                + (output_tokens / 1_000_000.0) * pricing.output_price_per_1m_usd
            )
            return CostResult(
                model_id=model_id,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                total_tokens=total_tokens,
                pricing_available=True,
                estimated_cost_usd=round(cost_usd, 8),
                display_cost=f"${cost_usd:.6f}",
                currency=self._currency,
                source=pricing.source,
                last_verified=pricing.last_verified,
            )
