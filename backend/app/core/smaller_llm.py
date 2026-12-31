"""Structured model gateway for lightweight application tasks."""

from pydantic import BaseModel

from app.core.config import Settings
from work_management_ai.model_gateway.contracts import (
    ModelGateway,
    StructuredModelRequest,
    StructuredModelResponse,
)
from work_management_ai.model_gateway.errors import ModelUnavailableError
from work_management_ai.model_gateway.structured_output import StructuredOutputGateway


class DisabledSmallerLLMGateway:
    async def generate_structured[OutputT: BaseModel](
        self, request: StructuredModelRequest[OutputT]
    ) -> StructuredModelResponse[OutputT]:
        raise ModelUnavailableError("smaller LLM is not configured")


def build_smaller_llm_gateway(settings: Settings) -> ModelGateway:
    provider = settings.ai_provider
    api_key = settings.main_model_api_key
    if provider == "codex_proxy" and api_key is not None:
        return StructuredOutputGateway(
            model_name=settings.ai_smaller_llm_model,
            api_key=api_key,
            provider=provider,
            codex_proxy_url=settings.codex_proxy_url,
        )
    if provider not in ("openai", "openrouter") or api_key is None:
        return DisabledSmallerLLMGateway()

    model = settings.ai_smaller_llm_model.strip()
    if not model and provider == "openai":
        model = "gpt-4o-mini"
    if not model:
        return DisabledSmallerLLMGateway()

    return StructuredOutputGateway(model_name=model, api_key=api_key, provider=provider)
