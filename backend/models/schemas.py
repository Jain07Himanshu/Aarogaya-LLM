"""Pydantic V2 request and configuration validation schemas."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from backend.security.url_validator import validate_trusted_nvidia_base_url


class ChatMessage(BaseModel):
    """Single message in a chat conversation."""

    role: Literal["system", "user", "assistant"]
    content: str = Field(min_length=1, max_length=32000)

    @field_validator("content")
    @classmethod
    def _non_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("Message content must not be empty or whitespace only.")
        return v


class ChatRequest(BaseModel):
    """Payload accepted by POST /api/chat."""

    prompt: str | None = Field(default=None, max_length=32000)
    messages: list[ChatMessage] | None = Field(default=None, min_length=1, max_length=50)
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    top_p: float | None = Field(default=None, gt=0.0, le=1.0)
    max_tokens: int | None = Field(default=None, ge=1, le=32768)
    stream: bool = False

    def resolve_messages(self) -> list[dict[str, str]]:
        """Normalize prompt or messages list into OpenAI-format dicts."""
        if self.messages:
            return [{"role": m.role, "content": m.content} for m in self.messages]
        if self.prompt and self.prompt.strip():
            return [{"role": "user", "content": self.prompt.strip()}]
        raise ValueError("Either a non-empty 'prompt' or 'messages' list is required.")


class ModelUpdatePayload(BaseModel):
    """Non-secret updates for a single model slot."""

    model_config = ConfigDict(allow_inf_nan=False)

    base_model_id: str | None = Field(default=None, min_length=1, max_length=200)
    prefix: str | None = Field(default=None, max_length=50)
    base_url: str | None = Field(default=None, min_length=8, max_length=300)
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    top_p: float | None = Field(default=None, gt=0.0, le=1.0)
    max_tokens: int | None = Field(default=None, ge=1, le=131072)
    timeout_seconds: float | None = Field(default=None, gt=0.0, le=300.0)

    @field_validator("base_model_id")
    @classmethod
    def _non_blank_model_id(cls, v: str | None) -> str | None:
        if v is not None and not v.strip():
            raise ValueError("base_model_id must not be blank.")
        return v.strip() if v is not None else None

    @field_validator("base_url")
    @classmethod
    def _trusted_base_url(cls, v: str | None) -> str | None:
        if v is None:
            return None
        return validate_trusted_nvidia_base_url(v)


class RouterUpdatePayload(BaseModel):
    """Validated updates for ModelRouter thresholds."""

    model_config = ConfigDict(allow_inf_nan=False)

    latency_threshold_seconds: float | None = Field(default=None, gt=0.1, le=120.0)
    error_rate_threshold: float | None = Field(default=None, gt=0.0, le=1.0)
    cooldown_seconds: float | None = Field(default=None, ge=1.0, le=3600.0)
    recovery_success_count: int | None = Field(default=None, ge=1, le=20)
    rolling_window_size: int | None = Field(default=None, ge=3, le=500)
    min_samples_for_eval: int | None = Field(default=None, ge=1, le=100)
    max_retries: int | None = Field(default=None, ge=0, le=5)
    retry_backoff_seconds: float | None = Field(default=None, ge=0.0, le=30.0)


class PricingUpdateEntry(BaseModel):
    """Validated pricing configuration for a model."""

    model_config = ConfigDict(allow_inf_nan=False)

    model_id: str = Field(min_length=1, max_length=200)
    input_price_per_1m_usd: float | None = Field(default=None, ge=0.0, le=1000.0)
    output_price_per_1m_usd: float | None = Field(default=None, ge=0.0, le=1000.0)
    source: str = Field(default="User-configured reference rate", max_length=200)

    @field_validator("model_id")
    @classmethod
    def _non_blank_pricing_model(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("model_id must not be blank.")
        return v.strip()


class SettingsUpdateRequest(BaseModel):
    """Payload accepted by PUT /api/settings."""

    primary_model: ModelUpdatePayload | None = None
    backup_model: ModelUpdatePayload | None = None
    router: RouterUpdatePayload | None = None
    pricing: list[PricingUpdateEntry] | None = None


class SlowdownSimulationRequest(BaseModel):
    """Payload accepted by POST /api/admin/simulate-slowdown."""

    delay_seconds: float = Field(default=6.0, ge=0.1, le=60.0)
    target: Literal["primary", "backup"] = "primary"
    duration_requests: int | None = Field(default=None, ge=1, le=1000)


class ErrorSimulationRequest(BaseModel):
    """Payload accepted by POST /api/admin/simulate-errors."""

    error_rate: float = Field(default=1.0, gt=0.0, le=1.0)
    http_status: Literal[429, 500, 502, 503, 504] = 503
    target: Literal["primary", "backup"] = "primary"
    duration_requests: int | None = Field(default=None, ge=1, le=1000)
