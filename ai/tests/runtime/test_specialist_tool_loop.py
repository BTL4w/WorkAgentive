import asyncio
from collections import deque

import pytest
from pydantic import BaseModel, ConfigDict, Field

from work_management_ai.model_gateway.contracts import ModelUsage
from work_management_ai.model_gateway.errors import (
    ModelEmptyResponseError,
    ModelGatewayError,
    ModelRateLimitError,
    ModelUnavailableError,
)
from work_management_ai.model_gateway.tool_contracts import (
    ToolCall,
    ToolItem,
    ToolModelRequest,
    ToolModelResponse,
    ToolSchema,
)
from work_management_ai.runtime.contracts import JsonValue
from work_management_ai.runtime.specialist_tool_loop import (
    ReadBatchBudget,
    SpecialistLoopStop,
    SpecialistRepairRequired,
    SpecialistToolLoop,
    ToolObservation,
)


class Answer(BaseModel):
    text: str


class Lookup(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str = Field(min_length=1)
    limit: int = Field(default=2, gt=0)


class ToolAccessDenied(ValueError):
    pass


def lookup(call_id: str, key: str, *, explicit_limit: int | None = None) -> ToolCall:
    arguments: dict[str, JsonValue] = {"key": key}
    if explicit_limit is not None:
        arguments["limit"] = explicit_limit
    return ToolCall(name="lookup", call_id=call_id, arguments=arguments)


def calls(*batch: ToolCall) -> ToolModelResponse[Answer]:
    return ToolModelResponse(tool_calls=batch, model_ref="fixture")


def final(value: str = "grounded") -> ToolModelResponse[Answer]:
    return ToolModelResponse(
        final=Answer(text=value),
        model_ref="fixture",
        usage=ModelUsage(input_tokens=10, output_tokens=5),
    )


class Gateway:
    def __init__(self, *script: ToolModelResponse[Answer] | ModelGatewayError):
        self.script = deque(script)
        self.items: list[tuple[ToolItem, ...]] = []

    async def generate_step[OutputT: BaseModel](
        self, request: ToolModelRequest[OutputT]
    ) -> ToolModelResponse[OutputT]:
        self.items.append(request.items)
        entry = self.script.popleft()
        if isinstance(entry, ModelGatewayError):
            raise entry
        return ToolModelResponse(
            final=request.response_schema.model_validate(entry.final.model_dump())
            if entry.final
            else None,
            tool_calls=entry.tool_calls,
            model_ref=entry.model_ref,
            usage=entry.usage,
        )


type Receipt = tuple[int, int]


class Hooks:
    def __init__(self) -> None:
        self.executed: list[str] = []
        self.staged: list[tuple[int, tuple[str, ...]]] = []
        self.hints: list[str | None] = []
        self.fallbacks: list[str] = []
        self.recorded: list[tuple[Receipt, ModelUsage | None, str | None]] = []
        self.observations: dict[str, ToolObservation] = {}
        self.expected_parallel_calls = 0
        self.ready = asyncio.Event()
        self.started = asyncio.Event()
        self.cancelled: set[str] = set()
        self.failures: dict[str, Exception] = {}

    async def prepare_step(
        self,
        step: int,
        history: tuple[ToolItem, ...],
        tool_repair_items: tuple[ToolItem, ...],
        repair_hint: str | None,
    ) -> ToolModelRequest[Answer]:
        self.hints.append(repair_hint)
        return ToolModelRequest(
            invocation_key=f"test:{step}",
            items=(*history, *tool_repair_items),
            tools=(ToolSchema(reference="lookup@1", description="Read", input_contract=Lookup),),
            response_schema=Answer,
            parallel_tool_calls=True,
        )

    async def reserve_model_step(
        self, step: int, attempt: int, request: ToolModelRequest[Answer]
    ) -> Receipt:
        return step, attempt

    async def record_model_step(
        self, receipt: Receipt, usage: ModelUsage | None, *, safe_code: str | None = None
    ) -> None:
        self.recorded.append((receipt, usage, safe_code))

    async def stage_calls(self, step: int, calls: tuple[ToolCall, ...]) -> None:
        self.staged.append((step, tuple(call.call_id for call in calls)))

    async def execute_tool(self, call: ToolCall) -> ToolObservation:
        assert any(call.call_id in batch for _, batch in self.staged)
        self.executed.append(call.call_id)
        self.started.set()
        if error := self.failures.get(call.call_id):
            raise error
        if self.expected_parallel_calls:
            if len(self.executed) >= self.expected_parallel_calls:
                self.ready.set()
            try:
                await self.ready.wait()
            except asyncio.CancelledError:
                self.cancelled.add(call.call_id)
                raise
        return self.observations.get(
            call.call_id, ToolObservation(content={"status": "OK"}, succeeded=True)
        )

    async def verify_final(self, candidate: Answer) -> str:
        if candidate.text == "unsupported":
            raise SpecialistRepairRequired("CLAIM_UNSUPPORTED")
        return candidate.text

    async def fallback(self, safe_code: str) -> str:
        self.fallbacks.append(safe_code)
        return f"fallback:{safe_code}"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("bad", "safe_code"),
    [
        (
            ToolCall(call_id="invalid", name="lookup", arguments={"limit": 2}),
            "TOOL_ARGUMENTS_INVALID",
        ),
        (ToolCall(call_id="invalid", name="unknown", arguments={"key": "private"}), "UNKNOWN_TOOL"),
    ],
)
async def test_invalid_calls_repair_without_dispatch_and_clear_after_recovery(
    bad: ToolCall, safe_code: str
) -> None:
    gateway = Gateway(calls(bad), calls(lookup("valid", "public")), final())
    hooks = Hooks()
    result = await SpecialistToolLoop(gateway, hooks, max_steps=3, max_tool_calls=1).run(
        timeout_seconds=2
    )
    assert result == "grounded"
    assert hooks.executed == ["valid"]
    assert hooks.staged == [(2, ("valid",))]
    repaired_call, denial = gateway.items[1]
    assert repaired_call.call is not None and repaired_call.call.arguments == {}
    assert isinstance(denial.content, dict) and denial.content["safe_code"] == safe_code
    assert all(item.call_id != "invalid" for item in gateway.items[2])


@pytest.mark.asyncio
async def test_final_after_invalid_call_drops_old_repair_items_when_verifier_requires_repair():
    gateway = Gateway(
        calls(ToolCall(call_id="bad", name="unknown", arguments={})), final("unsupported"), final()
    )
    hooks = Hooks()
    result = await SpecialistToolLoop(
        gateway, hooks, max_steps=3, max_tool_calls=1, max_repairs=2
    ).run(timeout_seconds=2)
    assert result == "grounded"
    assert gateway.items[1]
    assert not gateway.items[2]
    assert hooks.hints == [None, "UNKNOWN_TOOL", "CLAIM_UNSUPPORTED"]


@pytest.mark.asyncio
async def test_soft_rejection_is_an_observation_without_echoing_denied_arguments():
    gateway = Gateway(
        calls(lookup("denied", "private")), calls(lookup("refined", "public")), final()
    )
    hooks = Hooks()
    hooks.observations["denied"] = ToolObservation(
        content={"status": "REJECTED", "safe_code": "PRIVATE_VALUE"},
        succeeded=False,
        expose_arguments=False,
    )
    result = await SpecialistToolLoop(gateway, hooks, max_steps=3, max_tool_calls=2).run(
        timeout_seconds=2
    )
    assert result == "grounded"
    assert hooks.executed == ["denied", "refined"]
    denied_call, denial = gateway.items[1]
    assert denied_call.call is not None and denied_call.call.arguments == {}
    assert denial.content == {"status": "REJECTED", "safe_code": "PRIVATE_VALUE"}


@pytest.mark.asyncio
async def test_parallel_reads_observe_order_and_block_normalized_duplicate():
    gateway = Gateway(
        calls(lookup("one", "same"), lookup("two", "different")),
        calls(lookup("duplicate", "same", explicit_limit=2)),
        final(),
    )
    hooks = Hooks()
    hooks.expected_parallel_calls = 2
    result = await SpecialistToolLoop(gateway, hooks, max_steps=3, max_tool_calls=2).run(
        timeout_seconds=2
    )
    assert result == "grounded"
    assert hooks.executed == ["one", "two"]
    assert hooks.staged == [(1, ("one", "two"))]
    assert [(item.kind, item.call_id) for item in gateway.items[1]] == [
        ("tool_call", None),
        ("tool_call", None),
        ("tool_result", "one"),
        ("tool_result", "two"),
    ]
    assert gateway.items[2][-1].content == {"status": "REJECTED", "safe_code": "NO_PROGRESS"}


@pytest.mark.asyncio
async def test_tool_limit_rejects_batch_before_staging_any_call():
    gateway = Gateway(calls(lookup("one", "same"), lookup("two", "different")))
    hooks = Hooks()
    loop = SpecialistToolLoop(gateway, hooks, max_steps=3, max_tool_calls=1)
    result = await loop.run(timeout_seconds=2)
    assert result == "fallback:BUDGET_EXHAUSTED"
    stop = loop.budget_stop
    assert stop and stop.code == "TOOL_BATCH" and stop.step == 1
    assert (stop.limit, stop.used, stop.remaining, stop.requested) == (1, 0, 1, 2)
    assert hooks.executed == hooks.staged == []


@pytest.mark.asyncio
async def test_transient_retry_records_each_model_attempt_against_same_step():
    gateway = Gateway(ModelRateLimitError("provider detail"), final())
    hooks = Hooks()
    result = await SpecialistToolLoop(gateway, hooks, max_steps=1, max_tool_calls=0).run(
        timeout_seconds=2
    )
    assert result == "grounded"
    assert hooks.recorded == [
        ((1, 1), None, "MODEL_RATE_LIMITED"),
        ((1, 2), ModelUsage(input_tokens=10, output_tokens=5), None),
    ]


@pytest.mark.asyncio
async def test_resume_verifies_saved_final_without_model_reissue():
    gateway = Gateway()
    hooks = Hooks()
    result = await SpecialistToolLoop(gateway, hooks, max_steps=1, max_tool_calls=1).run(
        timeout_seconds=2, start_step=2, candidate=Answer(text="grounded")
    )
    assert result == "grounded"
    assert not hooks.recorded


@pytest.mark.asyncio
async def test_resume_does_not_repeat_successful_tool_call():
    saved = lookup("saved", "public")
    gateway = Gateway(calls(lookup("repeat", "public", explicit_limit=2)), final())
    hooks = Hooks()
    result = await SpecialistToolLoop(gateway, hooks, max_steps=3, max_tool_calls=1).run(
        timeout_seconds=2,
        start_step=2,
        tool_calls_used=1,
        successful_calls=(saved,),
        history=(
            ToolItem(kind="tool_call", call=saved),
            ToolItem(kind="tool_result", call_id="saved", content={"status": "OK"}),
        ),
    )
    assert result == "grounded"
    assert not hooks.executed
    assert gateway.items[1][-1].content == {"status": "REJECTED", "safe_code": "NO_PROGRESS"}


@pytest.mark.asyncio
async def test_exhausted_verifier_repair_uses_fallback():
    gateway = Gateway(final("unsupported"), final("unsupported"))
    hooks = Hooks()
    result = await SpecialistToolLoop(gateway, hooks, max_steps=5, max_tool_calls=1).run(
        timeout_seconds=2
    )
    assert result == "fallback:CLAIM_UNSUPPORTED"
    assert len(hooks.recorded) == 2


@pytest.mark.asyncio
async def test_parallel_hard_stop_cancels_batch_and_uses_typed_fallback():
    hooks = Hooks()
    hooks.expected_parallel_calls = 3  # The sibling can only exit through cancellation.
    hooks.failures["stop"] = SpecialistLoopStop("TOOL_PERMISSION_REVOKED")
    gateway = Gateway(calls(lookup("wait", "one"), lookup("stop", "two")))
    result = await SpecialistToolLoop(gateway, hooks, max_steps=3, max_tool_calls=2).run(
        timeout_seconds=2
    )
    assert result == "fallback:TOOL_PERMISSION_REVOKED"
    assert hooks.cancelled == {"wait"}


@pytest.mark.asyncio
async def test_parallel_policy_failure_preserves_exception_and_never_calls_fallback():
    hooks = Hooks()
    hooks.expected_parallel_calls = 3
    hooks.failures["stop"] = ToolAccessDenied("ACTOR_REVOKED")
    gateway = Gateway(calls(lookup("wait", "one"), lookup("stop", "two")))
    with pytest.raises(ToolAccessDenied, match="ACTOR_REVOKED"):
        await SpecialistToolLoop(gateway, hooks, max_steps=3, max_tool_calls=2).run(
            timeout_seconds=2
        )
    assert hooks.cancelled == {"wait"}
    assert not hooks.fallbacks


@pytest.mark.asyncio
async def test_parallel_budget_stop_does_not_mask_sibling_policy_failure():
    hooks = Hooks()
    hooks.failures["budget"] = SpecialistLoopStop("BUDGET_EXHAUSTED")
    hooks.failures["policy"] = ToolAccessDenied("ACTOR_REVOKED")
    gateway = Gateway(calls(lookup("budget", "one"), lookup("policy", "two")))
    with pytest.raises(ToolAccessDenied, match="ACTOR_REVOKED"):
        await SpecialistToolLoop(gateway, hooks, max_steps=3, max_tool_calls=2).run(
            timeout_seconds=2
        )
    assert not hooks.fallbacks


@pytest.mark.asyncio
async def test_external_cancellation_propagates_and_does_not_publish_fallback():
    hooks = Hooks()
    hooks.expected_parallel_calls = 3
    gateway = Gateway(calls(lookup("wait", "one")))
    task = asyncio.create_task(
        SpecialistToolLoop(gateway, hooks, max_steps=3, max_tool_calls=1).run(timeout_seconds=2)
    )
    await hooks.started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert hooks.cancelled == {"wait"}
    assert not hooks.fallbacks


@pytest.mark.asyncio
async def test_deadline_expiration_uses_fallback_after_pending_read_is_cancelled():
    hooks = Hooks()
    hooks.expected_parallel_calls = 2
    gateway = Gateway(calls(lookup("wait", "one")))
    result = await SpecialistToolLoop(gateway, hooks, max_steps=3, max_tool_calls=1).run(
        timeout_seconds=0.05
    )
    assert result == "fallback:SPECIALIST_TIMEOUT"
    assert hooks.cancelled == {"wait"}


@pytest.mark.asyncio
@pytest.mark.parametrize("remaining", [-1.0, 0.05])
async def test_investigation_cutoff_leaves_time_for_root(remaining: float) -> None:
    from uuid import uuid4

    from work_management_ai.evaluation.tool_loop_harness import make_harness
    from work_management_ai.runtime.run_budget import CandidateBudget, candidate_budget

    orch, _, scope, lease, *_ = make_harness(responses=())
    hooks = Hooks()
    hooks.expected_parallel_calls = 2
    gateway = Gateway(calls(lookup("wait", "one")))
    binding = CandidateBudget(
        scope=scope,
        lease=lease,
        store=orch.budget,
        interval_id=uuid4(),
        allocation_id=uuid4(),
        investigation_deadline=asyncio.get_running_loop().time() + remaining,
    )
    loop = SpecialistToolLoop(gateway, hooks, max_steps=3, max_tool_calls=1)
    with candidate_budget(binding):
        result = await loop.run(timeout_seconds=2)
    assert result == "fallback:BUDGET_EXHAUSTED"
    assert loop.budget_stop and loop.budget_stop.code == "INVESTIGATION_DEADLINE_MS"
    assert loop.budget_stop.remaining == 0
    assert hooks.cancelled == ({"wait"} if remaining > 0 else set())
    assert len(gateway.items) == int(remaining > 0)


@pytest.mark.asyncio
async def test_empty_completion_retries_same_step_without_replaying_reads_or_spending_repair():
    empty = ModelEmptyResponseError("empty", usage=ModelUsage(40, 0))
    gateway = Gateway(calls(lookup("one", "public")), empty, final("unsupported"), final())
    hooks = Hooks()
    result = await SpecialistToolLoop(gateway, hooks, max_steps=3, max_tool_calls=1).run(
        timeout_seconds=3
    )
    assert result == "grounded"
    assert hooks.executed == ["one"]
    assert gateway.items[1] == gateway.items[2]
    assert hooks.hints == [None, None, None, "CLAIM_UNSUPPORTED"]
    assert hooks.recorded[1:3] == [
        ((2, 1), ModelUsage(40, 0), "MODEL_EMPTY_RESPONSE"),
        ((2, 2), ModelUsage(10, 5), None),
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("empty", [True, False])
async def test_provider_failure_never_repaired_as_output(empty: bool):
    failure = ModelEmptyResponseError if empty else ModelUnavailableError
    gateway = Gateway(failure("private", usage=ModelUsage(12, 0)), failure("private"), final())
    hooks = Hooks()
    result = await SpecialistToolLoop(gateway, hooks, max_steps=5, max_tool_calls=1).run(
        timeout_seconds=3
    )
    assert result == "fallback:MODEL_UNAVAILABLE"
    assert hooks.hints == ([None, None] if empty else [None])
    assert hooks.recorded[0][1] == ModelUsage(12, 0)
    assert not hooks.staged


@pytest.mark.asyncio
async def test_step_limit_is_distinct_from_tool_limit():
    loop = SpecialistToolLoop(
        Gateway(calls(lookup("one", "a"))), Hooks(), max_steps=1, max_tool_calls=3
    )
    assert await loop.run(timeout_seconds=2) == "fallback:BUDGET_EXHAUSTED"
    stop = loop.budget_stop
    assert stop and stop.code == "MODEL_STEPS"
    assert (stop.step, stop.limit, stop.used, stop.remaining, stop.requested) == (2, 1, 1, 0, 1)


@pytest.mark.asyncio
async def test_resume_keeps_spent_repair_and_read_slots_after_provider_retry():
    hooks = Hooks()
    gateway = Gateway(
        ModelRateLimitError("temporary"), calls(lookup("a", "one"), lookup("b", "two"))
    )
    loop = SpecialistToolLoop(
        gateway,
        hooks,
        max_steps=5,
        max_tool_calls=4,
        read_batch_budget=lambda _: ReadBatchBudget(available=4, verification_slots=0),
    )
    result = await loop.run(timeout_seconds=2, start_step=3, tool_calls_used=3, repairs_used=1)
    assert result == "fallback:BUDGET_EXHAUSTED"
    assert loop.budget_stop and loop.budget_stop.remaining == 1
    assert hooks.staged == hooks.executed == []
    assert [record[0] for record in hooks.recorded] == [(3, 1), (3, 2)]


@pytest.mark.asyncio
@pytest.mark.parametrize("parallel", [1, 2, 4])
async def test_read_concurrency_preserves_batch_order_and_count(parallel: int):
    class Measured(Hooks):
        active = 0
        peak = 0

        async def execute_tool(self, call: ToolCall) -> ToolObservation:
            self.active += 1
            self.peak = max(self.active, self.peak)
            try:
                await asyncio.sleep(0)
                return await super().execute_tool(call)
            finally:
                self.active -= 1

    hooks = Measured()
    gateway = Gateway(calls(*(lookup(str(i), str(i)) for i in range(4))), final())
    loop = SpecialistToolLoop(
        gateway, hooks, max_steps=2, max_tool_calls=4, parallel_reads=parallel
    )
    assert await loop.run(timeout_seconds=2) == "grounded"
    assert hooks.peak == parallel and hooks.active == 0
    assert hooks.executed == ["0", "1", "2", "3"]
    assert len(hooks.staged) == 1
