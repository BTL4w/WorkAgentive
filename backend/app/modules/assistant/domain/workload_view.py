"""Read-only chat views composed from validated Assignment results."""

from datetime import date
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, PositiveInt

from app.modules.assistant.domain.schedule_preview import SchedulePreview
from app.modules.assistant.domain.week_moves import TeamTable
from work_management_ai.agents.assignment.reassignment import (
    CombinedBlock,
    CombinedPlan,
    StrategyComparison,
    TeamChange,
    TeamComparison,
    TeamLoad,
)
from work_management_ai.agents.planning.decomposition import (
    SplitAllocation,
    SplitComparison,
    SplitLoad,
    SplitOption,
)
from work_management_ai.schemas.workload_layout import WorkloadLayout


class DeadlineView(BaseModel):
    kind: Literal["deadline"] = "deadline"
    week: PositiveInt
    target_week: PositiveInt
    task_count: PositiveInt
    latest_due: date
    target_start: date


class WorkloadOption(BaseModel):
    method: Literal["transfers", "schedule", "split", "combined", "mixed"]
    overload_before: int = Field(ge=0)
    overload_after: int = Field(ge=0)
    changes: tuple[TeamChange, ...] = ()
    splits: tuple[SplitAllocation, ...] = ()
    loads: tuple[TeamLoad, ...]
    split_started: bool | None = None


class WorkloadView(BaseModel):
    kind: Literal["combined", "batch", "strategies"]
    week: PositiveInt
    search_limited: bool
    options: tuple[WorkloadOption, ...] = Field(min_length=1, max_length=3)


type Preview = SchedulePreview | WorkloadView | DeadlineView | TeamTable | SplitOption


type PresentedPreview = tuple[Preview, WorkloadLayout | None]


def present(view: Preview, raw: object) -> PresentedPreview:
    """Bind only to the verified preview from the same completed agent run."""
    if isinstance(view, DeadlineView):
        return view, None
    layout = WorkloadLayout.read(raw)
    if (
        layout
        and {"comparison", "recommendation"}.intersection(layout.blocks)
        and (not isinstance(view, (TeamTable, WorkloadView)) or len(view.options) < 2)
    ):
        return view, None
    return view, layout


def _loads(week: int, rows: tuple[SplitLoad, ...]) -> tuple[TeamLoad, ...]:
    return tuple(TeamLoad(week=week, **r.model_dump()) for r in rows)


def _strategies(result: StrategyComparison) -> WorkloadView | None:
    options: list[WorkloadOption] = []
    for impact in result.ranked():
        if impact.strategy == "split":
            split = result.option
            if split is None:
                continue
            options.append(
                WorkloadOption(
                    method="split",
                    overload_before=result.overload_before,
                    overload_after=impact.overload_after,
                    loads=_loads(result.week, split.loads),
                    splits=(
                        SplitAllocation.model_validate(split.model_dump(exclude={"week", "loads"})),
                    ),
                    split_started=result.split_started,
                )
            )
        else:
            comparison = result.transfers if impact.strategy == "transfers" else result.schedule
            if comparison and comparison.options:
                options.append(
                    WorkloadOption(method=impact.strategy, **comparison.options[0].model_dump())
                )
    if not options:
        return None
    return WorkloadView(
        kind="strategies",
        week=result.week,
        options=tuple(options),
        search_limited=any(c and c.search_limited for c in (result.transfers, result.schedule)),
    )


def workload_preview(data: dict[str, object]) -> Preview | None:
    """Project public display fields only. Review binding is handled independently."""
    if "changes" in data and "split" in data:
        plan = CombinedPlan.model_validate(data)
        return WorkloadView(
            kind="combined",
            week=plan.week,
            search_limited=plan.search_limited,
            options=(
                WorkloadOption(
                    method="combined",
                    overload_before=plan.overload_before,
                    overload_after=plan.overload_after,
                    changes=plan.changes,
                    loads=plan.loads,
                    splits=(plan.split,),
                    split_started=plan.split_started,
                ),
            ),
        )
    if data.get("blocker") == "ALL_TASKS_DUE_BEFORE_TARGET_WEEK":
        conflict = CombinedBlock.model_validate(data)
        if conflict.task_count and conflict.latest_due and conflict.target_start:
            return DeadlineView(
                week=conflict.week,
                target_week=conflict.target_week,
                task_count=conflict.task_count,
                latest_due=conflict.latest_due,
                target_start=conflict.target_start,
            )
        return None
    if "transfers" in data:
        return _strategies(StrategyComparison.model_validate(data))
    if "option" in data and "blocker" in data and "target_week" not in data:
        result = SplitComparison.model_validate(data)
        if result.bundle:
            batch = result.bundle
            return WorkloadView(
                kind="batch",
                week=result.week,
                search_limited=batch.search_limited,
                options=(
                    WorkloadOption(
                        method="split",
                        overload_before=batch.overload_before,
                        overload_after=batch.overload_after,
                        loads=_loads(result.week, batch.loads),
                        splits=batch.tasks,
                    ),
                ),
            )
        return None if result.review else result.option
    if "search_limited" in data:
        team = TeamComparison.model_validate(data)
        if team.options:
            return TeamTable(
                week=team.week,
                priority=team.priority,
                search_limited=team.search_limited,
                options=team.options,
            )
    return None


class SelectWorkloadOption(BaseModel):
    model_config = ConfigDict(extra="forbid")
    option: int = Field(strict=True, ge=1, le=10)


class WorkloadReview(BaseModel):
    id: UUID
    project: str
    week: PositiveInt
    option: PositiveInt
    plan: WorkloadOption | SplitOption
    status: Literal["PENDING", "REJECTED", "REVISE", "APPLIED", "EXPIRED", "STALE"]
    expires_at: AwareDatetime


def selected_option(view: Preview | None, number: int) -> WorkloadOption | SplitOption | None:
    if isinstance(view, SplitOption):
        return view if number == 1 else None
    if not isinstance(view, (TeamTable, WorkloadView)) or not 1 <= number <= len(view.options):
        return None
    if isinstance(view, WorkloadView):
        return view.options[number - 1]
    whole = view.options[number - 1]
    moves = sum(c.source_week != c.target_week for c in whole.changes)
    method: Literal["transfers", "schedule", "mixed"] = (
        "transfers" if not moves else "schedule" if moves == len(whole.changes) else "mixed"
    )
    return WorkloadOption(method=method, **whole.model_dump())
