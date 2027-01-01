"""Eligibility for a human-reviewed, week-only edit of one open task."""

from app.modules.people_capacity.domain.workload_simulation import (
    WeekMove,
    WorkloadSnapshot,
    simulate_week_moves,
)
from work_management_ai.tools.planning.week_move import WeekMovePlan


def review_plan(snapshot: WorkloadSnapshot, move: WeekMove) -> WeekMovePlan | None:
    comparison = simulate_week_moves(snapshot, (move,))
    task = next(t for t in snapshot.tasks if t.id == move.task_id)
    loads = {a.week: a for a in comparison.before if a.member == task.member}
    src, dst = loads[task.week], loads[move.target_week_id]
    check = comparison.checks[0]
    # TaskService requires any existing due date to stay within the target week.
    # Undated tasks retain no date and require explicit human review.
    if (
        not task.title
        or not snapshot.project_name
        or not task.effort
        or check.start is None
        or check.end is None
        or (task.due is not None and not check.start <= task.due <= check.end)
        or check.blocks
        or check.blocked_by
        or check.uncertain_links
        or src.effective_hours is None
        or dst.effective_hours is None
        or src.unknown_efforts
        or dst.unknown_efforts
        or dst.allocated_hours + task.effort > dst.effective_hours
    ):
        return None
    return WeekMovePlan(
        project_id=snapshot.project_id,
        project_version=snapshot.version,
        project_name=snapshot.project_name,
        task_id=task.id,
        task_version=task.version,
        task_title=task.title,
        source_id=task.week,
        target_id=move.target_week_id,
        source_week=src.number,
        target_week=dst.number,
        start=check.start,
        end=check.end,
        due=task.due,
        hours=task.effort,
        source_before=src.allocated_hours,
        target_before=dst.allocated_hours,
        source_capacity=src.effective_hours,
        target_capacity=dst.effective_hours,
        baseline_fingerprint=comparison.baseline_fingerprint,
    )
