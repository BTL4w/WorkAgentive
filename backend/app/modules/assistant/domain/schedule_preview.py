"""Public, read-only projections of Planning's independent week-move trials."""

from pydantic import BaseModel, Field, PositiveInt

from work_management_ai.agents.assignment.reassignment import TeamLoad
from work_management_ai.tools.planning.exploration import ExplorationResult
from work_management_ai.tools.planning.simulation import (
    MoveCheck,
    SimulationInput,
    SimulationResult,
)


class ScheduleTask(BaseModel):
    title: str
    check: MoveCheck


class ScheduleTrial(BaseModel):
    tasks: tuple[ScheduleTask, ...] = Field(min_length=1, max_length=5)
    loads: tuple[TeamLoad, ...] = Field(min_length=2, max_length=10)
    review_week: PositiveInt | None = None


class SchedulePreview(BaseModel):
    trials: tuple[ScheduleTrial, ...] = Field(min_length=1, max_length=6)
    limited: bool


def schedule_preview(data: dict[str, object]) -> SchedulePreview | None:
    if data.get("exploration"):
        result = ExplorationResult.model_validate(data["exploration"])
        candidates = {c.index: c for c in result.candidates}
        members = {m.member: m for m in result.loads}
        trials: list[ScheduleTrial] = []
        for trial in result.trials:
            tasks: list[ScheduleTask] = []
            moved: dict[int, int] = {}
            if len(trial.indices) != len(trial.checks):
                return None
            for index, check in zip(trial.indices, trial.checks, strict=True):
                candidate = candidates.get(index)
                if not candidate or candidate.member not in members:
                    return None
                tasks.append(ScheduleTask(title=candidate.title, check=check))
                moved[candidate.member] = moved.get(candidate.member, 0) + candidate.hours
            loads: list[TeamLoad] = []
            for member, hours in moved.items():
                m = members[member]
                name = m.display_name or f"#{member}"
                loads.extend(
                    (
                        TeamLoad(
                            member=name,
                            week=result.source_week,
                            before=m.source,
                            after=m.source - hours,
                            capacity=m.source_capacity,
                        ),
                        TeamLoad(
                            member=name,
                            week=result.target_week,
                            before=m.target,
                            after=m.target + hours,
                            capacity=m.target_capacity,
                        ),
                    )
                )
            trials.append(
                ScheduleTrial(
                    tasks=tuple(tasks),
                    loads=tuple(loads),
                    review_week=result.target_week if trial.eligible and len(tasks) == 1 else None,
                )
            )
        if not trials:
            return None
        return SchedulePreview(
            trials=tuple(trials), limited=result.incomplete or data.get("limited") is True
        )

    if not data.get("simulation"):
        return None
    comparison = SimulationResult.model_validate(data["simulation"])
    request = SimulationInput.model_validate(data.get("request"))
    if len(comparison.checks) != len(request.moves):
        return None
    tasks = [
        ScheduleTask(title=m.task_title, check=c)
        for m, c in zip(request.moves, comparison.checks, strict=True)
    ]
    loads = []
    ids = list(dict.fromkeys(c.membership_id for c in comparison.changes))
    for row in comparison.changes:
        if row.capacity is None or row.unknown_before or row.unknown_after:
            return None
        loads.append(
            TeamLoad(
                member=row.display_name or f"#{ids.index(row.membership_id) + 1}",
                week=row.week_number,
                before=row.before,
                after=row.after,
                capacity=row.capacity,
            )
        )
    week = None
    if len(tasks) == 1 and tasks[0].check.clear and len(loads) == 2:
        target = next((r for r in loads if r.after > r.before), None)
        if target and target.after <= target.capacity:
            week = target.week
    return SchedulePreview(
        trials=(ScheduleTrial(tasks=tuple(tasks), loads=tuple(loads), review_week=week),),
        limited=False,
    )
