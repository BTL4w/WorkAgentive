"""Verified facts for comparing same-week changes of assignee."""

from collections import Counter
from dataclasses import dataclass
from datetime import date
from uuid import UUID

from app.modules.people_capacity.domain.workload_simulation import (
    SimulationTask,
    WorkloadSnapshot,
    allocations,
)
from work_management_ai.agents.assignment.reassignment import (
    ReassignmentScope,
    TeamChange,
    TransferOption,
)


@dataclass(frozen=True)
class TeamMember:
    id: UUID
    name: str
    skills: tuple[str, ...]


@dataclass(frozen=True)
class TaskRequirements:
    id: UUID
    skills: tuple[str, ...]
    in_progress: bool


@dataclass(frozen=True)
class TransferSnapshot:
    workload: WorkloadSnapshot
    team: tuple[TeamMember, ...]
    requirements: tuple[TaskRequirements, ...]
    today: date


@dataclass(frozen=True)
class Candidate:
    task: SimulationTask
    recipient: UUID
    option: TransferOption


@dataclass(frozen=True)
class TransferPair:
    task: SimulationTask
    recipient: UUID
    change: TeamChange
    source_before: int
    source_capacity: int
    target_before: int
    target_capacity: int


def transfer_pairs(
    snapshot: TransferSnapshot, scope: ReassignmentScope
) -> tuple[list[TransferPair], tuple[str, ...]]:
    """Validate immutable constraints. A pair may still need another task to move."""
    data = snapshot.workload
    team = {member.id: member for member in snapshot.team}
    requirements = {r.id: r for r in snapshot.requirements}
    loads = {(a.member, a.week): a for a in allocations(data, ())}
    slots = {(w.member, w.week): w for w in data.weeks}
    names = Counter(m.name for m in snapshot.team)
    titles = Counter(t.title for t in data.tasks)
    reasons: set[str] = set()
    candidates: list[TransferPair] = []
    if scope.recipient and names[scope.recipient] != 1:
        return [], ("RECIPIENT_NOT_UNIQUE_ON_TEAM",)
    if scope.task_title and titles[scope.task_title] != 1:
        return [], ("TASK_NOT_UNIQUE_ON_TEAM",)
    for task in data.tasks:
        if scope.task_title and scope.task_title != task.title:
            continue
        src = loads.get((task.member, task.week))
        req = requirements.get(task.id)
        source = team.get(task.member)
        if (
            not task.is_open
            or task.project_id != data.project_id
            or not source
            or names[source.name] != 1
            or titles[task.title] != 1
            or not req
            or not src
            or src.number != scope.week
            or not task.effort
            or src.effective_hours is None
            or src.unknown_efforts
        ):
            reasons.add("INCOMPLETE_OR_AMBIGUOUS_TASK")
            continue
        if not src.overload_hours and scope.team_balance is None:
            reasons.add("SOURCE_NOT_OVERLOADED")
            continue
        slot = slots[task.member, task.week]
        if (
            not task.due
            or not slot.start
            or not slot.end
            or task.due < snapshot.today
            or not slot.start <= task.due <= slot.end
        ):
            reasons.add("DEADLINE_UNVERIFIED_OR_PAST")
            continue
        links = [link for link in data.links if link.task == task.id]
        # Equal or missing deadlines cannot establish order for overlapping weeks.
        if any(
            link.start is None
            or link.end is None
            or (
                (
                    link.end >= slot.start
                    and (link.start > slot.end or link.due is None or link.due >= task.due)
                )
                if link.is_predecessor
                else (
                    link.start <= slot.end
                    and (link.end < slot.start or link.due is None or link.due <= task.due)
                )
            )
            for link in links
        ):
            reasons.add("DEPENDENCY_CONFLICT_OR_UNKNOWN")
            continue
        required = tuple(sorted({" ".join(label.lower().split()) for label in req.skills}))
        if not required or not all(required):
            reasons.add("MISSING_SKILL_REQUIREMENTS")
            continue
        for person in snapshot.team:
            if person.id == task.member or (scope.recipient and scope.recipient != person.name):
                continue
            dst = loads.get((person.id, task.week))
            if names[person.name] != 1 or not set(required).issubset(person.skills):
                reasons.add("UNVERIFIED_SKILLS_OR_IDENTITY")
                continue
            if (
                not dst
                or dst.number != scope.week
                or dst.unknown_efforts
                or not dst.effective_hours
                or task.effort > dst.effective_hours
            ):
                reasons.add("INSUFFICIENT_OR_UNKNOWN_CAPACITY")
                continue
            candidates.append(
                TransferPair(
                    task,
                    person.id,
                    TeamChange(
                        task=task.title,
                        source=source.name,
                        target=person.name,
                        source_week=scope.week,
                        target_week=scope.week,
                        hours=task.effort,
                        skills=required,
                        due=task.due,
                        open_links=len(links),
                        in_progress=req.in_progress,
                    ),
                    src.allocated_hours,
                    src.effective_hours,
                    dst.allocated_hours,
                    dst.effective_hours,
                )
            )
    return candidates, tuple(sorted(reasons)) or (() if candidates else ("NO_MATCHING_PAIR",))


def simulate(
    snapshot: TransferSnapshot, scope: ReassignmentScope
) -> tuple[list[Candidate], tuple[str, ...]]:
    pairs, blockers = transfer_pairs(snapshot, scope)
    reasons = set(blockers)
    candidates: list[Candidate] = []
    for pair in pairs:
        c = pair.change
        if pair.target_before + c.hours > pair.target_capacity:
            reasons.add("INSUFFICIENT_OR_UNKNOWN_CAPACITY")
            continue
        assert c.due is not None
        candidates.append(
            Candidate(
                pair.task,
                pair.recipient,
                TransferOption(
                    task_title=c.task,
                    source=c.source,
                    target=c.target,
                    hours=c.hours,
                    source_before=pair.source_before,
                    source_capacity=pair.source_capacity,
                    target_before=pair.target_before,
                    target_capacity=pair.target_capacity,
                    skills=c.skills,
                    due=c.due,
                    open_links=c.open_links,
                    in_progress=c.in_progress,
                ),
            )
        )
    return candidates, tuple(sorted(reasons))
