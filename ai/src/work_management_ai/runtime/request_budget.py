"""Optional local prompt measurement for a verified, fixed native model route."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel

from work_management_ai.model_gateway.contracts import ModelUsage
from work_management_ai.model_gateway.tool_contracts import ToolModelRequest
from work_management_ai.runtime.run_budget import RemainingBudget

type CounterFailure = Literal[
    "MODEL_CHANGED", "USAGE_UNAVAILABLE", "COUNTER_DRIFT", "COUNTER_UNAVAILABLE"
]
type ProfileVersion = Literal["1017-v1", "1214-auto-observe-v1"]
type TokenLimit = Literal["request_tokens", "run_tokens"]


@dataclass(frozen=True)
class MeasurementProfile:
    version: ProfileVersion
    provider: str
    model: str
    endpoint: str | None
    revision: str
    tokenizer_sha256: str
    template_sha256: str
    policy: str
    effort: str
    request_format: str
    window: int
    max_output_tokens: int | None
    reserved_output: int | None
    margin: int | None


@dataclass(frozen=True)
class RequestCapacity:
    fits: bool
    headroom: int
    run_exhausted: bool
    input_tokens: int
    request_limit_tokens: int
    run_remaining_tokens: int | None
    effective_limit_tokens: int
    reasons: tuple[TokenLimit, ...]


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
    balance = remaining.available.input_tokens if remaining.input_tokens_limited else None
    cap = min(request_cap, balance) if balance is not None else request_cap
    reasons: list[TokenLimit] = []
    if count > request_cap:
        reasons.append("request_tokens")
    if balance is not None and count > balance:
        reasons.append("run_tokens")
    return RequestCapacity(
        fits=not reasons,
        headroom=max(0, cap - count),
        run_exhausted=reasons == ["run_tokens"],
        input_tokens=count,
        request_limit_tokens=request_cap,
        run_remaining_tokens=balance,
        effective_limit_tokens=cap,
        reasons=tuple(reasons),
    )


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
    disabled_reason: CounterFailure | None = None
    # The runtime pin can be bare while the gateway reports a provider-qualified ID.
    response_model_ref: str | None = None

    profile: MeasurementProfile | None = None

    def enabled_for(self, model_ref: str) -> bool:
        return (
            self.disabled_reason is None
            and bool(model_ref)
            and self.model_ref == model_ref
            and self.window > 0
            and self.reserved_output > 0
            and self.margin >= 0
            and (
                self.profile is None
                or (
                    self.profile.model == model_ref
                    and self.profile.window == self.window
                    and self.profile.margin == self.margin
                    and self.profile.reserved_output == self.reserved_output
                    and bool(self.profile.endpoint)
                )
            )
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
        self,
        count: int,
        usage: ModelUsage | None,
        *,
        model_ref: str | None = None,
        model_changed: bool = False,
    ) -> None:
        if model_changed or (
            model_ref is not None and model_ref != (self.response_model_ref or self.model_ref)
        ):
            self.disabled_reason = "MODEL_CHANGED"
        elif usage is None:
            self.disabled_reason = "USAGE_UNAVAILABLE"
        elif abs(usage.input_tokens - count) > self.margin:
            self.disabled_reason = "COUNTER_DRIFT"
