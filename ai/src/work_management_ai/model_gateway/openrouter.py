"""OpenRouter Chat Completions transport for the typed model gateways."""

from typing import cast, override

from langchain_core.language_models import LanguageModelInput
from langchain_openai import ChatOpenAI
from pydantic import SecretStr

from work_management_ai.model_gateway.contracts import ReasoningEffort


class _OpenRouterChatOpenAI(ChatOpenAI):
    @override
    def _get_request_payload(
        self,
        input_: LanguageModelInput,
        *,
        stop: list[str] | None = None,
        **kwargs: object,
    ) -> dict[str, object]:
        payload = cast(
            dict[str, object],
            super()._get_request_payload(input_, stop=stop, **kwargs),  # pyright: ignore[reportUnknownMemberType]
        )
        if "max_completion_tokens" in payload:
            payload["max_tokens"] = payload.pop("max_completion_tokens")
        # OpenRouter enables parallel calls by default. Sending the hint explicitly
        # excludes tool-capable endpoints that do not advertise it under require_parameters.
        payload.pop("parallel_tool_calls", None)
        return payload


def routing_options(
    openrouter_endpoint: str, reasoning_effort: ReasoningEffort
) -> dict[str, object]:
    routing: dict[str, object] = {
        "require_parameters": True,
        "data_collection": "deny",
        "zdr": True,
    }
    if endpoint := openrouter_endpoint.strip():
        routing["only"] = [endpoint]

    reasoning: dict[str, object] = {"enabled": False}
    if reasoning_effort == "on":
        reasoning = {"enabled": True, "exclude": True}
    elif reasoning_effort != "off":
        reasoning = {"effort": reasoning_effort, "exclude": True}

    return {"provider": routing, "reasoning": reasoning}


def create_openrouter_chat_model(
    *,
    model_name: str,
    api_key: SecretStr,
    timeout_seconds: float,
    use_responses_api: bool,
    max_output_tokens: int | None = None,
    openrouter_endpoint: str = "",
    reasoning_effort: ReasoningEffort = "off",
) -> _OpenRouterChatOpenAI:
    return _OpenRouterChatOpenAI(
        model=model_name,
        api_key=api_key,
        base_url="https://openrouter.ai/api/v1",
        timeout=timeout_seconds,
        max_retries=0,
        max_completion_tokens=max_output_tokens,
        use_responses_api=use_responses_api,
        extra_body=routing_options(openrouter_endpoint, reasoning_effort),
    )
