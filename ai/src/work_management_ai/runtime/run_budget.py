"""Candidate-only conserved budget port and provider boundary.

A reservation is durable before a physical attempt. Replayed receipts authorize
reconciliation, never another provider request. Legacy calls outside candidate
scope retain their existing behavior and v1 budgets.
"""

import asyncio
import json
from collections.abc import AsyncGenerator, Awaitable, Callable, Generator
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from typing import Literal, Protocol, Self
from uuid import UUID, uuid4

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from work_management_ai.model_gateway.contracts import (
    ModelGateway,
    ModelMessage,
    ModelRequestLimits,
    ModelUsage,
    StructuredModelRequest,
    StructuredModelResponse,
    validate_request,
)
from work_management_ai.model_gateway.errors import (
    ModelInvalidOutputError,
    ModelTimeoutError,
    ModelUnavailableError,
)
from work_management_ai.model_gateway.tool_contracts import (
    NativeToolGateway,
    ToolModelRequest,
    ToolModelResponse,
)
from work_management_ai.runtime.contracts import (
    ActorReference,
    BudgetStop,
    DelegationBrief,
    ToolExecutionRequest,
    ToolExecutionResult,
    ToolExecutorPort,
)
from work_management_ai.runtime.model_attempts import model_attempt
from work_management_ai.runtime.tool_loop_contracts import RunLease, RunScope, ToolLoopUsage


class BudgetError(ValueError):
    """Safe deterministic denial; no provider payloads."""

    budget_stop: BudgetStop | None = None


class _Contract(BaseModel):
    model_config = ConfigDict(
        extra="forbid", frozen=True, allow_inf_nan=False, revalidate_instances="always"
    )


class UsageReservation(_Contract):
    operation_id: UUID = Field(default_factory=uuid4)
    kind: Literal["MODEL", "TOOL", "HANDOFF", "INTERVAL"]
    allocation_id: UUID | None = None
    interval_id: UUID | None = None
    input_tokens: int = Field(default=0, ge=0, strict=True)
    output_tokens: int = Field(default=0, ge=0, strict=True)
    retry_of: UUID | None = None
    repair_of: UUID | None = None

    @model_validator(mode="after")
    def shape(self) -> Self:
        valid = self.input_tokens == self.output_tokens == 0 or (
            self.kind == "MODEL" and self.input_tokens > 0 and self.output_tokens > 0
        )
        valid = valid and ((self.kind == "INTERVAL") == (self.interval_id is None))
        valid = valid and not (self.retry_of and self.repair_of)
        valid = valid and (self.kind == "MODEL" or not (self.retry_of or self.repair_of))
        if not valid:
            raise BudgetError("BUDGET_RESERVATION_INVALID")
        return self


class BudgetReceipt(_Contract):
    scope: RunScope
    lease: RunLease
    reservation: UsageReservation
    replayed: bool = False
    seconds_remaining: float = Field(default=30, gt=0, le=180)


class ChildJobClaim(_Contract):
    kind: Literal["PLANNING", "REPORTING"]
    job_id: UUID
    worker_id: str = Field(min_length=1, max_length=128)
    attempt: int = Field(gt=0, strict=True)
    lease_until: AwareDatetime


class JobBudgetReceipt(_Contract):
    scope: RunScope
    claim: ChildJobClaim
    reservation: UsageReservation
    replayed: bool = False
    seconds_remaining: float = Field(gt=0, le=180)


class ChildAllocation(_Contract):
    allocation_id: UUID
    allowance: ToolLoopUsage


class RemainingBudget(_Contract):
    usage: ToolLoopUsage
    available: ToolLoopUsage
    input_tokens_limited: bool = True


class RunBudgetPort(Protocol):
    async def recover_tool(
        self,
        scope: RunScope,
        operation_id: UUID,
        *,
        lease: RunLease,
        interval_id: UUID,
        allocation_id: UUID | None,
    ) -> BudgetReceipt:
        """Recover a tool's original reservation without charging a resumed interval."""
        ...

    async def reserve(
        self, scope: RunScope, reservation: UsageReservation, *, lease: RunLease
    ) -> BudgetReceipt: ...
    async def allocate_child(
        self, scope: RunScope, allocation: ChildAllocation, *, lease: RunLease
    ) -> ChildAllocation: ...
    async def close_child(
        self, scope: RunScope, allocation_id: UUID, *, lease: RunLease
    ) -> None: ...
    async def settle(
        self, scope: RunScope, receipt: BudgetReceipt, usage: ModelUsage | None
    ) -> None: ...
    async def remaining(self, scope: RunScope) -> RemainingBudget: ...


class ChildJobBudgetPort(Protocol):
    async def reserve_for_job(
        self,
        scope: RunScope,
        allocation_id: UUID,
        *,
        job_claim_token: ChildJobClaim,
        reservation: UsageReservation,
    ) -> JobBudgetReceipt: ...
    async def settle_for_job(
        self,
        scope: RunScope,
        receipt: JobBudgetReceipt,
        usage: ModelUsage | None,
    ) -> None: ...


@dataclass(frozen=True)
class ChildJobBudget:
    scope: RunScope
    allocation_id: UUID
    claim: ChildJobClaim
    store: ChildJobBudgetPort
    interval_id: UUID
    operation_id: UUID | None = None
    retry_of: UUID | None = None
    repair_of: UUID | None = None
    delegation_brief: DelegationBrief | None = None


_CHILD_JOB: ContextVar[ChildJobBudget | None] = ContextVar("child_job_budget", default=None)


@contextmanager
def child_job_budget(binding: ChildJobBudget) -> Generator[None]:
    token = _CHILD_JOB.set(binding)
    try:
        yield
    finally:
        _CHILD_JOB.reset(token)


@dataclass(frozen=True)
class CandidateBudget:
    scope: RunScope
    lease: RunLease
    store: RunBudgetPort
    interval_id: UUID
    allocation_id: UUID | None = None
    operation_id: UUID | None = None
    retry_of: UUID | None = None
    repair_of: UUID | None = None
    delegation_brief: DelegationBrief | None = None
    allowance: ToolLoopUsage | None = None
    reserve_final_request: bool = False
    resumed_interval: bool = False
    # Local monotonic cutoff, rebuilt from the durable root interval on resume.
    investigation_deadline: float | None = None
    # Called after a fresh native reservation, immediately before dispatch.
    before_dispatch: Callable[[UUID], Awaitable[None]] | None = None


_CANDIDATE: ContextVar[CandidateBudget | None] = ContextVar(
    "tool_loop_candidate_budget", default=None
)


@contextmanager
def candidate_budget(binding: CandidateBudget) -> Generator[None]:
    if binding.lease.scope != binding.scope:
        raise BudgetError("BUDGET_SCOPE_MISMATCH")
    token = _CANDIDATE.set(binding)
    try:
        yield
    finally:
        _CANDIDATE.reset(token)


def current_candidate_budget() -> CandidateBudget | None:
    """Runtime binding only; never populated from model or client content."""
    return _CANDIDATE.get()


@asynccontextmanager
async def specialist_tool_budget(
    actor: ActorReference, *, operation_id: UUID | None = None
) -> AsyncGenerator[None]:
    """Charge a Specialist application call against the candidate child allocation."""
    binding = current_candidate_budget()
    if binding is None:
        yield
        return
    if (
        binding.allocation_id is None
        or actor.organization_id != binding.scope.organization_id
        or actor.membership_id != binding.scope.membership_id
    ):
        raise BudgetError("BUDGET_SCOPE_MISMATCH")
    receipt = await binding.store.reserve(
        binding.scope,
        UsageReservation(
            operation_id=operation_id or uuid4(),
            kind="TOOL",
            allocation_id=binding.allocation_id,
            interval_id=binding.interval_id,
        ),
        lease=binding.lease,
    )
    if receipt.replayed:
        raise BudgetError("TOOL_ATTEMPT_ALREADY_RESERVED")
    try:
        async with asyncio.timeout(receipt.seconds_remaining):
            yield
    finally:
        await binding.store.settle(binding.scope, receipt, None)


class BudgetedSpecialistTools:
    """Charge each legacy Specialist tool call against the candidate child allocation."""

    def __init__(self, executor: ToolExecutorPort) -> None:
        self._executor = executor

    async def execute(self, request: ToolExecutionRequest) -> ToolExecutionResult:
        async with specialist_tool_budget(request.actor):
            return await self._executor.execute(request)


class BudgetedToolLoopGateway:
    def __init__(
        self,
        gateway: ModelGateway,
        *,
        native: NativeToolGateway | None = None,
        include_delegation_brief: bool = True,
    ):
        self.gateway, self.native = gateway, native
        self._include_delegation_brief = include_delegation_brief

    async def _reserve(
        self,
        context: CandidateBudget | ChildJobBudget,
    ) -> BudgetReceipt | JobBudgetReceipt:
        reservation = UsageReservation(
            operation_id=context.operation_id or uuid4(),
            kind="MODEL",
            allocation_id=context.allocation_id,
            interval_id=context.interval_id,
            retry_of=context.retry_of,
            repair_of=context.repair_of,
        )
        if isinstance(context, ChildJobBudget):
            receipt = await context.store.reserve_for_job(
                context.scope,
                context.allocation_id,
                job_claim_token=context.claim,
                reservation=reservation,
            )
        else:
            receipt = await context.store.reserve(context.scope, reservation, lease=context.lease)
        if receipt.replayed:
            raise BudgetError("MODEL_ATTEMPT_ALREADY_RESERVED")
        return receipt

    @staticmethod
    async def _settle(
        context: CandidateBudget | ChildJobBudget,
        receipt: BudgetReceipt | JobBudgetReceipt,
        usage: ModelUsage | None,
    ) -> None:
        if isinstance(context, ChildJobBudget) and isinstance(receipt, JobBudgetReceipt):
            await context.store.settle_for_job(context.scope, receipt, usage)
        elif isinstance(context, CandidateBudget) and isinstance(receipt, BudgetReceipt):
            await context.store.settle(context.scope, receipt, usage)
        else:
            raise BudgetError("BUDGET_SCOPE_MISMATCH")

    async def generate_structured[OutputT: BaseModel](
        self, request: StructuredModelRequest[OutputT]
    ) -> StructuredModelResponse[OutputT]:
        context = _CANDIDATE.get() or _CHILD_JOB.get()
        if context is None:
            return await self.gateway.generate_structured(request)
        if self._include_delegation_brief and context.delegation_brief is not None:
            message = ModelMessage(
                role="user",
                content=json.dumps(
                    {"delegated_objective": context.delegation_brief.model_dump(mode="json")},
                    ensure_ascii=False,
                ),
            )
            request = replace(request, messages=(*request.messages, message))
        limits = request.limits
        if limits is None and any(message.images for message in request.messages):
            limits = ModelRequestLimits()
        if limits is not None:
            limits = replace(limits, max_output_tokens=None)
        request = replace(request, max_output_tokens=None, limits=limits)
        validate_request(request)
        receipt = await self._reserve(context)
        seconds = min(request.timeout_seconds, receipt.seconds_remaining, 60)
        bounded = replace(request, timeout_seconds=seconds)
        try:
            async with asyncio.timeout(seconds):
                with model_attempt(receipt.reservation.operation_id) as attempt:
                    result = await self.gateway.generate_structured(bounded)
                    if attempt is not None:
                        attempt.usage = result.usage
        except ModelInvalidOutputError as exc:
            await self._settle(context, receipt, exc.usage)
            raise
        except TimeoutError:
            await self._settle(context, receipt, None)
            raise ModelTimeoutError("MODEL_TIMEOUT") from None
        except BaseException:
            await self._settle(context, receipt, None)
            raise
        await self._settle(context, receipt, result.usage)
        return result

    async def generate_step[OutputT: BaseModel](
        self, request: ToolModelRequest[OutputT]
    ) -> ToolModelResponse[OutputT]:
        if self.native is None:
            raise BudgetError("NATIVE_GATEWAY_UNAVAILABLE")
        context = _CANDIDATE.get()
        if context is None:
            return await self.native.generate_step(request)
        request = type(request).model_validate(request)
        receipt = await self._reserve(context)
        seconds = min(request.timeout_seconds, receipt.seconds_remaining, 60)
        bounded = request.model_copy(update={"timeout_seconds": seconds})
        try:
            async with asyncio.timeout(seconds):
                if context.before_dispatch is not None:
                    await context.before_dispatch(receipt.reservation.operation_id)
                with model_attempt(receipt.reservation.operation_id) as attempt:
                    result = await self.native.generate_step(bounded)
                    if attempt is not None:
                        attempt.usage = result.usage
        except (ModelInvalidOutputError, ModelUnavailableError) as exc:
            await self._settle(context, receipt, exc.usage)
            raise
        except TimeoutError:
            await self._settle(context, receipt, None)
            raise ModelTimeoutError("MODEL_TIMEOUT") from None
        except BaseException:
            await self._settle(context, receipt, None)
            raise
        await self._settle(context, receipt, result.usage)
        return result
