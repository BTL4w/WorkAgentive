"""A read-only comparison can supply one immutable, human-reviewable transfer."""

from datetime import date
from typing import Literal, Protocol
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, PositiveInt, model_validator

from work_management_ai.runtime.contracts import ContextReference, JsonValue


class _Frozen(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ReassignmentScope(_Frozen):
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
            self.source_before <= self.source_capacity
            or self.hours > self.source_before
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
            not self.scope.request_review
            or self.source_id == self.target_id
            or self.scope.task_title not in (None, self.option.task_title)
            or self.scope.recipient not in (None, self.option.target)
        ):
            raise ValueError("INVALID_TRANSFER_REVIEW")
        return self


class TransferComparison(_Frozen):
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
                }
            )
        return {
            "week": self.week,
            "eligible_count": self.eligible_count,
            "options": options,
            "blockers": [] if options else list(self.blockers),
        }

    @model_validator(mode="after")
    def validate_selection(self) -> "TransferComparison":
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


class ReassignmentPort(Protocol):
    async def compare(
        self, project: ContextReference, scope: ReassignmentScope
    ) -> TransferComparison | None: ...
