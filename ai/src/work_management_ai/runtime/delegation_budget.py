"""Preflighted read-only pair. A grant holds capacity, never dispatch authority."""

from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol, runtime_checkable
from uuid import UUID, uuid5

from work_management_ai.runtime.contracts import (
    AgentHandoffV2,
    AgentId,
    ContextReference,
    ParallelRead,
)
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


PAIR_READS = {
    DelegationPair.WORK: (ParallelRead.PROJECT, ParallelRead.PROJECT),
    DelegationPair.RISK: (ParallelRead.RISK, ParallelRead.RISK),
    DelegationPair.MIXED: (ParallelRead.PROJECT, ParallelRead.RISK),
}


def pinned_pairs(
    enabled: frozenset[DelegationPair], pins: set[tuple[str, str]]
) -> frozenset[DelegationPair]:
    return frozenset(pair for pair in enabled if all(op.pin in pins for op in PAIR_READS[pair]))


def pair_kind(handoffs: tuple[AgentHandoffV2, ...]) -> DelegationPair | None:
    if len(handoffs) != 2:
        return None
    first, second = handoffs
    if first.actor != second.actor or first.orchestration_run_id != second.orchestration_run_id:
        return None
    operations = (first.parallel_read, second.parallel_read)
    if operations[0] == operations[1]:
        left, right = (h.locked_project or h.locked_task for h in handoffs)
        if not left or not right or left.resource_id == right.resource_id:
            return None
    for pair, reads in PAIR_READS.items():
        if operations == reads or operations == reads[::-1]:
            return pair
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
    refs = tuple(evidence)
    targets: dict[ParallelRead, set[UUID]] = {op: set() for op in ParallelRead}
    for ref in refs:
        if op := ParallelRead.for_target(ref):
            targets[op].add(ref.resource_id)
    result: set[DelegationPair] = set()
    for pair, reads in PAIR_READS.items():
        if pair not in enabled:
            continue
        if any(op.pin[0] not in specialists or len(targets[op]) < reads.count(op) for op in reads):
            continue
        minima = [investigation_minimum(op.pin[0], refs) for op in reads]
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
