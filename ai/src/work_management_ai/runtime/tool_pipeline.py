"""One guarded invocation, durable dispatch claim, and receipt-based recovery.

Policies/handlers are trusted application registrations, never model selections.
A started call is never dispatched again: missing effect receipts require inspection.
"""

import asyncio
import hashlib
import json
import re
from collections.abc import Callable, Mapping
from contextlib import suppress
from datetime import UTC, datetime
from typing import Literal, Protocol, runtime_checkable
from uuid import NAMESPACE_URL, UUID, uuid5

from pydantic import BaseModel, ConfigDict, Field, SerializeAsAny, ValidationError

from work_management_ai.model_gateway.tool_contracts import ToolCall
from work_management_ai.runtime.contracts import (
    AgentHandoffV2,
    ContextReference,
    JsonValue,
    RiskLevel,
)
from work_management_ai.runtime.delegation_budget import (
    DelegationBranch,
    DelegationPair,
    GroupBudgetPort,
    GroupGrant,
    delegation_allocation_id,
    pair_kind,
)
from work_management_ai.runtime.run_budget import (
    BudgetError,
    BudgetReceipt,
    UsageReservation,
    current_candidate_budget,
)
from work_management_ai.runtime.session_history import (
    DelegationPosition,
    ToolArgumentsPayload,
    ToolBatchPosition,
    ToolResultPayload,
)
from work_management_ai.runtime.session_log import (
    EventDraft,
    InvocationDescriptor,
    InvocationReceipt,
    InvocationStartedError,
    SegmentJournal,
    SessionLogPort,
    SettledInvocation,
)
from work_management_ai.runtime.tool_loop_contracts import (
    AdmittedTool,
    AdmittedToolSet,
    BackendToolResult,
    CompletedToolResult,
    DeferredToolResult,
    RejectedToolResult,
    RunLease,
    RunScope,
    ToolInvocationContext,
    ToolLoopLimits,
    ToolOutcome,
    WaitReference,
)
from work_management_ai.tools.skills.contracts import LoadedSkill

TOOL_OUTPUT_MAX_BYTES = 16_384


def tool_output_limit(output: BaseModel) -> int:
    """Allow a full read-only project page plus its versioned references."""
    from work_management_ai.agents.work_intelligence.investigation_skill import (
        ADAPTIVE_WORK_VERSION,
        GOAL_WORK_VERSION,
        LIVE_WORK_VERSION,
    )
    from work_management_ai.runtime.contracts import AgentId, AgentRunStatus
    from work_management_ai.tools.delegation.contracts import DelegateAgentOutputV2

    if (
        isinstance(output, DelegateAgentOutputV2)
        and output.agent_id == AgentId.WORK_INTELLIGENCE
        and output.agent_version in (LIVE_WORK_VERSION, ADAPTIVE_WORK_VERSION, GOAL_WORK_VERSION)
        and (output.status == AgentRunStatus.COMPLETED or output.is_work_clarification)
        and not output.proposed_actions
        and output.workflow_run_id is None
    ):
        return 32_768
    return TOOL_OUTPUT_MAX_BYTES


def tool_output_size_bytes(output: BaseModel) -> int:
    return len(output.model_dump_json().encode("utf-8"))


class ToolPolicyError(ValueError):
    """Only registered safe codes may cross this boundary; never exception text."""

    def __init__(self, code: str, *, stop_segment: bool = False, terminal: bool = False):
        if not re.fullmatch(r"[A-Z][A-Z0-9_]{0,99}", code):
            raise ValueError("INVALID_TOOL_ERROR_CODE")
        self.code, self.stop_segment = code, stop_segment
        self.terminal = terminal
        super().__init__(code)


class PendingDelegationGroup(ToolPolicyError):
    """Preserve the root interval while at least one branch still needs reconciliation."""


class PreparedTool(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, revalidate_instances="always")
    arguments: SerializeAsAny[BaseModel]
    policy_version: str = Field(min_length=1, max_length=128)
    resource_versions: tuple[ContextReference, ...] = ()
    decision: Literal["ALLOW", "NEEDS_INPUT"] = "ALLOW"


class ToolPolicyPort(Protocol):
    """Mandatory application checks, including current role/risk/approval/version.

    pre_execute normalizes only. guard rechecks current authorization and evidence,
    including cached results. post_execute verifies without rewriting committed facts.
    rejected persists sensitive denial audit using safe identifiers only.
    """

    async def pre_execute(
        self, scope: RunScope, tool: AdmittedTool, arguments: BaseModel
    ) -> PreparedTool: ...
    async def guard(
        self,
        context: ToolInvocationContext,
        tool: AdmittedTool,
        evidence: tuple[ContextReference, ...],
    ) -> None: ...
    async def post_execute(
        self, context: ToolInvocationContext, result: BackendToolResult
    ) -> None: ...
    async def rejected(
        self, scope: RunScope, invocation_id: UUID, tool_reference: str | None, safe_code: str
    ) -> None: ...


@runtime_checkable
class DelegationPreflight(Protocol):
    async def preflight_delegations(
        self, contexts: tuple[ToolInvocationContext, ...]
    ) -> tuple[AgentHandoffV2, ...]: ...


class RecoverableToolBackend(Protocol):
    async def execute(
        self, context: ToolInvocationContext, arguments: BaseModel
    ) -> BackendToolResult: ...
    async def reconcile(
        self, context: ToolInvocationContext, arguments: BaseModel
    ) -> BackendToolResult | None:
        """Read a canonical service receipt by identity; None means unknown, not retry."""
        ...


@runtime_checkable
class ToolResultAccessPort(Protocol):
    async def revalidate_result(
        self, context: ToolInvocationContext, result: BackendToolResult
    ) -> None:
        """Check resource-specific access/pins for fresh and cached observations."""
        ...


@runtime_checkable
class ToolWaitAccessPort(Protocol):
    async def revalidate_wait(self, context: ToolInvocationContext, wait: WaitReference) -> None:
        """Verify exact resource access for replay of an already settled wait."""
        ...


# Authority is supplied by the runtime and application, never as model arguments.
_RESERVED = frozenset(
    {
        "organization_id",
        "tenant_id",
        "membership_id",
        "actor",
        "actor_id",
        "actor_membership_id",
        "role",
        "permissions",
        "approved",
        "approval_state",
        "approval_granted",
        "policy_version",
        "lease",
        "fencing_token",
        "receipt_id",
        "budget_allocation_id",
        "locked_project",
        "source_turn_ref",
        "system_prompt",
        "chain_of_thought",
        "hidden_reasoning",
        "raw_provider_response",
    }
)
_SECURITY = frozenset(
    {
        "PERMISSION_DENIED",
        "TENANT_MISMATCH",
        "APPROVAL_REQUIRED",
        "TOOL_ARGUMENTS_CHANGED",
        "INVOCATION_CONFLICT",
    }
)


def _encoded(value: object) -> str:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    )


def payload_fingerprint(value: object) -> str:
    return hashlib.sha256(_encoded(value).encode()).hexdigest()


def _visible(value: JsonValue, *, arguments: bool) -> None:
    if isinstance(value, dict):
        forbidden = (
            _RESERVED
            if arguments
            else _RESERVED
            & {"system_prompt", "chain_of_thought", "hidden_reasoning", "raw_provider_response"}
        )
        if forbidden.intersection(value):
            raise ToolPolicyError(
                "TOOL_AUTHORITY_FIELDS" if arguments else "TOOL_OUTPUT_INVALID", stop_segment=True
            )
        for item in value.values():
            _visible(item, arguments=arguments)
    elif isinstance(value, list):
        for item in value:
            _visible(item, arguments=arguments)


def validate_output_visibility(output: BaseModel) -> None:
    _visible(output.model_dump(mode="json"), arguments=False)


class ToolPipeline:
    def __init__(
        self,
        *,
        store: SessionLogPort,
        policy: ToolPolicyPort,
        backends: Mapping[str, RecoverableToolBackend],
        limits: ToolLoopLimits | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        parallel_pairs: frozenset[DelegationPair] = frozenset(),
        recovery_pairs: frozenset[DelegationPair] = frozenset(),
        grouped_sequential: bool = False,
    ):
        self.store, self.policy, self.backends = store, policy, dict(backends)
        self.limits = limits or ToolLoopLimits()
        self._clock = clock
        self.parallel_pairs = parallel_pairs
        self.grouped_sequential = grouped_sequential
        self.recovery_pairs = recovery_pairs | parallel_pairs

    @staticmethod
    def invocation_id(scope: RunScope, call_id: str) -> UUID:
        return uuid5(
            NAMESPACE_URL, f"tool:{scope.organization_id}:{scope.orchestration_run_id}:{call_id}"
        )

    @staticmethod
    def permits_parallel(tool: AdmittedTool) -> bool:
        return tool.risk is RiskLevel.READ_ONLY and tool.reference in {
            "explore_projects@1",
            "read_project_context@1",
            "read_actor_context@1",
            "get_agent_capabilities@1",
        }

    async def _append(
        self,
        scope: RunScope,
        lease: RunLease,
        event: EventDraft,
        journal: SegmentJournal,
    ) -> None:
        # A batch shares one event sequence. Keep the CAS read and append together.
        async with journal.lock:
            records = await journal.refresh()
            await self.store.append(
                scope, event, expected_sequence=records[-1].sequence if records else 0, lease=lease
            )

    async def _event(
        self,
        scope: RunScope,
        lease: RunLease,
        receipt: InvocationReceipt,
        kind: str,
        safe_code: str | None = None,
        *,
        journal: SegmentJournal,
    ) -> None:
        event = EventDraft.model_validate(
            dict(
                event_id=uuid5(receipt.descriptor.invocation_id, f"{kind}:{safe_code}"),
                safe_code=safe_code,
                kind=kind,
                invocation=receipt.descriptor,
                causation_id=receipt.requested_event_id,
            )
        )
        await self._append(scope, lease, event, journal)

    async def _deny(
        self,
        scope: RunScope,
        call: ToolCall,
        invocation_id: UUID,
        reference: str | None,
        error: ToolPolicyError,
    ) -> RejectedToolResult:
        code, stop = error.code, error.stop_segment or error.code in _SECURITY
        try:
            await self.policy.rejected(scope, invocation_id, reference, code)
        except Exception:
            code, stop = "TOOL_AUDIT_UNAVAILABLE", True
        return RejectedToolResult(
            invocation_id=invocation_id, call_id=call.call_id, safe_code=code, stop_segment=stop
        )

    @staticmethod
    def _unchanged(context: ToolInvocationContext, arguments: BaseModel, original: str) -> None:
        if (
            _encoded(context.canonical_arguments.model_dump(mode="json")) != original
            or _encoded(arguments.model_dump(mode="json")) != original
        ):
            raise ToolPolicyError("TOOL_ARGUMENTS_CHANGED", stop_segment=True)

    async def _prepare_invocation(
        self,
        scope: RunScope,
        call: ToolCall,
        tool: AdmittedTool,
        lease: RunLease,
        allocation_id: UUID,
        *,
        batch: ToolBatchPosition | None = None,
    ) -> tuple[
        PreparedTool, BaseModel, ToolArgumentsPayload, InvocationDescriptor, ToolInvocationContext
    ]:
        invocation_id = self.invocation_id(scope, call.call_id)
        _visible(call.arguments, arguments=True)
        # JSON mode accepts UUID/date strings while retaining strict numeric validation.
        arguments = tool.input_contract.model_validate_json(_encoded(call.arguments), strict=True)
        prepared = PreparedTool.model_validate(
            await self.policy.pre_execute(scope, tool, arguments)
        )
        if batch is not None and prepared.decision == "NEEDS_INPUT":
            raise ToolPolicyError("TOOL_BATCH_REQUIRES_INPUT", stop_segment=True)
        if any(ref.organization_id != scope.organization_id for ref in prepared.resource_versions):
            raise ToolPolicyError("TENANT_MISMATCH", stop_segment=True)
        arguments = tool.input_contract.model_validate_json(
            prepared.arguments.model_dump_json(), strict=True
        )
        raw = arguments.model_dump(mode="json")
        _visible(raw, arguments=True)
        body = ToolArgumentsPayload(
            arguments=raw,
            references=prepared.resource_versions,
            policy_version=prepared.policy_version,
            tool_fingerprint=tool.fingerprint,
            batch=batch,
        )
        descriptor = InvocationDescriptor(
            invocation_id=invocation_id,
            call_id=call.call_id,
            tool_reference=tool.reference,
            tool_version=tool.version,
            arguments_fingerprint=payload_fingerprint(body.model_dump(mode="json")),
        )
        context = ToolInvocationContext(
            scope=scope,
            lease=lease,
            invocation_id=invocation_id,
            call_id=call.call_id,
            tool_reference=tool.reference,
            tool_version=tool.version,
            arguments_fingerprint=descriptor.arguments_fingerprint,
            canonical_arguments=arguments.model_copy(deep=True),
            policy_version=prepared.policy_version,
            resource_versions=prepared.resource_versions,
            receipt_id=invocation_id,
            budget_allocation_id=allocation_id,
            limits=self.limits,
        )
        return prepared, arguments, body, descriptor, context

    async def preflight_delegations(
        self,
        scope: RunScope,
        calls: tuple[ToolCall, ...],
        *,
        admitted: AdmittedToolSet,
        lease: RunLease,
    ) -> tuple[AgentHandoffV2, ...]:
        """Check a fresh group without reservations, journal writes or dispatch authority."""
        branches = await self._prepare_group(
            scope, calls, admitted=admitted, lease=lease, replay=False
        )
        return tuple(branch.handoff for branch in branches)

    async def reserve_delegations(
        self,
        scope: RunScope,
        calls: tuple[ToolCall, ...],
        *,
        admitted: AdmittedToolSet,
        lease: RunLease,
        journal: SegmentJournal,
    ) -> GroupGrant:
        grant, _ = await self._reserve_delegations(
            scope, calls, admitted=admitted, lease=lease, journal=journal
        )
        return grant

    async def execute_delegations(
        self,
        scope: RunScope,
        calls: tuple[ToolCall, ...],
        *,
        admitted: AdmittedToolSet,
        lease: RunLease,
        journal: SegmentJournal,
    ) -> tuple[ToolOutcome, ...]:
        """Dispatch only the validated pair. Journal writes happen in completion order."""
        binding = current_candidate_budget()
        if (
            not self.recovery_pairs
            or binding is None
            or not isinstance(binding.store, GroupBudgetPort)
        ):
            raise ToolPolicyError("TOOL_BATCH_REQUIRES_READS", stop_segment=True)
        if (
            binding.investigation_deadline is not None
            and binding.investigation_deadline <= asyncio.get_running_loop().time()
        ):
            raise BudgetError("BUDGET_EXHAUSTED")
        grant, branches = await self._reserve_delegations(
            scope, calls, admitted=admitted, lease=lease, journal=journal
        )
        stop: RejectedToolResult | None = None
        tasks: list[asyncio.Task[ToolOutcome]] = []

        def cancel_peers() -> None:
            for task in tasks:
                if task is not asyncio.current_task() and not task.cancelling():
                    task.cancel()

        async def run(call: ToolCall, branch: DelegationBranch) -> ToolOutcome:
            nonlocal stop
            try:
                outcome = await self._execute(
                    scope,
                    call,
                    admitted=admitted,
                    lease=lease,
                    batch=branch.payload.batch,
                    journal=journal,
                    branch=branch,
                )
            except asyncio.CancelledError:
                cancel_peers()
                raise
            if isinstance(outcome, RejectedToolResult) and outcome.stop_segment and stop is None:
                stop = outcome
                cancel_peers()
            return outcome

        try:
            async with asyncio.TaskGroup() as group:
                for call, branch in zip(calls, branches, strict=True):
                    task = group.create_task(run(call, branch))
                    tasks.append(task)
                    if self.grouped_sequential:
                        result = await task
                        if isinstance(result, RejectedToolResult) and result.stop_segment:
                            break
            # Stop before dispatching the next reserved call. The store rejects
            # REJECTED for a started invocation, even on recovery after a crash.
            for skipped in branches[len(tasks) :]:
                async with journal.lock:
                    receipt = await self.store.get_invocation(
                        scope, skipped.descriptor.invocation_id
                    )
                    if receipt is None or receipt.descriptor != skipped.descriptor:
                        raise PendingDelegationGroup("INVOCATION_CONFLICT", stop_segment=True)
                    if receipt.settlement is None:
                        # A racing or previously started call must remain pending.
                        with suppress(InvocationStartedError):
                            await self.store.settle_invocation(
                                scope,
                                receipt,
                                SettledInvocation(status="REJECTED", safe_code="CANCELLED"),
                                lease=lease,
                            )
            if stop is None and any(task.cancelled() for task in tasks):
                # TaskGroup does not propagate a child that was individually cancelled.
                raise asyncio.CancelledError
        except asyncio.CancelledError as cancelled:
            # A reclaimed job must see unsettled receipts, including not-yet-started siblings.
            try:
                await binding.store.reconcile_group(scope, grant.group_id, lease=lease)
            except Exception as cleanup_error:
                raise cancelled from cleanup_error
            raise
        pending = await binding.store.reconcile_group(scope, grant.group_id, lease=lease)
        if pending:
            raise PendingDelegationGroup(
                stop.safe_code if stop else "TOOL_RECONCILIATION_REQUIRED", stop_segment=True
            )
        if stop is not None:
            return (stop,)
        return tuple(task.result() for task in tasks)

    async def _reserve_delegations(
        self,
        scope: RunScope,
        calls: tuple[ToolCall, ...],
        *,
        admitted: AdmittedToolSet,
        lease: RunLease,
        journal: SegmentJournal,
    ) -> tuple[GroupGrant, tuple[DelegationBranch, ...]]:
        """T2 boundary. Revalidate the full pair on every attempt, including replay."""
        binding = current_candidate_budget()
        if (
            binding is None
            or not isinstance(binding.store, GroupBudgetPort)
            or journal.scope != scope
            or journal.store is not self.store
        ):
            raise ToolPolicyError("TOOL_RUNTIME_SCOPE_INVALID")
        branches = await self._prepare_group(
            scope, calls, admitted=admitted, lease=lease, replay=True
        )
        async with journal.lock:
            records = await journal.refresh()
            existing = {
                row.invocation.invocation_id
                for row in records
                if row.kind == "tool.requested"
                and row.correlation_id
                and row.invocation
                and row.invocation.tool_reference == "delegate_agent@2"
            }
            if existing and existing != {b.descriptor.invocation_id for b in branches}:
                raise ToolPolicyError("TOOL_BATCH_REQUIRES_READS", stop_segment=True)
            permitted = self.recovery_pairs if existing else self.parallel_pairs
            kind = pair_kind(tuple(b.handoff for b in branches))
            if kind not in permitted:
                raise ToolPolicyError("TOOL_BATCH_REQUIRES_READS", stop_segment=True)
            sequence = len(records)
            grant = await binding.store.reserve_group(
                scope,
                branches,
                interval_id=binding.interval_id,
                lease=lease,
                expected_sequence=sequence,
            )
            await journal.refresh()
            return grant, branches

    async def _prepare_group(
        self,
        scope: RunScope,
        calls: tuple[ToolCall, ...],
        *,
        admitted: AdmittedToolSet,
        lease: RunLease,
        replay: bool,
    ) -> tuple[DelegationBranch, ...]:
        binding = current_candidate_budget()
        backend = self.backends.get("delegate_agent@2")
        if (
            binding is None
            or binding.scope != scope
            or binding.lease != lease
            or lease.scope != scope
            or lease.expires_at <= self._clock()
            or binding.allocation_id is not None
            or len(calls) != 2
            or len({call.call_id for call in calls}) != 2
            or not isinstance(backend, DelegationPreflight)
        ):
            raise ToolPolicyError("TOOL_BATCH_REQUIRES_READS")
        try:
            tool = admitted.resolve("delegate_agent")
            if tool.reference != "delegate_agent@2" or tool.schema.wire_name != "delegate_agent":
                raise ToolPolicyError("TOOL_BATCH_REQUIRES_READS")
            contexts: list[ToolInvocationContext] = []
            requests: list[tuple[InvocationDescriptor, ToolArgumentsPayload]] = []
            group_id = uuid5(
                scope.orchestration_run_id, payload_fingerprint([c.call_id for c in calls])
            )
            for index, call in enumerate(calls):
                call = ToolCall.model_validate(call)
                if call.name != tool.schema.wire_name or not re.fullmatch(
                    r"[A-Za-z0-9_-]{1,128}", call.call_id
                ):
                    raise ToolPolicyError("TOOL_BATCH_REQUIRES_READS")
                _, arguments, body, descriptor, context = await self._prepare_invocation(
                    scope,
                    call,
                    tool,
                    lease,
                    binding.interval_id,
                    batch=ToolBatchPosition(
                        id=group_id,
                        index=index,
                        delegation=DelegationPosition(
                            allocation_id=delegation_allocation_id(
                                self.invocation_id(scope, call.call_id)
                            )
                        ),
                    ),
                )
                if (
                    not replay
                    and await self.store.get_invocation(scope, descriptor.invocation_id) is not None
                ):
                    # Recovery requires the full durable group, never a subset of receipts.
                    raise ToolPolicyError("INVOCATION_CONFLICT")
                await self.policy.guard(context, tool, ())
                self._unchanged(context, arguments, _encoded(body.arguments))
                contexts.append(context)
                requests.append((descriptor, body))
            handoffs = await backend.preflight_delegations(tuple(contexts))
            self._admission(admitted, "delegate_agent", tool)
            if lease.expires_at <= self._clock():
                raise ToolPolicyError("TOOL_RUNTIME_SCOPE_INVALID")
            return tuple(
                DelegationBranch(descriptor, payload, handoff)
                for (descriptor, payload), handoff in zip(requests, handoffs, strict=True)
            )
        except (KeyError, ValueError):
            # No branch identifiers or visibility hints in the model repair.
            raise ToolPolicyError("TOOL_BATCH_REQUIRES_READS") from None

    async def execute(
        self,
        scope: RunScope,
        call: ToolCall,
        *,
        admitted: AdmittedToolSet,
        lease: RunLease,
        resume_wait: WaitReference | None = None,
        batch: ToolBatchPosition | None = None,
        journal_lock: asyncio.Lock | None = None,
        journal: SegmentJournal | None = None,
    ) -> ToolOutcome:
        return await self._execute(
            scope,
            call,
            admitted=admitted,
            lease=lease,
            resume_wait=resume_wait,
            batch=batch,
            journal_lock=journal_lock,
            journal=journal,
            branch=None,
        )

    @staticmethod
    async def _dispatch(
        context: ToolInvocationContext,
        arguments: BaseModel,
        tool: AdmittedTool,
        backend: RecoverableToolBackend,
        fresh: bool,
        resume_wait: WaitReference | None,
        remaining: float,
        deadline: float | None,
    ) -> BackendToolResult:
        seconds = min(tool.timeout_seconds, remaining, 180)
        if deadline is not None:
            seconds = min(seconds, deadline - asyncio.get_running_loop().time())
        if seconds <= 0:
            raise ToolPolicyError("TOOL_TIMEOUT", stop_segment=True)
        async with asyncio.timeout(seconds):
            if fresh:
                result = await backend.execute(context, arguments.model_copy(deep=True))
            else:
                result = await backend.reconcile(context, arguments.model_copy(deep=True))
                if result is None:
                    raise ToolPolicyError("TOOL_RECONCILIATION_REQUIRED", stop_segment=True)
                if resume_wait is not None and result.wait_ref == resume_wait:
                    raise ToolPolicyError("CONTINUATION_RESULT_UNAVAILABLE", stop_segment=True)
        return result

    async def _execute(
        self,
        scope: RunScope,
        call: ToolCall,
        *,
        branch: DelegationBranch | None,
        admitted: AdmittedToolSet,
        lease: RunLease,
        resume_wait: WaitReference | None = None,
        batch: ToolBatchPosition | None = None,
        journal_lock: asyncio.Lock | None = None,
        journal: SegmentJournal | None = None,
    ) -> ToolOutcome:
        invocation_id = self.invocation_id(scope, call.call_id)
        tool: AdmittedTool | None = None
        receipt: InvocationReceipt | None = None
        started = False
        budget: BudgetReceipt | None = None
        binding = current_candidate_budget()
        if journal is None:
            journal = SegmentJournal(self.store, scope, lock=journal_lock)
        elif journal.scope != scope or journal.store is not self.store or journal_lock is not None:
            raise ValueError("TOOL_RUNTIME_SCOPE_INVALID")
        try:
            if (
                binding is None
                or binding.scope != scope
                or binding.lease != lease
                or lease.scope != scope
            ):
                raise ToolPolicyError("TOOL_RUNTIME_SCOPE_INVALID", stop_segment=True)
            call = ToolCall.model_validate(call)
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", call.call_id):
                raise ToolPolicyError("TOOL_CALL_ID_INVALID")
            try:
                tool = admitted.resolve(call.name)
            except ToolPolicyError:
                raise
            except (KeyError, ValueError):
                raise ToolPolicyError("UNKNOWN_TOOL") from None
            if tool.schema.wire_name != call.name:
                raise ToolPolicyError("UNKNOWN_TOOL")
            if batch is not None and branch is None and not self.permits_parallel(tool):
                raise ToolPolicyError("TOOL_BATCH_REQUIRES_READS", stop_segment=True)
            backend = self.backends.get(tool.reference)
            if backend is None:
                raise ToolPolicyError("TOOL_UNAVAILABLE")
            prepared, arguments, body, descriptor, context = await self._prepare_invocation(
                scope, call, tool, lease, binding.allocation_id or binding.interval_id, batch=batch
            )
            original = _encoded(body.arguments)
            receipt = await self.store.get_invocation(scope, invocation_id)
            if branch is not None:
                if receipt is None or descriptor != branch.descriptor or body != branch.payload:
                    raise ToolPolicyError("INVOCATION_CONFLICT", stop_segment=True)
                context = context.model_copy(update={"group_handoff": branch.handoff})
            if receipt is not None and receipt.descriptor != descriptor:
                raise ToolPolicyError("INVOCATION_CONFLICT", stop_segment=True)
            resume = resume_wait is not None
            if resume and (
                receipt is None
                or receipt.settlement is None
                or receipt.settlement.wait_ref != resume_wait
                or resume_wait.scope != scope
                or resume_wait.source_invocation_id != invocation_id
            ):
                raise ToolPolicyError("CONTINUATION_WAIT_MISMATCH", stop_segment=True)
            reservation = UsageReservation(
                operation_id=invocation_id,
                kind="HANDOFF"
                if tool.reference in {"delegate_agent@1", "delegate_agent@2"}
                else "TOOL",
                interval_id=binding.interval_id,
                allocation_id=binding.allocation_id,
            )
            budget = (
                await binding.store.reserve(scope, reservation, lease=lease)
                if receipt is None
                else await binding.store.recover_tool(
                    scope,
                    invocation_id,
                    lease=lease,
                    interval_id=binding.interval_id,
                    allocation_id=binding.allocation_id,
                )
            )
            if receipt is None:
                ref = await self.store.put_payload(
                    scope,
                    body.model_dump(mode="json"),
                    classification="RAW_CONTEXT",
                    kind="TOOL_ARGUMENTS",
                    lease=lease,
                )
                await self._append(
                    scope,
                    lease,
                    EventDraft(
                        event_id=uuid5(invocation_id, "requested"),
                        kind="tool.requested",
                        invocation=descriptor,
                        payload_ref=ref,
                    ),
                    journal,
                )
                receipt = await self.store.get_invocation(scope, invocation_id)
                assert receipt is not None
            else:
                # Expired original arguments cannot be recreated from a loaded copy.
                await self.store.get_payload(scope, receipt.arguments_ref)
            await self.policy.guard(context, tool, ())
            self._unchanged(context, arguments, original)
            self._admission(admitted, call.name, tool)
            if receipt.settlement is not None and not resume:
                if branch is not None and receipt.settlement.wait_ref is not None:
                    raise ToolPolicyError("TOOL_BATCH_UNEXPECTED_WAIT", stop_segment=True)
                outcome = await self._replay(context, tool, receipt, backend)
                self._unchanged(context, arguments, original)
                self._admission(admitted, call.name, tool)
                await binding.store.settle(scope, budget, None)
                return outcome
            if not resume:
                await self._event(scope, lease, receipt, "tool.authorized", journal=journal)
            if resume and prepared.decision == "NEEDS_INPUT":
                raise ToolPolicyError("CONTINUATION_INPUT_REQUIRED", stop_segment=True)
            if prepared.decision == "NEEDS_INPUT" and not resume:
                wait = WaitReference(
                    wait_id=uuid5(invocation_id, "needs-input"),
                    scope=scope,
                    kind="USER_INPUT",
                    source_invocation_id=invocation_id,
                )
                await self.store.settle_invocation(
                    scope,
                    receipt,
                    SettledInvocation(status="DEFERRED", wait_ref=wait),
                    lease=lease,
                )
                await binding.store.settle(scope, budget, None)
                return DeferredToolResult(
                    invocation_id=invocation_id, call_id=call.call_id, wait_ref=wait
                )
            async with journal.lock:
                fresh = not resume and await self.store.start_invocation(
                    scope, receipt, lease=lease
                )
            started = True
            result = await self._dispatch(
                context,
                arguments,
                tool,
                backend,
                fresh,
                resume_wait,
                budget.seconds_remaining,
                binding.investigation_deadline if branch else None,
            )
            self._unchanged(context, arguments, original)
            result = self._validate(context, tool, result)
            if batch is not None and result.wait_ref is not None:
                raise ToolPolicyError("TOOL_BATCH_UNEXPECTED_WAIT", stop_segment=True)
            try:
                await self.policy.post_execute(context, result.model_copy(deep=True))
            except ToolPolicyError:
                raise
            except Exception:
                raise ToolPolicyError("TOOL_POSTCONDITION_FAILED", stop_segment=True) from None
            self._unchanged(context, arguments, original)
            await self.policy.guard(context, tool, result.evidence)
            await self._result_access(context, tool, backend, result)
            self._unchanged(context, arguments, original)
            self._admission(admitted, call.name, tool)
            if result.wait_ref is not None:
                settlement = SettledInvocation(status="DEFERRED", wait_ref=result.wait_ref)
                outcome: ToolOutcome = DeferredToolResult(
                    invocation_id=invocation_id, call_id=call.call_id, wait_ref=result.wait_ref
                )
            else:
                assert result.output is not None
                value = ToolResultPayload(
                    output=result.output.model_dump(mode="json"),
                    references=result.evidence,
                    loaded_skill=result.loaded_skill,
                )
                ref = await self.store.put_payload(
                    scope,
                    value.model_dump(mode="json"),
                    classification="RAW_CONTEXT",
                    kind="TOOL_RESULT",
                    lease=lease,
                )
                settlement = SettledInvocation(status="COMPLETED", payload_ref=ref)
                outcome = CompletedToolResult(
                    invocation_id=invocation_id,
                    call_id=call.call_id,
                    payload_ref=ref,
                    evidence=result.evidence,
                )
            async with journal.lock:
                await self.store.settle_invocation(scope, receipt, settlement, lease=lease)
            await binding.store.settle(scope, budget, None)
            return outcome
        except asyncio.CancelledError:
            # Caller cancellation propagates. A started receipt remains pending for reconciliation.
            raise
        except ValidationError:
            error = ToolPolicyError(
                "TOOL_INPUT_INVALID" if not started else "TOOL_OUTPUT_INVALID", stop_segment=started
            )
        except ToolPolicyError as exc:
            error = exc
        except (BudgetError, TimeoutError):
            error = ToolPolicyError(
                "TOOL_TIMEOUT" if started else "TOOL_BUDGET_DENIED", stop_segment=True
            )
        except Exception:
            error = ToolPolicyError(
                "TOOL_RECONCILIATION_REQUIRED" if started else "TOOL_RUNTIME_UNAVAILABLE",
                stop_segment=True,
            )
        if branch is not None and error.code in _SECURITY | {"CONTEXT_DENIED", "TOOL_NOT_ALLOWED"}:
            # Persist an access failure that remains blocking even after a crash.
            error = ToolPolicyError("CONTEXT_REVOKED", stop_segment=True, terminal=error.terminal)
        return await self._reject_failed_invocation(
            scope=scope,
            call=call,
            invocation_id=invocation_id,
            tool=tool,
            receipt=receipt,
            lease=lease,
            started=started,
            budget=budget,
            error=error,
            journal=journal,
        )

    async def _reject_failed_invocation(
        self,
        *,
        scope: RunScope,
        call: ToolCall,
        invocation_id: UUID,
        tool: AdmittedTool | None,
        receipt: InvocationReceipt | None,
        lease: RunLease,
        started: bool,
        budget: BudgetReceipt | None,
        error: ToolPolicyError,
        journal: SegmentJournal,
    ) -> RejectedToolResult:
        binding = current_candidate_budget()
        # A started invocation requires a terminal outcome from its backend.
        rejected_terminal = False
        if receipt is not None and receipt.settlement is None and (not started or error.terminal):
            try:
                async with journal.lock:
                    await self.store.settle_invocation(
                        scope,
                        receipt,
                        SettledInvocation(
                            status="FAILED" if started else "REJECTED", safe_code=error.code
                        ),
                        lease=lease,
                    )
                rejected_terminal = True
            except InvocationStartedError:
                started = True
            except Exception:
                error = ToolPolicyError("TOOL_RUNTIME_UNAVAILABLE", stop_segment=True)
        if receipt is not None and receipt.settlement is None and started and not rejected_terminal:
            error = ToolPolicyError(error.code, stop_segment=True)
            try:
                await self._event(scope, lease, receipt, "tool.denied", error.code, journal=journal)
            except Exception:
                error = ToolPolicyError("TOOL_RUNTIME_UNAVAILABLE", stop_segment=True)
        if budget is not None and binding is not None and rejected_terminal:
            try:
                await binding.store.settle(scope, budget, None)
            except Exception:
                error = ToolPolicyError("TOOL_RUNTIME_UNAVAILABLE", stop_segment=True)
        return await self._deny(scope, call, invocation_id, tool.reference if tool else None, error)

    @staticmethod
    def _admission(admitted: AdmittedToolSet, name: str, tool: AdmittedTool) -> None:
        try:
            if admitted.resolve(name) != tool:
                raise KeyError(name)
        except (KeyError, ValueError):
            raise ToolPolicyError("TOOL_ADMISSION_REVOKED", stop_segment=True) from None

    @staticmethod
    def _validate(
        context: ToolInvocationContext, tool: AdmittedTool, value: BackendToolResult
    ) -> BackendToolResult:
        value = BackendToolResult.model_validate(value)
        if any(ref.organization_id != context.scope.organization_id for ref in value.evidence):
            raise ToolPolicyError("TENANT_MISMATCH", stop_segment=True)
        if value.wait_ref is not None:
            if (
                value.wait_ref.scope != context.scope
                or value.wait_ref.source_invocation_id != context.invocation_id
            ):
                raise ToolPolicyError("TENANT_MISMATCH", stop_segment=True)
        else:
            assert value.output is not None
            output = tool.output_contract.model_validate_json(
                value.output.model_dump_json(), strict=True
            )
            validate_output_visibility(output)
            if tool.reference == "load_skill@1" and isinstance(output, LoadedSkill):
                if value.loaded_skill != output.pin:
                    raise ToolPolicyError("TOOL_OUTPUT_INVALID", stop_segment=True)
            elif value.loaded_skill is not None:
                raise ToolPolicyError("TOOL_OUTPUT_INVALID", stop_segment=True)
            elif tool_output_size_bytes(output) > tool_output_limit(output):
                raise ToolPolicyError("TOOL_OUTPUT_LIMIT", stop_segment=True)
            value = value.model_copy(update={"output": output})
        return value

    async def _replay(
        self,
        context: ToolInvocationContext,
        tool: AdmittedTool,
        receipt: InvocationReceipt,
        backend: RecoverableToolBackend,
    ) -> ToolOutcome:
        value = receipt.settlement
        assert value is not None
        if value.status == "FAILED":
            return RejectedToolResult(
                invocation_id=receipt.descriptor.invocation_id,
                call_id=context.call_id,
                safe_code=value.safe_code or "TOOL_FAILED",
                stop_segment=value.context_failure is not None,
            )
        if value.status == "REJECTED":
            raise ToolPolicyError(value.safe_code or "TOOL_FAILED", stop_segment=True)
        if value.wait_ref is not None:
            result = self._validate(context, tool, BackendToolResult(wait_ref=value.wait_ref))
            await self.policy.guard(context, tool, result.evidence)
            if isinstance(backend, ToolWaitAccessPort):
                await backend.revalidate_wait(context, value.wait_ref)
            return DeferredToolResult(
                invocation_id=context.invocation_id,
                call_id=context.call_id,
                wait_ref=value.wait_ref,
            )
        assert value.payload_ref is not None
        payload = ToolResultPayload.model_validate(
            await self.store.get_payload(context.scope, value.payload_ref)
        )
        result = self._validate(
            context,
            tool,
            BackendToolResult(
                output=tool.output_contract.model_validate_json(
                    _encoded(payload.output), strict=True
                ),
                evidence=payload.references,
                loaded_skill=payload.loaded_skill,
            ),
        )
        await self.policy.guard(context, tool, result.evidence)
        await self._result_access(context, tool, backend, result)
        return CompletedToolResult(
            invocation_id=context.invocation_id,
            call_id=context.call_id,
            payload_ref=value.payload_ref,
            evidence=result.evidence,
        )

    @staticmethod
    async def _result_access(
        context: ToolInvocationContext,
        tool: AdmittedTool,
        backend: RecoverableToolBackend,
        result: BackendToolResult,
    ) -> None:
        if isinstance(backend, ToolResultAccessPort):
            await backend.revalidate_result(context, result.model_copy(deep=True))
        elif tool.reference == "load_skill@1":
            raise ToolPolicyError("TOOL_RESULT_VALIDATOR_UNAVAILABLE", stop_segment=True)
