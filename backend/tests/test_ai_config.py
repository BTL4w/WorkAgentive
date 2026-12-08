"""AI runtime configuration validation tests."""

from pathlib import Path
from typing import Literal

import pytest
from pydantic import SecretStr, ValidationError

from app.core.config import Settings


def test_ai_configuration_defaults_to_disabled_without_credentials() -> None:
    settings = Settings(environment="test")

    assert settings.ai_provider == "disabled"
    assert settings.ai_model == ""
    assert settings.openai_api_key is None
    assert settings.openrouter_reasoning_by_policy is None
    assert settings.langsmith_tracing is False
    assert settings.langsmith_api_key is None
    assert settings.ai_raw_context_retention_days == 30
    assert settings.ai_redacted_trace_retention_days == 90


def test_mock_provider_is_valid_without_external_credentials() -> None:
    settings = Settings(environment="local", ai_provider="mock")

    assert settings.ai_provider == "mock"
    assert settings.openai_api_key is None


def test_openrouter_selects_separate_main_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPEN_ROUTER_API", "router-test-key")
    monkeypatch.setenv("APP_OPENROUTER_ENDPOINT", "sail-research/fp4")
    settings = Settings(
        environment="local",
        ai_provider="openrouter",
        ai_model="deepseek/deepseek-v4.1-flash-1017",
        openai_api_key=SecretStr("title-test-key"),
    )

    assert settings.main_model_api_key == SecretStr("router-test-key")
    assert settings.openrouter_endpoint == "sail-research/fp4"
    assert settings.openai_api_key == SecretStr("title-test-key")


def test_openrouter_loads_reasoning_by_model_policy(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.modules.assistant.adapters import tool_loop_runtime
    from app.modules.planning_runs.adapters import ai_runtime

    monkeypatch.setenv(
        "APP_OPENROUTER_REASONING_BY_POLICY",
        '{"structured_proposal_only":"low","native_tool_calling":"off"}',
    )
    settings = Settings(
        ai_provider="openrouter", ai_model="test-model", openrouter_api_key=SecretStr("router-test")
    )
    expected = {
        "structured_proposal_only": "low",
        "native_tool_calling": "off",
    }
    assert settings.openrouter_reasoning_by_policy == expected
    captured: list[object] = []

    def create_gateway(**kwargs: object) -> object:
        captured.append(kwargs["openrouter_reasoning_by_policy"])
        return object()

    monkeypatch.setattr(ai_runtime, "StructuredOutputGateway", create_gateway)
    monkeypatch.setattr(tool_loop_runtime, "ChatCompletionsToolGateway", create_gateway)
    ai_runtime.build_model_gateway(settings)
    tool_loop_runtime.build_native_gateway(settings)
    assert captured == [expected, expected]

    monkeypatch.setenv("APP_OPENROUTER_REASONING_BY_POLICY", '{"native_tool_calling":"typo"}')
    with pytest.raises(ValidationError, match="openrouter_reasoning_by_policy"):
        Settings()


@pytest.mark.parametrize(
    ("provider", "expected_model", "expected_key"),
    [
        ("openai", "gpt-4o-mini", "openai-test-key"),
        ("openrouter", "other/smaller-model", "router-test-key"),
    ],
)
def test_smaller_llm_builds_a_separate_model_with_the_selected_provider(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    provider: Literal["openai", "openrouter"],
    expected_model: str,
    expected_key: str,
) -> None:
    from app.core import smaller_llm

    monkeypatch.chdir(tmp_path)
    settings = Settings(
        ai_provider=provider,
        ai_model="main-model",
        ai_smaller_llm_model="other/smaller-model" if provider == "openrouter" else "",
        openai_api_key=SecretStr("openai-test-key"),
        openrouter_api_key=SecretStr("router-test-key"),
        openrouter_endpoint="main-model-endpoint",
    )
    captured: dict[str, object] = {}

    def create_gateway(**kwargs: object) -> object:
        captured.update(kwargs)
        return object()

    monkeypatch.setattr(smaller_llm, "StructuredOutputGateway", create_gateway)

    smaller_llm.build_smaller_llm_gateway(settings)

    assert captured == {
        "model_name": expected_model,
        "api_key": SecretStr(expected_key),
        "provider": provider,
    }


@pytest.mark.asyncio
async def test_openrouter_without_a_smaller_model_uses_title_fallback(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from app.core.smaller_llm import build_smaller_llm_gateway
    from work_management_ai.conversation_title import fallback_title, generate_title

    monkeypatch.chdir(tmp_path)
    settings = Settings(
        ai_provider="openrouter",
        ai_model="main-model",
        ai_smaller_llm_model="",
        openai_api_key=SecretStr("openai-test-key"),
        openrouter_api_key=SecretStr("router-test-key"),
    )
    message = "Track progress on the migration"
    title = await generate_title(build_smaller_llm_gateway(settings), message=message, locale="en")

    assert title.fallback is True
    assert title.title == fallback_title(message)


@pytest.mark.parametrize(
    ("model", "api_key"),
    [
        ("", SecretStr("provided-key")),
        ("gpt-planning", None),
    ],
)
def test_production_openai_requires_model_and_api_key(
    model: str,
    api_key: SecretStr | None,
) -> None:
    with pytest.raises(ValidationError, match="OpenAI production configuration"):
        Settings(
            environment="production",
            session_secure_cookie=True,
            ai_provider="openai",
            ai_model=model,
            openai_api_key=api_key,
        )


def test_production_openai_accepts_complete_configuration() -> None:
    settings = Settings(
        environment="production",
        session_secure_cookie=True,
        ai_provider="openai",
        ai_model="gpt-planning",
        openai_api_key=SecretStr("provided-key"),
    )

    assert settings.openai_api_key is not None
    assert settings.openai_api_key.get_secret_value() == "provided-key"


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("ai_raw_context_retention_days", 31),
        ("ai_redacted_trace_retention_days", 91),
        ("ai_raw_context_retention_days", -1),
        ("ai_redacted_trace_retention_days", -1),
    ],
)
def test_ai_retention_cannot_exceed_policy(field: str, value: int) -> None:
    with pytest.raises(ValidationError):
        Settings(**{field: value})  # type: ignore[arg-type]


def test_ai_validation_errors_do_not_reveal_secrets() -> None:
    secret = "highly-sensitive-provider-key"

    with pytest.raises(ValidationError) as captured:
        Settings(
            environment="production",
            session_secure_cookie=True,
            ai_provider="openai",
            ai_model="",
            openai_api_key=SecretStr(secret),
        )

    assert secret not in str(captured.value)
