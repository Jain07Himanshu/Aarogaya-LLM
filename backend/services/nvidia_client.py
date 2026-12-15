"""Reusable NVIDIA NIM inference client using the OpenAI Python SDK."""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable

from openai import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    AuthenticationError,
    BadRequestError,
    NotFoundError,
    OpenAI,
    RateLimitError,
)

from backend.config.settings import ModelConfig
from backend.security.url_validator import (
    TRUSTED_NVIDIA_BASE_URLS,
    validate_trusted_nvidia_base_url,
)

logger = logging.getLogger("aarogya.nvidia_client")


class InferenceError(Exception):
    """Normalized exception for LLM inference failures."""

    def __init__(
        self,
        message: str,
        *,
        error_type: str,
        http_status: int,
        model_id: str,
        retryable: bool = False,
        simulated: bool = False,
        latency_ms: float = 0.0,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.error_type = error_type
        self.http_status = http_status
        self.model_id = model_id
        self.retryable = retryable
        self.simulated = simulated
        self.latency_ms = latency_ms


@dataclass
class InferenceResult:
    """Normalized response and telemetry captured from a model invocation."""

    model_id: str
    base_model_id: str
    role: str
    content: str
    reasoning_content: str | None
    finish_reason: str | None
    input_tokens: int
    output_tokens: int
    total_tokens: int
    tokens_estimated: bool
    latency_ms: float
    ttft_ms: float | None = None
    provider_request_id: str | None = None
    usage_metadata: dict[str, Any] = field(default_factory=dict)
    simulated: bool = False


def estimate_token_count(text: str) -> int:
    """Conservative fallback estimator (~4 chars per token) when provider omits usage."""
    stripped = text.strip()
    if not stripped:
        return 0
    return max(1, (len(stripped) + 3) // 4)


def estimate_messages_tokens(messages: list[dict[str, Any]]) -> int:
    """Estimate input token count across chat messages."""
    total = 0
    for msg in messages:
        content = msg.get("content")
        if isinstance(content, str):
            total += estimate_token_count(content) + 4
        elif isinstance(content, list):
            for part in content:
                if isinstance(part, dict) and isinstance(part.get("text"), str):
                    total += estimate_token_count(part["text"])
            total += 4
    return max(1, total)


class NVIDIAInferenceClient:
    """Thread-safe OpenAI-SDK client targeting NVIDIA Build / NIM endpoints."""

    def __init__(
        self,
        api_key: str,
        client_factory: Callable[[str, float], OpenAI] | None = None,
        fault_injector: Any | None = None,
        allowed_base_urls: Iterable[str] = TRUSTED_NVIDIA_BASE_URLS,
    ) -> None:
        self._api_key = api_key
        self._client_factory = client_factory
        self._fault_injector = fault_injector
        self._allowed_base_urls = tuple(allowed_base_urls)
        self._clients: dict[tuple[str, float], OpenAI] = {}
        self._lock = threading.RLock()

    def set_fault_injector(self, fault_injector: Any | None) -> None:
        """Attach or replace the dev-only fault-injection wrapper."""
        with self._lock:
            self._fault_injector = fault_injector

    def _get_client(self, base_url: str, timeout_seconds: float) -> OpenAI:
        if not self._api_key.strip():
            raise InferenceError(
                "NVIDIA_API_KEY is not configured.",
                error_type="auth_error",
                http_status=401,
                model_id="unconfigured",
                retryable=False,
            )
        try:
            validated_url = validate_trusted_nvidia_base_url(
                base_url,
                allowed_base_urls=self._allowed_base_urls,
            )
        except ValueError as exc:
            raise InferenceError(
                str(exc),
                error_type="invalid_request",
                http_status=400,
                model_id="untrusted_endpoint",
                retryable=False,
            ) from exc

        key = (validated_url, timeout_seconds)
        with self._lock:
            if key not in self._clients:
                if self._client_factory is not None:
                    self._clients[key] = self._client_factory(validated_url, timeout_seconds)
                else:
                    self._clients[key] = OpenAI(
                        base_url=validated_url,
                        api_key=self._api_key,
                        timeout=timeout_seconds,
                        max_retries=0,
                    )
            return self._clients[key]

    @staticmethod
    def _deep_merge_dicts(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
        merged = dict(base)
        for key, value in override.items():
            if isinstance(value, dict) and isinstance(merged.get(key), dict):
                merged[key] = NVIDIAInferenceClient._deep_merge_dicts(merged[key], value)
            else:
                merged[key] = value
        return merged

    @staticmethod
    def _read_field(obj: Any, *names: str) -> Any:
        if obj is None:
            return None
        for name in names:
            if isinstance(obj, dict) and obj.get(name) is not None:
                return obj[name]
            val = getattr(obj, name, None)
            if val is not None:
                return val
            extra = getattr(obj, "model_extra", None)
            if isinstance(extra, dict) and extra.get(name) is not None:
                return extra[name]
        return None

    @staticmethod
    def _build_request_kwargs(
        model_config: ModelConfig,
        messages: list[dict[str, Any]],
        *,
        temperature: float | None = None,
        top_p: float | None = None,
        max_tokens: int | None = None,
        stream: bool = False,
        extra_body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Build payload using per-model config without adding unsupported parameters."""
        kwargs: dict[str, Any] = {
            "model": model_config.effective_model_id,
            "messages": messages,
            "stream": stream,
        }
        eff_temp = temperature if temperature is not None else model_config.temperature
        eff_top_p = top_p if top_p is not None else model_config.top_p
        eff_max_tokens = max_tokens if max_tokens is not None else model_config.max_tokens

        if eff_temp is not None:
            kwargs["temperature"] = eff_temp
        if eff_top_p is not None:
            kwargs["top_p"] = eff_top_p
        if eff_max_tokens is not None:
            kwargs["max_tokens"] = eff_max_tokens

        merged_extra = dict(model_config.extra_body)
        if extra_body:
            merged_extra = NVIDIAInferenceClient._deep_merge_dicts(merged_extra, extra_body)
        if merged_extra:
            kwargs["extra_body"] = merged_extra

        if stream:
            kwargs["stream_options"] = {"include_usage": True}

        return kwargs

    @staticmethod
    def _extract_usage(usage_obj: Any, messages: list[dict[str, Any]], output_text: str) -> tuple[int, int, int, bool, dict[str, Any]]:
        """Extract provider-reported token usage, falling back to estimation only if absent."""
        if usage_obj is not None:
            prompt_tokens = NVIDIAInferenceClient._read_field(usage_obj, "prompt_tokens")
            completion_tokens = NVIDIAInferenceClient._read_field(usage_obj, "completion_tokens")
            total_tokens = NVIDIAInferenceClient._read_field(usage_obj, "total_tokens")
            if prompt_tokens is not None and completion_tokens is not None:
                p_tok = int(prompt_tokens)
                c_tok = int(completion_tokens)
                t_tok = int(total_tokens) if total_tokens is not None else (p_tok + c_tok)
                details: dict[str, Any] = {}
                comp_details = NVIDIAInferenceClient._read_field(
                    usage_obj, "completion_tokens_details"
                )
                if comp_details is not None:
                    if hasattr(comp_details, "model_dump"):
                        details["completion_tokens_details"] = comp_details.model_dump()
                    elif isinstance(comp_details, dict):
                        details["completion_tokens_details"] = comp_details
                    elif hasattr(comp_details, "__dict__"):
                        details["completion_tokens_details"] = dict(vars(comp_details))
                return p_tok, c_tok, t_tok, False, details

        est_in = estimate_messages_tokens(messages)
        est_out = estimate_token_count(output_text)
        return est_in, est_out, est_in + est_out, True, {}

    @staticmethod
    def _classify_exception(exc: Exception, model_id: str) -> InferenceError:
        if isinstance(exc, InferenceError):
            return exc
        if isinstance(exc, AuthenticationError):
            return InferenceError(
                "NVIDIA API authentication failed (check NVIDIA_API_KEY).",
                error_type="auth_error",
                http_status=401,
                model_id=model_id,
                retryable=False,
            )
        if isinstance(exc, RateLimitError):
            return InferenceError(
                "NVIDIA API rate limit exceeded.",
                error_type="rate_limit",
                http_status=429,
                model_id=model_id,
                retryable=True,
            )
        if isinstance(exc, (APITimeoutError, TimeoutError)):
            return InferenceError(
                "NVIDIA API request timed out.",
                error_type="timeout",
                http_status=504,
                model_id=model_id,
                retryable=True,
            )
        if isinstance(exc, (NotFoundError, BadRequestError)):
            status = getattr(exc, "status_code", 400) or 400
            return InferenceError(
                f"Invalid model or request parameters for {model_id}: {exc}",
                error_type="invalid_request",
                http_status=int(status),
                model_id=model_id,
                retryable=False,
            )
        if isinstance(exc, APIStatusError):
            status = getattr(exc, "status_code", 502) or 502
            return InferenceError(
                f"NVIDIA API provider error ({status}) for {model_id}.",
                error_type="provider_error",
                http_status=int(status),
                model_id=model_id,
                retryable=int(status) >= 500,
            )
        if isinstance(exc, APIConnectionError):
            return InferenceError(
                f"Failed to connect to NVIDIA API endpoint for {model_id}.",
                error_type="connection_error",
                http_status=503,
                model_id=model_id,
                retryable=True,
            )
        return InferenceError(
            f"Unexpected inference failure for {model_id}: {type(exc).__name__}",
            error_type="provider_error",
            http_status=502,
            model_id=model_id,
            retryable=False,
        )

    def chat_completion(
        self,
        model_config: ModelConfig,
        messages: list[dict[str, Any]],
        *,
        temperature: float | None = None,
        top_p: float | None = None,
        max_tokens: int | None = None,
        stream: bool = False,
        extra_body: dict[str, Any] | None = None,
        is_health_probe: bool = False,
    ) -> InferenceResult:
        """Execute a chat completion against NVIDIA NIM and measure latency/usage."""
        model_id = model_config.effective_model_id
        simulated = False
        injected_delay = 0.0

        if self._fault_injector is not None:
            fault_decision = self._fault_injector.evaluate(
                model_config.role, model_id, is_probe=is_health_probe
            )
            simulated = fault_decision.simulated
            injected_delay = fault_decision.delay_seconds
            if fault_decision.should_fail:
                fail_start = time.perf_counter()
                if injected_delay > 0:
                    time.sleep(injected_delay)
                elapsed_fail_ms = round((time.perf_counter() - fail_start) * 1000.0, 2)
                raise InferenceError(
                    fault_decision.error_message,
                    error_type=fault_decision.error_type,
                    http_status=fault_decision.http_status,
                    model_id=model_id,
                    retryable=fault_decision.retryable,
                    simulated=True,
                    latency_ms=elapsed_fail_ms,
                )

        client = self._get_client(model_config.base_url, model_config.timeout_seconds)
        kwargs = self._build_request_kwargs(
            model_config,
            messages,
            temperature=temperature,
            top_p=top_p,
            max_tokens=max_tokens,
            stream=stream,
            extra_body=extra_body,
        )

        start = time.perf_counter()
        if injected_delay > 0:
            time.sleep(injected_delay)

        try:
            if stream:
                return self._execute_streaming(
                    client=client,
                    kwargs=kwargs,
                    model_config=model_config,
                    messages=messages,
                    start=start,
                    simulated=simulated,
                )
            response = client.chat.completions.create(**kwargs)
            elapsed_ms = (time.perf_counter() - start) * 1000.0
            return self._parse_non_streaming(
                response=response,
                model_config=model_config,
                messages=messages,
                elapsed_ms=elapsed_ms,
                simulated=simulated,
            )
        except Exception as exc:
            elapsed_err_ms = round((time.perf_counter() - start) * 1000.0, 2)
            classified = self._classify_exception(exc, model_id)
            classified.simulated = classified.simulated or simulated
            if classified.latency_ms <= 0.0:
                classified.latency_ms = elapsed_err_ms
            logger.warning(
                "Inference error on model=%s type=%s status=%s simulated=%s",
                model_id,
                classified.error_type,
                classified.http_status,
                classified.simulated,
            )
            raise classified from exc

    def _parse_non_streaming(
        self,
        *,
        response: Any,
        model_config: ModelConfig,
        messages: list[dict[str, Any]],
        elapsed_ms: float,
        simulated: bool,
    ) -> InferenceResult:
        choices = getattr(response, "choices", None) or []
        if not choices:
            raise InferenceError(
                f"Provider returned no choices for {model_config.effective_model_id}.",
                error_type="provider_error",
                http_status=502,
                model_id=model_config.effective_model_id,
                simulated=simulated,
            )
        first_choice = choices[0]
        message = self._read_field(first_choice, "message")
        finish_reason = self._read_field(first_choice, "finish_reason")
        content = self._read_field(message, "content") or ""
        reasoning = self._read_field(message, "reasoning_content", "reasoning")

        if not content.strip() and finish_reason == "length":
            raise InferenceError(
                f"Model {model_config.effective_model_id} exhausted token budget before producing final content.",
                error_type="provider_error",
                http_status=502,
                model_id=model_config.effective_model_id,
                retryable=False,
                simulated=simulated,
            )

        usage_obj = getattr(response, "usage", None)
        in_tok, out_tok, tot_tok, estimated, details = self._extract_usage(
            usage_obj, messages, content + (reasoning or "")
        )
        return InferenceResult(
            model_id=model_config.effective_model_id,
            base_model_id=model_config.base_model_id,
            role=model_config.role,
            content=content,
            reasoning_content=reasoning,
            finish_reason=finish_reason,
            input_tokens=in_tok,
            output_tokens=out_tok,
            total_tokens=tot_tok,
            tokens_estimated=estimated,
            latency_ms=round(elapsed_ms, 2),
            ttft_ms=None,
            provider_request_id=getattr(response, "id", None),
            usage_metadata=details,
            simulated=simulated,
        )

    def _execute_streaming(
        self,
        *,
        client: OpenAI,
        kwargs: dict[str, Any],
        model_config: ModelConfig,
        messages: list[dict[str, Any]],
        start: float,
        simulated: bool,
    ) -> InferenceResult:
        stream_resp = client.chat.completions.create(**kwargs)
        content_parts: list[str] = []
        reasoning_parts: list[str] = []
        ttft_ms: float | None = None
        finish_reason: str | None = None
        usage_obj: Any = None
        provider_id: str | None = None

        for chunk in stream_resp:
            if provider_id is None:
                provider_id = self._read_field(chunk, "id")
            chunk_usage = self._read_field(chunk, "usage")
            if chunk_usage is not None:
                usage_obj = chunk_usage
            choices = self._read_field(chunk, "choices") or []
            if not choices:
                continue
            choice = choices[0]
            fr = self._read_field(choice, "finish_reason")
            if fr is not None:
                finish_reason = fr
            delta = self._read_field(choice, "delta")
            if delta is None:
                continue
            r_chunk = self._read_field(delta, "reasoning_content", "reasoning")
            if r_chunk:
                if ttft_ms is None:
                    ttft_ms = (time.perf_counter() - start) * 1000.0
                reasoning_parts.append(r_chunk)
            c_chunk = self._read_field(delta, "content")
            if c_chunk:
                if ttft_ms is None:
                    ttft_ms = (time.perf_counter() - start) * 1000.0
                content_parts.append(c_chunk)

        elapsed_ms = (time.perf_counter() - start) * 1000.0
        content = "".join(content_parts)
        reasoning = "".join(reasoning_parts) or None
        if not content.strip() and finish_reason == "length":
            raise InferenceError(
                f"Model {model_config.effective_model_id} exhausted token budget before producing final content.",
                error_type="provider_error",
                http_status=502,
                model_id=model_config.effective_model_id,
                retryable=False,
                simulated=simulated,
                latency_ms=round(elapsed_ms, 2),
            )
        in_tok, out_tok, tot_tok, estimated, details = self._extract_usage(
            usage_obj, messages, content + (reasoning or "")
        )
        return InferenceResult(
            model_id=model_config.effective_model_id,
            base_model_id=model_config.base_model_id,
            role=model_config.role,
            content=content,
            reasoning_content=reasoning,
            finish_reason=finish_reason,
            input_tokens=in_tok,
            output_tokens=out_tok,
            total_tokens=tot_tok,
            tokens_estimated=estimated,
            latency_ms=round(elapsed_ms, 2),
            ttft_ms=round(ttft_ms, 2) if ttft_ms is not None else None,
            provider_request_id=provider_id,
            usage_metadata=details,
            simulated=simulated,
        )
