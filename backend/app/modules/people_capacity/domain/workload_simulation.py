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
    def dependency_risk(self) -> bool:
        return bool(self.blocks or self.blocked_by or self.uncertain_links)

    @property
    def deadline(self) -> Literal["UNKNOWN", "LATE", "WITHIN_WEEK", "AFTER_WEEK", "CLEAR"]:
        if self.due is None or self.start is None or self.end is None:
            return "UNKNOWN"
        if self.due < self.start:
            return "LATE"
        if self.due > self.end:
            return "AFTER_WEEK"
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


@dataclass(frozen=True, slots=True)
class _Window:
    start: date | None
    end: date | None
    due: date | None

    def valid(self, today: date | None) -> bool:
        if self.start is None or self.end is None or self.start > self.end:
            return False
        if self.due and not self.start <= self.due <= self.end:
            return False
        return today is None or (self.due or self.end) >= today


class DependencyGraph:
    """Inspect only ancestors and descendants. Never cross into a sibling branch."""

    def __init__(self, links: tuple[RelatedTask, ...]) -> None:
        self.edges: dict[tuple[UUID, bool], list[RelatedTask]] = {}
        for link in links:
            self.edges.setdefault((link.task, link.is_predecessor), []).append(link)

    def check(
        self,
        task: SimulationTask,
        slot: WeekLoad,
        *,
        today: date | None = None,
        targets: dict[UUID, WeekLoad] | None = None,
    ) -> ScheduleCheck:
        root = _Window(slot.start, slot.end, task.due)
        blocked_by = blocks = uncertain = checked = 0
        for backward in (True, False):
            pending = [(task.id, root)]
            seen: set[UUID] = set()
            while pending:
                current, window = pending.pop()
                if current in seen:
                    continue
                seen.add(current)
                for edge in self.edges.get((current, backward), ()):
                    checked += 1
                    dst = targets.get(edge.other) if targets else None
                    other = _Window(
                        dst.start if dst else edge.start, dst.end if dst else edge.end, edge.due
                    )
                    pending.append((edge.other, other))
                    earlier, later = (other, window) if backward else (window, other)
                    if (earlier.start and later.end and earlier.start > later.end) or (
                        earlier.start and later.due and earlier.start > later.due
                    ):
                        if backward:
                            blocked_by += 1
                        else:
                            blocks += 1
                    elif not other.valid(today) or not window.start or not window.end:
                        uncertain += 1
                    elif earlier.end and later.start and earlier.end < later.start:
                        continue
                    # Existing deadlines establish order for unchanged weeks only.
                    # A hypothetical move still needs review for overlapping windows.
                    elif targets is not None or not (
                        earlier.due and later.due and earlier.due < later.due
                    ):
                        uncertain += 1
        return ScheduleCheck(task.due, slot.start, slot.end, blocked_by, blocks, uncertain, checked)


def _schedule_checks(
    snapshot: WorkloadSnapshot, moves: tuple[WeekMove, ...]
) -> tuple[ScheduleCheck, ...]:
    tasks = {t.id: t for t in snapshot.tasks}
    weeks = {w.week: w for w in snapshot.weeks}
    targets = {m.task_id: weeks[m.target_week_id] for m in moves}
    graph = DependencyGraph(snapshot.links)
    return tuple(graph.check(tasks[task], dst, targets=targets) for task, dst in targets.items())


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
