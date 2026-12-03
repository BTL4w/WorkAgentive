"""Capture evaluation usage and safe gateway diagnostics."""

from pydantic import BaseModel, ConfigDict

from work_management_ai.model_gateway.contracts import (
    ModelGateway,
    ModelUsage,
    StructuredModelRequest,
    StructuredModelResponse,
)
from work_management_ai.model_gateway.errors import ModelGatewayError, ModelInvalidOutputError


class ObservedModelFailure(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    invocation_key: str
    error_type: str
    schema_issues: tuple[tuple[str, str], ...] = ()


class ObservedGateway:
    def __init__(self, gateway: ModelGateway) -> None:
        self.gateway = gateway
        self.calls = 0
        self.inputs = 0
        self.outputs = 0
        self.usage_known = True
        self.cost_usd = 0.0
        self.cost_known = True
        self.refs: list[str] = []
        self.failures: list[ObservedModelFailure] = []

    def _record_usage(self, usage: ModelUsage | None) -> None:
        if usage is None:
            self.usage_known = self.cost_known = False
            return
        self.inputs += usage.input_tokens
        self.outputs += usage.output_tokens
        if usage.cost_usd is None:
            self.cost_known = False
        else:
            self.cost_usd += usage.cost_usd

    async def generate_structured[T: BaseModel](
        self, request: StructuredModelRequest[T]
    ) -> StructuredModelResponse[T]:
        self.calls += 1
        try:
            response = await self.gateway.generate_structured(request)
        except ModelGatewayError as error:
            invalid_output = error if isinstance(error, ModelInvalidOutputError) else None
            self._record_usage(invalid_output.usage if invalid_output else None)
            self.failures.append(
                ObservedModelFailure(
                    invocation_key=request.invocation_key,
                    error_type=type(error).__name__,
                    schema_issues=invalid_output.schema_issues if invalid_output else (),
                )
            )
            raise
        self.refs.append(response.model_ref)
        self._record_usage(response.usage)
        return response
