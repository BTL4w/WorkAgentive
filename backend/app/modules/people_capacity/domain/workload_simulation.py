"""Compare weekly allocations without changing a task or its assignee."""

import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import date
from typing import Literal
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
    due: date | None = None
    title: str = ""


@dataclass(frozen=True, slots=True)
class WeekLoad:
    member: UUID
    week: UUID
    number: int
    capacity: int | None
    leave: int
    # Includes work from other projects in the same calendar week, without IDs.
    other_efforts: tuple[int | None, ...]
    start: date | None = None
    end: date | None = None
    display_name: str | None = None


@dataclass(frozen=True, slots=True)
class RelatedTask:
    task: UUID
    other: UUID
    is_predecessor: bool
    start: date | None
    end: date | None
    due: date | None


@dataclass(frozen=True, slots=True)
class ScheduleCheck:
    due: date | None
    start: date | None
    end: date | None
    blocked_by: int
    blocks: int
    uncertain_links: int
    checked_links: int

    @property
    def deadline(self) -> Literal["UNKNOWN", "LATE", "WITHIN_WEEK", "CLEAR"]:
        if self.due is None or self.start is None or self.end is None:
            return "UNKNOWN"
        if self.due < self.start:
            return "LATE"
        return "WITHIN_WEEK" if self.due < self.end else "CLEAR"


@dataclass(frozen=True, slots=True)
class WorkloadSnapshot:
    project_id: UUID
    version: int
    tasks: tuple[SimulationTask, ...]
    weeks: tuple[WeekLoad, ...]
    links: tuple[RelatedTask, ...] = ()
    project_name: str = ""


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
    checks: tuple[ScheduleCheck, ...]


def _schedule_checks(
    snapshot: WorkloadSnapshot, moves: tuple[WeekMove, ...]
) -> tuple[ScheduleCheck, ...]:
    tasks = {t.id: t for t in snapshot.tasks}
    weeks = {w.week: w for w in snapshot.weeks}
    targets = {m.task_id: weeks[m.target_week_id] for m in moves}
    checks: list[ScheduleCheck] = []
    for task, dst in targets.items():
        blocked_by = blocks = uncertain = checked = 0
        for link in snapshot.links:
            if link.task != task:
                continue
            checked += 1
            # Both ends may move in the same independent hypothesis.
            other = targets.get(link.other)
            start = other.start if other else link.start
            end = other.end if other else link.end
            if dst.start is None or dst.end is None:
                uncertain += 1
            elif link.is_predecessor and start is not None and start > dst.end:
                blocked_by += 1
            elif not link.is_predecessor and (
                (end is not None and end < dst.start)
                or (link.due is not None and link.due < dst.start)
            ):
                blocks += 1
            elif (
                start is None
                or end is None
                or (end >= dst.start if link.is_predecessor else start <= dst.end)
            ):
                uncertain += 1
        checks.append(
            ScheduleCheck(
                tasks[task].due, dst.start, dst.end, blocked_by, blocks, uncertain, checked
            )
        )
    return tuple(checks)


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

    return WorkloadComparison(
        allocations(snapshot, ()),
        allocations(snapshot, moves),
        fingerprint(snapshot),
        _schedule_checks(snapshot, moves),
    )


def fingerprint(snapshot: WorkloadSnapshot) -> str:
    return hashlib.sha256(
        json.dumps(asdict(snapshot), sort_keys=True, default=str).encode()
    ).hexdigest()


def allocations(snapshot: WorkloadSnapshot, moves: tuple[WeekMove, ...]) -> tuple[Allocation, ...]:
    targets = {m.task_id: m.target_week_id for m in moves}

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

    return tuple(calculate(w, targets) for w in snapshot.weeks)
