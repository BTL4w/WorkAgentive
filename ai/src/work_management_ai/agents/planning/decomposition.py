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
    mode: Literal["EXPLICIT", "IF_NEEDED", "COMPARE"]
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
        if self.target_week is not None and self.mode != "COMPARE":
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


class SplitOption(_Frozen):
    task: Title
    source: str
    week: int
    due: date
    total: Hours
    remaining: Hours
    parts: tuple[Part, ...]
    owners: tuple[str, ...]
    loads: tuple[SplitLoad, ...]
    external_links: int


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
            self.request.mode == "COMPARE"
            or self.request.max_tasks != 1
            or not (len(o.parts) == len(o.owners) == len(self.owner_ids))
            or sum(p.hours for p in o.parts) != o.remaining
            or o.remaining > o.total
            or (self.request.count and len(o.parts) != self.request.count)
        ):
            raise ValueError("INVALID_SPLIT_BINDING")
        return self


class SplitComparison(_Frozen):
    week: int
    option: SplitOption | None = None
    blocker: str | None = None
    clarification: str | None = None
    review: SplitPlan | None = None

    @model_validator(mode="after")
    def consistent(self) -> "SplitComparison":
        if (
            bool(self.option) == bool(self.blocker)
            or (self.review and self.review.option != self.option)
            or (self.option and self.option.week != self.week)
        ):
            raise ValueError("INVALID_SPLIT_RESULT")
        return self

    def observation(self) -> dict[str, JsonValue]:
        return {"decomposition": True, **self.model_dump(mode="json", exclude={"review"})}
