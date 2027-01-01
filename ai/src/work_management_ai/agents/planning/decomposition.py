"""Same-week breakdowns. All indices are one-based."""

from datetime import date
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictInt, model_validator

from work_management_ai.runtime.contracts import JsonValue

type Hours = Annotated[StrictInt, Field(ge=1, le=10000)]
type Title = Annotated[str, Field(min_length=1, max_length=200)]
type TaskLimit = Annotated[StrictInt, Field(ge=1, le=3)]
type Count = Annotated[StrictInt, Field(ge=2, le=6)]


class _Frozen(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)


class SplitRequest(_Frozen):
    mode: Literal["EXPLICIT", "IF_NEEDED", "COMPARE", "COMBINE"]
    target_week: StrictInt | None = Field(
        default=None, ge=1, le=2147483647, exclude_if=lambda v: v is None
    )
    max_tasks: TaskLimit = Field(default=1, exclude_if=lambda v: v == 1)
    redistribute: bool = Field(default=False, strict=True)
    count: Count | None = None

    @model_validator(mode="after")
    def comparison_only(self) -> "SplitRequest":
        if self.max_tasks > 1 and self.mode != "IF_NEEDED":
            raise ValueError("MULTI_SPLIT_REQUIRES_FALLBACK")
        if self.mode == "COMBINE" and (self.target_week is None or not self.redistribute):
            raise ValueError("INVALID_COMBINED_SCOPE")
        if self.target_week is not None and self.mode not in {"COMPARE", "COMBINE"}:
            raise ValueError("UNEXPECTED_DESTINATION")
        return self


class Part(_Frozen):
    title: Title
    deliverable: str = Field(min_length=1, max_length=400)
    hours: Hours
    skills: tuple[Annotated[str, Field(min_length=1, max_length=80)], ...] = Field(
        min_length=1, max_length=10
    )
    depends_on: tuple[Annotated[StrictInt, Field(ge=1, le=5)], ...] = Field(max_length=5)


class Breakdown(_Frozen):
    parts: tuple[Part, ...] = Field(min_length=2, max_length=6)

    @model_validator(mode="after")
    def ordered(self) -> "Breakdown":
        if len({p.title.casefold() for p in self.parts}) != len(self.parts):
            raise ValueError("DUPLICATE_PART")
        for i, p in enumerate(self.parts, 1):
            if len(set(p.depends_on)) != len(p.depends_on) or any(n >= i for n in p.depends_on):
                raise ValueError("INVALID_PART_ORDER")
        return self


class SplitChoice(_Frozen):
    breakdown: Breakdown | None
    clarification: str | None = Field(max_length=300)

    @model_validator(mode="after")
    def one_answer(self) -> "SplitChoice":
        if bool(self.breakdown) == bool(self.clarification):
            raise ValueError("EXPECTED_BREAKDOWN_OR_QUESTION")
        return self


class TaskChoice(SplitChoice):
    task: Title


class BatchChoice(_Frozen):
    choices: tuple[TaskChoice, ...] = Field(min_length=2, max_length=3)

    @model_validator(mode="after")
    def distinct_sources(self) -> "BatchChoice":
        if len({c.task.casefold() for c in self.choices}) != len(self.choices):
            raise ValueError("DUPLICATE_SPLIT_SOURCE")
        return self


class SplitAttempt(_Frozen):
    fingerprint: str = Field(pattern="^[a-f0-9]{64}$")
    choice: SplitChoice | BatchChoice


class SplitFacts(_Frozen):
    task: Title
    description: str
    criteria: tuple[str, ...]
    skills: tuple[str, ...]
    due: date
    total: Hours
    remaining: Hours
    done_text: str = ""
    next_steps: str = ""
    started: bool
    free_hours: tuple[int, ...]


class PreparedSplit(_Frozen):
    candidates: tuple[SplitFacts, ...] = Field(default=(), max_length=3, exclude_if=lambda v: not v)
    facts: SplitFacts | None = None
    blocker: str | None = None
    fingerprint: str = ""


class SplitLoad(_Frozen):
    member: str
    before: int
    after: int
    capacity: int


class SplitAllocation(_Frozen):
    task: Title
    source: str
    due: date
    total: Hours
    remaining: Hours
    parts: tuple[Part, ...]
    owners: tuple[str, ...]
    external_links: int

    @model_validator(mode="after")
    def conserved(self) -> "SplitAllocation":
        Breakdown(parts=self.parts)
        if (
            len(self.parts) != len(self.owners)
            or self.remaining > self.total
            or sum(p.hours for p in self.parts) != self.remaining
        ):
            raise ValueError("INVALID_SPLIT_ALLOCATION")
        return self


class SplitOption(SplitAllocation):
    week: int
    loads: tuple[SplitLoad, ...]


class SplitBundle(_Frozen):
    tasks: tuple[SplitAllocation, ...] = Field(min_length=1, max_length=3)
    loads: tuple[SplitLoad, ...]
    overload_before: StrictInt = Field(ge=1)
    overload_after: StrictInt = Field(ge=0)
    search_limited: bool
    blockers: tuple[str, ...] = ()

    @model_validator(mode="after")
    def reconciled(self) -> "SplitBundle":
        rows = {r.member: r for r in self.loads}
        delta: dict[str, int] = {}
        titles = [t.task.casefold() for t in self.tasks]
        for t in self.tasks:
            delta[t.source] = delta.get(t.source, 0) - t.total
            for part, owner in zip(t.parts, t.owners, strict=True):
                titles.append(part.title.casefold())
                delta[owner] = delta.get(owner, 0) + part.hours
        relief = sum(max(0, r.before - r.capacity) for r in self.loads)
        if (
            len(set(titles)) != len(titles)
            or len(rows) != len(self.loads)
            or rows.keys() != delta.keys()
            or not relief
            or self.overload_before - self.overload_after != relief
            or any(
                r.before + delta[r.member] != r.after or not 0 <= r.after <= r.capacity
                for r in self.loads
            )
        ):
            raise ValueError("INVALID_JOINT_LOAD")
        return self


class SplitPlan(_Frozen):
    project_id: UUID
    project_name: str
    project_version: int
    task_id: UUID
    task_version: int
    source_id: UUID
    owner_ids: tuple[UUID, ...]
    fingerprint: str = Field(pattern="^[a-f0-9]{64}$")
    request: SplitRequest
    option: SplitOption

    @model_validator(mode="after")
    def binding(self) -> "SplitPlan":
        o = self.option
        Breakdown(parts=o.parts)
        if (
            self.request.mode in {"COMPARE", "COMBINE"}
            or self.request.max_tasks != 1
            or not (len(o.parts) == len(o.owners) == len(self.owner_ids))
            or sum(p.hours for p in o.parts) != o.remaining
            or o.remaining > o.total
            or (self.request.count and len(o.parts) != self.request.count)
        ):
            raise ValueError("INVALID_SPLIT_BINDING")
        return self


class SplitComparison(_Frozen):
    bundle: SplitBundle | None = Field(default=None, exclude_if=lambda v: v is None)
    week: int
    option: SplitOption | None = None
    blocker: str | None = None
    clarification: str | None = None
    review: SplitPlan | None = None

    @model_validator(mode="after")
    def consistent(self) -> "SplitComparison":
        if (
            sum(map(bool, (self.option, self.blocker, self.bundle))) != 1
            or (self.review and self.review.option != self.option)
            or (self.option and self.option.week != self.week)
        ):
            raise ValueError("INVALID_SPLIT_RESULT")
        return self

    def observation(self) -> dict[str, JsonValue]:
        view = self.model_dump(mode="json", exclude={"review"})
        plan = self.bundle or self.option
        if plan:
            view["newly_full_slots"] = sum(r.before < r.capacity == r.after for r in plan.loads)
        return {"decomposition": True, **view}
