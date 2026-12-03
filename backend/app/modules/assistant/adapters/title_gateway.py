"""Deterministic model fixture for conversation naming in mock mode."""

from pydantic import BaseModel

from work_management_ai.conversation_title import fallback_title
from work_management_ai.model_gateway.contracts import (
    StructuredModelRequest,
    StructuredModelResponse,
)


class MockTitleGateway:
    async def generate_structured[OutputT: BaseModel](
        self, request: StructuredModelRequest[OutputT]
    ) -> StructuredModelResponse[OutputT]:
        return StructuredModelResponse(
            parsed=request.output_schema.model_validate(
                {
                    "title": fallback_title(request.messages[-1].content),
                }
            ),
            model_ref="mock:conversation-title-v1",
        )
