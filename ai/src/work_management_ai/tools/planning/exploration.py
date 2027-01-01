"""Bounded, read-only overload exploration for a verified project."""

from datetime import date
from typing import Annotated, Literal, Protocol, runtime_checkable
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StrictInt, model_validator

from work_management_ai.runtime.contracts import ContextReference
from work_management_ai.tools.planning.simulation import MoveCheck

EXPLORE = "planning.explore_week_moves@1"
MAX_TASKS = 40
type Week = Annotated[StrictInt, Field(ge=1, le=2147483647)]
type Option = Annotated[
    tuple[Annotated[StrictInt, Field(ge=1, le=MAX_TASKS)], ...], Field(min_length=1, max_length=5)
]
type Options = Annotated[tuple[Option, ...], Field(max_length=3)]


class _Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ExplorationScope(_Contract):
    project_ref: UUID
    baseline_version: Week
    source_week: Week
    target_week: Week | Literal["NEXT"] = "NEXT"

    @model_validator(mode="after")
    def later_week(self) -> "ExplorationScope":
        if self.target_week != "NEXT" and self.target_week <= self.source_week:
            raise ValueError("EXPECTED_LATER_WEEK")
        return self


class _Options(_Contract):
    options: Options

    @model_validator(mode="after")
    def distinct_moves(self) -> "_Options":
        if any(len(set(o)) != len(o) for o in self.options):
            raise ValueError("DUPLICATE_TASK")
        return self


class ExplorationChoice(_Options):
    preferred: Option | None = None


class ExplorationInput(_Options):
    scope: ExplorationScope
    baseline_fingerprint: Annotated[str, Field(pattern="^[0-9a-f]{64}$")] | None = None

    @model_validator(mode="after")
    def bind_snapshot(self) -> "ExplorationInput":
        if bool(self.options) != bool(self.baseline_fingerprint):
            raise ValueError("EXPECTED_BOUND_OPTIONS")
        return self


class Candidate(_Contract):
    index: int
    title: str
    member: int
    hours: int
    due: date | None = None


class MemberLoad(_Contract):
    display_name: str | None = None
    member: int
    source: int
    source_capacity: int
    target: int
    target_capacity: int


class Trial(_Contract):
    indices: Option
    overload_before: int
    overload_after: int
    moved_hours: int
    new_target_overload: int
    checks: tuple[MoveCheck, ...] = ()

    @property
    def eligible(self) -> bool:
        return (
            self.overload_after < self.overload_before
            and self.new_target_overload == 0
            and len(self.checks) == len(self.indices)
            and all(c.clear for c in self.checks)
        )


class ExplorationResult(_Contract):
    observed_at: AwareDatetime
    baseline_fingerprint: str
    source_week: int
    target_week: int
    incomplete: bool
    loads: tuple[MemberLoad, ...]
    candidates: tuple[Candidate, ...]
    trials: tuple[Trial, ...]


@runtime_checkable
class ExplorationPort(Protocol):
    async def explore(
        self, ref: ContextReference, request: ExplorationInput
    ) -> ExplorationResult | None: ...
