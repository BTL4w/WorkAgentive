"""Compare weekly allocations without changing a task or its assignee."""

import hashlib
import json
from dataclasses import asdict, dataclass
from uuid import UUID

from app.modules.people_capacity.domain.workload import WorkloadInput, calculate_weekly_workload


@dataclass(frozen=True, slots=True)
class WeekMove:
    task_id: UUID
    target_week_id: UUID


@dataclass(frozen=True, slots=True)
class SimulationTask:
    id: UUID
    project_id: UUID
    version: int
    member: UUID
    week: UUID
    effort: int | None
    is_open: bool


@dataclass(frozen=True, slots=True)
class WeekLoad:
    member: UUID
    week: UUID
    number: int
    capacity: int | None
    leave: int
    # Includes work from other projects in the same calendar week, without IDs.
    other_efforts: tuple[int | None, ...]


@dataclass(frozen=True, slots=True)
class WorkloadSnapshot:
    project_id: UUID
    version: int
    tasks: tuple[SimulationTask, ...]
    weeks: tuple[WeekLoad, ...]


@dataclass(frozen=True, slots=True)
class Allocation:
    member: UUID
    week: UUID
    number: int
    allocated_hours: int
    effective_hours: int | None
    overload_hours: int | None
    unknown_efforts: int


@dataclass(frozen=True, slots=True)
class WorkloadComparison:
    before: tuple[Allocation, ...]
    after: tuple[Allocation, ...]
    baseline_fingerprint: str


def simulate_week_moves(
    snapshot: WorkloadSnapshot, moves: tuple[WeekMove, ...]
) -> WorkloadComparison:
    tasks = {t.id: t for t in snapshot.tasks}
    targets = {m.task_id: m.target_week_id for m in moves}
    slots = {(w.member, w.week) for w in snapshot.weeks}
    if (
        not moves
        or len(targets) != len(moves)
        or len(tasks) != len(snapshot.tasks)
        or len(slots) != len(snapshot.weeks)
        or not targets.keys() <= tasks.keys()
    ):
        raise ValueError("INVALID_WEEK_MOVE")
    for task in tasks.values():
        if (
            not task.is_open
            or task.project_id != snapshot.project_id
            or (task.member, task.week) not in slots
            or (
                task.id in targets
                and (targets[task.id] == task.week or (task.member, targets[task.id]) not in slots)
            )
        ):
            raise ValueError("INVALID_WEEK_MOVE")

    def calculate(w: WeekLoad, changes: dict[UUID, UUID]) -> Allocation:
        efforts = w.other_efforts + tuple(
            t.effort
            for t in snapshot.tasks
            if t.member == w.member and changes.get(t.id, t.week) == w.week
        )
        known = tuple(e for e in efforts if e is not None)
        unknown = len(efforts) - len(known)
        load = calculate_weekly_workload(
            WorkloadInput(w.member, w.week, w.capacity or 0, None, w.leave, known)
        )
        capacity = load.effective_capacity_hours if w.capacity is not None else None
        hours = load.allocated_effort_hours
        overload = None if capacity is None or unknown else max(0, hours - capacity)
        return Allocation(w.member, w.week, w.number, hours, capacity, overload, unknown)

    return WorkloadComparison(
        tuple(calculate(w, {}) for w in snapshot.weeks),
        tuple(calculate(w, targets) for w in snapshot.weeks),
        hashlib.sha256(
            json.dumps(asdict(snapshot), sort_keys=True, default=str).encode()
        ).hexdigest(),
    )
