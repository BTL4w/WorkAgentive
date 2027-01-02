"""Compose the existing Specialist harnesses within a pinned Assistant run."""

from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.modules.assistant.adapters.adaptive_planning_goals import (
    AssistantAdaptivePlanning,
    PlanningReferences,
)
from app.modules.assistant.adapters.agent_runtime import (
    CurrentActorResolverPort,
    CurrentAgentActorResolver,
)
from app.modules.assistant.adapters.assignment_receipts import PostgreSQLAssignmentReceiptReader
from app.modules.assistant.adapters.assignment_tools import (
    AssistantAssignmentContextResolver,
    AssistantAssignmentExplicitCommandAdapter,
)
from app.modules.assistant.adapters.candidate_access import CandidateAccess
from app.modules.assistant.adapters.child_job_receipts import PostgreSQLChildJobReceipts
from app.modules.assistant.adapters.daily_update_tools import DailyUpdateContextResolver
from app.modules.assistant.adapters.delegation_tools import (
    BackendDelegationTool,
    GoalSpecialistHarness,
    PostgreSQLDailyUpdateReceiptReader,
    PostgreSQLGoalSourceTurnReader,
    PostgreSQLGoalSpecialistRunner,
    PostgreSQLWorkflowWaitVerifier,
)
from app.modules.assistant.adapters.execution_recorder import PostgreSQLExecutionRecorder
from app.modules.assistant.adapters.orchestration_tools import ApplicationToolBackend
from app.modules.assistant.adapters.retrieval_runtime import RetrievalRuntime
from app.modules.assistant.adapters.risk_tools import RiskToolAdapter
from app.modules.assistant.adapters.skill_decisions import PostgreSQLSkillDecisions
from app.modules.assistant.adapters.skill_release import release_pin
from app.modules.assistant.adapters.specialist_retrieval import PlanningSpecialistRetrieval
from app.modules.assistant.adapters.tool_loop_runtime import CandidateBackends
from app.modules.assistant.domain.models import AssistantJob
from app.modules.identity.domain.auth import AuthenticatedActor
from app.modules.people_capacity.adapters.simulation import SimulationRepository
from app.modules.people_capacity.application.reassignment import ReassignmentService
from app.modules.people_capacity.application.simulation_service import SimulationService
from app.modules.planning_runs.adapters.project_context import PlanningProjectContextReader
from app.modules.planning_runs.application.run_service import PlanningRunService
from work_management_ai.agents.assignment.harness import AssignmentAgentHarness
from work_management_ai.agents.daily_update.contracts import DailyUpdateHandoff, DailyUpdateRequest
from work_management_ai.agents.daily_update.harness import DailyUpdateHarness
from work_management_ai.agents.planning.contracts import ADAPTIVE_PLANNING_MANIFESTS
from work_management_ai.agents.planning.harness import PlanningAgentHarness
from work_management_ai.agents.reporting.harness import ReportingHarness
from work_management_ai.agents.retrieve.harness import RetrieveHarness
from work_management_ai.agents.risk.harness import RiskHarness
from work_management_ai.agents.risk.tool_loop import RISK_TOOL_LOOP_VERSION
from work_management_ai.agents.work_intelligence.harness import WorkIntelligenceHarness
from work_management_ai.agents.work_intelligence.investigation_skill import WorkSkillTrial
from work_management_ai.agents.work_intelligence.tool_loop import (
    WORK_TOOL_LOOP_VERSION,
    RiskCheckFactory,
)
from work_management_ai.model_gateway.contracts import ModelGateway
from work_management_ai.model_gateway.tool_contracts import NativeToolGateway
from work_management_ai.runtime.activation import ActivationContext
from work_management_ai.runtime.agent_registry import AgentRegistry
from work_management_ai.runtime.context_exploration import ExplorationProjector
from work_management_ai.runtime.contracts import (
    ActorReference,
    AgentHandoffV2,
    AgentId,
    AgentResult,
    ContextReference,
    DailySummaryResponseBlock,
    ToolExecutionRequest,
    ToolExecutionResult,
    ToolExecutorPort,
)
from work_management_ai.runtime.delegation import DelegationAdapterV2, DelegationError
from work_management_ai.runtime.run_budget import (
    BudgetedSpecialistTools,
    BudgetedToolLoopGateway,
    current_candidate_budget,
)
from work_management_ai.runtime.tool_loop_contracts import (
    BackendToolResult,
    RunScope,
    ToolInvocationContext,
)
from work_management_ai.runtime.tool_pipeline import ToolPolicyError
from work_management_ai.runtime.tool_registry import ToolRegistry


class CandidateReferences:
    def __init__(self, policy: CandidateAccess, projector: ExplorationProjector) -> None:
        self.policy, self.projector = policy, projector
        self.evidence: dict[UUID, ContextReference] = {}

    async def resolve(
        self, scope: RunScope, reference_ids: tuple[UUID, ...]
    ) -> tuple[ContextReference, ...]:
        refs = self.recorded(scope, reference_ids)
        await self.revalidate(scope, refs)
        return refs

    def recorded(
        self, scope: RunScope, reference_ids: tuple[UUID, ...]
    ) -> tuple[ContextReference, ...]:
        if scope != self.projector.scope:
            raise DelegationError("DELEGATION_CONTEXT_DENIED", stop_segment=True)
        values = dict(self.evidence)
        report = self.projector.current
        if report is not None:
            for ref in report.context_refs:
                values[ref.ref_id] = ContextReference(
                    reference_id=ref.ref_id,
                    organization_id=scope.organization_id,
                    resource_type=ref.resource_type,
                    resource_id=ref.resource_id,
                    version=ref.version,
                    fingerprint=ref.fingerprint,
                    observed_at=ref.observed_at,
                )
        try:
            return tuple(values[ref_id] for ref_id in reference_ids)
        except KeyError:
            raise DelegationError("DELEGATION_CONTEXT_DENIED") from None

    async def revalidate(
        self, scope: RunScope, refs: tuple[ContextReference, ...], *, retain: bool = False
    ) -> None:
        if scope != self.projector.scope:
            raise DelegationError("DELEGATION_CONTEXT_DENIED", stop_segment=True)
        report = self.projector.current
        if report is not None:
            blocked = self.projector.unresolved_resources(report)
            # A Risk assessment is keyed by its task, even without a TASK row.
            if any(
                (ref.resource_type.casefold(), ref.resource_id) in blocked
                or (ref.resource_type == "RISK_CONTEXT" and ("task", ref.resource_id) in blocked)
                for ref in refs
            ):
                raise DelegationError("DELEGATION_CLARIFICATION_REQUIRED")
        # A write may advance its own input version. Check handoffs on each use,
        # and let the pipeline guard retain the evidence actually returned.
        await self.policy.assert_refs(scope, refs, retain=retain)

    def observe(self, refs: tuple[ContextReference, ...]) -> None:
        for ref in refs:
            if ref.organization_id != self.projector.scope.organization_id:
                raise DelegationError("DELEGATION_CONTEXT_DENIED", stop_segment=True)
            known = self.evidence.setdefault(ref.reference_id, ref)
            if not known.same_observation(ref):
                raise DelegationError("DELEGATION_CONTEXT_CONFLICT", stop_segment=True)

    async def verify(self, handoff: AgentHandoffV2) -> None:
        scope = self.projector.scope
        if (
            handoff.actor.organization_id != scope.organization_id
            or handoff.actor.membership_id != scope.membership_id
            or handoff.orchestration_run_id != scope.orchestration_run_id
            or handoff.source_turn_ref != scope.turn_id
        ):
            raise DelegationError("DELEGATION_CONTEXT_DENIED", stop_segment=True)
        # Work is read-only. Keep all observations used for synthesis through publication.
        await self.revalidate(
            scope,
            handoff.context_references,
            retain=handoff.target_agent_id is AgentId.WORK_INTELLIGENCE,
        )


@dataclass(frozen=True, slots=True)
class _ReadTools:
    work: ToolExecutorPort
    risk: ToolExecutorPort

    async def execute(self, request: ToolExecutionRequest) -> ToolExecutionResult:
        if request.locked_project is not None and request.tool_id == "risk.read":
            return ToolExecutionResult(
                status="REJECTED", typed_output={}, safe_error_code="TOOL_NOT_ALLOWED"
            )
        return await (self.risk if request.tool_id == "risk.read" else self.work).execute(request)


@dataclass(frozen=True, slots=True)
class _Retrieve:
    gateway: BudgetedToolLoopGateway
    runtime: RetrievalRuntime
    actors: CurrentAgentActorResolver
    source: PostgreSQLGoalSourceTurnReader
    activation: ActivationContext | None

    async def run(self, handoff: AgentHandoffV2) -> AgentResult:
        usage = await self.runtime.usage(handoff)
        return await RetrieveHarness(
            model_gateway=self.gateway,
            native_gateway=self.gateway,
            tool_executor=self.runtime,
            usage_port=usage,
            actor_resolver=self.actors,
            activation=self.activation,
            source_turns=self.source,
        ).run(handoff)


class _AutomationPreview:
    def __init__(self, actor: AuthenticatedActor, root_id: UUID, tools: ToolExecutorPort) -> None:
        self.actor, self.root_id, self.tools = actor, root_id, tools

    async def execute(
        self, context: ToolInvocationContext, arguments: BaseModel
    ) -> BackendToolResult:
        response = await self.tools.execute(
            ToolExecutionRequest(
                agent_run_id=self.root_id,
                tool_id="automation.preview",
                tool_version="1.0.0",
                call_id=str(context.invocation_id),
                actor=ActorReference(
                    organization_id=self.actor.organization_id,
                    membership_id=self.actor.membership_id,
                ),
                typed_input=arguments.model_dump(mode="json"),
                idempotency_key=f"candidate-preview:{context.invocation_id}",
            )
        )
        if response.status != "SUCCEEDED":
            raise ToolPolicyError("SCHEDULE_PREVIEW_UNAVAILABLE")
        return BackendToolResult(
            output=DailySummaryResponseBlock.model_validate(response.typed_output)
        )

    async def reconcile(
        self, context: ToolInvocationContext, arguments: BaseModel
    ) -> BackendToolResult:
        return await self.execute(context, arguments)


@dataclass(frozen=True, slots=True)
class CandidateSpecialists:
    sessions: async_sessionmaker[AsyncSession]
    registry: AgentRegistry
    tools: ToolRegistry
    actors: CurrentActorResolverPort
    gateway: ModelGateway
    native_gateway: NativeToolGateway
    work: ToolExecutorPort
    planning: ToolExecutorPort
    assignment: ToolExecutorPort
    assignment_contexts: AssistantAssignmentContextResolver
    daily_update: ToolExecutorPort
    daily_update_contexts: DailyUpdateContextResolver
    risk: RiskToolAdapter
    recorded_risk: ToolExecutorPort
    reporting: ToolExecutorPort
    automation: ToolExecutorPort
    retrieval: RetrievalRuntime | None
    activation: ActivationContext | None
    timezone: str
    task_layout_organizations: tuple[UUID, ...] = ()
    risk_checks: RiskCheckFactory | None = None
    planning_references: PlanningReferences | None = None
    adaptive_planning_runs: PlanningRunService | None = None
    planning_project_context: PlanningProjectContextReader | None = None

    async def build(
        self,
        actor: AuthenticatedActor,
        scope: RunScope,
        job: AssistantJob,
        recorder: PostgreSQLExecutionRecorder,
        root_id: UUID,
        access: CandidateAccess,
        projector: ExplorationProjector,
        locale: Literal["vi", "en"],
    ) -> CandidateBackends:
        refs = CandidateReferences(access, projector)
        actors = CurrentAgentActorResolver(self.actors)
        gateway = BudgetedToolLoopGateway(self.gateway)
        source = PostgreSQLGoalSourceTurnReader(
            session_factory=self.sessions, actor=actor, scope=scope
        )

        async def resolve_daily_target(
            request: DailyUpdateRequest, locale: Literal["vi", "en"], original_report: str
        ) -> DailyUpdateHandoff | None:
            current = await self.actors.resolve(
                organization_id=actor.organization_id,
                membership_id=actor.membership_id,
            )
            if current is None or (current.organization_id, current.membership_id) != (
                actor.organization_id,
                actor.membership_id,
            ):
                return None
            value, _ = await self.daily_update_contexts.resolve(
                actor=current,
                task_title=request.task_title,
                draft_reference=str(request.draft_reference) if request.draft_reference else None,
                report=original_report,
                locale=locale,
            )
            return value

        pins = access.specialist_pins or self.registry.specialist_pins(
            goal_directed=True,
            versions={
                AgentId.PLANNING: "1.1.0",
                AgentId.RISK: RISK_TOOL_LOOP_VERSION,
                AgentId.WORK_INTELLIGENCE: WORK_TOOL_LOOP_VERSION,
            },
        )
        adaptive_planning = None
        if any(
            pin.reference == AgentId.PLANNING.value and pin.version in ADAPTIVE_PLANNING_MANIFESTS
            for pin in pins
        ):
            if self.planning_references is None or self.adaptive_planning_runs is None:
                raise ToolPolicyError("PLANNING_CONTEXT_UNAVAILABLE", stop_segment=True)
            adaptive_planning = AssistantAdaptivePlanning(
                actor,
                self.planning_references,
                self.adaptive_planning_runs,
                self.planning_project_context,
                SimulationService(SimulationRepository(self.sessions)),
            )

        assignment_command = AssistantAssignmentExplicitCommandAdapter(
            source_turn=source,
            actor_resolver=self.actors,
            resolver=self.assignment_contexts,
            command_gateway=BudgetedToolLoopGateway(self.gateway, include_delegation_brief=False),
        )

        def work_trial(run_id: UUID) -> WorkSkillTrial:
            budget = current_candidate_budget()
            release = access.skill_release
            if (
                budget is None
                or budget.scope != scope
                or budget.lease.job_id != job.id
                or budget.lease.job_attempt != job.attempt_count
                or release is None
                or release_pin(release.release_id) not in pins
            ):
                raise ToolPolicyError("SKILL_SCOPE_MISMATCH", stop_segment=True)
            return WorkSkillTrial(
                release.bindings[0],
                release.mode == "forced",
                PostgreSQLSkillDecisions(self.sessions, actor, budget, run_id, release),
            )

        receipts = PostgreSQLAssignmentReceiptReader(session_factory=self.sessions, actor=actor)
        harnesses: dict[AgentId, GoalSpecialistHarness] = {
            AgentId.WORK_INTELLIGENCE: WorkIntelligenceHarness(
                risk_checks=self.risk_checks,
                trial_factory=work_trial if access.skill_release is not None else None,
                model_gateway=gateway,
                tool_executor=BudgetedSpecialistTools(_ReadTools(self.work, self.recorded_risk)),
                actor_resolver=actors,
                goal_access=refs,
                native_gateway=BudgetedToolLoopGateway(self.gateway, native=self.native_gateway),
            ),
            AgentId.PLANNING: PlanningAgentHarness(
                model_gateway=gateway,
                tool_executor=BudgetedSpecialistTools(self.planning),
                actor_resolver=actors,
                goal_access=refs,
                adaptive_planning=adaptive_planning,
                source_turns=source,
                specialist_retrieval=PlanningSpecialistRetrieval(
                    runtime=self.retrieval,
                    recorder=recorder,
                    actors=actors,
                    source=source,
                    model=gateway,
                    native=BudgetedToolLoopGateway(self.gateway, native=self.native_gateway),
                    scope=scope,
                    activation=self.activation,
                )
                if self.retrieval is not None
                else None,
            ),
            AgentId.ASSIGNMENT: AssignmentAgentHarness(
                # Intake already includes the brief. Re-appending it to Planning's
                # task-only request would turn a split into a second team analysis.
                model_gateway=BudgetedToolLoopGateway(self.gateway, include_delegation_brief=False),
                tool_executor=BudgetedSpecialistTools(self.assignment),
                actor_resolver=actors,
                goal_access=refs,
                explicit_command=assignment_command,
                source_turns=source,
                previous_reviews=receipts,
                transfers=ReassignmentService(actor, SimulationRepository(self.sessions)),
            ),
            AgentId.DAILY_UPDATE: DailyUpdateHarness(
                model_gateway=gateway,
                tool_executor=BudgetedSpecialistTools(self.daily_update),
                actor_resolver=actors,
                goal_access=refs,
                source_turns=source,
                resolve_target=resolve_daily_target,
            ),
            AgentId.RISK: RiskHarness(
                model_gateway=gateway,
                tool_executor=BudgetedSpecialistTools(self.recorded_risk),
                actor_resolver=actors,
                goal_access=refs,
                native_gateway=BudgetedToolLoopGateway(self.gateway, native=self.native_gateway),
            ),
            AgentId.REPORTING: ReportingHarness(
                model_gateway=gateway,
                tool_executor=BudgetedSpecialistTools(self.reporting),
                actor_resolver=actors,
                goal_access=refs,
            ),
        }
        if self.retrieval is not None:
            harnesses[AgentId.RETRIEVE] = _Retrieve(
                BudgetedToolLoopGateway(
                    self.gateway, native=self.native_gateway, include_delegation_brief=False
                ),
                self.retrieval,
                actors,
                source,
                self.activation,
            )
        runners = {
            agent_id: PostgreSQLGoalSpecialistRunner(
                recorder=recorder,
                harness=harnesses[agent_id],
                pin=pin,
                risk_tools=self.risk if agent_id is AgentId.RISK else None,
                assignment_command=assignment_command if agent_id is AgentId.ASSIGNMENT else None,
                assignment_receipts=receipts if agent_id is AgentId.ASSIGNMENT else None,
            )
            for pin in pins
            if (agent_id := AgentId(pin.reference)) in harnesses
        }
        task_layout = actor.organization_id in self.task_layout_organizations
        delegate = DelegationAdapterV2(
            allow_task_layout=task_layout,
            scope=scope,
            parent_agent_run_id=root_id,
            actor_role=actor.role.value,
            locale=locale,
            timezone=self.timezone,
            agent_registry=self.registry,
            specialist_pins=pins,
            runners=runners,
            tool_registry=self.tools,
            activation=self.activation,
            references=refs,
            evidence_sets=access.evidence_sets,
            workflow_verifier=PostgreSQLWorkflowWaitVerifier(
                session_factory=self.sessions, actor=actor
            ),
            child_job_receipts=PostgreSQLChildJobReceipts(sessions=self.sessions, actor=actor),
            daily_update_goal_receipts=PostgreSQLDailyUpdateReceiptReader(
                session_factory=self.sessions,
                actor=actor,
            ),
        )
        preview = _AutomationPreview(actor, root_id, self.automation)
        return CandidateBackends(
            {
                "delegate_agent@2": BackendDelegationTool(
                    actor=actor, adapter=delegate, risk_tools=self.risk
                ),
                "automation.preview@1": ApplicationToolBackend(
                    actor=actor,
                    execute=preview.execute,
                    reconcile=preview.reconcile,
                ),
            },
            specialists=lambda request: (
                delegate.available_specialists() if request == scope else ()
            ),
            allow_task_layout=task_layout,
            observe=refs.observe,
            prior_reads=delegate.replace_prior_reads,
        )
