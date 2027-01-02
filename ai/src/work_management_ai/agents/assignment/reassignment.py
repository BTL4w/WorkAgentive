"""Read-only comparisons and immutable plans for human review."""

from datetime import date
from typing import Literal, Protocol, runtime_checkable
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PositiveInt,
    ValidationInfo,
    field_validator,
    model_validator,
)

from work_management_ai.agents.planning.decomposition import (
    PreparedSplit,
    SplitAllocation,
    SplitAttempt,
    SplitComparison,
    SplitRequest,
)
from work_management_ai.runtime.contracts import ContextReference, JsonValue


class _Frozen(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


MAX_TEAM_CHANGES = 40
MAX_TEAM_OPTIONS = 10

type RankingReason = Literal[
    "LOWER_OVERLOAD",
    "FEWER_STARTED",
    "FEWER_NEWLY_FULL",
    "LOWER_PEAK_LOAD",
    "MORE_EVEN_LOAD",
    "FEWER_CHANGES",
    "FEWER_OPEN_LINKS",
]


class TeamBalance(_Frozen):
    """Allowed changes to distinct tasks from one project week."""

    allow_transfers: bool = Field(default=True, strict=True)
    target_week: PositiveInt | None = Field(default=None, strict=True, le=2147483647)
    keep_started: bool = Field(default=False, strict=True)
    require_both: bool = Field(default=False, strict=True, exclude_if=lambda v: not v)
    min_changes: PositiveInt = Field(default=1, strict=True, le=MAX_TEAM_CHANGES)
    max_changes: PositiveInt = Field(default=5, strict=True, le=MAX_TEAM_CHANGES)
    # Keep historical plan serialization (and therefore card IDs) for the default.
    max_options: PositiveInt = Field(
        default=3, strict=True, le=MAX_TEAM_OPTIONS, exclude_if=lambda v: v == 3
    )


class ReassignmentScope(_Frozen):
    split: SplitRequest | None = Field(default=None, exclude_if=lambda v: v is None)
    team_balance: TeamBalance | None = Field(
        default=None,
        exclude_if=lambda v: v is None,
        description="Only for whole-task plans. Must be null for any split, including IF_NEEDED.",
    )
    week: PositiveInt = Field(le=2147483647, strict=True)
    task_title: str | None = Field(default=None, min_length=1, max_length=300)
    recipient: str | None = Field(
        default=None,
        min_length=1,
        max_length=255,
        description=(
            "Exact teammate name supplied by the user. Use null for open selection. "
            "Never use pronouns, roles or descriptions of the requester as names."
        ),
    )
    priority: Literal["BALANCE", "CONTINUITY"] = "BALANCE"
    request_review: bool = Field(default=False, strict=True)

    @field_validator("team_balance")
    @classmethod
    def normalize_fallback_defaults(
        cls, team: TeamBalance | None, info: ValidationInfo
    ) -> TeamBalance | None:
        # IF_NEEDED runs exactly this whole-task comparison first. Never discard
        # custom constraints or mix an explicit split with a team plan.
        split = info.data.get("split")
        if split and split.mode == "IF_NEEDED" and team == TeamBalance():
            return None
        return team

    @model_validator(mode="after")
    def valid_team_scope(self) -> "ReassignmentScope":
        if self.split and (
            self.team_balance
            or self.recipient
            or (self.split.mode != "EXPLICIT" and self.request_review)
            or (self.split.mode == "IF_NEEDED" and self.task_title)
            or (self.split.target_week is not None and self.split.target_week <= self.week)
        ):
            raise ValueError("INVALID_SPLIT_SCOPE")
        team = self.team_balance
        if team and (
            self.task_title
            or self.recipient
            or team.min_changes > team.max_changes
            or (
                team.require_both
                and (not team.allow_transfers or not team.target_week or team.max_changes < 2)
            )
            or (team.target_week is None and not team.allow_transfers)
            or (team.target_week is not None and team.target_week <= self.week)
        ):
            raise ValueError("INVALID_TEAM_SCOPE")
        return self


class TransferOption(_Frozen):
    task_title: str
    source: str
    target: str
    hours: PositiveInt
    source_before: PositiveInt
    source_capacity: int = Field(ge=0)
    target_before: int = Field(ge=0)
    target_capacity: PositiveInt
    skills: tuple[str, ...] = Field(min_length=1)
    due: date
    open_links: int = Field(ge=0)
    in_progress: bool

    @model_validator(mode="after")
    def validate_load(self) -> "TransferOption":
        if (
            self.hours > self.source_before
            or self.target_before + self.hours > self.target_capacity
            or self.source == self.target
        ):
            raise ValueError("INVALID_TRANSFER_LOAD")
        return self


class ReassignmentPlan(_Frozen):
    project_id: UUID
    project_version: PositiveInt
    project_name: str
    week_id: UUID
    task_id: UUID
    task_version: PositiveInt
    source_id: UUID
    target_id: UUID
    scope: ReassignmentScope
    option: TransferOption
    baseline_fingerprint: str = Field(pattern="^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def validate_binding(self) -> "ReassignmentPlan":
        if (
            self.scope.team_balance is not None
            or not self.scope.request_review
            or self.option.source_before <= self.option.source_capacity
            or self.source_id == self.target_id
            or self.scope.task_title not in (None, self.option.task_title)
            or self.scope.recipient not in (None, self.option.target)
        ):
            raise ValueError("INVALID_TRANSFER_REVIEW")
        return self


class TransferComparison(_Frozen):
    priority: Literal["BALANCE", "CONTINUITY"] = Field(
        default="BALANCE", exclude_if=lambda v: v == "BALANCE"
    )
    week: PositiveInt
    eligible_count: int = Field(ge=0)
    options: tuple[TransferOption, ...] = Field(max_length=3)
    blockers: tuple[str, ...]
    review: ReassignmentPlan | None = None

    def observation(self) -> dict[str, JsonValue]:
        """No private review arguments or rejected-pair reasons on eligible options."""
        options: list[JsonValue] = []
        for item in self.options:
            options.append(
                {
                    **item.model_dump(mode="json", exclude={"skills"}),
                    "verified_matching_skills": list(item.skills),
                    "source_after": item.source_before - item.hours,
                    "target_after": item.target_before + item.hours,
                    "target_spare_hours": item.target_capacity - item.target_before - item.hours,
                    "newly_full_slots": int(
                        item.target_before + item.hours == item.target_capacity
                    ),
                }
            )
        return {
            "week": self.week,
            "priority": self.priority,
            "eligible_count": self.eligible_count,
            "options": options,
            "blockers": [] if options else list(self.blockers),
        }

    @model_validator(mode="after")
    def validate_selection(self) -> "TransferComparison":
        if any(o.source_before <= o.source_capacity for o in self.options):
            raise ValueError("SOURCE_NOT_OVERLOADED")
        if len(self.options) != min(self.eligible_count, 3) or (
            self.review is not None
            and (
                not self.options
                or self.review.option != self.options[0]
                or self.week != self.review.scope.week
            )
        ):
            raise ValueError("INVALID_TRANSFER_COMPARISON")
        return self


class TeamChange(_Frozen):
    task: str
    source: str
    target: str
    source_week: PositiveInt
    target_week: PositiveInt
    hours: PositiveInt
    due: date | None
    skills: tuple[str, ...]
    in_progress: bool
    open_links: int = Field(ge=0)

    # Older receipts have no destination calendar. Never infer it from a week number.
    target_end: date | None = Field(default=None, exclude_if=lambda v: v is None)

    @model_validator(mode="after")
    def one_effect(self) -> "TeamChange":
        move = self.source_week != self.target_week
        if move != (self.source == self.target) or (not move and not self.skills):
            raise ValueError("INVALID_TEAM_CHANGE")
        return self


class TeamLoad(_Frozen):
    member: str
    week: PositiveInt
    before: int = Field(ge=0)
    after: int = Field(ge=0)
    capacity: int = Field(ge=0)


class TeamOption(_Frozen):
    changes: tuple[TeamChange, ...] = Field(min_length=1, max_length=MAX_TEAM_CHANGES)
    loads: tuple[TeamLoad, ...] = Field(min_length=2, max_length=2 * MAX_TEAM_CHANGES)
    overload_before: int = Field(ge=0)
    overload_after: int = Field(ge=0)


class CombinedBlock(SplitComparison):
    """No individual method is recommended when a required combination fails."""

    target_week: PositiveInt
    target_start: date | None = None
    latest_due: date | None = None
    task_count: PositiveInt | None = None

    @model_validator(mode="after")
    def blocked_only(self) -> "CombinedBlock":
        if not self.blocker or self.target_week <= self.week:
            raise ValueError("INVALID_COMBINED_BLOCK")
        if self.blocker == "ALL_TASKS_DUE_BEFORE_TARGET_WEEK" and not (
            self.latest_due
            and self.target_start
            and self.latest_due < self.target_start
            and self.task_count
        ):
            raise ValueError("INVALID_DEADLINE_EVIDENCE")
        return self

    def observation(self) -> dict[str, JsonValue]:
        return {
            "combined_plan": True,
            "individual_methods_evaluated_separately": False,
            **self.model_dump(mode="json", exclude_none=True),
        }


class CombinedPlan(TeamOption):
    """One read-only simulation. Every row reflects all three kinds of changes."""

    week: PositiveInt
    target_week: PositiveInt
    split: SplitAllocation
    split_started: bool
    search_limited: Literal[True] = True
    review: None = None

    @model_validator(mode="after")
    def reconciled(self) -> "CombinedPlan":
        delta: dict[tuple[str, int], int] = {}

        def add(member: str, week: int, hours: int) -> None:
            key = member, week
            delta[key] = delta.get(key, 0) + hours

        parent = self.split
        add(parent.source, self.week, -parent.total)
        for part, owner in zip(parent.parts, parent.owners, strict=True):
            add(owner, self.week, part.hours)
        for c in self.changes:
            add(c.source, c.source_week, -c.hours)
            add(c.target, c.target_week, c.hours)
        tasks = [parent.task, *(c.task for c in self.changes), *(p.title for p in parent.parts)]
        rows = {(r.member, r.week): r for r in self.loads}
        relief = sum(
            max(0, r.before - r.capacity) - max(0, r.after - r.capacity)
            for r in self.loads
            if r.week == self.week
        )
        if (
            self.target_week <= self.week
            or {c.target_week for c in self.changes} != {self.week, self.target_week}
            or any(c.source_week != self.week for c in self.changes)
            or len(set(tasks)) != len(tasks)
            or rows.keys() != delta.keys()
            or len(rows) != len(self.loads)
            or any(r.before + delta[key] != r.after for key, r in rows.items())
            or any(
                rows[c.target, c.target_week].after > rows[c.target, c.target_week].capacity
                for c in self.changes
            )
            or any(
                rows[m, self.week].after > rows[m, self.week].capacity
                for m in (*parent.owners, parent.source)
            )
            or relief <= 0
            or self.overload_before - self.overload_after != relief
        ):
            raise ValueError("INVALID_COMBINED_PLAN")
        return self

    def observation(self) -> dict[str, JsonValue]:
        return {
            "combined_plan": True,
            **self.model_dump(mode="json", exclude={"review"}),
            "newly_full_slots": sum(r.before < r.capacity == r.after for r in self.loads),
        }


class BoundChange(_Frozen):
    task_id: UUID
    task_version: PositiveInt
    source_id: UUID
    target_id: UUID
    move_week: bool


class TeamPlan(_Frozen):
    project_id: UUID
    project_version: PositiveInt
    project_name: str
    scope: ReassignmentScope
    option: TeamOption
    edits: tuple[BoundChange, ...]
    baseline_fingerprint: str = Field(pattern="^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def validate_binding(self) -> "TeamPlan":
        team = self.scope.team_balance
        if (
            not team
            or not self.scope.request_review
            or not team.min_changes <= len(self.edits) <= team.max_changes
            or (team.require_both and len({e.move_week for e in self.edits}) != 2)
            or len(self.edits) != len(self.option.changes)
            or len({e.task_id for e in self.edits}) != len(self.edits)
        ):
            raise ValueError("INVALID_TEAM_PLAN")
        for edit, change in zip(self.edits, self.option.changes, strict=True):
            if (
                edit.source_id == edit.target_id
                or change.source_week != self.scope.week
                or edit.move_week != (change.target_week != change.source_week)
                or (edit.move_week and change.target_week != team.target_week)
                or (not edit.move_week and not team.allow_transfers)
                or (team.keep_started and change.in_progress)
            ):
                raise ValueError("TEAM_PLAN_OUT_OF_SCOPE")
        return self


class CurrentLoad(_Frozen):
    member: str
    hours: int = Field(ge=0)
    capacity: int = Field(ge=0)


class DeadlineConflict(_Frozen):
    target_week: PositiveInt
    target_start: date
    tasks_due_before_start: PositiveInt
    earliest_due: date
    latest_due: date
    # A bounded sample of affected assignees, never internal membership IDs.
    affected: tuple[CurrentLoad, ...] = Field(max_length=5)
    affected_count: PositiveInt


class TeamComparison(_Frozen):
    deadline_conflict: DeadlineConflict | None = Field(default=None, exclude_if=lambda v: v is None)
    priority: Literal["BALANCE", "CONTINUITY"] = "BALANCE"
    as_of: date | None = Field(default=None, exclude_if=lambda v: v is None)
    week: PositiveInt
    options: tuple[TeamOption, ...] = Field(max_length=MAX_TEAM_OPTIONS)
    blockers: tuple[str, ...]
    search_limited: bool
    eligible_transfer_pairs: int = Field(default=0, ge=0)
    eligible_week_moves: int = Field(default=0, ge=0)
    ranking_reason: RankingReason | None = Field(default=None, exclude_if=lambda v: v is None)
    review: TeamPlan | None = None

    @model_validator(mode="after")
    def validate_selection(self) -> "TeamComparison":
        if self.review and (
            not self.options
            or self.review.option != self.options[0]
            or self.review.scope.week != self.week
        ):
            raise ValueError("INVALID_TEAM_SELECTION")
        return self

    def observation(self, *, summaries: bool = False) -> dict[str, JsonValue]:
        view: dict[str, JsonValue] = {
            "team_balance": True,
            **self.model_dump(mode="json", exclude={"review", "options"}),
        }

        if self.deadline_conflict:
            view["transfer_only_impact_evaluated"] = False

        if self.options:
            # Stable, one-based references for both the full and compact views.
            view["recommended_option"] = 1
            best = self.options[0]
            started = sum(c.in_progress for c in best.changes)
            more_changes: list[JsonValue] = [
                i
                for i, option in enumerate(self.options[1:], 2)
                if option.loads == best.loads
                and len(option.changes) > len(best.changes)
                and sum(c.in_progress for c in option.changes) == started
            ]
            if more_changes:
                view["same_load_more_changes_options"] = more_changes
            alternatives = [
                (sum(c.in_progress for c in option.changes), i)
                for i, option in enumerate(self.options[1:], 2)
                if option.overload_after == best.overload_after
            ]
            if alternatives:
                count, index = min(alternatives)
                if count < started:
                    view["same_relief_fewer_started_option"] = index

        def exposure(option: TeamOption) -> dict[str, JsonValue]:
            # Counts describe evidence, not a probability or a severity classification.
            return {
                "change_count": len(option.changes),
                "started_tasks": sum(c.in_progress for c in option.changes),
                "newly_full_slots": sum(r.before < r.capacity == r.after for r in option.loads),
                "open_links": sum(c.open_links for c in option.changes),
                "due_today": sum(c.due == self.as_of for c in option.changes)
                if self.as_of
                else None,
                "undated": sum(c.due is None for c in option.changes),
                "earliest_due": min(
                    (c.due.isoformat() for c in option.changes if c.due), default=None
                ),
            }

        if not summaries:
            view["options"] = [{**o.model_dump(mode="json"), **exposure(o)} for o in self.options]
            return view

        # Never drop a whole alternative or claim that a partial list is the plan.
        view["summary_only"] = True
        view["options"] = [
            {
                "hours": sum(c.hours for c in o.changes),
                "week_moves": sum(c.source_week != c.target_week for c in o.changes),
                **exposure(o),
                "overload_before": o.overload_before,
                "overload_after": o.overload_after,
                "affected_members": len({row.member for row in o.loads}),
            }
            for o in self.options
        ]
        return view


type StrategyName = Literal["transfers", "schedule", "split"]


class StrategyImpact(_Frozen):
    strategy: StrategyName
    overload_after: int = Field(ge=0)
    started_tasks: int = Field(ge=0)
    newly_full_slots: int = Field(ge=0)
    links: int = Field(ge=0)
    changes: PositiveInt

    def rank(self) -> tuple[int, ...]:
        return (
            self.overload_after,
            self.started_tasks,
            self.newly_full_slots,
            self.links,
            self.changes,
        )


class StrategyComparison(SplitComparison):
    """Read-only best whole plan per strategy alongside the split or its blocker."""

    transfers: TeamComparison
    schedule: TeamComparison | None
    overload_before: int = Field(ge=0)
    split_started: bool
    strategy_order: tuple[StrategyName, ...] = Field(
        default=(), max_length=3, exclude_if=lambda v: not v
    )
    ranking_reason: RankingReason | None = Field(default=None, exclude_if=lambda v: v is None)

    @model_validator(mode="after")
    def advice_only(self) -> "StrategyComparison":
        if self.review or any(
            plan and (plan.review or plan.week != self.week or len(plan.options) > 1)
            for plan in (self.transfers, self.schedule)
        ):
            raise ValueError("INVALID_STRATEGY_COMPARISON")
        if self.strategy_order:
            available = {
                name
                for name, ok in (
                    ("transfers", self.transfers.options),
                    ("schedule", self.schedule and self.schedule.options),
                    ("split", self.option),
                )
                if ok
            }
            if len(self.strategy_order) != len(available) or set(self.strategy_order) != available:
                raise ValueError("INVALID_STRATEGY_ORDER")
        return self

    def ranked(self) -> list[StrategyImpact]:
        impacts: list[StrategyImpact] = []
        for plan in (self.transfers, self.schedule):
            if not plan or not plan.options:
                continue
            best = plan.options[0]
            impacts.append(
                StrategyImpact(
                    strategy="transfers" if plan is self.transfers else "schedule",
                    overload_after=best.overload_after,
                    started_tasks=sum(c.in_progress for c in best.changes),
                    newly_full_slots=sum(r.before < r.capacity == r.after for r in best.loads),
                    links=sum(c.open_links for c in best.changes),
                    changes=len(best.changes),
                )
            )
        if self.option:
            split = self.option
            relief = sum(
                max(0, r.before - r.capacity) - max(0, r.after - r.capacity) for r in split.loads
            )
            impacts.append(
                StrategyImpact(
                    strategy="split",
                    overload_after=self.overload_before - relief,
                    started_tasks=int(self.split_started),
                    newly_full_slots=sum(r.before < r.capacity == r.after for r in split.loads),
                    links=split.external_links + sum(len(p.depends_on) for p in split.parts),
                    changes=len(split.parts),
                )
            )
        if self.strategy_order:
            return sorted(impacts, key=lambda item: self.strategy_order.index(item.strategy))
        # Older receipts only contain the affected rows, without the full team baseline.
        return sorted(impacts, key=StrategyImpact.rank)

    def observation(self) -> dict[str, JsonValue]:
        view = self.model_dump(
            mode="json", exclude={"review", "transfers", "schedule", "strategy_order"}
        )
        view["decomposition"] = True
        if self.blocker == "SPECIFY_ONE_OPEN_TASK":
            view["split_evaluation"] = {
                "status": "NOT_EVALUATED",
                "required_input": "ONE_OPEN_TASK_TITLE",
                "feasibility": "UNKNOWN",
            }
        view["ranked_strategies"] = [item.model_dump(mode="json") for item in self.ranked()]
        for name, plan in (("transfers", self.transfers), ("schedule", self.schedule)):
            if plan:
                detail = plan.observation()
                # A zero for a disallowed method would look like a failed search.
                detail.pop("recommended_option", None)
                if name == "transfers":
                    detail.pop("eligible_week_moves", None)
                else:
                    detail.pop("eligible_transfer_pairs", None)
                    detail.pop("transfer_only_impact_evaluated", None)
                view[name] = detail
        return view


def parse_comparison(
    value: object, scope: ReassignmentScope
) -> TransferComparison | TeamComparison | SplitComparison | CombinedPlan:
    if scope.split:
        if scope.split.mode == "COMBINE":
            if isinstance(value, dict) and "changes" in value:
                plan = CombinedPlan.model_validate(value)
                if (
                    plan.week != scope.week
                    or plan.target_week != scope.split.target_week
                    or (scope.task_title and plan.split.task != scope.task_title)
                    or (scope.split.count and len(plan.split.parts) != scope.split.count)
                ):
                    raise ValueError("COMPARISON_SCOPE_MISMATCH")
                return plan
            blocked = CombinedBlock.model_validate(value)
            if blocked.week != scope.week or blocked.target_week != scope.split.target_week:
                raise ValueError("COMPARISON_SCOPE_MISMATCH")
            return blocked
        if scope.split.mode == "COMPARE":
            split = StrategyComparison.model_validate(value)
            if bool(split.schedule) != bool(scope.split.target_week) or (
                split.option and scope.task_title and split.option.task != scope.task_title
            ):
                raise ValueError("COMPARISON_SCOPE_MISMATCH")
        else:
            split = SplitComparison.model_validate(value)
        if split.bundle and (
            scope.split.mode != "IF_NEEDED"
            or scope.split.max_tasks < 2
            or len(split.bundle.tasks) > scope.split.max_tasks
            or any(
                scope.split.count and len(t.parts) != scope.split.count for t in split.bundle.tasks
            )
        ):
            raise ValueError("COMPARISON_SCOPE_MISMATCH")
        if split.week != scope.week or (
            split.review and (not scope.request_review or split.review.request != scope.split)
        ):
            raise ValueError("COMPARISON_SCOPE_MISMATCH")
        return split
    result = (
        TeamComparison.model_validate(value)
        if scope.team_balance
        else TransferComparison.model_validate(value)
    )
    limits = scope.team_balance
    if (
        isinstance(result, TeamComparison)
        and limits
        and (
            len(result.options) > limits.max_options
            or any(
                not limits.min_changes <= len(o.changes) <= limits.max_changes
                for o in result.options
            )
        )
    ):
        raise ValueError("COMPARISON_LIMIT_MISMATCH")
    if result.week != scope.week or (result.review and result.review.scope != scope):
        raise ValueError("COMPARISON_SCOPE_MISMATCH")
    return result


class CurrentMemberLoad(_Frozen):
    member: str = Field(min_length=1, max_length=200)
    allocated: int = Field(ge=0)
    capacity: int | None = Field(ge=0)
    unknown_efforts: int = Field(ge=0)


class CurrentWorkload(_Frozen):
    """Hours include concurrent work. Task count covers open project work on this team."""

    week: PositiveInt
    project_tasks: int = Field(ge=0)
    rows: tuple[CurrentMemberLoad, ...] = Field(min_length=1, max_length=100)

    def capacity_totals(self) -> dict[str, int]:
        """Keep unused member hours separate from the net team balance."""
        spare = excess = 0
        for row in self.rows:
            if row.unknown_efforts or row.capacity is None:
                return {}
            delta = row.capacity - row.allocated
            spare += max(0, delta)
            excess += max(0, -delta)
        return {"spare": spare, "excess": excess, "net": spare - excess}


@runtime_checkable
class CurrentWorkloadPort(Protocol):
    async def current_workload(
        self, project: ContextReference, week: int
    ) -> CurrentWorkload | None: ...


class ReassignmentPort(Protocol):
    async def compare(
        self, project: ContextReference, scope: ReassignmentScope
    ) -> TransferComparison | TeamComparison | None: ...


@runtime_checkable
class SplitPort(Protocol):
    async def split(
        self,
        project: ContextReference,
        scope: ReassignmentScope,
        attempt: SplitAttempt | None = None,
    ) -> PreparedSplit | SplitComparison | TeamComparison | CombinedPlan | None: ...
