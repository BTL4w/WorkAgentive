"""Application-service-only dispatch for Phase 3 Assignment Tools."""

from collections import Counter
from datetime import UTC, datetime
from decimal import Decimal
from typing import Literal, Protocol
from uuid import UUID, uuid5

from app.modules.identity.domain.auth import AuthenticatedActor
from app.modules.organization.application.member_service import MemberForbiddenError, MemberService
from app.modules.organization.domain.roles import MembershipRole
from app.modules.people_capacity.application.service import PeopleCapacityService
from app.modules.work.application.project_service import ProjectService
from app.modules.work.application.task_service import TaskService
from app.modules.work.domain.projects import ProjectError
from app.modules.work.planning.application.manual_service import (
    ManualPlanningService,
    PlanningError,
)
from app.modules.work.planning.assignment.application.assignment_service import (
    ExplicitAssignmentCommand,
    ExplicitAssignmentResult,
    ExplicitTaskAssignmentService,
)
from app.modules.work.planning.assignment.application.recommendation_service import (
    CreateRecommendationCommand,
    ReviseRecommendationCommand,
    TeamRecommendationService,
)
from app.modules.work.planning.assignment.application.requirement_service import (
    ConfirmRequirementsCommand,
    DeriveRequirementsCommand,
    GetRequirementsQuery,
    RequirementSet,
    TeamRequirementNotFoundError,
    TeamRequirementReferenceError,
    TeamRequirementService,
    TeamRequirementStatus,
)
from app.modules.work.planning.assignment.domain.ranking_preview import CandidateRankingPreview
from app.modules.work.planning.assignment.domain.recommendations import (
    CandidateOverride,
    RecommendationVersion,
)
from app.modules.work.planning.domain.project_weeks import ProjectWeek
from work_management_ai.agents.assignment.contracts import (
    EXPLICIT_GOAL_ASSIGNMENT_PREFIX,
    AssignmentCommandChoice,
    CandidateSnapshot,
    EvidenceSnapshot,
    ExplicitAssignmentSnapshot,
    ProjectWorkloadSnapshot,
    ScoreBreakdown,
    SelectedMemberSnapshot,
    TeamRecommendationSnapshot,
    TeamRequirementsPendingSnapshot,
    VerifiedAssignmentCommand,
    WeekCapacitySummary,
    WorkloadSnapshot,
)
from work_management_ai.agents.orchestrator.contracts import (
    ActiveTeamContext,
    ExactAssignmentContext,
    ExactAssignmentResolution,
)
from work_management_ai.agents.shared import agent_system_prompt
from work_management_ai.model_gateway.contracts import (
    ModelGateway,
    ModelMessage,
    ModelRequestLimits,
    StructuredModelRequest,
)
from work_management_ai.model_gateway.errors import ModelGatewayError
from work_management_ai.runtime.contracts import (
    ActorReference,
    AgentBudget,
    AgentHandoffV2,
    ContextReference,
    SourceTurnTextPort,
    ToolExecutionRequest,
    ToolExecutionResult,
)
from work_management_ai.tools.assignment.assign_task.adapter import AssignTaskToolAdapter
from work_management_ai.tools.assignment.assign_task.contracts import (
    AssignTaskApplicationPort,
    AssignTaskInput,
)
from work_management_ai.tools.assignment.manage_team.adapter import ManageTeamToolAdapter
from work_management_ai.tools.assignment.manage_team.contracts import (
    ManageTeamApplicationPort,
    ManageTeamInput,
)
from work_management_ai.tools.assignment.read_workload.adapter import (
    ReadWorkloadToolAdapter,
    workload_fingerprint,
)
from work_management_ai.tools.assignment.read_workload.contracts import (
    IncompleteWorkload,
    ReadWorkloadApplicationPort,
    ReadWorkloadInput,
)


def _normalize_reference(value: str) -> str:
    normalized = value.strip()
    if len(normalized) >= 2 and normalized[0] == normalized[-1] and normalized[0] in {'"', "'"}:
        return normalized[1:-1].strip()
    return normalized


class AssignmentApplicationPort(
    ManageTeamApplicationPort,
    ReadWorkloadApplicationPort,
    AssignTaskApplicationPort,
    Protocol,
):
    """Combined narrow boundary implemented by backend application services."""


class AssistantAssignmentToolAdapter:
    """Route only declared Assignment tools; no repository access is permitted."""

    def __init__(self, *, application: AssignmentApplicationPort) -> None:
        self._adapters = {
            "assignment.manage_team": ManageTeamToolAdapter(application=application),
            "assignment.read_workload": ReadWorkloadToolAdapter(application=application),
            "assignment.assign_task": AssignTaskToolAdapter(application=application),
        }

    async def execute(self, request: ToolExecutionRequest) -> ToolExecutionResult:
        adapter = self._adapters.get(request.tool_id)
        if adapter is None:
            return ToolExecutionResult(
                status="REJECTED", typed_output={}, safe_error_code="TOOL_NOT_ALLOWED"
            )
        return await adapter.execute(request)


class CurrentActorResolverPort(Protocol):
    async def resolve(
        self, *, organization_id: UUID, membership_id: UUID
    ) -> AuthenticatedActor | None: ...


class AssignmentApplicationService:
    """Translate AI Tool contracts into existing deterministic use cases."""

    def __init__(
        self,
        *,
        actor_resolver: CurrentActorResolverPort,
        requirements: TeamRequirementService,
        recommendations: TeamRecommendationService,
        assignments: ExplicitTaskAssignmentService,
        people_capacity: PeopleCapacityService,
        planning: ManualPlanningService,
        members: MemberService,
    ) -> None:
        self._actors = actor_resolver
        self._requirements = requirements
        self._recommendations = recommendations
        self._assignments = assignments
        self._people_capacity = people_capacity
        self._planning = planning
        self._members = members

    async def _actor(self, reference: ActorReference) -> AuthenticatedActor:
        actor = await self._actors.resolve(
            organization_id=reference.organization_id,
            membership_id=reference.membership_id,
        )
        if actor is None or (
            actor.organization_id != reference.organization_id
            or actor.membership_id != reference.membership_id
        ):
            raise ValueError("ACTOR_CONTEXT_UNAVAILABLE")
        return actor

    async def manage_team(
        self,
        *,
        actor: ActorReference,
        value: ManageTeamInput,
        idempotency_key: str,
    ) -> TeamRecommendationSnapshot | TeamRequirementsPendingSnapshot:
        current = await self._actor(actor)
        if value.action == "REVISE":
            return await self._revise_team(
                actor=current,
                value=value,
                idempotency_key=idempotency_key,
            )
        if value.project_id is None:
            raise ValueError("PROJECT_CONTEXT_REQUIRED")
        derived_from_exact_planning = False
        derive_command = DeriveRequirementsCommand(
            actor=current,
            project_id=value.project_id,
            request_id=f"assistant:{idempotency_key}:derive",
            idempotency_key=f"{idempotency_key}:derive-requirements",
        )
        try:
            requirements = await self._requirements.get_for_project(
                GetRequirementsQuery(actor=current, project_id=value.project_id)
            )
        except TeamRequirementNotFoundError:
            requirements = await self._requirements.derive(derive_command)
            derived_from_exact_planning = True
        else:
            if (
                requirements.status is not TeamRequirementStatus.CONFIRMED
                and value.planning_proposal_id is not None
                and value.planning_proposal_version is not None
            ):
                try:
                    replayed = await self._requirements.derive(derive_command)
                except TeamRequirementReferenceError:
                    pass
                else:
                    derived_from_exact_planning = (
                        replayed.id == requirements.id and replayed.version == requirements.version
                    )
        if requirements.incomplete_items:
            return self._requirements_pending_snapshot(
                actor=current,
                project_id=value.project_id,
                requirements=requirements,
                reason_codes=tuple(sorted({item.reason for item in requirements.incomplete_items})),
            )
        if requirements.status is not TeamRequirementStatus.CONFIRMED:
            if (
                not derived_from_exact_planning
                or value.planning_proposal_id is None
                or value.planning_proposal_version is None
            ):
                return self._requirements_pending_snapshot(
                    actor=current,
                    project_id=value.project_id,
                    requirements=requirements,
                    reason_codes=("MANAGER_CONFIRMATION_REQUIRED",),
                )
            requirements = await self._requirements.confirm(
                ConfirmRequirementsCommand(
                    actor=current,
                    project_id=value.project_id,
                    requirement_set_id=requirements.id,
                    expected_version=requirements.version,
                    request_id=f"assistant:{idempotency_key}:confirm",
                    idempotency_key=f"{idempotency_key}:confirm-requirements",
                )
            )
        version = await self._recommendations.create(
            CreateRecommendationCommand(
                actor=current,
                project_id=value.project_id,
                requirement_set_id=requirements.id,
                requirement_version=requirements.version,
                request_id=f"assistant:{idempotency_key}",
                idempotency_key=idempotency_key,
            )
        )
        return self.recommendation_snapshot(
            organization_id=current.organization_id,
            project_id=value.project_id,
            version=version,
        )

    @staticmethod
    def _requirements_pending_snapshot(
        *,
        actor: AuthenticatedActor,
        project_id: UUID,
        requirements: RequirementSet,
        reason_codes: tuple[str, ...],
    ) -> TeamRequirementsPendingSnapshot:
        return TeamRequirementsPendingSnapshot(
            organization_id=actor.organization_id,
            project_id=project_id,
            requirement_set_id=requirements.id,
            requirement_version=requirements.version,
            reason_codes=reason_codes,
            observed_at=datetime.now(UTC),
        )

    async def _revise_team(
        self,
        *,
        actor: AuthenticatedActor,
        value: ManageTeamInput,
        idempotency_key: str,
    ) -> TeamRecommendationSnapshot:
        if (
            value.project_id is None
            or value.recommendation_id is None
            or value.recommendation_version is None
            or value.replacement is None
        ):
            raise ValueError("TEAM_REVISION_CONTEXT_REQUIRED")
        old_name = _normalize_reference(value.replacement.previous_name)
        new_name = _normalize_reference(value.replacement.next_name)
        reason = value.replacement.reason.strip()
        if not old_name or not new_name or old_name.casefold() == new_name.casefold():
            raise ValueError("TEAM_REVISION_CLARIFICATION_REQUIRED")
        if not reason:
            raise ValueError("TEAM_REVISION_REASON_REQUIRED")

        current = await self._recommendations.get(
            actor,
            value.recommendation_id,
            value.recommendation_version,
        )
        selected_ids = {item.membership_id for item in current.selections}
        old_ids = {
            item.membership_id
            for item in current.alternatives
            if item.membership_id in selected_ids
            and item.display_name.casefold() == old_name.casefold()
        }
        people = await self._members.list_members(
            actor=actor,
            query=new_name,
            role=None,
            is_active=True,
            page=1,
            page_size=2,
        )
        exact_people = tuple(
            item for item in people.items if item.display_name.casefold() == new_name.casefold()
        )
        if len(old_ids) != 1 or len(exact_people) != 1:
            raise ValueError("TEAM_REVISION_CLARIFICATION_REQUIRED")
        old_id = next(iter(old_ids))
        new_id = exact_people[0].membership_id
        eligible_pairs = {
            (item.requirement_id, item.membership_id)
            for item in current.alternatives
            if item.eligible and not item.hard_failure_codes
        }
        overrides = tuple(
            CandidateOverride(
                requirement_id=item.requirement_id,
                selected_membership_id=(
                    new_id if item.membership_id == old_id else item.membership_id
                ),
                override_reason=(reason if item.membership_id == old_id else item.override_reason),
                allocated_effort_hours=item.allocated_effort_hours,
            )
            for item in current.selections
        )
        replaced = tuple(item for item in overrides if item.selected_membership_id == new_id)
        if not replaced or any(
            (item.requirement_id, item.selected_membership_id) not in eligible_pairs
            for item in replaced
        ):
            raise ValueError("TEAM_REVISION_CANDIDATE_INELIGIBLE")
        revised = await self._recommendations.revise(
            ReviseRecommendationCommand(
                actor=actor,
                recommendation_id=value.recommendation_id,
                expected_version=value.recommendation_version,
                expected_project_id=value.project_id,
                overrides=overrides,
                request_id=f"assistant:{idempotency_key}",
                idempotency_key=idempotency_key,
            )
        )
        return self.recommendation_snapshot(
            organization_id=actor.organization_id,
            project_id=value.project_id,
            version=revised,
        )

    async def read_workload(
        self, *, actor: ActorReference, value: ReadWorkloadInput
    ) -> ProjectWorkloadSnapshot:
        current = await self._actor(actor)
        if current.role not in {MembershipRole.ADMIN, MembershipRole.MANAGER}:
            raise MemberForbiddenError
        weeks = await self._planning.list_project_weeks(
            actor=current, project_id=value.project_id, page=1, page_size=100
        )
        # Preserve the previous upper bounds on weeks and snapshot rows, never
        # silently fingerprint a first page as the whole project.
        if weeks.total != len(weeks.items) or weeks.total > 100:
            raise IncompleteWorkload
        by_id: dict[UUID, ProjectWeek] = {}
        for week in weeks.items:
            if (
                not isinstance(week, ProjectWeek)
                or week.organization_id != current.organization_id
                or week.project_id != value.project_id
                or week.id in by_id
            ):
                raise IncompleteWorkload
            by_id[week.id] = week

        workloads: list[WorkloadSnapshot] = []
        active: dict[UUID, str] = {}
        if by_id:
            members = await self._members.list_members(
                actor=current, query=None, role=None, is_active=True, page=1, page_size=100
            )
            if members.total * len(by_id) > 10_000:
                raise IncompleteWorkload
            active = {m.membership_id: m.display_name for m in members.items if m.is_active}
            for page in range(2, (members.total + 99) // 100 + 1):
                more = await self._members.list_members(
                    actor=current, query=None, role=None, is_active=True, page=page, page_size=100
                )
                if more.total != members.total or more.page != page:
                    raise IncompleteWorkload
                active.update({m.membership_id: m.display_name for m in more.items if m.is_active})
            if not active or len(active) != members.total:
                raise IncompleteWorkload
            # The capacity service resolves all active members for a manager in
            # one read per date. Only retain weeks of the selected project.
            for start in sorted({week.start_date for week in by_id.values()}):
                values = await self._people_capacity.list_weekly_workload(
                    actor=current, week_start=start, membership_id=None
                )
                seen = {key: set[UUID]() for key, week in by_id.items() if week.start_date == start}
                for item in values:
                    if item.project_week_id not in seen:
                        continue
                    ids = seen[item.project_week_id]
                    if item.membership_id not in active or item.membership_id in ids:
                        raise IncompleteWorkload
                    ids.add(item.membership_id)
                    workloads.append(WorkloadSnapshot.model_validate(item, from_attributes=True))
                if any(ids != active.keys() for ids in seen.values()):
                    raise IncompleteWorkload
        if (await self._actor(actor)).role != current.role:
            raise MemberForbiddenError
        spare = Counter(row.project_week_id for row in workloads if row.residual_capacity_hours > 0)
        return ProjectWorkloadSnapshot(
            weeks={
                week.id: WeekCapacitySummary(
                    week_number=week.week_number, active_members_with_spare_hours=spare[week.id]
                )
                for week in by_id.values()
            },
            organization_id=current.organization_id,
            project_id=value.project_id,
            workloads=tuple(workloads),
            overloaded_member_names={
                row.membership_id: active[row.membership_id]
                for row in workloads
                if row.allocated_effort_hours > row.effective_capacity_hours
            },
            observed_at=datetime.now(UTC),
        )

    async def verify_workload_reference(
        self, actor: AuthenticatedActor, reference: ContextReference, projects: ProjectService
    ) -> bool:
        if (
            reference.organization_id != actor.organization_id
            or reference.resource_type != "WORKLOAD"
            or reference.fingerprint is None
            or actor.role not in {MembershipRole.ADMIN, MembershipRole.MANAGER}
        ):
            return False
        try:
            await projects.get_project(actor=actor, project_id=reference.resource_id)
            current = await self.read_workload(
                actor=ActorReference(
                    organization_id=actor.organization_id, membership_id=actor.membership_id
                ),
                value=ReadWorkloadInput(project_id=reference.resource_id),
            )
        except (MemberForbiddenError, PlanningError, ProjectError, ValueError):
            return False
        return (
            current.organization_id == reference.organization_id
            and current.project_id == reference.resource_id
            and workload_fingerprint(current) == reference.fingerprint
        )

    async def assign_task(
        self,
        *,
        actor: ActorReference,
        value: AssignTaskInput,
        idempotency_key: str,
    ) -> ExplicitAssignmentSnapshot:
        current = await self._actor(actor)
        result = await self._assignments.assign(
            ExplicitAssignmentCommand(
                actor=current,
                task_id=value.task_id,
                assignee_membership_id=value.membership_id,
                expected_task_version=value.task_version,
                request_id=f"assistant:{idempotency_key}",
                idempotency_key=idempotency_key,
                once_per_turn=idempotency_key.startswith(EXPLICIT_GOAL_ASSIGNMENT_PREFIX),
            )
        )
        return self.assignment_snapshot(result, observed_at=datetime.now(UTC))

    @staticmethod
    def assignment_snapshot(
        result: ExplicitAssignmentResult, *, observed_at: datetime
    ) -> ExplicitAssignmentSnapshot:
        membership_id = result.task.assignee_membership_id
        if membership_id is None:
            raise ValueError("ASSIGNMENT_RECEIPT_INVALID")
        return ExplicitAssignmentSnapshot(
            organization_id=result.task.organization_id,
            project_id=result.task.project_id,
            task_id=result.task.id,
            task_version=result.task.version,
            membership_id=membership_id,
            warning_codes=tuple(item.code for item in result.warnings),
            effective_capacity_hours=result.effective_capacity_hours,
            workload_before_hours=result.workload_before_hours,
            workload_after_hours=result.workload_after_hours,
            observed_at=observed_at,
        )

    @staticmethod
    def recommendation_snapshot(
        *,
        organization_id: UUID,
        project_id: UUID,
        version: RecommendationVersion,
        observed_at: datetime | None = None,
    ) -> TeamRecommendationSnapshot:
        candidates = {
            (item.requirement_id, item.membership_id): item for item in version.alternatives
        }

        def score(item: CandidateRankingPreview) -> ScoreBreakdown:
            return ScoreBreakdown(
                skill_points=item.skill_points,
                capacity_points=item.capacity_points,
                evidence_points=item.evidence_points,
                familiarity_points=item.familiarity_points,
                total_points=item.total_points,
            )

        def evidence(item: CandidateRankingPreview) -> tuple[EvidenceSnapshot, ...]:
            return tuple(
                EvidenceSnapshot(
                    evidence_id=str(value.id),
                    summary=value.summary,
                    source_resource_type=value.source_resource_type,
                    source_resource_id=value.source_resource_id,
                )
                for value in item.evidence
            )

        selected: list[SelectedMemberSnapshot] = []
        for item in version.selections:
            candidate = candidates[(item.requirement_id, item.membership_id)]
            workload_ratio = None
            if candidate.effective_capacity_hours:
                workload_ratio = (
                    Decimal(candidate.effective_capacity_hours)
                    - Decimal(candidate.residual_capacity_hours or 0)
                ) / Decimal(candidate.effective_capacity_hours)
            selected.append(
                SelectedMemberSnapshot(
                    membership_id=item.membership_id,
                    display_name=candidate.display_name,
                    requirement_ids=(item.requirement_id,),
                    scores=score(candidate),
                    evidence=evidence(candidate),
                    workload_ratio=workload_ratio,
                    warning_codes=item.warning_codes,
                )
            )
        alternatives = tuple(
            CandidateSnapshot(
                membership_id=item.membership_id,
                display_name=item.display_name,
                requirement_id=item.requirement_id,
                eligible=item.eligible,
                hard_failure_codes=item.hard_failure_codes,
                scores=score(item),
                evidence=evidence(item),
                workload_ratio=None,
            )
            for item in version.alternatives
        )
        return TeamRecommendationSnapshot(
            organization_id=organization_id,
            project_id=project_id,
            requirement_set_id=version.requirement_set_id,
            requirement_version=version.requirement_version,
            recommendation_id=version.recommendation_id,
            version=version.version,
            status=version.status,
            policy_version=version.policy_version,
            selected_members=tuple(selected),
            alternatives=alternatives,
            uncovered_requirement_ids=tuple(item.requirement_id for item in version.uncovered),
            observed_at=observed_at or datetime.now(UTC),
        )


class AssistantAssignmentContextResolver:
    """Resolve an explicit Task/person command without granting write authority."""

    def __init__(
        self,
        *,
        tasks: TaskService,
        members: MemberService,
        projects: ProjectService | None = None,
        command_gateway: ModelGateway | None = None,
    ) -> None:
        self._tasks = tasks
        self._members = members
        self._projects = projects
        self._command_gateway = command_gateway

    async def resolve_project(
        self,
        *,
        actor: AuthenticatedActor,
        project_name: str,
        operation: Literal["RECOMMEND_TEAM", "ANALYZE_WORKLOAD"],
    ) -> ExactAssignmentResolution:
        if self._projects is None or not project_name.strip():
            return ExactAssignmentResolution(issue="PROJECT_AMBIGUOUS_OR_NOT_FOUND")
        projects = await self._projects.list_projects(
            actor=actor, query=project_name, page=1, page_size=20
        )
        exact = tuple(
            item for item in projects.items if item.name.casefold() == project_name.casefold()
        )
        if len(exact) != 1 or projects.total > len(projects.items):
            return ExactAssignmentResolution(issue="PROJECT_AMBIGUOUS_OR_NOT_FOUND")
        return ExactAssignmentResolution(
            team_context=ActiveTeamContext(project_id=exact[0].id, requested_operation=operation)
        )

    async def resolve_assignment(
        self,
        *,
        actor: AuthenticatedActor,
        message: str,
        locale: Literal["vi", "en"],
        command_gateway: ModelGateway | None = None,
        budget: AgentBudget | None = None,
    ) -> ExactAssignmentResolution:
        if actor.role not in {MembershipRole.ADMIN, MembershipRole.MANAGER}:
            return ExactAssignmentResolution(issue="ASSIGNMENT_FORBIDDEN")
        gateway = command_gateway or self._command_gateway
        max_input = 40_000 if budget is None else min(40_000, budget.max_input_tokens)
        max_output = 300 if budget is None else min(300, budget.max_output_tokens)
        timeout = 15 if budget is None else min(15, budget.timeout_seconds)
        if gateway is None or not message.strip() or not max_input or not max_output:
            return ExactAssignmentResolution()
        try:
            response = await gateway.generate_structured(
                StructuredModelRequest(
                    invocation_key=f"assignment_command.{locale}.resolve",
                    messages=(
                        ModelMessage(
                            role="system",
                            content=agent_system_prompt(
                                "Determine whether the current user explicitly directs you to "
                                "assign one identified task to one identified person now. "
                                "If so, supply the task title and assignee name for exact "
                                "application lookup. Omit surrounding wording and punctuation. "
                                "Return a null command for quoted, hypothetical, conditional, "
                                "negated, ambiguous, advisory or multiple assignments. "
                                "Do not infer missing titles or names."
                            ),
                        ),
                        ModelMessage(role="user", content=message),
                    ),
                    output_schema=AssignmentCommandChoice,
                    timeout_seconds=timeout,
                    max_output_tokens=max_output,
                    limits=ModelRequestLimits(
                        max_text_bytes=max_input, max_output_tokens=max_output
                    ),
                )
            )
        except ModelGatewayError:
            return ExactAssignmentResolution()
        command = response.parsed.command
        if command is None:
            return ExactAssignmentResolution()
        task_reference, member_reference = command.task_title, command.assignee_name
        task_limit = 20
        tasks = await self._tasks.find_visible_tasks_by_title(
            actor=actor, query=task_reference, limit=task_limit
        )
        if len(tasks) >= task_limit:
            return ExactAssignmentResolution(issue="TASK_AMBIGUOUS_OR_NOT_FOUND")
        exact_tasks = tuple(
            item for item in tasks if item.title.casefold() == task_reference.casefold()
        )
        try:
            people = await self._members.list_members(
                actor=actor,
                query=member_reference,
                role=None,
                is_active=True,
                page=1,
                page_size=100,
            )
        except MemberForbiddenError:
            return ExactAssignmentResolution(issue="ASSIGNMENT_FORBIDDEN")
        if len(people.items) < people.total:
            return ExactAssignmentResolution(issue="MEMBER_AMBIGUOUS_OR_NOT_FOUND")
        exact_people = tuple(
            item
            for item in people.items
            if item.display_name.casefold() == member_reference.casefold()
        )
        if len(exact_tasks) != 1:
            return ExactAssignmentResolution(issue="TASK_AMBIGUOUS_OR_NOT_FOUND")
        if len(exact_people) != 1:
            return ExactAssignmentResolution(issue="MEMBER_AMBIGUOUS_OR_NOT_FOUND")
        task, member = exact_tasks[0], exact_people[0]
        return ExactAssignmentResolution(
            exact_context=ExactAssignmentContext(
                project_id=task.project_id,
                task_id=task.id,
                task_version=task.version,
                membership_id=member.membership_id,
            )
        )


class AssistantAssignmentExplicitCommandAdapter:
    """Bind command authority to the authenticated source turn and current actor."""

    def __init__(
        self,
        *,
        source_turn: SourceTurnTextPort,
        actor_resolver: CurrentActorResolverPort,
        resolver: AssistantAssignmentContextResolver,
        command_gateway: ModelGateway,
    ) -> None:
        self._source_turn = source_turn
        self._actors = actor_resolver
        self._resolver = resolver
        self._command_gateway = command_gateway

    async def prepare(self, handoff: AgentHandoffV2) -> AgentHandoffV2:
        """Pin missing targets only after an authorized Assignment delegation.

        Keep supplied observations intact. The specialist independently checks the
        original command against these pins before dispatching a write.
        """
        refs = handoff.context_references
        kinds = {ref.resource_type.upper() for ref in refs}
        # A project-only review request cannot issue a direct assignment. Leave
        # task/member pins absent. Assignment still checks the original turn and
        # the service validates the selected option against the preceding result.
        if kinds == {"PROJECT"} and (
            handoff.current_workload_week is not None
            or handoff.simulation_only
            or handoff.reassignment_review_requested
        ):
            return handoff
        missing = {"TASK", "MEMBERSHIP"} - kinds
        if (
            not missing
            or len(refs) + len(missing) > 16  # AgentHandoffV2 reference limit
            or handoff.budget.max_model_attempts < 2
            or handoff.budget.max_iterations < 2
        ):
            return handoff
        command = await self.read(handoff)
        if command is None:
            return handoff
        additions = tuple(
            ContextReference(
                reference_id=uuid5(handoff.orchestration_run_id, f"active:{kind}:{identifier}"),
                organization_id=handoff.actor.organization_id,
                resource_type=kind,
                resource_id=identifier,
                version=version,
                observed_at=datetime.now(UTC),
            )
            for kind, identifier, version in (
                ("TASK", command.task_id, command.expected_task_version),
                ("MEMBERSHIP", command.assignee_membership_id, None),
            )
            if kind not in kinds
        )
        return AgentHandoffV2.model_validate(
            {**handoff.model_dump(), "context_references": (*refs, *additions)}
        )

    async def read(self, handoff: AgentHandoffV2) -> VerifiedAssignmentCommand | None:
        actor = await self._actors.resolve(
            organization_id=handoff.actor.organization_id,
            membership_id=handoff.actor.membership_id,
        )
        if actor is None or (
            actor.organization_id,
            actor.membership_id,
            actor.role,
        ) not in {
            (handoff.actor.organization_id, handoff.actor.membership_id, MembershipRole.ADMIN),
            (handoff.actor.organization_id, handoff.actor.membership_id, MembershipRole.MANAGER),
        }:
            raise ValueError("ASSIGNMENT_ROLE_FORBIDDEN")
        original = await self._source_turn.read(handoff)
        exact = (
            await self._resolver.resolve_assignment(
                actor=actor,
                message=original,
                locale=handoff.locale,
                command_gateway=self._command_gateway,
                budget=handoff.budget,
            )
        ).exact_context
        if exact is None:
            return None
        return VerifiedAssignmentCommand(
            project_id=exact.project_id,
            task_id=exact.task_id,
            expected_task_version=exact.task_version,
            assignee_membership_id=exact.membership_id,
        )


class TeamRecommendationSnapshotAdapter:
    """Hydrate current recommendation version through its application service."""

    def __init__(self, service: TeamRecommendationService) -> None:
        self._service = service

    async def get_recommendation_version(
        self, *, actor: AuthenticatedActor, recommendation_id: UUID
    ) -> int | None:
        try:
            value = await self._service.get(actor, recommendation_id)
        except Exception:
            return None
        return value.version
