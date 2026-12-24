"""Candidate wrapper tests: reservations precede every physical provider attempt."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from pydantic import BaseModel

from work_management_ai.model_gateway.contracts import (
    ModelMessage,
    ModelUsage,
    StructuredModelRequest,
    StructuredModelResponse,
)
from work_management_ai.model_gateway.errors import ModelEmptyResponseError, ModelInvalidInputError
from work_management_ai.model_gateway.tool_contracts import (
    ToolItem,
    ToolModelRequest,
    ToolModelResponse,
)
from work_management_ai.runtime.run_budget import (
    BudgetedToolLoopGateway,
    BudgetReceipt,
    CandidateBudget,
    ChildAllocation,
    RemainingBudget,
    UsageReservation,
    candidate_budget,
)
from work_management_ai.runtime.tool_loop_contracts import (
    RunLease,
    RunScope,
    ToolLoopLimits,
    ToolLoopUsage,
)


class Answer(BaseModel):
    text: str


@dataclass(frozen=True)
class CapturedCall:
    timeout_seconds: float
    max_output_tokens: int | None


class Provider:
    def __init__(self):
        self.calls: list[CapturedCall] = []
        self.usage: ModelUsage | None = ModelUsage(input_tokens=20, output_tokens=4)

    async def generate_structured[T: BaseModel](
        self, request: StructuredModelRequest[T]
    ) -> StructuredModelResponse[T]:
        self.calls.append(CapturedCall(request.timeout_seconds, request.max_output_tokens))
        return StructuredModelResponse(
            parsed=request.output_schema.model_validate({"text": "ok"}),
            model_ref="fixture",
            usage=self.usage,
        )

    async def generate_step[T: BaseModel](
        self, request: ToolModelRequest[T]
    ) -> ToolModelResponse[T]:
        self.calls.append(CapturedCall(request.timeout_seconds, request.max_output_tokens))
        return ToolModelResponse(
            final=request.response_schema.model_validate({"text": "ok"}),
            model_ref="fixture",
            usage=self.usage,
        )


class Budget:
    def __init__(self, scope: RunScope, lease: RunLease):
        self.scope, self.lease = scope, lease
        self.reservations: list[UsageReservation] = []
        self.settlements: list[ModelUsage | None] = []
        self.reject = False

    async def recover_tool(
        self,
        scope: RunScope,
        operation_id: UUID,
        *,
        lease: RunLease,
        interval_id: UUID,
        allocation_id: UUID | None,
    ) -> BudgetReceipt:
        reservation = next(r for r in self.reservations if r.operation_id == operation_id)
        return BudgetReceipt(scope=scope, lease=lease, reservation=reservation, replayed=True)

    async def remaining(self, scope: RunScope) -> RemainingBudget:
        return RemainingBudget(
            usage=ToolLoopUsage(),
            available=ToolLoopUsage(input_tokens=48000, output_tokens=8000),
        )

    async def reserve(
        self, scope: RunScope, reservation: UsageReservation, *, lease: RunLease
    ) -> BudgetReceipt:
        if self.reject:
            raise ValueError("BUDGET_EXHAUSTED")
        self.reservations.append(reservation)
        return BudgetReceipt(scope=scope, lease=lease, reservation=reservation)

    async def settle(
        self, scope: RunScope, receipt: BudgetReceipt, usage: ModelUsage | None
    ) -> None:
        self.settlements.append(usage)

    async def allocate_child(
        self, scope: RunScope, allocation: ChildAllocation, *, lease: RunLease
    ) -> ChildAllocation:
        return allocation

    async def close_child(self, scope: RunScope, allocation_id: UUID, *, lease: RunLease) -> None:
        pass


@pytest.fixture
def binding() -> tuple[CandidateBudget, Budget]:
    scope = RunScope(**{key: uuid4() for key in RunScope.model_fields})
    lease = RunLease(
        scope=scope,
        lease_id=uuid4(),
        job_id=uuid4(),
        worker_id="w",
        fencing_token=1,
        expires_at=datetime.now(UTC) + timedelta(seconds=60),
    )
    store = Budget(scope, lease)
    return CandidateBudget(scope=scope, lease=lease, store=store, interval_id=uuid4()), store


def request() -> StructuredModelRequest[Answer]:
    return StructuredModelRequest(
        invocation_key="same-key",
        messages=(ModelMessage(role="user", content="hello"),),
        output_schema=Answer,
        timeout_seconds=60,
        max_output_tokens=100,
    )


@pytest.mark.asyncio
async def test_legacy_is_noop_outside_candidate():
    provider = Provider()
    gateway = BudgetedToolLoopGateway(provider, native=provider)
    await gateway.generate_structured(request())
    assert len(provider.calls) == 1
    assert provider.calls[0].max_output_tokens == 100


@pytest.mark.asyncio
@pytest.mark.parametrize("native", [False, True])
async def test_candidate_reserves_calls_and_records_actual_tokens(
    binding: tuple[CandidateBudget, Budget], native: bool
):
    context, store = binding
    provider = Provider()
    provider.usage = ModelUsage(input_tokens=96000, output_tokens=12000)
    gateway = BudgetedToolLoopGateway(provider, native=provider)
    with candidate_budget(context):
        if native:
            await gateway.generate_step(
                ToolModelRequest(
                    invocation_key="n",
                    items=(ToolItem(kind="message", role="user", content="hello"),),
                    tools=(),
                    response_schema=Answer,
                    max_output_tokens=None,
                )
            )
        else:
            await gateway.generate_structured(request())
    assert len(store.reservations) == len(provider.calls) == 1
    assert store.reservations[0].input_tokens == store.reservations[0].output_tokens == 0
    assert provider.calls[0].max_output_tokens is None
    assert provider.calls[0].timeout_seconds <= 30
    assert store.settlements == [provider.usage]


@pytest.mark.asyncio
async def test_denial_precedes_provider(binding: tuple[CandidateBudget, Budget]):
    context, store = binding
    store.reject = True
    provider = Provider()
    with candidate_budget(context), pytest.raises(ValueError, match="BUDGET_EXHAUSTED"):
        await BudgetedToolLoopGateway(provider).generate_structured(request())
    assert provider.calls == []


@pytest.mark.asyncio
async def test_unknown_usage_and_distinct_physical_attempts(
    binding: tuple[CandidateBudget, Budget],
):
    context, store = binding
    provider = Provider()
    provider.usage = None
    with candidate_budget(context):
        gateway = BudgetedToolLoopGateway(provider)
        await gateway.generate_structured(request())
        await gateway.generate_structured(request())
    assert store.settlements == [None, None]
    assert store.reservations[0].operation_id != store.reservations[1].operation_id


def test_limits_still_match_approved_caps():
    assert ToolLoopLimits().model_dump() == dict(
        root_model_requests=8,
        total_model_requests=24,
        total_tool_calls=12,
        handoffs=6,
        input_tokens=48000,
        output_tokens=8000,
        segments=4,
        segment_seconds=180,
        active_seconds=720,
        retry_per_invocation=1,
        repair_per_response=1,
    )
    with pytest.raises(ValueError):
        UsageReservation(kind="MODEL", input_tokens=0, output_tokens=100, interval_id=uuid4())


@pytest.mark.asyncio
async def test_media_can_enter_provider_without_token_estimate(
    binding: tuple[CandidateBudget, Budget],
):
    from dataclasses import replace

    from work_management_ai.model_gateway.contracts import ModelImagePart

    context, store = binding
    provider = Provider()
    media = replace(
        request(),
        messages=(
            ModelMessage(
                role="user",
                content="image",
                images=(
                    ModelImagePart(
                        mime_type="image/png",
                        data=b"\x89PNG\r\n\x1a\nfixture",
                        source_ref="authorized-fixture",
                    ),
                ),
            ),
        ),
    )
    with candidate_budget(context):
        await BudgetedToolLoopGateway(provider).generate_structured(media)
    assert len(provider.calls) == len(store.reservations) == 1


@pytest.mark.asyncio
async def test_replayed_receipt_does_not_call_provider(binding: tuple[CandidateBudget, Budget]):
    class ReplayingBudget(Budget):
        async def reserve(
            self, scope: RunScope, reservation: UsageReservation, *, lease: RunLease
        ) -> BudgetReceipt:
            receipt = await super().reserve(scope, reservation, lease=lease)
            return receipt.model_copy(update={"replayed": True})

    from dataclasses import replace

    context, _ = binding
    replay = ReplayingBudget(context.scope, context.lease)
    provider = Provider()
    with (
        candidate_budget(replace(context, store=replay)),
        pytest.raises(ValueError, match="MODEL_ATTEMPT_ALREADY_RESERVED"),
    ):
        await BudgetedToolLoopGateway(provider).generate_structured(request())
    assert provider.calls == []


@pytest.mark.asyncio
async def test_invalid_timeout_denied_before_reservation(binding: tuple[CandidateBudget, Budget]):
    from dataclasses import replace

    context, store = binding
    provider = Provider()
    with candidate_budget(context), pytest.raises(ModelInvalidInputError):
        await BudgetedToolLoopGateway(provider).generate_structured(
            replace(request(), timeout_seconds=float("nan"))
        )
    assert store.reservations == provider.calls == []


@pytest.mark.parametrize(
    "limited,left,count,reserve,expected",
    [
        (False, 0, 20000, 4000, (True, 7000)),
        (True, 21000, 20000, 4000, (True, 1000)),
        (True, 0, 1, 4000, (False, 0)),
        (False, 0, 27000, 4000, (True, 0)),
        (False, 0, 27001, 4000, (False, 0)),
        (False, 0, 1, 33000, (False, 0)),
        (False, 0, None, 4000, None),
        (False, 0, 0, 4000, (True, 27000)),
    ],
)
def test_request_budget_uses_only_enforced_limits(
    limited: bool, left: int, count: int | None, reserve: int, expected: tuple[bool, int] | None
) -> None:
    from work_management_ai.runtime.request_budget import request_capacity

    rem = RemainingBudget(
        available=ToolLoopUsage(input_tokens=left),
        usage=ToolLoopUsage(),
        input_tokens_limited=limited,
    )
    result = request_capacity(
        count,
        remaining=rem,
        window=32000,
        reserved_output=reserve,
        margin=1000,
        request_limit=30000,
    )
    assert (None if result is None else (result.fits, result.headroom)) == expected


@pytest.mark.parametrize(
    ("reported", "tokens", "disabled"),
    [
        ("openrouter:demo", 1512, None),
        ("openrouter:demo", 1513, "COUNTER_DRIFT"),
        ("openai:demo", 1000, "MODEL_CHANGED"),
        ("openrouter:other", 1000, "MODEL_CHANGED"),
    ],
)
def test_route_uses_configured_gateway_identity(
    reported: str, tokens: int, disabled: str | None
) -> None:
    from work_management_ai.runtime.request_budget import RequestBudget

    policy = RequestBudget[Answer](
        "demo", 32000, 4000, 512, lambda _: 1000, response_model_ref="openrouter:demo"
    )
    assert policy.enabled_for("demo") and not policy.enabled_for("openrouter:demo")
    policy.observe(1000, ModelUsage(tokens, 1), model_ref=reported)
    assert policy.disabled_reason == disabled
    assert policy.enabled_for("demo") == (disabled is None)


@pytest.mark.asyncio
async def test_cancelled_native_request_settles_once_without_inventing_usage(
    binding: tuple[CandidateBudget, Budget],
) -> None:
    import asyncio

    context, store = binding
    started = asyncio.Event()

    class SlowProvider(Provider):
        async def generate_step[T: BaseModel](
            self, request: ToolModelRequest[T]
        ) -> ToolModelResponse[T]:
            started.set()
            await asyncio.Event().wait()
            raise AssertionError("unexpected completion")

    provider = SlowProvider()
    gateway = BudgetedToolLoopGateway(provider, native=provider)
    with candidate_budget(context):
        task = asyncio.create_task(
            gateway.generate_step(
                ToolModelRequest(
                    invocation_key="interrupted",
                    items=(ToolItem(kind="message", role="user", content="hello"),),
                    tools=(),
                    response_schema=Answer,
                )
            )
        )
        await asyncio.wait_for(started.wait(), timeout=2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert len(store.reservations) == 1
    assert store.settlements == [None]


@pytest.mark.asyncio
async def test_empty_completion_settles_actual_usage(binding: tuple[CandidateBudget, Budget]):
    context, store = binding

    class EmptyProvider(Provider):
        async def generate_step[T: BaseModel](
            self, request: ToolModelRequest[T]
        ) -> ToolModelResponse[T]:
            raise ModelEmptyResponseError("no decision", usage=ModelUsage(42, 0))

    provider = EmptyProvider()
    gateway = BudgetedToolLoopGateway(provider, native=provider)
    with candidate_budget(context), pytest.raises(ModelEmptyResponseError):
        await gateway.generate_step(
            ToolModelRequest(invocation_key="empty", items=(), tools=(), response_schema=Answer)
        )
    assert len(store.reservations) == 1
    assert store.settlements == [ModelUsage(42, 0)]


@pytest.mark.asyncio
async def test_observe_attempts_without_new_reservations(binding: tuple[CandidateBudget, Budget]):
    from work_management_ai.runtime.model_attempts import http_attempt, trace_attempts

    class Monitored(Provider):
        async def generate_structured[T: BaseModel](
            self, request: StructuredModelRequest[T]
        ) -> StructuredModelResponse[T]:
            with pytest.raises(TimeoutError), http_attempt():
                raise TimeoutError("private transport error")
            with http_attempt():
                return await super().generate_structured(request)

    context, store = binding
    provider = Monitored()
    gateway = BudgetedToolLoopGateway(provider)
    with candidate_budget(context):
        first = await gateway.generate_structured(request())
        with trace_attempts() as trace:
            second = await gateway.generate_structured(request())
            provider.usage = None
            await gateway.generate_structured(request())
        await gateway.generate_structured(request())
    assert first == second
    assert len(store.reservations) == len(store.settlements) == len(provider.calls) == 4
    assert len(trace.operations) == 2
    known, missing = [trace.operations[r.operation_id].metrics() for r in store.reservations[1:3]]
    assert known["http_attempts"] == 2 and known["receipts"] == 1
    assert known["receipt_by_attempt"] == (False, True)
    assert known["input_tokens"] == 20 and known["output_tokens"] == 4
    assert missing["input_tokens"] is None and missing["usage_gap"] == "USAGE_UNAVAILABLE"
    assert store.settlements == [first.usage, first.usage, None, None]
