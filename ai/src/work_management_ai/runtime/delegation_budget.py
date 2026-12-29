"""Private, preflighted Work pair. A grant holds capacity, never dispatch authority."""

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Protocol, runtime_checkable
from uuid import UUID, uuid5

from work_management_ai.runtime.contracts import AgentHandoffV2, AgentId, ContextReference
from work_management_ai.runtime.run_budget import ChildAllocation, RunBudgetPort
from work_management_ai.runtime.session_history import ToolArgumentsPayload
from work_management_ai.runtime.session_log import InvocationDescriptor
from work_management_ai.runtime.tool_loop_contracts import RunLease, RunScope

INVESTIGATION_READS = {AgentId.WORK_INTELLIGENCE: 1, AgentId.RISK: 2}


def investigation_minimum(agent: AgentId, evidence: Iterable[ContextReference]) -> tuple[int, int]:
    # With a pinned target Risk reads the snapshot before its first model call.
    pinned = agent is AgentId.RISK and any(
        ref.resource_type.upper() in {"TASK", "RISK_CONTEXT"} and ref.version is not None
        for ref in evidence
    )
    return (1 if pinned else 2), INVESTIGATION_READS[agent]


def delegation_allocation_id(receipt_id: UUID) -> UUID:
    return uuid5(receipt_id, "child-budget")


@dataclass(frozen=True)
class DelegationBranch:
    descriptor: InvocationDescriptor
    payload: ToolArgumentsPayload
    handoff: AgentHandoffV2


@dataclass(frozen=True)
class GroupGrant:
    group_id: UUID
    allocations: tuple[ChildAllocation, ...]
    replayed: bool


@runtime_checkable
class GroupBudgetPort(RunBudgetPort, Protocol):
    async def reserve_group(
        self,
        scope: RunScope,
        branches: tuple[DelegationBranch, ...],
        *,
        interval_id: UUID,
        lease: RunLease,
        expected_sequence: int,
    ) -> GroupGrant: ...

    async def reconcile_group(
        self, scope: RunScope, group_id: UUID, *, lease: RunLease
    ) -> tuple[UUID, ...]:
        """Release terminal branches and return invocation IDs still awaiting receipts."""
        ...
