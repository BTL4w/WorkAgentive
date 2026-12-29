"""Read current Risk evidence and bind suggestions to the approved Project plan."""

from collections.abc import Callable
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.execution_fence import assert_execution_fence
from app.modules.identity.adapters.active_scope import active_actor_scope
from app.modules.identity.domain.auth import AuthenticatedActor
from app.modules.organization.adapters.database_models import MembershipModel
from app.modules.organization.domain.roles import MembershipRole
from app.modules.planning_runs.application.ports import PlanningRunTransaction
from app.modules.progress.domain.blockers import BlockerError
from app.modules.risk.adapters.repository import RiskRepository
from app.modules.work.adapters.database_models import ProjectModel, TaskModel
from app.modules.work.domain.approved_plan_outline import ApprovedPlanOutlineV1
from app.modules.work.domain.tasks import TaskStatus
from work_management_ai.agents.risk.contracts import RiskExplanationInput
from work_management_ai.runtime.contracts import ContextReference
from work_management_ai.tracing import trace_span
from work_management_ai.workflows.planning.planning_assessment import AssessedOutlineSource
from work_management_ai.workflows.planning.planning_review_signals import (
    REVIEW_SIGNAL_RESOURCE,
    PlanningReviewSignal,
    ReviewSignalResult,
    ReviewSuggestion,
    review_risk_context,
)


class PlanningRiskReviewSignals:
    def __init__(
        self,
        transactions: Callable[[AuthenticatedActor], PlanningRunTransaction],
        timezone: str,
    ) -> None:
        self._transactions, self._timezone = transactions, timezone

    async def from_risk_reference(
        self,
        actor: AuthenticatedActor,
        ref: ContextReference,
        *,
        project_id: UUID | None = None,
    ) -> ReviewSignalResult:
        async with trace_span(
            "workflow", workflow_node="planning.review_signal", workflow_version="1.0"
        ) as span:
            result = ReviewSignalResult(status="UNKNOWN")
            if (
                ref.organization_id == actor.organization_id
                and ref.resource_type == "RISK_CONTEXT"
                and ref.version is not None
                and ref.fingerprint is not None
                and ref.freshness_required
            ):
                result = await self._evaluate(
                    actor, ref.resource_id, ref.version, project_id, ref.fingerprint
                )
            span.capture_outputs(
                {
                    "version": 1,
                    "planning_review_opt_in": True,
                    "planning_review_source": "RISK",
                    "planning_review_result": result.status,
                    "planning_review_reason": result.suggestion.signal.reason
                    if result.suggestion
                    else None,
                }
            )
            return result

    async def evaluate_review_signal(
        self, actor: AuthenticatedActor, signal: PlanningReviewSignal
    ) -> ReviewSuggestion | None:
        if actor.organization_id != signal.organization_id:
            return None
        result = await self._evaluate(
            actor,
            signal.task_id,
            signal.task_version,
            signal.project_id,
            signal.evidence_fingerprint,
        )
        suggestion = result.suggestion
        return suggestion if suggestion is not None and suggestion.signal == signal else None

    async def is_current(
        self,
        actor: AuthenticatedActor,
        task_id: UUID,
        task_version: int | None,
        suggestion_id: UUID,
    ) -> bool:
        if task_version is None:
            return False
        result = await self._evaluate(actor, task_id, task_version, None, None)
        return result.suggestion is not None and result.suggestion.suggestion_id == suggestion_id

    async def verify_reference(self, actor: AuthenticatedActor, ref: ContextReference) -> bool:
        if (
            ref.organization_id != actor.organization_id
            or ref.resource_type != REVIEW_SIGNAL_RESOURCE
            or ref.version is None
            or not ref.freshness_required
        ):
            return False
        result = await self._evaluate(actor, ref.resource_id, ref.version, None, None)
        return result.suggestion is not None and result.suggestion.reference() == ref

    async def _evaluate(
        self,
        actor: AuthenticatedActor,
        task_id: UUID,
        task_version: int,
        project_id: UUID | None,
        risk_fingerprint: str | None,
    ) -> ReviewSignalResult:
        unknown = ReviewSignalResult(status="UNKNOWN")
        if actor.role not in {MembershipRole.ADMIN, MembershipRole.MANAGER}:
            return unknown
        try:
            async with self._transactions(actor) as transaction:
                session = transaction.session
                assert isinstance(session, AsyncSession)
                # Match the recorder: lock the active job before the membership.
                # The planning transaction checks the same fence again on exit.
                await assert_execution_fence(session)
                risk = RiskRepository(session, actor, self._timezone)
                await risk.authenticate()
                scope = active_actor_scope(actor, manager=True).where(
                    MembershipModel.user_id == actor.user_id, MembershipModel.role == actor.role
                )
                if not await session.scalar(select(scope)):
                    return unknown
                query = (
                    select(
                        TaskModel.status,
                        ProjectModel.id,
                        ProjectModel.version,
                        ProjectModel.approved_plan_outline,
                    )
                    .join(
                        ProjectModel,
                        (ProjectModel.organization_id == TaskModel.organization_id)
                        & (ProjectModel.id == TaskModel.project_id),
                    )
                    .where(
                        TaskModel.organization_id == actor.organization_id,
                        TaskModel.id == task_id,
                        TaskModel.version == task_version,
                    )
                )
                if project_id is not None:
                    query = query.where(ProjectModel.id == project_id)
                row = (await session.execute(query)).one_or_none()
                if row is None:
                    return unknown
                status, resolved_project_id, project_version, raw_outline = row
                if raw_outline is None:
                    return ReviewSignalResult(status="NO_SUGGESTION")
                outline = ApprovedPlanOutlineV1.model_validate(raw_outline)
                if task_id not in outline.task_ids_by_plan_item.values():
                    return ReviewSignalResult(status="NO_SUGGESTION")
                context, observed_at = await risk.read_context_source(task_id)
                if context.task_version != task_version or (
                    risk_fingerprint is not None and context.fingerprint != risk_fingerprint
                ):
                    return unknown
                revision = outline.structural_revision or outline
                return review_risk_context(
                    RiskExplanationInput.model_validate(context.model_dump(mode="json")),
                    organization_id=actor.organization_id,
                    project_id=resolved_project_id,
                    project_version=project_version,
                    outline_source=AssessedOutlineSource(
                        proposal_id=revision.proposal_id,
                        proposal_version=revision.proposal_version,
                        approval_id=revision.approval_id,
                    ),
                    observed_at=observed_at,
                    task_open=status is not TaskStatus.DONE,
                )
        except BlockerError:
            return unknown
