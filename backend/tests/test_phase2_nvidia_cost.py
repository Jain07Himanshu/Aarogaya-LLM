"""Phase 2 unit tests: NVIDIA inference client, settings resolution, and cost tracker."""

from __future__ import annotations

import json
import time
from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import pytest
from openai import (
    APITimeoutError,
    AuthenticationError,
    InternalServerError,
    NotFoundError,
    RateLimitError,
)

from backend.config.settings import ModelConfig, load_config
from backend.observability.cost_tracker import CostTracker
from backend.services.nvidia_client import InferenceError, NVIDIAInferenceClient


def _make_httpx_response(status_code: int) -> httpx.Response:
    req = httpx.Request("POST", "https://integrate.api.nvidia.com/v1/chat/completions")
    return httpx.Response(status_code=status_code, request=req)


def test_default_model_config_and_exact_nvidia_params(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in (
        "NVIDIA_BASE_URL",
        "PRIMARY_MODEL",
        "PRIMARY_MODEL_PREFIX",
        "PRIMARY_TEMPERATURE",
        "PRIMARY_TOP_P",
        "PRIMARY_MAX_TOKENS",
        "PRIMARY_EXTRA_BODY",
        "BACKUP_MODEL",
        "BACKUP_MODEL_PREFIX",
        "BACKUP_TEMPERATURE",
        "BACKUP_TOP_P",
        "BACKUP_MAX_TOKENS",
        "BACKUP_EXTRA_BODY",
    ):
        monkeypatch.delenv(var, raising=False)

    cfg = load_config()
    assert cfg.nvidia_base_url == "https://integrate.api.nvidia.com/v1"
    assert cfg.primary_model.base_url == "https://integrate.api.nvidia.com/v1"
    assert cfg.backup_model.base_url == "https://integrate.api.nvidia.com/v1"

    assert cfg.primary_model.base_model_id == "nvidia/nemotron-3.5-lightning-30b-a3b"
    assert cfg.primary_model.prefix == ""
    assert cfg.primary_model.effective_model_id == "nvidia/nemotron-3.5-lightning-30b-a3b"
    assert cfg.primary_model.temperature is None
    assert cfg.primary_model.top_p is None
    assert cfg.primary_model.max_tokens == 1024

    assert cfg.backup_model.base_model_id == "minimaxai/minimax-m3.1-flash"
    assert cfg.backup_model.prefix == ""
    assert cfg.backup_model.effective_model_id == "minimaxai/minimax-m3.1-flash"
    assert cfg.backup_model.temperature is None
    assert cfg.backup_model.top_p is None
    assert cfg.backup_model.max_tokens == 1024

    primary_payload = NVIDIAInferenceClient._build_request_kwargs(
        cfg.primary_model, [{"role": "user", "content": "Hello"}]
    )
    assert primary_payload == {
        "model": "nvidia/nemotron-3.5-lightning-30b-a3b",
        "messages": [{"role": "user", "content": "Hello"}],
        "stream": False,
        "max_tokens": 1024,
    }
    assert "stream_options" not in primary_payload
    assert "extra_body" not in primary_payload

    backup_payload = NVIDIAInferenceClient._build_request_kwargs(
        cfg.backup_model, [{"role": "user", "content": "Hello"}]
    )
    assert backup_payload == {
        "model": "minimaxai/minimax-m3.1-flash",
        "messages": [{"role": "user", "content": "Hello"}],
        "stream": False,
        "max_tokens": 1024,
    }


def test_nemotron_chat_template_kwargs_enable_thinking_passthrough(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(
        "BACKUP_EXTRA_BODY", '{"chat_template_kwargs": {"enable_thinking": false}}'
    )
    cfg = load_config()
    assert cfg.backup_model.extra_body == {"chat_template_kwargs": {"enable_thinking": False}}

    mock_openai = MagicMock()
    mock_openai.chat.completions.create.return_value = SimpleNamespace(
        id="chatcmpl-nem-think",
        choices=[
            SimpleNamespace(
                finish_reason="stop",
                message=SimpleNamespace(content="Direct answer without thinking."),
            )
        ],
        usage=SimpleNamespace(prompt_tokens=12, completion_tokens=6, total_tokens=18),
    )

    client = NVIDIAInferenceClient(
        api_key="nvapi-test-key",
        client_factory=lambda base_url, timeout: mock_openai,
    )
    res = client.chat_completion(
        cfg.backup_model,
        [{"role": "user", "content": "Summarize"}],
        extra_body={"chat_template_kwargs": {"custom_flag": True}},
    )

    assert res.content == "Direct answer without thinking."
    sent_kwargs = mock_openai.chat.completions.create.call_args.kwargs
    assert sent_kwargs["model"] == "minimaxai/minimax-m3.1-flash"
    assert sent_kwargs["max_tokens"] == 1024
    assert sent_kwargs["extra_body"] == {
        "chat_template_kwargs": {"enable_thinking": False, "custom_flag": True}
    }


def test_primary_glm_response_with_reasoning_and_usage() -> None:
    mock_openai = MagicMock()
    mock_openai.chat.completions.create.return_value = SimpleNamespace(
        id="chatcmpl-glm-1",
        choices=[
            SimpleNamespace(
                finish_reason="stop",
                message=SimpleNamespace(
                    content="Aarogya LLM is healthy.",
                    reasoning_content="Checking system intent concisely.",
                ),
            )
        ],
        usage=SimpleNamespace(
            prompt_tokens=18,
            completion_tokens=12,
            total_tokens=30,
            completion_tokens_details=SimpleNamespace(reasoning_tokens=5),
        ),
    )

    client = NVIDIAInferenceClient(
        api_key="nvapi-test-key",
        client_factory=lambda base_url, timeout: mock_openai,
    )
    model_cfg = ModelConfig(role="primary", base_model_id="z-ai/glm-5.3-flash")
    res = client.chat_completion(model_cfg, [{"role": "user", "content": "Status?"}])

    assert res.model_id == "z-ai/glm-5.3-flash"
    assert res.content == "Aarogya LLM is healthy."
    assert res.reasoning_content == "Checking system intent concisely."
    assert res.input_tokens == 18
    assert res.output_tokens == 12
    assert res.total_tokens == 30
    assert res.tokens_estimated is False
    assert res.usage_metadata["completion_tokens_details"]["reasoning_tokens"] == 5
    assert res.latency_ms >= 0.0


def test_backup_nemotron_success_and_estimated_tokens_fallback() -> None:
    mock_openai = MagicMock()
    mock_openai.chat.completions.create.return_value = SimpleNamespace(
        id="chatcmpl-nem-1",
        choices=[
            SimpleNamespace(
                finish_reason="stop",
                message=SimpleNamespace(content="Fallback response ready."),
            )
        ],
        usage=None,
    )

    client = NVIDIAInferenceClient(
        api_key="nvapi-test-key",
        client_factory=lambda base_url, timeout: mock_openai,
    )
    model_cfg = ModelConfig(
        role="backup",
        base_model_id="nvidia/nemotron-3.5-bolt-e4b",
        temperature=1.0,
        top_p=0.95,
        max_tokens=1024,
    )
    res = client.chat_completion(model_cfg, [{"role": "user", "content": "Ping"}])

    assert res.model_id == "nvidia/nemotron-3.5-bolt-e4b"
    assert res.base_model_id == "nvidia/nemotron-3.5-bolt-e4b"
    assert res.content == "Fallback response ready."
    assert res.tokens_estimated is True
    assert res.input_tokens > 0
    assert res.output_tokens > 0
    assert res.total_tokens == res.input_tokens + res.output_tokens


def test_streaming_measures_ttft_and_total_latency_separately() -> None:
    def chunk_generator():
        time.sleep(0.01)
        yield SimpleNamespace(
            id="stream-1",
            usage=None,
            choices=[
                SimpleNamespace(
                    finish_reason=None,
                    delta=SimpleNamespace(content=None, reasoning_content="Thinking... "),
                )
            ],
        )
        yield SimpleNamespace(
            id="stream-1",
            usage=None,
            choices=[SimpleNamespace(finish_reason=None, delta=SimpleNamespace(content="Hello "))],
        )
        time.sleep(0.02)
        yield SimpleNamespace(
            id="stream-1",
            usage=None,
            choices=[SimpleNamespace(finish_reason="stop", delta=SimpleNamespace(content="world"))],
        )
        # Final usage-only chunk with empty choices[]
        yield SimpleNamespace(
            id="stream-1",
            usage=SimpleNamespace(prompt_tokens=10, completion_tokens=4, total_tokens=14),
            choices=[],
        )

    mock_openai = MagicMock()
    mock_openai.chat.completions.create.return_value = chunk_generator()

    client = NVIDIAInferenceClient(
        api_key="nvapi-test-key",
        client_factory=lambda base_url, timeout: mock_openai,
    )
    model_cfg = ModelConfig(
        role="primary",
        base_model_id="z-ai/glm-5.3-flash",
        temperature=0.5,
        top_p=1.0,
        max_tokens=1024,
    )
    res = client.chat_completion(model_cfg, [{"role": "user", "content": "Hi"}], stream=True)

    assert res.content == "Hello world"
    assert res.reasoning_content == "Thinking... "
    assert res.finish_reason == "stop"
    assert res.ttft_ms is not None
    assert res.latency_ms >= res.ttft_ms
    assert res.tokens_estimated is False
    assert res.total_tokens == 14


def test_nemotron_streaming_with_dict_chunks_and_api_key_not_logged(caplog) -> None:
    def nemotron_stream():
        yield {
            "id": "stream-nem-1",
            "choices": [{"finish_reason": None, "delta": {"reasoning_content": "Step 1. "}}],
        }
        yield {
            "id": "stream-nem-1",
            "choices": [{"finish_reason": "stop", "delta": {"content": "Nemotron answer."}}],
            "usage": {"prompt_tokens": 15, "completion_tokens": 9, "total_tokens": 24},
        }

    mock_openai = MagicMock()
    mock_openai.chat.completions.create.return_value = nemotron_stream()

    secret_key = "nvapi-must-never-appear-in-logs-98765"
    client = NVIDIAInferenceClient(
        api_key=secret_key,
        client_factory=lambda base_url, timeout: mock_openai,
    )
    model_cfg = ModelConfig(
        role="backup",
        base_model_id="nvidia/nemotron-3.5-bolt-e4b",
        temperature=1.0,
        top_p=0.95,
        max_tokens=1024,
        extra_body={"chat_template_kwargs": {"enable_thinking": True}},
    )
    res = client.chat_completion(model_cfg, [{"role": "user", "content": "Hi"}], stream=True)

    assert res.model_id == "nvidia/nemotron-3.5-bolt-e4b"
    assert res.content == "Nemotron answer."
    assert res.reasoning_content == "Step 1. "
    assert res.input_tokens == 15
    assert res.output_tokens == 9
    assert res.total_tokens == 24
    assert res.tokens_estimated is False
    assert secret_key not in caplog.text


@pytest.mark.parametrize(
    ("exc_factory", "expected_type", "expected_status"),
    [
        (
            lambda: AuthenticationError(
                "Unauthorized", response=_make_httpx_response(401), body=None
            ),
            "auth_error",
            401,
        ),
        (
            lambda: NotFoundError(
                "Model not found", response=_make_httpx_response(404), body=None
            ),
            "invalid_request",
            404,
        ),
        (
            lambda: APITimeoutError(
                request=httpx.Request("POST", "https://integrate.api.nvidia.com/v1/chat/completions")
            ),
            "timeout",
            504,
        ),
        (
            lambda: RateLimitError(
                "Too many requests", response=_make_httpx_response(429), body=None
            ),
            "rate_limit",
            429,
        ),
        (
            lambda: InternalServerError(
                "Upstream error", response=_make_httpx_response(500), body=None
            ),
            "provider_error",
            500,
        ),
    ],
)
def test_provider_error_classification(exc_factory, expected_type: str, expected_status: int) -> None:
    mock_openai = MagicMock()
    mock_openai.chat.completions.create.side_effect = exc_factory()

    client = NVIDIAInferenceClient(
        api_key="nvapi-test-key",
        client_factory=lambda base_url, timeout: mock_openai,
    )
    model_cfg = ModelConfig(role="primary", base_model_id="z-ai/glm-5.3-flash")

    with pytest.raises(InferenceError) as exc_info:
        client.chat_completion(model_cfg, [{"role": "user", "content": "Test"}])

    assert exc_info.value.error_type == expected_type
    assert exc_info.value.http_status == expected_status


def test_missing_api_key_raises_auth_error() -> None:
    client = NVIDIAInferenceClient(api_key="")
    model_cfg = ModelConfig(role="primary", base_model_id="z-ai/glm-5.3-flash")
    with pytest.raises(InferenceError) as exc_info:
        client.chat_completion(model_cfg, [{"role": "user", "content": "Test"}])
    assert exc_info.value.error_type == "auth_error"
    assert exc_info.value.http_status == 401


def test_cost_tracker_unavailable_and_configured_calculations(tmp_path) -> None:
    pricing_file = tmp_path / "pricing.json"
    pricing_file.write_text(
        json.dumps(
            {
                "currency": "USD",
                "models": {
                    "z-ai/glm-5.3-flash": {
                        "input_price_per_1m_usd": None,
                        "output_price_per_1m_usd": None,
                        "source": "NVIDIA Build Prototyping",
                        "last_verified": "2026-12-15",
                    },
                    "nvidia/nemotron-3.5-bolt-e4b": {
                        "input_price_per_1m_usd": 0.10,
                        "output_price_per_1m_usd": 0.40,
                        "source": "Configured Reference",
                        "last_verified": "2026-12-15",
                    },
                },
            }
        ),
        encoding="utf-8",
    )
    tracker = CostTracker(pricing_file)

    unpriced = tracker.calculate_cost("z-ai/glm-5.3-flash", 1000, 500)
    assert unpriced.pricing_available is False
    assert unpriced.estimated_cost_usd is None
    assert unpriced.display_cost == "Pricing unavailable"

    # Resolves stg/ prefix to base entry when stg/ entry isn't separately defined
    priced = tracker.calculate_cost("stg/nvidia/nemotron-3.5-bolt-e4b", 1_000_000, 500_000)
    assert priced.pricing_available is True
    assert priced.estimated_cost_usd == pytest.approx(0.30)
    assert priced.display_cost == "$0.300000"
