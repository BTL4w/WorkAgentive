"""Public approval data. Only the server can supply the proposed change."""

from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID, uuid5

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, PositiveInt

from work_management_ai.agents.assignment.reassignment import (
    RankingReason,
    ReassignmentPlan,
    TeamOption,
    TeamPlan,
    TransferOption,
)
from work_management_ai.agents.planning.decomposition import SplitOption, SplitPlan
from work_management_ai.tools.planning.week_move import WeekMovePlan

REVIEW_TTL = timedelta(minutes=30)


class WeekMoveDecision(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    decision: Literal["APPROVE", "REJECT", "REVISE"]


class WeekMoveCard(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    id: UUID
    project: str
    task: str
    source_week: PositiveInt
    target_week: PositiveInt
    source_before: int
    source_after: int
    source_capacity: int
    target_before: int
    target_after: int
    target_capacity: int
    due: str | None
    expires_at: AwareDatetime
    status: Literal["PENDING", "REJECTED", "REVISE", "EXPIRED", "STALE", "APPLIED"]
    applied_version: PositiveInt | None = None


def pending_card(
    run_id: UUID, plan: WeekMovePlan, created: datetime, now: datetime
) -> WeekMoveCard:
    expires = created + REVIEW_TTL
    return WeekMoveCard(
        id=uuid5(run_id, "week-move-v1:" + plan.model_dump_json()),
        project=plan.project_name,
        task=plan.task_title,
        source_week=plan.source_week,
        target_week=plan.target_week,
        source_before=plan.source_before,
        source_after=plan.source_before - plan.hours,
        source_capacity=plan.source_capacity,
        target_capacity=plan.target_capacity,
        target_before=plan.target_before,
        target_after=plan.target_before + plan.hours,
        due=plan.due.isoformat() if plan.due else None,
        expires_at=expires,
        status="EXPIRED" if now >= expires else "PENDING",
    )


class ReassignmentCard(TransferOption):
    id: UUID
    project: str
    week: PositiveInt
    source_after: int
    target_after: int
    expires_at: AwareDatetime
    status: Literal["PENDING", "REJECTED", "REVISE", "EXPIRED", "STALE", "APPLIED"]
    applied_version: PositiveInt | None = None


def transfer_card(
    run_id: UUID, plan: ReassignmentPlan, created: datetime, now: datetime
) -> ReassignmentCard:
    expires = created + REVIEW_TTL
    opt = plan.option
    return ReassignmentCard(
        **opt.model_dump(),
        id=uuid5(run_id, "reassignment-v1:" + plan.model_dump_json()),
        project=plan.project_name,
        week=plan.scope.week,
        source_after=opt.source_before - opt.hours,
        target_after=opt.target_before + opt.hours,
        expires_at=expires,
        status="EXPIRED" if now >= expires else "PENDING",
    )


class TeamTable(BaseModel):
    """Public historical simulation with no approval arguments."""

    week: PositiveInt
    priority: Literal["BALANCE", "CONTINUITY"]
    search_limited: bool
    options: tuple[TeamOption, ...]
    ranking_reason: RankingReason | None = Field(default=None, exclude_if=lambda v: v is None)


class TeamCard(TeamOption):
    id: UUID
    project: str
    week: PositiveInt
    expires_at: AwareDatetime
    status: Literal["PENDING", "REJECTED", "REVISE", "EXPIRED", "STALE", "APPLIED"]
    applied_versions: tuple[PositiveInt, ...] = ()


def team_card(run_id: UUID, plan: TeamPlan, created: datetime, now: datetime) -> TeamCard:
    expires = created + REVIEW_TTL
    return TeamCard(
        **plan.option.model_dump(),
        id=uuid5(run_id, "team-balance-v1:" + plan.model_dump_json()),
        project=plan.project_name,
        week=plan.scope.week,
        expires_at=expires,
        status="EXPIRED" if now >= expires else "PENDING",
    )


class SplitCard(SplitOption):
    id: UUID
    project: str
    expires_at: AwareDatetime
    status: Literal["PENDING", "REJECTED", "REVISE", "EXPIRED", "STALE", "APPLIED"]
    applied_versions: tuple[PositiveInt, ...] = ()


def split_card(run_id: UUID, plan: SplitPlan, created: datetime, now: datetime) -> SplitCard:
    expires = created + REVIEW_TTL
    return SplitCard(
        **plan.option.model_dump(),
        id=uuid5(run_id, "split-v1:" + plan.model_dump_json()),
        project=plan.project_name,
        expires_at=expires,
        status="EXPIRED" if now >= expires else "PENDING",
    )
