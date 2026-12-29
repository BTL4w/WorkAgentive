"""Preflighted read-only pair. A grant holds capacity, never dispatch authority."""

from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol, runtime_checkable
from uuid import UUID, uuid5

from work_management_ai.runtime.contracts import AgentHandoffV2, AgentId, ContextReference
from work_management_ai.runtime.run_budget import ChildAllocation, RunBudgetPort
from work_management_ai.runtime.session_history import ToolArgumentsPayload
from work_management_ai.runtime.session_log import InvocationDescriptor
from work_management_ai.runtime.tool_loop_contracts import RunLease, RunScope, ToolLoopUsage

INVESTIGATION_READS = {AgentId.WORK_INTELLIGENCE: 1, AgentId.RISK: 2}


def investigation_minimum(agent: AgentId, evidence: Iterable[ContextReference]) -> tuple[int, int]:
    # With a pinned target Risk reads the snapshot before its first model call.
    pinned = agent is AgentId.RISK and any(
        ref.resource_type.upper() in {"TASK", "RISK_CONTEXT"} and ref.version is not None
        for ref in evidence
    )
    return (1 if pinned else 2), INVESTIGATION_READS[agent]


class DelegationPair(StrEnum):
    WORK = "work-work"
    RISK = "risk-risk"
    MIXED = "work-risk"


def pair_kind(handoffs: tuple[AgentHandoffV2, ...]) -> DelegationPair | None:
    if len(handoffs) != 2:
        return None
    first, second = handoffs
    if first.locked_project and second.locked_project:
        if first.locked_project.resource_id != second.locked_project.resource_id:
            return DelegationPair.WORK
    elif first.locked_task and second.locked_task:
        if first.locked_task.resource_id != second.locked_task.resource_id:
            return DelegationPair.RISK
    elif (first.locked_project and second.locked_task) or (
        second.locked_project and first.locked_task
    ):
        return DelegationPair.MIXED
    return None


def offer_pairs(
    enabled: frozenset[DelegationPair],
    specialists: set[AgentId],
    evidence: Iterable[ContextReference],
    available: ToolLoopUsage,
    segment_seconds: int,
) -> frozenset[DelegationPair]:
    """Estimate before the current request. Reservation still checks live balances."""
    if (
        not enabled
        or available.root_model_requests < 2
        or available.handoffs < 2
        or available.segments < 2
        or available.active_seconds < 2 * segment_seconds
    ):
        return frozenset()
    refs = [ref for ref in evidence if ref.version and ref.freshness_required]
    projects = {ref.resource_id for ref in refs if ref.resource_type.upper() == "PROJECT"}
    tasks = {
        ref.resource_id
        for ref in refs
        if (
            ref.resource_type.upper() == "TASK"
            or (ref.resource_type.upper() == "RISK_CONTEXT" and ref.fingerprint)
        )
    }
    counts = {AgentId.WORK_INTELLIGENCE: len(projects), AgentId.RISK: len(tasks)}
    result: set[DelegationPair] = set()
    work, risk = AgentId.WORK_INTELLIGENCE, AgentId.RISK
    for pair, agents in (
        (DelegationPair.WORK, (work, work)),
        (DelegationPair.RISK, (risk, risk)),
        (DelegationPair.MIXED, (work, risk)),
    ):
        if pair not in enabled:
            continue
        if any(agent not in specialists or counts[agent] < agents.count(agent) for agent in agents):
            continue
        minima = [investigation_minimum(agent, refs) for agent in agents]
        if available.total_model_requests >= 2 + sum(
            m for m, _ in minima
        ) and available.total_tool_calls >= 2 + sum(t for _, t in minima):
            result.add(pair)
    return frozenset(result)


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
