"""Optional local prompt measurement for a verified, fixed native model route."""

from collections.abc import Callable
from dataclasses import dataclass

from pydantic import BaseModel

from work_management_ai.model_gateway.contracts import ModelUsage
from work_management_ai.model_gateway.tool_contracts import ToolModelRequest
from work_management_ai.runtime.run_budget import RemainingBudget


@dataclass(frozen=True)
class RequestCapacity:
    fits: bool
    headroom: int
    run_exhausted: bool


def request_capacity(
    count: int | None,
    *,
    remaining: RemainingBudget,
    window: int,
    reserved_output: int,
    margin: int,
    request_limit: int,
) -> RequestCapacity | None:
    """All units are tokens. Unknown input is distinct from a measured zero."""
    if count is None:
        return None
    request_cap = max(0, min(request_limit, window - reserved_output - margin))
    cap = request_cap
    if remaining.input_tokens_limited:
        cap = min(cap, remaining.available.input_tokens)
    return RequestCapacity(count <= cap, max(0, cap - count), cap < count <= request_cap)


class MeasurementUnavailable(RuntimeError):
    """Discard the candidate and project again with the original byte bound."""


@dataclass
class RequestBudget[T: BaseModel]:
    """Only trusted runtime code can supply a counter bound to the selected route."""

    model_ref: str
    window: int
    reserved_output: int
    margin: int
    count_input: Callable[[ToolModelRequest[T]], int | None]
    disabled_reason: str | None = None
    # The runtime pin can be bare while the gateway reports a provider-qualified ID.
    response_model_ref: str | None = None

    def enabled_for(self, model_ref: str) -> bool:
        return (
            self.disabled_reason is None
            and bool(model_ref)
            and self.model_ref == model_ref
            and self.window > 0
            and self.reserved_output > 0
            and self.margin >= 0
        )

    def measure(self, request: ToolModelRequest[T]) -> int:
        if self.disabled_reason is None:
            try:
                count = self.count_input(request)
            except Exception:
                count = None
            if type(count) is int and count >= 0:
                return count
            self.disabled_reason = "COUNTER_UNAVAILABLE"
        raise MeasurementUnavailable

    def capacity(
        self, count: int, remaining: RemainingBudget, request_limit: int
    ) -> RequestCapacity:
        result = request_capacity(
            count,
            remaining=remaining,
            window=self.window,
            reserved_output=self.reserved_output,
            margin=self.margin,
            request_limit=request_limit,
        )
        assert result is not None
        return result

    def observe(
        self, count: int, usage: ModelUsage | None, *, model_ref: str | None = None
    ) -> None:
        if model_ref is not None and model_ref != (self.response_model_ref or self.model_ref):
            self.disabled_reason = "MODEL_CHANGED"
        elif usage is not None and abs(usage.input_tokens - count) > self.margin:
            self.disabled_reason = "COUNTER_DRIFT"
