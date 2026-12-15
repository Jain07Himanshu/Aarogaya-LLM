"""Application configuration loaded from environment variables with Pydantic V2 validation."""

from __future__ import annotations

import ipaddress
import json
import os
from pathlib import Path
from typing import Any, Literal

from dotenv import load_dotenv
from pydantic import BaseModel, Field, field_validator

from backend.security.url_validator import (
    DEFAULT_TRUSTED_NVIDIA_BASE_URL,
    validate_trusted_nvidia_base_url,
)


def _parse_optional_float(value: str | None) -> float | None:
    if value is None or value.strip() == "":
        return None
    return float(value)


def _parse_optional_int(value: str | None) -> int | None:
    if value is None or value.strip() == "":
        return None
    return int(value)


def _parse_extra_body(value: str | None) -> dict[str, Any]:
    if value is None or value.strip() == "":
        return {}
    parsed = json.loads(value)
    if not isinstance(parsed, dict):
        raise ValueError("EXTRA_BODY must be a JSON object")
    return parsed


class ModelConfig(BaseModel):
    """Configuration for an independently configurable NVIDIA LLM endpoint."""

    role: Literal["primary", "backup"]
    base_model_id: str = Field(min_length=1)
    prefix: str = Field(default="")
    base_url: str = Field(default=DEFAULT_TRUSTED_NVIDIA_BASE_URL, min_length=1)
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    top_p: float | None = Field(default=None, gt=0.0, le=1.0)
    max_tokens: int | None = Field(default=None, ge=1, le=131072)
    timeout_seconds: float = Field(default=30.0, gt=0.0, le=300.0)
    extra_body: dict[str, Any] = Field(default_factory=dict)

    @field_validator("base_url")
    @classmethod
    def _validate_base_url(cls, v: str) -> str:
        return validate_trusted_nvidia_base_url(v)

    @property
    def effective_model_id(self) -> str:
        """Return the exact wire model identifier including any configured prefix."""
        return f"{self.prefix}{self.base_model_id}"

    def to_public_dict(self) -> dict[str, Any]:
        """Serialize non-secret model configuration for API responses."""
        return {
            "role": self.role,
            "base_model_id": self.base_model_id,
            "prefix": self.prefix,
            "effective_model_id": self.effective_model_id,
            "base_url": self.base_url,
            "temperature": self.temperature,
            "top_p": self.top_p,
            "max_tokens": self.max_tokens,
            "timeout_seconds": self.timeout_seconds,
            "extra_body": self.extra_body,
        }


class RouterConfig(BaseModel):
    """Thresholds and timing parameters governing self-healing model routing."""

    latency_threshold_seconds: float = Field(default=5.0, gt=0.0, le=120.0)
    error_rate_threshold: float = Field(default=0.20, gt=0.0, le=1.0)
    cooldown_seconds: float = Field(default=60.0, ge=1.0, le=3600.0)
    recovery_success_count: int = Field(default=3, ge=1, le=20)
    rolling_window_size: int = Field(default=20, ge=3, le=500)
    min_samples_for_eval: int = Field(default=3, ge=1, le=100)
    max_retries: int = Field(default=1, ge=0, le=5)
    retry_backoff_seconds: float = Field(default=0.5, ge=0.0, le=30.0)


class AppConfig(BaseModel):
    """Top-level backend runtime configuration."""

    app_env: str = Field(default="development")
    flask_host: str = Field(default="0.0.0.0")
    flask_port: int = Field(default=5000, ge=1, le=65535)
    cors_origins: list[str] = Field(
        default_factory=lambda: ["http://localhost:5173", "http://localhost:3001"]
    )
    max_content_length_bytes: int = Field(default=1048576, ge=1024)
    enable_fault_injection: bool = Field(default=True)
    admin_token: str = Field(default="change-me-local-admin-token")
    nvidia_api_key: str = Field(default="")
    nvidia_base_url: str = Field(default="https://integrate.api.nvidia.com/v1")
    primary_model: ModelConfig
    backup_model: ModelConfig
    router: RouterConfig
    sqlite_db_path: str = Field(default="backend/data/aarogya.db")
    pricing_config_path: str = Field(default="backend/config/pricing.json")
    otel_service_name: str = Field(default="aarogya-doctor-api")
    otel_exporter_otlp_endpoint: str = Field(default="http://localhost:4317")
    otel_enabled: bool = Field(default=True)
    grafana_url: str = Field(default="http://localhost:3000")
    rate_limit_enabled: bool = Field(default=True)
    rate_limit_storage: str = Field(default="memory")
    rate_limit_max_keys: int = Field(default=10000, ge=1, le=1000000)
    chat_rate_limit_requests: int = Field(default=30, ge=1, le=100000)
    chat_rate_limit_window_seconds: int = Field(default=60, ge=1, le=86400)
    admin_rate_limit_requests: int = Field(default=10, ge=1, le=10000)
    admin_rate_limit_window_seconds: int = Field(default=60, ge=1, le=86400)
    trusted_proxies: list[str] = Field(default_factory=list)

    @field_validator("app_env")
    @classmethod
    def _normalize_env(cls, v: str) -> str:
        return v.strip().lower()

    @field_validator("nvidia_base_url")
    @classmethod
    def _validate_nvidia_base_url(cls, v: str) -> str:
        return validate_trusted_nvidia_base_url(v)

    @field_validator("trusted_proxies")
    @classmethod
    def _validate_trusted_proxies(cls, proxies: list[str]) -> list[str]:
        cleaned: list[str] = []
        for entry in proxies:
            item = entry.strip()
            if not item:
                continue
            ipaddress.ip_network(item, strict=False)
            cleaned.append(item)
        return cleaned

    @property
    def fault_injection_allowed(self) -> bool:
        """Fault injection is strictly forbidden in production."""
        return self.app_env != "production" and self.enable_fault_injection

    def to_public_settings(self) -> dict[str, Any]:
        """Return safe runtime configuration with all secrets omitted."""
        return {
            "app_env": self.app_env,
            "fault_injection_allowed": self.fault_injection_allowed,
            "nvidia_api_key_configured": bool(self.nvidia_api_key.strip()),
            "nvidia_base_url": self.nvidia_base_url,
            "primary_model": self.primary_model.to_public_dict(),
            "backup_model": self.backup_model.to_public_dict(),
            "router": self.router.model_dump(),
            "grafana_url": self.grafana_url,
        }


def load_config(env_file: str | Path | None = None) -> AppConfig:
    """Load configuration from optional .env file and process environment."""
    if env_file is not None:
        load_dotenv(dotenv_path=env_file, override=False)
    else:
        default_env = Path(__file__).resolve().parents[2] / ".env"
        if default_env.exists():
            load_dotenv(dotenv_path=default_env, override=False)

    shared_base_url = os.getenv("NVIDIA_BASE_URL", "https://integrate.api.nvidia.com/v1").strip()
    cors_raw = os.getenv("CORS_ORIGINS", "http://localhost:5173,http://localhost:3001")
    cors_origins = [origin.strip() for origin in cors_raw.split(",") if origin.strip()]

    primary = ModelConfig(
        role="primary",
        base_model_id=os.getenv("PRIMARY_MODEL", "nvidia/nemotron-3.5-lightning-30b-a3b").strip(),
        prefix=os.getenv("PRIMARY_MODEL_PREFIX", "").strip(),
        base_url=os.getenv("PRIMARY_BASE_URL", "").strip() or shared_base_url,
        temperature=_parse_optional_float(os.getenv("PRIMARY_TEMPERATURE")),
        top_p=_parse_optional_float(os.getenv("PRIMARY_TOP_P")),
        max_tokens=_parse_optional_int(os.getenv("PRIMARY_MAX_TOKENS", "1024")),
        timeout_seconds=float(os.getenv("PRIMARY_TIMEOUT_SECONDS", "30")),
        extra_body=_parse_extra_body(os.getenv("PRIMARY_EXTRA_BODY")),
    )

    backup = ModelConfig(
        role="backup",
        base_model_id=os.getenv("BACKUP_MODEL", "minimaxai/minimax-m3.1-flash").strip(),
        prefix=os.getenv("BACKUP_MODEL_PREFIX", "").strip(),
        base_url=os.getenv("BACKUP_BASE_URL", "").strip() or shared_base_url,
        temperature=_parse_optional_float(os.getenv("BACKUP_TEMPERATURE")),
        top_p=_parse_optional_float(os.getenv("BACKUP_TOP_P")),
        max_tokens=_parse_optional_int(os.getenv("BACKUP_MAX_TOKENS", "1024")),
        timeout_seconds=float(os.getenv("BACKUP_TIMEOUT_SECONDS", "20")),
        extra_body=_parse_extra_body(os.getenv("BACKUP_EXTRA_BODY")),
    )

    router = RouterConfig(
        latency_threshold_seconds=float(os.getenv("LATENCY_THRESHOLD_SECONDS", "5.0")),
        error_rate_threshold=float(os.getenv("ERROR_RATE_THRESHOLD", "0.20")),
        cooldown_seconds=float(os.getenv("COOLDOWN_SECONDS", "60")),
        recovery_success_count=int(os.getenv("RECOVERY_SUCCESS_COUNT", "3")),
        rolling_window_size=int(os.getenv("ROLLING_WINDOW_SIZE", "20")),
        min_samples_for_eval=int(os.getenv("MIN_SAMPLES_FOR_EVAL", "3")),
        max_retries=int(os.getenv("MAX_RETRIES", "1")),
        retry_backoff_seconds=float(os.getenv("RETRY_BACKOFF_SECONDS", "0.5")),
    )

    return AppConfig(
        app_env=os.getenv("APP_ENV", "development"),
        flask_host=os.getenv("FLASK_HOST", "0.0.0.0"),
        flask_port=int(os.getenv("FLASK_PORT", "5000")),
        cors_origins=cors_origins,
        max_content_length_bytes=int(os.getenv("MAX_CONTENT_LENGTH_BYTES", "1048576")),
        enable_fault_injection=os.getenv("ENABLE_FAULT_INJECTION", "true").lower() == "true",
        admin_token=os.getenv("ADMIN_TOKEN", "change-me-local-admin-token"),
        nvidia_api_key=os.getenv("NVIDIA_API_KEY", ""),
        nvidia_base_url=shared_base_url,
        primary_model=primary,
        backup_model=backup,
        router=router,
        sqlite_db_path=os.getenv("SQLITE_DB_PATH", "backend/data/aarogya.db"),
        pricing_config_path=os.getenv("PRICING_CONFIG_PATH", "backend/config/pricing.json"),
        otel_service_name=os.getenv("OTEL_SERVICE_NAME", "aarogya-doctor-api"),
        otel_exporter_otlp_endpoint=os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://localhost:4317"),
        otel_enabled=os.getenv("OTEL_ENABLED", "true").lower() == "true",
        grafana_url=os.getenv("GRAFANA_URL", "http://localhost:3000"),
        rate_limit_enabled=os.getenv("RATE_LIMIT_ENABLED", "true").lower() == "true",
        rate_limit_storage=os.getenv("RATE_LIMIT_STORAGE", "memory").strip(),
        rate_limit_max_keys=int(os.getenv("RATE_LIMIT_MAX_KEYS", "10000")),
        chat_rate_limit_requests=int(os.getenv("CHAT_RATE_LIMIT_REQUESTS", "30")),
        chat_rate_limit_window_seconds=int(os.getenv("CHAT_RATE_LIMIT_WINDOW_SECONDS", "60")),
        admin_rate_limit_requests=int(os.getenv("ADMIN_RATE_LIMIT_REQUESTS", "10")),
        admin_rate_limit_window_seconds=int(os.getenv("ADMIN_RATE_LIMIT_WINDOW_SECONDS", "60")),
        trusted_proxies=[
            p.strip() for p in os.getenv("TRUSTED_PROXIES", "").split(",") if p.strip()
        ],
    )
