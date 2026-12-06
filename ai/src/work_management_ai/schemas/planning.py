"""Typed structured output for the Phase 2 planning model."""

from datetime import date
from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

_QuestionText = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)
]


class PlanningSchema(BaseModel):
    """Reject provider fields that are not part of the approved contract."""

    model_config = ConfigDict(extra="forbid")


class PlanningIntake(PlanningSchema):
    question: _QuestionText | None
    start_date: date | None
    start_source_index: int | None = Field(ge=0, strict=True)
    relative_days: int | None = Field(strict=True)

    @model_validator(mode="after")
    def check_outcome(self) -> Self:
        if self.relative_days is not None:
            if self.start_date is not None or self.start_source_index is None:
                raise ValueError("provide one date offset with a user message source")
        elif self.start_date is None and (
            self.question is None or self.start_source_index is not None
        ):
            raise ValueError("provide a blocking question or a start date")
        return self

    def resolve_start_date(
        self, message_dates: tuple[date | None, ...], confirmed_start_date: date | None
    ) -> date | None:
        source = self.start_source_index
        if source is None:
            return confirmed_start_date if self.start_date == confirmed_start_date else None
        if source >= len(message_dates):
            return None
        if self.relative_days is None:
            return self.start_date
        anchor = message_dates[source]
        if anchor is None:
            return None
        ordinal = anchor.toordinal() + self.relative_days
        if not date.min.toordinal() <= ordinal <= date.max.toordinal():
            return None
        return date.fromordinal(ordinal)


class ProposedProject(PlanningSchema):
    """Project proposal; backend approval maps ``title`` to the Project name."""

    title: str
    description: str | None
    start_date: date | None
    due_date: date | None


class ProposedGoal(PlanningSchema):
    title: str
    description: str | None
    expected_outcomes: list[str]
    target_date: date | None


class ProposedMilestone(PlanningSchema):
    """Milestone proposal; list order determines position during approval mapping."""

    ref: str
    title: str
    description: str | None
    due_date: date | None


class ProposedProjectWeek(PlanningSchema):
    ref: str
    week_number: int
    start_date: date
    end_date: date
    objective: str


class ProposedTask(PlanningSchema):
    ref: str
    project_week_ref: str
    milestone_ref: str | None
    title: str
    description: str | None
    due_date: date | None
    assignee_membership_id: None = None
    required_skill_labels: list[str]
    estimated_effort_hours: int
    acceptance_criteria: list[str]


class ProposedDependency(PlanningSchema):
    predecessor_ref: str
    successor_ref: str


class ProposedAssumption(PlanningSchema):
    description: str
    source: str


class PlanningModelOutput(PlanningSchema):
    project: ProposedProject
    goal: ProposedGoal
    milestones: list[ProposedMilestone]
    project_weeks: list[ProposedProjectWeek]
    tasks: list[ProposedTask]
    dependencies: list[ProposedDependency]
    assumptions: list[ProposedAssumption]


class PlanningGenerationDecision(PlanningSchema):
    question: _QuestionText | None
    proposal: PlanningModelOutput | None

    @model_validator(mode="after")
    def check_outcome(self) -> Self:
        if (self.question is None) == (self.proposal is None):
            raise ValueError("provide one blocking question or a proposal")
        return self
