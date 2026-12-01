"""Gate 3 verifies authority and rebuilds the reviewed projection under the approval lock."""

from dataclasses import replace
from uuid import UUID

from app.modules.identity.domain.auth import AuthenticatedActor
from app.modules.planning_runs.adapters.database_models import (
    ProposalVersionModel,
    WorkflowCheckpointModel,
    WorkflowRunModel,
)
from app.modules.planning_runs.adapters.draft_repository import PostgreSQLPlanningDraftReader
from app.modules.planning_runs.application.draft_ports import ADAPTIVE_WORKFLOW_VERSION
from app.modules.planning_runs.application.run_service import fingerprint
from app.modules.planning_runs.domain.models import ProposalStaleError, ProposalValidationError
from work_management_ai.schemas.adaptive_planning import PlanningDraftV2
from work_management_ai.workflows.planning.adaptive_materialization import (
    PlanningReviewV1,
    evaluate_materialization,
)


async def verify_adaptive_review(
    *,
    drafts: PostgreSQLPlanningDraftReader,
    actor: AuthenticatedActor,
    run: WorkflowRunModel,
    version: ProposalVersionModel,
    checkpoint: WorkflowCheckpointModel,
    approval_id: UUID,
    content: dict[str, object],
) -> PlanningReviewV1:
    if (
        run.workflow_version != ADAPTIVE_WORKFLOW_VERSION
        or version.workflow_version != ADAPTIVE_WORKFLOW_VERSION
        or run.workflow_name != "project_planning"
        or run.project_id is not None
        or version.planning_review is None
    ):
        raise ProposalStaleError
    review = PlanningReviewV1.model_validate(version.planning_review)
    binding = review.binding
    if (
        version.source_draft_id != binding.draft_id
        or version.source_draft_version != binding.draft_version
        or review.scope.project_id is not None
        or checkpoint.state.get("binding") != binding.model_dump(mode="json")
        or checkpoint.state.get("review_fingerprint") != review.fingerprint
        or checkpoint.state.get("proposal_id") != str(version.proposal_id)
        or checkpoint.state.get("proposal_version") != version.version_number
        or checkpoint.state.get("approval_id") != str(approval_id)
        or checkpoint.state.get("workflow_version") != ADAPTIVE_WORKFLOW_VERSION
    ):
        raise ProposalStaleError
    body = review.model_dump(mode="json", exclude={"fingerprint"})
    if (
        fingerprint("planning.review.v1", {"review": body, "content": content})
        != review.fingerprint
    ):
        raise ProposalStaleError
    await drafts.require_live_context(actor, run.id)
    source = await drafts.get_snapshot(actor, binding.draft_id, binding.draft_version)
    if (
        source.workflow_run_id != run.id
        or source.current_version != binding.draft_version
        or source.fingerprint != binding.fingerprint
    ):
        raise ProposalStaleError

    draft = PlanningDraftV2.model_validate(source.content.content)
    constraint_ids = frozenset(review.confirmed_constraint_ids)
    confirmed = tuple(c for c in draft.constraints if c.id in constraint_ids)
    if frozenset(c.id for c in confirmed) != constraint_ids:
        raise ProposalStaleError
    conditions = {
        item.id: item.condition_met
        for item in (*review.outline.deliverables, *review.outline.success_criteria)
        if item.condition_met is not None
    }
    result = evaluate_materialization(
        draft,
        review.scope,
        review.calendar_anchor,
        review.timezone,
        context=replace(await drafts.validation_context(actor, run), trusted_constraints=confirmed),
        confirmed_conditions=conditions,
    )
    if result.projection is None:
        raise ProposalValidationError(findings=result.findings)
    if (
        result.projection.model_dump(mode="json") != content
        or result.outline != review.outline
        or result.selected_item_ids != review.selected_item_ids
        or result.remaining_item_ids != review.remaining_item_ids
        or result.selected_dates != review.selected_dates
        or result.applies_through != review.applies_through
    ):
        raise ProposalStaleError
    return review
