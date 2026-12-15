"""Phase 1 smoke tests verifying environment template and installed dependencies."""

from importlib.metadata import version
from pathlib import Path


def test_core_dependencies_importable() -> None:
    import dotenv
    import flask
    import flask_cors
    import openai
    import opentelemetry.sdk.trace
    import prometheus_client
    import pydantic

    assert int(version("pydantic").split(".")[0]) >= 2
    assert version("flask")
    assert version("openai")
    assert version("prometheus-client")
    assert dotenv is not None
    assert flask is not None
    assert flask_cors is not None
    assert openai is not None
    assert prometheus_client is not None
    assert opentelemetry.sdk.trace is not None


def test_env_example_has_required_model_and_observability_keys() -> None:
    env_example = Path(__file__).resolve().parents[2] / ".env.example"
    assert env_example.exists()
    content = env_example.read_text(encoding="utf-8")
    required_entries = [
        "NVIDIA_API_KEY=",
        "NVIDIA_BASE_URL=https://integrate.api.nvidia.com/v1",
        "PRIMARY_MODEL=nvidia/nemotron-3.5-lightning-30b-a3b",
        "PRIMARY_MODEL_PREFIX=",
        "PRIMARY_MAX_TOKENS=1024",
        "BACKUP_MODEL=minimaxai/minimax-m3.1-flash",
        "BACKUP_MODEL_PREFIX=",
        "BACKUP_MAX_TOKENS=1024",
        "LATENCY_THRESHOLD_SECONDS=5.0",
        "ERROR_RATE_THRESHOLD=0.20",
        "COOLDOWN_SECONDS=60",
        "RECOVERY_SUCCESS_COUNT=3",
    ]
    for entry in required_entries:
        assert entry in content, f"Missing {entry} in .env.example"
