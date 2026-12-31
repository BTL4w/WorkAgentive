"""Bounded native tool loop for specialists with read-only capabilities."""

import asyncio
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Protocol, cast

from pydantic import BaseModel

from work_management_ai.model_gateway.contracts import ModelUsage
from work_management_ai.model_gateway.errors import (
    ModelEmptyResponseError,
    ModelGatewayError,
    ModelInvalidOutputError,
    ModelRateLimitError,
    ModelTimeoutError,
    ModelUnavailableError,
)
from work_management_ai.model_gateway.tool_contracts import (
    MAX_TOOL_CALLS_PER_STEP,
    ModelInvalidToolCallsError,
    NativeToolGateway,
    ToolCall,
    ToolItem,
    ToolModelRequest,
    ToolModelResponse,
    ToolSchema,
    validate_response_calls,
)
from work_management_ai.runtime.contracts import BudgetStop, JsonValue
from work_management_ai.runtime.run_budget import BudgetError, current_candidate_budget


class SpecialistLoopStop(RuntimeError):
    """An expected terminal condition, identified by a safe application code."""

    def __init__(self, code: str, *, budget_stop: BudgetStop | None = None) -> None:
        super().__init__(code)
        self.budget_stop = budget_stop

    @property
    def safe_code(self) -> str:
        return str(self)


class SpecialistRepairRequired(SpecialistLoopStop):
    """A deterministic verifier rejected the candidate."""


@dataclass(frozen=True)
class ReadBatchBudget:
    available: int
    verification_slots: int
    limit: int | None = None


@dataclass(frozen=True)
class ReadBatchRepair:
    """Pre-dispatch rejection. No calls or observations from this proposal are retained."""

    safe_code: str


@dataclass(frozen=True)
class _RejectedBatch:
    stop: BudgetStop
    unique_calls: int
    verification_slots: int

    def feedback(self, proposed: int) -> ToolItem:
        return ToolItem(
            kind="message",
            role="developer",
            content=json.dumps(
                {
                    "status": "REJECTED",
                    "safe_code": self.stop.code,
                    "available_slots": self.stop.remaining,
                    "requested_slots": self.stop.requested,
                    "verification_slots": self.verification_slots,
                    "proposed_calls": proposed,
                    "unique_new_calls": self.unique_calls,
                    "dispatched": 0,
                }
            ),
        )


@dataclass(frozen=True)
class ToolObservation:
    content: JsonValue
    succeeded: bool
    expose_arguments: bool = True


class SpecialistToolHooks[OutputT: BaseModel, ResultT, ReceiptT](Protocol):
    """Specialist-owned context, durable accounting, execution, and publication.

    Declarations must correspond to read-only tools. The execution hook is
    responsible for checking authorization and can be called concurrently.
    """

    async def prepare_step(
        self,
        step: int,
        history: tuple[ToolItem, ...],
        tool_repair_items: tuple[ToolItem, ...],
        repair_hint: str | None,
    ) -> ToolModelRequest[OutputT]: ...

    async def reserve_model_step(
        self, step: int, attempt: int, request: ToolModelRequest[OutputT]
    ) -> ReceiptT: ...

    async def record_model_step(
        self, receipt: ReceiptT, usage: ModelUsage | None, *, safe_code: str | None = None
    ) -> None: ...

    async def stage_calls(self, step: int, calls: tuple[ToolCall, ...]) -> None: ...

    async def execute_tool(self, call: ToolCall) -> ToolObservation: ...

    async def verify_final(self, candidate: OutputT) -> ResultT: ...

    async def fallback(self, safe_code: str) -> ResultT: ...


class SpecialistToolLoop[OutputT: BaseModel, ResultT, ReceiptT]:
    def __init__(
        self,
        gateway: NativeToolGateway,
        hooks: SpecialistToolHooks[OutputT, ResultT, ReceiptT],
        *,
        max_steps: int,
        max_tool_calls: int,
        max_repairs: int = 1,
        distinguish_malformed_calls: bool = False,
        parallel_reads: int = MAX_TOOL_CALLS_PER_STEP,
        finish_reads: Callable[[int, int, int], int] | None = None,
        read_batch_budget: Callable[[tuple[ToolCall, ...]], ReadBatchBudget | ReadBatchRepair]
        | None = None,
        on_batch_exhausted: Callable[[BudgetStop], Awaitable[ResultT]] | None = None,
        normalize_arguments: Callable[[ToolCall, dict[str, JsonValue]], JsonValue] | None = None,
    ):
        self.gateway = gateway
        self.hooks = hooks
        self.max_steps = max_steps
        self.max_tool_calls = max_tool_calls
        self.max_repairs = max_repairs
        self.distinguish_malformed_calls = distinguish_malformed_calls
        if not 1 <= parallel_reads <= MAX_TOOL_CALLS_PER_STEP:
            raise ValueError("INVALID_READ_CONCURRENCY")
        self.parallel_reads = parallel_reads
        self.finish_reads = finish_reads
        self.read_batch_budget = read_batch_budget
        self.on_batch_exhausted = on_batch_exhausted
        self.normalize_arguments = normalize_arguments
        self.budget_stop: BudgetStop | None = None

    async def run(
        self,
        *,
        timeout_seconds: float,
        start_step: int = 1,
        start_attempt: int = 1,
        history: tuple[ToolItem, ...] = (),
        successful_calls: tuple[ToolCall, ...] = (),
        tool_calls_used: int = 0,
        repair_hint: str | None = None,
        tool_repair_items: tuple[ToolItem, ...] = (),
        repairs_used: int = 0,
        candidate: OutputT | None = None,
    ) -> ResultT:
        """Run from a fresh or restored, fully settled decision boundary."""
        self.budget_stop = None
        step = start_step
        attempt = start_attempt
        successful = list(successful_calls)
        binding = current_candidate_budget()
        cutoff = binding.investigation_deadline if binding else None
        now = asyncio.get_running_loop().time()
        limited = cutoff is not None and cutoff <= now + timeout_seconds
        if cutoff is not None and cutoff <= now:
            self.budget_stop = BudgetStop(
                code="INVESTIGATION_DEADLINE_MS", limit=0, used=0, step=step
            )
            return await self.hooks.fallback("BUDGET_EXHAUSTED")
        timer = asyncio.timeout_at(cutoff if limited else now + timeout_seconds)
        try:
            async with timer:
                while True:
                    if candidate is not None:
                        try:
                            return await self.hooks.verify_final(candidate)
                        except SpecialistRepairRequired as error:
                            if repairs_used >= self.max_repairs or step > self.max_steps:
                                raise
                            repairs_used += 1
                            repair_hint = error.safe_code
                            candidate = None

                    if step > self.max_steps:
                        raise SpecialistLoopStop(
                            "BUDGET_EXHAUSTED",
                            budget_stop=BudgetStop(
                                code="MODEL_STEPS", limit=self.max_steps, used=step - 1, requested=1
                            ),
                        )
                    try:
                        request, response = await self._call_model(
                            step, attempt, history, tool_repair_items, repair_hint
                        )
                    except ModelInvalidOutputError as error:
                        malformed = (
                            self.distinguish_malformed_calls
                            and error.reason == "malformed_tool_call"
                        )
                        if repairs_used >= self.max_repairs or step >= self.max_steps:
                            if malformed and repair_hint == "MALFORMED_TOOL_CALL":
                                raise SpecialistLoopStop("MALFORMED_TOOL_CALL") from error
                            raise SpecialistLoopStop(self._invalid_output_code(error)) from error
                        repair_hint = (
                            "MALFORMED_TOOL_CALL" if malformed else self._invalid_output_code(error)
                        )
                        tool_repair_items = (
                            error.items if isinstance(error, ModelInvalidToolCallsError) else ()
                        )
                        repairs_used += 1
                    else:
                        repairing_batch = repair_hint == "TOOL_BATCH"
                        tool_repair_items = ()
                        repair_hint = None
                        candidate = response.final
                        if response.tool_calls:
                            batch = await self._observe_calls(
                                step,
                                request.tools,
                                response.tool_calls,
                                successful,
                                remaining=self.max_tool_calls - tool_calls_used,
                            )
                            if isinstance(batch, ReadBatchRepair):
                                if repairs_used >= self.max_repairs or step >= self.max_steps:
                                    raise SpecialistLoopStop(batch.safe_code)
                                repairs_used += 1
                                repair_hint = batch.safe_code
                            elif isinstance(batch, _RejectedBatch):
                                stop = batch.stop
                                if (
                                    self.read_batch_budget is None
                                    or repairs_used >= self.max_repairs
                                    or step >= self.max_steps
                                    or not stop.remaining
                                ):
                                    # Finish inside the investigation deadline. Only this
                                    # pre-dispatch rejection can use reserved verification slots.
                                    if self.on_batch_exhausted is not None:
                                        return await self.on_batch_exhausted(stop)
                                    raise SpecialistLoopStop("BUDGET_EXHAUSTED", budget_stop=stop)
                                # No calls ran. Keep the rejected proposal out of provider
                                # history and pass only trusted counts to the next decision.
                                repairs_used += 1
                                repair_hint = stop.code
                                tool_repair_items = (batch.feedback(len(response.tool_calls)),)
                            else:
                                observed, completed, count = batch
                                if repairing_batch and not count:
                                    raise SpecialistLoopStop("NO_PROGRESS")
                                history += observed
                                successful.extend(completed)
                                tool_calls_used += count
                    step += 1
                    attempt = 1
        except SpecialistLoopStop as error:
            safe_code = error.safe_code
            if error.budget_stop is not None:
                self.budget_stop = error.budget_stop.model_copy(update={"step": step})
        except TimeoutError:
            if timer.expired():
                self.budget_stop = BudgetStop(
                    code="INVESTIGATION_DEADLINE_MS" if limited else "SPECIALIST_TIMEOUT_MS",
                    limit=int(
                        1000 * (cutoff - now if limited and cutoff is not None else timeout_seconds)
                    ),
                    used=int(1000 * (asyncio.get_running_loop().time() - now)),
                    step=step,
                )
            safe_code = "BUDGET_EXHAUSTED" if limited and timer.expired() else "SPECIALIST_TIMEOUT"
        return await self.hooks.fallback(safe_code)

    @staticmethod
    def _invalid_output_code(error: ModelInvalidOutputError) -> str:
        return (
            error.code if isinstance(error, ModelInvalidToolCallsError) else "MODEL_INVALID_OUTPUT"
        )

    async def _call_model(
        self,
        step: int,
        first_attempt: int,
        history: tuple[ToolItem, ...],
        repairs: tuple[ToolItem, ...],
        repair_hint: str | None,
    ) -> tuple[ToolModelRequest[OutputT], ToolModelResponse[OutputT]]:
        for attempt in range(first_attempt, 3):
            request = await self.hooks.prepare_step(step, history, repairs, repair_hint)
            receipt = await self.hooks.reserve_model_step(step, attempt, request)
            try:
                response = await self.gateway.generate_step(request)
                validate_response_calls(request, response.tool_calls, usage=response.usage)
            except ModelInvalidOutputError as error:
                await self.hooks.record_model_step(
                    receipt, error.usage, safe_code=self._invalid_output_code(error)
                )
                raise
            except ModelEmptyResponseError as error:
                # No decision to repair. Reserve the next physical attempt on this step.
                await self.hooks.record_model_step(
                    receipt, error.usage, safe_code="MODEL_EMPTY_RESPONSE"
                )
                if attempt == 2:
                    raise SpecialistLoopStop("MODEL_UNAVAILABLE") from error
                await asyncio.sleep(0.5)
            except (ModelRateLimitError, ModelTimeoutError) as error:
                code = (
                    "MODEL_RATE_LIMITED"
                    if isinstance(error, ModelRateLimitError)
                    else "MODEL_TIMEOUT"
                )
                await self.hooks.record_model_step(receipt, None, safe_code=code)
                if attempt == 2:
                    raise SpecialistLoopStop(code) from error
            except (ModelGatewayError, BudgetError) as error:
                code = "BUDGET_EXHAUSTED" if isinstance(error, BudgetError) else "MODEL_UNAVAILABLE"
                usage = error.usage if isinstance(error, ModelUnavailableError) else None
                await self.hooks.record_model_step(receipt, usage, safe_code=code)
                denial = (
                    error.budget_stop or BudgetStop(code="MODEL_RESERVATION_DENIED")
                    if isinstance(error, BudgetError)
                    else None
                )
                raise SpecialistLoopStop(code, budget_stop=denial) from error
            else:
                await self.hooks.record_model_step(receipt, response.usage)
                return request, response
        raise SpecialistLoopStop(
            "BUDGET_EXHAUSTED",
            budget_stop=BudgetStop(
                code="RETRY_ATTEMPTS", limit=2, used=first_attempt - 1, requested=1
            ),
        )

    def _call_key(self, call: ToolCall, schemas: dict[str, ToolSchema]) -> tuple[str, str]:
        schema = schemas[call.name]
        arguments = call.arguments
        if schema.input_contract is not None:
            validated = schema.input_contract.model_validate_json(
                json.dumps(arguments), strict=True
            )
            arguments = cast(dict[str, JsonValue], validated.model_dump(mode="json"))
        normalized = (
            self.normalize_arguments(call, arguments) if self.normalize_arguments else arguments
        )
        return schema.reference, json.dumps(normalized, sort_keys=True, separators=(",", ":"))

    async def _observe_calls(
        self,
        step: int,
        tools: tuple[ToolSchema, ...],
        calls: tuple[ToolCall, ...],
        successful: list[ToolCall],
        *,
        remaining: int,
    ) -> tuple[tuple[ToolItem, ...], tuple[ToolCall, ...], int] | _RejectedBatch | ReadBatchRepair:
        declarations = {tool.wire_name: tool for tool in tools}
        seen = {
            self._call_key(call, declarations) for call in successful if call.name in declarations
        }
        pending: list[ToolCall] = []
        for call in calls:
            key = self._call_key(call, declarations)
            if key not in seen:
                pending.append(call)
                seen.add(key)
        limit = self.max_tool_calls
        verification_slots = 0
        if self.read_batch_budget is not None:
            budget = self.read_batch_budget(tuple(pending))
            if isinstance(budget, ReadBatchRepair):
                return budget
            remaining = min(remaining, budget.available)
            verification_slots = budget.verification_slots
            if budget.limit is not None:
                limit = min(limit, budget.limit)
        requested = len(pending) + verification_slots
        if requested > remaining:
            return _RejectedBatch(
                BudgetStop(
                    code="TOOL_BATCH",
                    limit=limit,
                    used=limit - remaining,
                    requested=requested,
                ),
                len(pending),
                verification_slots,
            )
        executed = await self._execute_calls(step, tuple(pending))
        charged = len(pending)
        if self.finish_reads is not None:
            charged = self.finish_reads(step, len(calls), len(pending))
            if not 0 <= charged <= len(pending):
                raise SpecialistLoopStop("INVALID_READ_ACCOUNTING")
        observations = {
            call.call_id: outcome for call, outcome in zip(pending, executed, strict=True)
        }
        duplicate = ToolObservation(
            content={"status": "REJECTED", "safe_code": "NO_PROGRESS"}, succeeded=False
        )
        paired = tuple((call, observations.get(call.call_id, duplicate)) for call in calls)
        return (
            (
                *(
                    ToolItem(
                        kind="tool_call",
                        call=call
                        if observation.expose_arguments
                        else call.model_copy(update={"arguments": {}}),
                    )
                    for call, observation in paired
                ),
                *(
                    ToolItem(kind="tool_result", call_id=call.call_id, content=observation.content)
                    for call, observation in paired
                ),
            ),
            tuple(call for call, observation in paired if observation.succeeded),
            charged,
        )

    async def _execute_calls(
        self, step: int, calls: tuple[ToolCall, ...]
    ) -> tuple[ToolObservation, ...]:
        if not calls:
            return ()
        await self.hooks.stage_calls(step, calls)
        if len(calls) == 1:
            return (await self.hooks.execute_tool(calls[0]),)
        try:
            # As in the Orchestrator, retain submission order and drain siblings on failure.
            tasks: list[asyncio.Task[ToolObservation]] = []
            for start in range(0, len(calls), self.parallel_reads):
                async with asyncio.TaskGroup() as group:
                    for call in calls[start : start + self.parallel_reads]:
                        tasks.append(group.create_task(self.hooks.execute_tool(call)))
        except ExceptionGroup as errors:
            # Surface a hard execution failure ahead of any sibling's fallback signal.
            failure = next(
                (
                    error
                    for error in errors.exceptions
                    if not isinstance(error, (SpecialistLoopStop, TimeoutError))
                ),
                errors.exceptions[0],
            )
            raise failure from None
        return tuple(task.result() for task in tasks)
