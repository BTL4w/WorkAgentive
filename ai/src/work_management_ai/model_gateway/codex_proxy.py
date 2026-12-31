"""Local Codex Chat Completions transport for development and isolated tests."""

import logging
import re
from time import monotonic
from typing import cast

import httpx
from langchain_core.messages import AIMessage
from langchain_openai import ChatOpenAI
from pydantic import SecretStr

from work_management_ai.model_gateway.contracts import ModelUsage
from work_management_ai.model_gateway.errors import ModelInvalidOutputError

logger = logging.getLogger(__name__)
DEFAULT_URL = "http://127.0.0.1:8080/v1"
LUNA = "gpt-6-luna"
TERRA = "gpt-6.1-terra"


def validate_proxy_url(url: str) -> str:
    match = re.fullmatch(
        r"http://(?:127\.0\.0\.1|localhost|host\.docker\.internal):([1-9]\d{0,4})/v1", url, re.ASCII
    )
    if not match or int(match[1]) > 65535:
        raise ValueError("Codex Proxy requires a local HTTP endpoint with explicit port and /v1")
    return url


def proxy_client(url: str) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        base_url=validate_proxy_url(url), trust_env=False, follow_redirects=False
    )


def create_codex_chat_model(
    *,
    model_name: str,
    api_key: SecretStr,
    timeout_seconds: float,
    use_responses_api: bool,
    client: httpx.AsyncClient,
    max_output_tokens: int | None = None,
) -> ChatOpenAI:
    if (
        use_responses_api
        or model_name not in (LUNA, TERRA)
        or not api_key.get_secret_value().strip()
    ):
        raise ValueError("Invalid Codex Proxy configuration")
    return ChatOpenAI(
        model=model_name,
        api_key=api_key,
        base_url=str(client.base_url),
        http_async_client=client,
        timeout=timeout_seconds,
        max_retries=0,
        max_completion_tokens=max_output_tokens,
        use_responses_api=False,
        reasoning_effort="low",
        store=False,
    )


def proxy_usage(model: str, message: object, cap: int | None, started: float) -> ModelUsage:
    """Record T43 Standard estimates separately from provider-reported USD."""
    if not isinstance(message, AIMessage):
        raise ModelInvalidOutputError("invalid Codex Proxy response")
    # The SDK may expose the final SSE counts only under response_metadata.
    counts = message.response_metadata.get("token_usage")
    if isinstance(counts, dict):
        wire = cast(dict[str, object], counts)
        prompt, completion = wire.get("prompt_tokens"), wire.get("completion_tokens")
    elif message.usage_metadata:
        prompt = message.usage_metadata["input_tokens"]
        completion = message.usage_metadata["output_tokens"]
    else:
        prompt = completion = None
    if type(prompt) is not int or type(completion) is not int or min(prompt, completion) <= 0:
        raise ModelInvalidOutputError("missing Codex Proxy token counts")
    usage = ModelUsage(prompt, completion)
    # Cached input is counted at full price. These are estimates, never ledger entries.
    rate = 2.5 if model == LUNA else 25.0
    credits = (usage.input_tokens + 5 * usage.output_tokens) * rate / 1_000_000
    logger.info(
        "Codex Proxy model=%s latency_ms=%d input_tokens=%d output_tokens=%d "
        "estimated_credits=%.7f",
        model,
        round((monotonic() - started) * 1000),
        usage.input_tokens,
        usage.output_tokens,
        credits,
    )
    # The proxy may drop max_completion_tokens. Reject before returning a decision to the runner.
    if cap is not None and usage.output_tokens > cap:
        raise ModelInvalidOutputError(
            "Codex Proxy exceeded output limit", reason="output_limit", usage=usage
        )
    if any(message.response_metadata.get(k) not in (None, model) for k in ("model", "model_name")):
        raise ModelInvalidOutputError("Codex Proxy returned a different model", usage=usage)
    return usage
