"""Only an authorized snapshot can enter a weekly comparison."""

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

from app.modules.identity.domain.auth import AuthenticatedActor
from app.modules.organization.domain.roles import MembershipRole
from app.modules.people_capacity.domain.workload_simulation import (
    WeekMove,
    WorkloadSnapshot,
    simulate_week_moves,
)
from work_management_ai.runtime.contracts import ContextReference
from work_management_ai.tools.planning.simulation import (
    SimulationInput,
    SimulationResult,
    WeeklyChange,
)


class SimulationSource(Protocol):
    async def load(
        self, actor: AuthenticatedActor, ref: ContextReference, request: SimulationInput
    ) -> tuple[WorkloadSnapshot, tuple[WeekMove, ...]] | None: ...


@dataclass(frozen=True, slots=True)
class SimulationService:
    source: SimulationSource

    async def compare(
        self, *, actor: AuthenticatedActor, ref: ContextReference, request: SimulationInput
    ) -> SimulationResult | None:
        if (
            actor.role not in (MembershipRole.ADMIN, MembershipRole.MANAGER)
            or ref.organization_id != actor.organization_id
            or ref.resource_type.upper() != "PROJECT"
            or ref.reference_id != request.project_ref
            or ref.version != request.baseline_version
        ):
            return None
        observed_at = datetime.now(UTC)
        loaded = await self.source.load(actor, ref, request)
        if loaded is None:
            return None
        baseline, moves = loaded
        if (baseline.project_id, baseline.version) != (ref.resource_id, ref.version):
            return None
        result = simulate_week_moves(baseline, moves)
        tasks = {t.id: t for t in baseline.tasks}
        return SimulationResult(
            observed_at=observed_at,
            baseline_fingerprint=result.baseline_fingerprint,
            changes=tuple(
                WeeklyChange(
                    membership_id=a.member,
                    week_id=a.week,
                    week_number=a.number,
                    move_indices=tuple(
                        i
                        for i, m in enumerate(moves)
                        if tasks[m.task_id].member == a.member
                        and a.week in (tasks[m.task_id].week, m.target_week_id)
                    ),
                    capacity=a.effective_hours,
                    before=a.allocated_hours,
                    after=b.allocated_hours,
                    unknown_before=a.unknown_efforts,
                    unknown_after=b.unknown_efforts,
                    overload_before=a.overload_hours,
                    overload_after=b.overload_hours,
                )
                for a, b in zip(result.before, result.after, strict=True)
            ),
        )
