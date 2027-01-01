"""Only an authorized snapshot can enter a weekly comparison."""

from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol
from uuid import UUID

from app.modules.identity.domain.auth import AuthenticatedActor
from app.modules.organization.domain.roles import MembershipRole
from app.modules.people_capacity.application.week_move_policy import review_plan
from app.modules.people_capacity.domain.workload_simulation import (
    ScheduleCheck,
    WeekMove,
    WorkloadSnapshot,
    allocations,
    fingerprint,
    simulate_week_moves,
)
from work_management_ai.runtime.contracts import ContextReference
from work_management_ai.tools.planning.exploration import (
    Candidate,
    ExplorationInput,
    ExplorationResult,
    ExplorationScope,
    MemberLoad,
    Trial,
)
from work_management_ai.tools.planning.simulation import (
    MoveCheck,
    SimulationInput,
    SimulationResult,
    WeeklyChange,
)


def _checks(checks: tuple[ScheduleCheck, ...]) -> tuple[MoveCheck, ...]:
    return tuple(MoveCheck.model_validate(c, from_attributes=True) for c in checks)


class SimulationSource(Protocol):
    async def candidates(
        self, actor: AuthenticatedActor, ref: ContextReference, scope: ExplorationScope
    ) -> tuple[WorkloadSnapshot, dict[UUID, str]] | None: ...

    async def load(
        self, actor: AuthenticatedActor, ref: ContextReference, request: SimulationInput
    ) -> tuple[WorkloadSnapshot, tuple[WeekMove, ...]] | None: ...


@dataclass(frozen=True, slots=True)
class SimulationService:
    source: SimulationSource

    @staticmethod
    def _permitted(
        actor: AuthenticatedActor,
        ref: ContextReference,
        request: SimulationInput | ExplorationScope,
    ) -> bool:
        return not (
            actor.role not in (MembershipRole.ADMIN, MembershipRole.MANAGER)
            or ref.organization_id != actor.organization_id
            or ref.resource_type.upper() != "PROJECT"
            or ref.reference_id != request.project_ref
            or ref.version != request.baseline_version
        )

    async def explore(
        self, *, actor: AuthenticatedActor, ref: ContextReference, request: ExplorationInput
    ) -> ExplorationResult | None:
        scope = request.scope
        if not self._permitted(actor, ref, scope):
            return None
        observed = datetime.now(UTC)
        loaded = await self.source.candidates(actor, ref, scope)
        if loaded is None:
            return None
        snapshot, titles = loaded
        digest = fingerprint(snapshot)
        if (snapshot.project_id, snapshot.version) != (ref.resource_id, ref.version) or (
            request.baseline_fingerprint and request.baseline_fingerprint != digest
        ):
            return None

        # Compare every alternative over exactly the same members and weeks.
        before = allocations(snapshot, ())
        source = {a.member: a for a in before if a.number == scope.source_week}
        target = {a.member: a for a in before if a.number != scope.source_week}
        names = {w.member: w.display_name for w in snapshot.weeks}
        loads: list[MemberLoad] = []
        members: dict[UUID, int] = {}
        incomplete = False
        for mid, src in source.items():
            dest = target[mid]
            if src.overload_hours is None:
                incomplete = True
                continue
            if not src.overload_hours:
                continue
            if (
                dest.overload_hours is None
                or src.effective_hours is None
                or dest.effective_hours is None
            ):
                incomplete = True
                continue
            members[mid] = len(members) + 1
            loads.append(
                MemberLoad(
                    member=members[mid],
                    display_name=names[mid],
                    source=src.allocated_hours,
                    source_capacity=src.effective_hours,
                    target=dest.allocated_hours,
                    target_capacity=dest.effective_hours,
                )
            )
        counts = Counter(titles.values())
        candidates: list[Candidate] = []
        ids: dict[int, UUID] = {}
        for t in snapshot.tasks:
            if t.member not in members:
                continue
            if t.effort is None or counts[titles[t.id]] != 1:
                incomplete = True
                continue
            index = len(candidates) + 1
            ids[index] = t.id
            candidates.append(
                Candidate(
                    index=index,
                    title=titles[t.id],
                    member=members[t.member],
                    hours=t.effort,
                    due=t.due,
                )
            )
        destination = next(iter(target.values()))
        trials: list[Trial] = []
        for indices in request.options:
            if not set(indices) <= ids.keys():
                return None
            moves = tuple(WeekMove(ids[i], destination.week) for i in indices)
            comparison = simulate_week_moves(snapshot, moves)
            trials.append(
                Trial(
                    indices=indices,
                    checks=_checks(comparison.checks),
                    overload_before=sum(
                        a.overload_hours or 0 for a in before if a.member in members
                    ),
                    overload_after=sum(
                        a.overload_hours or 0 for a in comparison.after if a.member in members
                    ),
                    moved_hours=sum(candidates[i - 1].hours for i in indices),
                    new_target_overload=sum(
                        max(0, (a.overload_hours or 0) - (target[a.member].overload_hours or 0))
                        for a in comparison.after
                        if a.member in members and a.number != scope.source_week
                    ),
                )
            )
        return ExplorationResult(
            observed_at=observed,
            baseline_fingerprint=digest,
            source_week=scope.source_week,
            target_week=destination.number,
            incomplete=incomplete,
            loads=tuple(loads),
            candidates=tuple(candidates),
            trials=tuple(trials),
        )

    async def compare(
        self, *, actor: AuthenticatedActor, ref: ContextReference, request: SimulationInput
    ) -> SimulationResult | None:
        if not self._permitted(actor, ref, request):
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
        names = {w.member: w.display_name for w in baseline.weeks}
        return SimulationResult(
            review=review_plan(baseline, moves[0]) if len(moves) == 1 else None,
            observed_at=observed_at,
            baseline_fingerprint=result.baseline_fingerprint,
            checks=_checks(result.checks),
            changes=tuple(
                WeeklyChange(
                    membership_id=a.member,
                    display_name=names[a.member],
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
