"""Durable backend boundary for the provider-neutral Agent Runtime."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Generator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from time import monotonic
from typing import Any, Literal, Protocol, cast
from uuid import NAMESPACE_URL, UUID, uuid5

from pydantic import BaseModel, ValidationError

from app.modules.assistant.adapters.assignment_tools import AssistantAssignmentContextResolver
from app.modules.assistant.adapters.daily_update_tools import DailyUpdateContextResolver
from app.modules.assistant.adapters.execution_recorder import PostgreSQLExecutionRecorder
from app.modules.assistant.adapters.report_chat_usage import report_chat_job_scope
from app.modules.assistant.adapters.retrieval_runtime import RetrievalRuntime, retrieval_job_scope
from app.modules.assistant.adapters.skill_release import (
    WORK_AUTO_RELEASE,
    WORK_LIVE_RELEASE,
    resolve_release,
)
from app.modules.assistant.application.ports import AssistantTransactionFactory
from app.modules.assistant.domain.models import (
    AgentModelInvocation,
    AssistantJob,
    AssistantMessage,
    InvocationStatus,
    OrchestrationRunStatus,
)
from app.modules.assistant.domain.session import SessionError
from app.modules.identity.domain.auth import AuthenticatedActor
from app.modules.planning_runs.application.draft_service import PlanningDraftService
from app.modules.planning_runs.application.run_service import PlanningRunService
from app.modules.planning_runs.domain.models import PlanningRunDomainError
from work_management_ai.agents.assignment.harness import AssignmentAgentHarness
from work_management_ai.agents.daily_update.contracts import DailyUpdateRequest
from work_management_ai.agents.daily_update.harness import DailyUpdateHarness
from work_management_ai.agents.orchestrator.contracts import (
    ActiveConversationContext,
    ActivePlanningContext,
    ActiveTeamContext,
    ActorContextResolverPort,
    ConversationExcerpt,
    ExactAssignmentResolution,
    ExecutionPlan,
    OrchestratorInput,
    OrchestratorOutput,
    OrchestratorTriggerInput,
    PendingFollowup,
    ProjectAssignmentRequest,
    PublicQueryValidatorPort,
    StepMode,
)
from work_management_ai.agents.orchestrator.harness import OrchestratorHarness
from work_management_ai.agents.orchestrator.prompts import (
    PROMPT_VERSION as ORCHESTRATOR_PROMPT_VERSION,
)
from work_management_ai.agents.planning.harness import PlanningAgentHarness
from work_management_ai.agents.planning.skills import ADAPTIVE_SKILL_RESOURCES
from work_management_ai.agents.reporting.harness import ReportingHarness
from work_management_ai.agents.reporting.usage import ReportingUsagePort
from work_management_ai.agents.retrieve.budget import RetrievalUsagePort
from work_management_ai.agents.retrieve.harness import RetrieveHarness
from work_management_ai.agents.risk.harness import RiskHarness
from work_management_ai.agents.work_intelligence.harness import WorkIntelligenceHarness
from work_management_ai.agents.work_intelligence.investigation_skill import WORK_SKILL_RESOURCES
from work_management_ai.model_gateway.contracts import (
    ModelGateway,
    StructuredModelRequest,
    StructuredModelResponse,
)
from work_management_ai.model_gateway.errors import (
    ModelInvalidOutputError,
    ModelRateLimitError,
    ModelTimeoutError,
    ModelUnavailableError,
)
from work_management_ai.runtime.activation import ActivationContext, capability_enabled
from work_management_ai.runtime.agent_registry import DEFAULT_AGENT_EVALUATOR_IDS, AgentRegistry
from work_management_ai.runtime.budgeted_gateway import BudgetedDailyGateway
from work_management_ai.runtime.contracts import (
    ActivityResponseBlock,
    ActorReference,
    AgentHandoff,
    AgentHarness,
    AgentId,
    AgentResult,
    ResolvedActorContext,
    ToolExecutionRequest,
    ToolExecutionResult,
    ToolExecutorPort,
)
from work_management_ai.runtime.daily_update_budget import (
    MODEL_ATTEMPT_SCOPE,
    BudgetScope,
    UsageStore,
    daily_model_scope,
)
from work_management_ai.runtime.execution_engine import (
    AgentExecutionEngine,
    DurableSpecialistRunner,
    ExecutionRecorderPort,
)
from work_management_ai.runtime.manifests import ToolManifest, load_yaml_resource
from work_management_ai.runtime.policy_guard import PolicyGuard
from work_management_ai.runtime.run_budget import BudgetedSpecialistTools, BudgetedToolLoopGateway
from work_management_ai.runtime.skill_registry import SkillRegistry
from work_management_ai.runtime.tool_registry import ToolRegistry
from work_management_ai.tracing import SpanSink, trace_session, trace_span

_SKILL_RESOURCES = (
    ("work_management_ai.skills.draft_management_report", "skill.yaml"),
    ("work_management_ai.skills.summarize_verified_project_metrics", "skill.yaml"),
    ("work_management_ai.skills.explain_verified_risk", "skill.yaml"),
    ("work_management_ai.skills.review_evidence_concerns", "skill.yaml"),
    ("work_management_ai.skills.extract_daily_update", "skill.yaml"),
    ("work_management_ai.skills.compare_daily_update_evidence", "skill.yaml"),
    ("work_management_ai.skills.answer_work_question", "skill.yaml"),
    ("work_management_ai.skills.create_project_plan", "skill.yaml"),
    ("work_management_ai.skills.revise_project_plan", "skill.yaml"),
    ("work_management_ai.skills.recommend_project_team", "skill.yaml"),
    ("work_management_ai.skills.analyze_workload", "skill.yaml"),
)
_TOOL_RESOURCES = (
    ("work_management_ai.tools.reporting", "tool.yaml"),
    ("work_management_ai.tools.reporting", "propose.yaml"),
    ("work_management_ai.tools.reporting", "chat.yaml"),
    ("work_management_ai.tools.automation", "tool.yaml"),
    ("work_management_ai.tools.risk", "tool.yaml"),
    ("work_management_ai.tools.daily_update", "tool.yaml"),
    ("work_management_ai.tools.work.read_my_tasks", "tool.yaml"),
    ("work_management_ai.tools.work.search_tasks", "tool.yaml"),
    ("work_management_ai.tools.work.read_dependency_graph", "tool.yaml"),
    ("work_management_ai.tools.work.recall_evidence", "tool.yaml"),
    ("work_management_ai.tools.work.read_project_dependencies", "tool.yaml"),
    ("work_management_ai.tools.work.read_project_blockers", "tool.yaml"),
    ("work_management_ai.tools.work.read_blockers", "tool.yaml"),
    ("work_management_ai.tools.work.read_project_tasks", "tool.yaml"),
    ("work_management_ai.tools.specialist_retrieval", "tool.yaml"),
    ("work_management_ai.tools.work.read_resource", "tool.yaml"),
    ("work_management_ai.tools.planning.manage_run", "tool.yaml"),
    ("work_management_ai.tools.planning", "simulate.yaml"),
    ("work_management_ai.tools.planning", "explore.yaml"),
    ("work_management_ai.tools.assignment.manage_team", "tool.yaml"),
    ("work_management_ai.tools.assignment.read_workload", "tool.yaml"),
    ("work_management_ai.tools.assignment.assign_task", "tool.yaml"),
)
_AGENT_RESOURCES = (
    ("work_management_ai.agents.reporting", "agent.yaml"),
    ("work_management_ai.agents.risk", "agent.yaml"),
    ("work_management_ai.agents.daily_update", "agent.yaml"),
    ("work_management_ai.agents.orchestrator", "agent.yaml"),
    ("work_management_ai.agents.work_intelligence", "agent.yaml"),
    ("work_management_ai.agents.planning", "agent.yaml"),
    ("work_management_ai.agents.assignment", "agent.yaml"),
)
_MODEL_SCOPE: ContextVar[tuple[UUID, UUID] | None] = ContextVar(
    "assistant_agent_model_scope", default=None
)


class CurrentActorResolverPort(Protocol):
    async def resolve(
        self, *, organization_id: UUID, membership_id: UUID
    ) -> AuthenticatedActor | None: ...


def resolve_ambient_planning_context(
    messages: tuple[AssistantMessage, ...],
) -> ActivePlanningContext | None:
    """Resolve the latest current proposal without inferring a user operation."""

    closed_workflows: set[UUID] = set()
    drafts = {
        str(block.get("workflow_run_id")): block
        for message in messages
        for block in message.content_blocks
        if block.get("kind") == "planning_draft"
    }
    for message in reversed(messages):
        for block in reversed(message.content_blocks):
            kind = block.get("kind")
            try:
                workflow_run_id = UUID(
                    str(
                        block.get("workflow_run_id")
                        or cast(dict[str, Any], block.get("response_context") or {}).get(
                            "workflow_run_id"
                        )
                    )
                )
            except (KeyError, ValueError):
                continue
            if kind == "decision_result":
                closed_workflows.add(workflow_run_id)
                continue
            if workflow_run_id not in closed_workflows and kind == "planning_draft":
                return ActivePlanningContext(
                    workflow_run_id=workflow_run_id,
                    workflow_status="DRAFT_AVAILABLE",
                    workflow_version="3.0.0",
                    proposal_id=None,
                    draft_id=UUID(str(block["draft_id"])),
                    draft_version=int(block["draft_version"]),
                )
            if (
                workflow_run_id not in closed_workflows
                and kind == "question"
                and isinstance(block.get("response_context"), dict)
                and block["response_context"].get("progressive")
            ):
                return ActivePlanningContext(
                    workflow_run_id=workflow_run_id,
                    workflow_status="NEEDS_INPUT",
                    workflow_version="3.0.0",
                    proposal_id=None,
                )
            if kind != "proposal" or workflow_run_id in closed_workflows:
                continue
            state = block.get("state")
            if block.get("read_only") is True or state not in {
                "READY_FOR_DECISION",
                "VALIDATION_FAILED",
            }:
                continue
            try:
                proposal_id = UUID(str(block["proposal_id"]))
                proposal_version = int(block["proposal_version"])
            except (KeyError, TypeError, ValueError):
                continue
            if proposal_version < 1:
                continue
            draft = drafts.get(str(workflow_run_id))
            return ActivePlanningContext(
                workflow_run_id=workflow_run_id,
                workflow_status="WAITING_FOR_DECISION",
                proposal_id=proposal_id,
                proposal_version=proposal_version,
                proposal_status=str(state),
                requested_operation=None,
                workflow_version="3.0.0" if draft else "2.0.0",
                draft_id=UUID(str(draft["draft_id"])) if draft else None,
                draft_version=int(draft["draft_version"]) if draft else None,
            )
    return None


def resolve_ambient_team_context(
    messages: tuple[AssistantMessage, ...],
    *,
    pending_followup: PendingFollowup | None = None,
) -> ActiveTeamContext | None:
    for message in reversed(messages):
        for block in reversed(message.content_blocks):
            if (
                block.get("kind") == "decision_result"
                and block.get("decision") == "APPROVE"
                and block.get("project_id") is not None
                and block.get("continue_team") is True
                and pending_followup is not None
                and pending_followup.state == "READY"
            ):
                try:
                    if (
                        UUID(str(block["workflow_run_id"]))
                        != pending_followup.planning_workflow_run_id
                        or UUID(str(block["project_id"])) != pending_followup.project_id
                    ):
                        continue
                    return ActiveTeamContext(
                        project_id=UUID(str(pending_followup.project_id)),
                        planning_proposal_id=pending_followup.planning_proposal_id,
                        planning_proposal_version=pending_followup.planning_proposal_version,
                        requested_operation="RECOMMEND_TEAM",
                    )
                except ValueError:
                    continue
            if block.get("kind") != "team_recommendation":
                continue
            try:
                return ActiveTeamContext(
                    project_id=UUID(str(block["project_id"])),
                    recommendation_id=UUID(str(block["recommendation_id"])),
                    recommendation_version=int(block["recommendation_version"]),
                    recommendation_status=str(block["status"]),
                )
            except (KeyError, TypeError, ValueError):
                continue
    return None


@contextmanager
def agent_model_scope(organization_id: UUID, agent_run_id: UUID) -> Generator[None]:
    """Bind safe tenant/run identity to model metadata recording for one Agent call."""
    token = _MODEL_SCOPE.set((organization_id, agent_run_id))
    try:
        yield
    finally:
        _MODEL_SCOPE.reset(token)


class AgentRecordingModelGateway:
    """Call the provider outside transactions, then persist allowlisted metadata."""

    def __init__(
        self,
        *,
        gateway: ModelGateway,
        transaction_factory: AssistantTransactionFactory,
    ) -> None:
        self._gateway = gateway
        self._transactions = transaction_factory

    async def generate_structured[StructuredOutputT: BaseModel](
        self, request: StructuredModelRequest[StructuredOutputT]
    ) -> StructuredModelResponse[StructuredOutputT]:
        scope = _MODEL_SCOPE.get()
        async with trace_span(
            "model",
            organization_id=scope[0] if scope else None,
            agent_run_id=scope[1] if scope else None,
            prompt_version=request.invocation_key[:64],
        ) as span:
            span.capture_inputs(
                {
                    "message_count": len(request.messages),
                    "system_message_count": sum(
                        message.role == "system" for message in request.messages
                    ),
                    "non_system_message_count": sum(
                        message.role != "system" for message in request.messages
                    ),
                    "timeout_seconds": request.timeout_seconds,
                }
            )
            response = await self._generate_structured(request)
            span.capture_outputs(response.parsed, parsed=True)
            span.model_reference = response.model_ref
            if response.usage is not None:
                span.input_tokens = response.usage.input_tokens
                span.output_tokens = response.usage.output_tokens
            return response

    async def _generate_structured[StructuredOutputT: BaseModel](
        self, request: StructuredModelRequest[StructuredOutputT]
    ) -> StructuredModelResponse[StructuredOutputT]:
        scope = _MODEL_SCOPE.get()
        if scope is None:
            raise RuntimeError("AGENT_MODEL_SCOPE_MISSING")
        organization_id, agent_run_id = scope
        async with self._transactions(organization_id) as transaction:
            await transaction.repository.get_agent_run(
                organization_id=organization_id, run_id=agent_run_id
            )
        started = monotonic()
        status = InvocationStatus.SUCCEEDED
        safe_error_code = None
        model_ref = "unknown:unavailable"
        usage = None
        try:
            response = await self._gateway.generate_structured(request)
            model_ref = response.model_ref
            usage = response.usage
        except Exception as error:
            status = InvocationStatus.FAILED
            safe_error_code = _safe_model_error_code(error)
            raise
        finally:
            provider, separator, model = model_ref.partition(":")
            invocation = AgentModelInvocation(
                id=uuid5(
                    NAMESPACE_URL,
                    (
                        f"agent-model:{agent_run_id}:{request.invocation_key}:{MODEL_ATTEMPT_SCOPE.get()}"
                        if MODEL_ATTEMPT_SCOPE.get() is not None
                        else f"agent-model:{agent_run_id}:{request.invocation_key}"
                    ),
                ),
                organization_id=organization_id,
                agent_run_id=agent_run_id,
                provider=provider or "unknown",
                model=model if separator else "unavailable",
                prompt_version=ORCHESTRATOR_PROMPT_VERSION
                if request.invocation_key.startswith("orchestrator.")
                else request.invocation_key[:64],
                schema_version="1.0",
                invocation_key=(
                    f"{request.invocation_key}:attempt:{MODEL_ATTEMPT_SCOPE.get()}"
                    if MODEL_ATTEMPT_SCOPE.get() is not None
                    else request.invocation_key
                ),
                status=status,
                input_tokens=usage.input_tokens if usage else None,
                output_tokens=usage.output_tokens if usage else None,
                duration_ms=max(0, int((monotonic() - started) * 1000)),
                safe_error_code=safe_error_code,
            )
            async with self._transactions(organization_id) as transaction:
                await transaction.repository.get_agent_run(
                    organization_id=organization_id, run_id=agent_run_id
                )
                await transaction.repository.append_agent_model_invocation(invocation=invocation)
                await transaction.commit()
        return response


def _safe_model_error_code(error: Exception) -> str:
    if isinstance(error, ModelInvalidOutputError):
        return "MODEL_INVALID_OUTPUT"
    if isinstance(error, ModelTimeoutError):
        return "MODEL_TIMEOUT"
    if isinstance(error, ModelRateLimitError):
        return "MODEL_RATE_LIMITED"
    if isinstance(error, ModelUnavailableError):
        return "MODEL_UNAVAILABLE"
    return "MODEL_GATEWAY_FAILED"


class _ScopedAgentHarness:
    def __init__(
        self,
        harness: AgentHarness,
        usage_store: UsageStore | None = None,
        reporting_usage_factory: Callable[[AgentHandoff], ReportingUsagePort] | None = None,
    ) -> None:
        self._harness = harness
        self._usage_store = usage_store
        self._reporting_usage_factory = reporting_usage_factory

    async def run(self, handoff: AgentHandoff) -> AgentResult:
        async with trace_span(
            "agent",
            organization_id=handoff.actor.organization_id,
            orchestration_run_id=handoff.orchestration_run_id,
            agent_run_id=uuid5(NAMESPACE_URL, f"agent-run:{handoff.idempotency_key}"),
            agent_id=handoff.target_agent_id.value,
            agent_version=handoff.target_agent_version,
        ) as span:
            span.capture_inputs(
                {
                    "typed_input": handoff.typed_input,
                    "budget": handoff.budget.model_dump(mode="json"),
                }
            )
            result = await self._run(handoff)
            span.capture_outputs(result)
            span.set_status(result.status.value)
            span.verifier_passed = (
                all(item.passed for item in result.verifier_results)
                if result.verifier_results
                else None
            )
            return result

    async def _run(self, handoff: AgentHandoff) -> AgentResult:
        run_id = uuid5(NAMESPACE_URL, f"agent-run:{handoff.idempotency_key}")
        with agent_model_scope(handoff.actor.organization_id, run_id):
            if handoff.target_agent_id in {AgentId.DAILY_UPDATE, AgentId.RISK}:
                scope = BudgetScope(
                    organization_id=handoff.actor.organization_id,
                    membership_id=handoff.actor.membership_id,
                    run_id=run_id,
                    max_model_attempts=handoff.budget.max_model_attempts,
                    timeout_seconds=handoff.budget.timeout_seconds,
                )
                with daily_model_scope(scope):
                    result = await self._harness.run(handoff)
                if self._usage_store is not None:
                    result = result.model_copy(
                        update={"model_attempts_used": await self._usage_store.run_attempts(scope)}
                    )
                return result
            if self._reporting_usage_factory is not None and isinstance(
                self._harness, ReportingHarness
            ):
                harness = ReportingHarness(
                    model_gateway=self._harness.gateway,
                    tool_executor=self._harness.tools,
                    actor_resolver=self._harness.actors,
                    usage=self._reporting_usage_factory(handoff),
                )
                return await harness.run(handoff)
            return await self._harness.run(handoff)


class _ScopedOrchestrator:
    def __init__(self, harness: OrchestratorHarness) -> None:
        self._harness = harness

    async def run_turn(self, value: OrchestratorInput) -> OrchestratorOutput:
        run_id = uuid5(NAMESPACE_URL, f"orchestrator:{value.turn_id}")
        async with trace_span(
            "agent",
            organization_id=value.actor.organization_id,
            orchestration_run_id=value.orchestration_run_id,
            agent_run_id=run_id,
            agent_id="orchestrator",
        ) as span:
            span.capture_inputs(
                {
                    "locale": value.locale,
                    "conversation_id": value.conversation_id,
                    "turn_id": value.turn_id,
                }
            )
            with agent_model_scope(value.actor.organization_id, run_id):
                result = await self._harness.run_turn(value)
            span.capture_outputs(result)
            span.set_status(result.status.value)
            return result

    async def run_trigger(self, value: OrchestratorTriggerInput) -> OrchestratorOutput:
        run_id = uuid5(NAMESPACE_URL, f"orchestrator:{value.orchestration_run_id}")
        async with trace_span(
            "agent",
            organization_id=value.actor.organization_id,
            orchestration_run_id=value.orchestration_run_id,
            agent_run_id=run_id,
            agent_id="orchestrator",
        ) as span:
            with agent_model_scope(value.actor.organization_id, run_id):
                result = await self._harness.run_trigger(value)
            span.set_status(result.status.value)
            return result


def build_agent_registry(
    *, activation: ActivationContext | None = None, work_skill_candidate: bool = False
) -> tuple[AgentRegistry, ToolRegistry]:
    """Load and validate every Phase-3 activated runtime resource at startup."""
    enabled = capability_enabled("retrieval.search_web", activation)
    skills = (
        (*_SKILL_RESOURCES, ("work_management_ai.skills.web_search_and_summarize", "skill.yaml"))
        if enabled
        else _SKILL_RESOURCES
    )
    tools = (
        (
            *_TOOL_RESOURCES,
            *(
                ("work_management_ai.tools.web", name)
                for name in ("search.yaml", "read_pages.yaml", "revalidate.yaml")
            ),
        )
        if enabled
        else _TOOL_RESOURCES
    )
    agents = (
        (*_AGENT_RESOURCES, ("work_management_ai.agents.retrieve", "agent.yaml"))
        if enabled
        else _AGENT_RESOURCES
    )
    if work_skill_candidate:
        # Both demo modes share this single catalog. Verify before adding it to the registry.
        resolve_release(WORK_AUTO_RELEASE)
    try:
        resolve_release(WORK_LIVE_RELEASE)
    except SessionError:
        if work_skill_candidate:
            skills = (*skills, *WORK_SKILL_RESOURCES)
    else:
        skills = (*skills, *WORK_SKILL_RESOURCES)
    skill_registry = SkillRegistry.from_resources((*skills, *ADAPTIVE_SKILL_RESOURCES))
    tool_registry = ToolRegistry(
        load_yaml_resource(package, resource, ToolManifest) for package, resource in tools
    )
    registry = AgentRegistry(
        skill_registry=skill_registry,
        tool_registry=tool_registry,
        evaluator_ids=DEFAULT_AGENT_EVALUATOR_IDS,
    )
    for package, resource in agents:
        registry.register_resource(package, resource)
    return registry, tool_registry


class CurrentAgentActorResolver(ActorContextResolverPort):
    """Translate durable identity state to the provider-neutral Agent contract."""

    def __init__(self, resolver: CurrentActorResolverPort) -> None:
        self._resolver = resolver

    async def resolve(self, reference: ActorReference) -> ResolvedActorContext:
        actor = await self._resolver.resolve(
            organization_id=reference.organization_id,
            membership_id=reference.membership_id,
        )
        if actor is None:
            return ResolvedActorContext(
                membership_id=reference.membership_id,
                organization_id=reference.organization_id,
                role="EMPLOYEE",
                is_active=False,
            )
        return ResolvedActorContext(
            membership_id=actor.membership_id,
            organization_id=actor.organization_id,
            role=actor.role.value,
            is_active=True,
        )


class InactivePlanningToolExecutor(ToolExecutorPort):
    """Fail closed until Task 8 activates the focused Planning bridge."""

    async def execute(self, request: ToolExecutionRequest) -> ToolExecutionResult:
        del request
        return ToolExecutionResult(
            status="REJECTED",
            typed_output={},
            safe_error_code="PLANNING_TOOL_BRIDGE_NOT_ACTIVE",
        )


class InactiveAssignmentToolExecutor(ToolExecutorPort):
    """Fail closed when a test composition omits the Phase 3 application bridge."""

    async def execute(self, request: ToolExecutionRequest) -> ToolExecutionResult:
        del request
        return ToolExecutionResult(
            status="REJECTED",
            typed_output={},
            safe_error_code="ASSIGNMENT_TOOL_BRIDGE_NOT_ACTIVE",
        )


async def resolve_planned_chat_context(
    value: OrchestratorInput,
    plan: ExecutionPlan,
    *,
    actors: CurrentActorResolverPort,
    assignment: AssistantAssignmentContextResolver | None,
    daily_update: DailyUpdateContextResolver | None,
    assignment_command_gateway: ModelGateway | None = None,
) -> ActiveConversationContext:
    context = value.active_context
    daily = tuple(step for step in plan.steps if step.target_agent_id is AgentId.DAILY_UPDATE)
    assignments = tuple(
        step for step in plan.steps if step.capability == "assignment.assign_task_explicitly"
    )
    projects = tuple(
        step
        for step in plan.steps
        if step.target_agent_id is AgentId.ASSIGNMENT
        and step.capability in {"assignment.recommend_team", "assignment.analyze_workload"}
        and not (plan.recommend_team_after_project and step.depends_on)
    )
    needs_daily = bool(daily) and daily_update is not None and context.daily_update is None
    needs_assignment = (
        len(assignments) == 1
        and assignments[0].target_agent_id is AgentId.ASSIGNMENT
        and assignments[0].mode is StepMode.EXPLICIT_WRITE
        and assignment is not None
        and context.exact_assignment is None
    )
    needs_project = (
        bool(projects)
        and assignment is not None
        and (context.active_team is None or context.active_team.requested_operation is None)
    )
    if not needs_daily and not needs_project and not needs_assignment:
        return context
    actor = await actors.resolve(
        organization_id=value.actor.organization_id, membership_id=value.actor.membership_id
    )
    if actor is None or (actor.organization_id, actor.membership_id) != (
        value.actor.organization_id,
        value.actor.membership_id,
    ):
        return context

    if needs_daily and daily_update is not None:
        resolved, issue = None, True
        if (
            len(daily) == 1
            and daily[0].capability == "daily_update.prepare"
            and (daily[0].mode is StepMode.PROPOSAL)
        ):
            try:
                request = DailyUpdateRequest.model_validate(daily[0].typed_input)
            except ValidationError:
                pass
            else:
                resolved, issue = await daily_update.resolve(
                    actor=actor,
                    task_title=request.task_title,
                    draft_reference=str(request.draft_reference)
                    if request.draft_reference
                    else None,
                    report=value.message,
                    locale=value.locale,
                )
        context = context.model_copy(
            update={"daily_update": resolved, "daily_update_resolution_issue": issue}
        )

    if needs_project and assignment is not None:
        resolution = ExactAssignmentResolution(issue="PROJECT_AMBIGUOUS_OR_NOT_FOUND")
        if len(projects) == 1:
            step = projects[0]
            operation = (
                "RECOMMEND_TEAM"
                if step.capability == "assignment.recommend_team"
                else "ANALYZE_WORKLOAD"
            )
            expected_mode = (
                StepMode.PROPOSAL if operation == "RECOMMEND_TEAM" else StepMode.READ_ONLY
            )
            if step.mode is expected_mode:
                try:
                    reference = ProjectAssignmentRequest.model_validate(step.typed_input)
                except ValidationError:
                    pass
                else:
                    resolution = await assignment.resolve_project(
                        actor=actor, project_name=reference.project_name, operation=operation
                    )
        context = context.model_copy(
            update={
                "active_team": resolution.team_context or context.active_team,
                "assignment_resolution_issue": resolution.issue,
            }
        )
    if needs_assignment and assignment is not None:
        resolution = await assignment.resolve_assignment(
            actor=actor,
            message=value.message,
            locale=value.locale,
            command_gateway=assignment_command_gateway,
        )
        issue = resolution.issue
        if resolution.exact_context is None and issue is None:
            issue = "TASK_AMBIGUOUS_OR_NOT_FOUND"
        context = context.model_copy(
            update={
                "exact_assignment": resolution.exact_context,
                "assignment_resolution_issue": issue,
            }
        )
    return context


def build_execution_engine_factory(
    *,
    model_gateway: ModelGateway,
    registry: AgentRegistry,
    actor_resolver: CurrentActorResolverPort,
    work_tool_executor: ToolExecutorPort,
    transaction_factory: AssistantTransactionFactory,
    planning_tool_executor: ToolExecutorPort | None = None,
    assignment_tool_executor: ToolExecutorPort | None = None,
    daily_update_tool_executor: ToolExecutorPort | None = None,
    risk_tool_executor: ToolExecutorPort | None = None,
    automation_tool_executor: ToolExecutorPort | None = None,
    daily_usage_store: UsageStore | None = None,
    daily_image_token_bound: int | None = None,
    reporting_tool_executor: ToolExecutorPort | None = None,
    reporting_usage: ReportingUsagePort | None = None,
    reporting_usage_factory: Callable[[AgentHandoff], ReportingUsagePort] | None = None,
    retrieval_tools: ToolExecutorPort | None = None,
    retrieval_usage: Callable[[AgentHandoff], Awaitable[RetrievalUsagePort]] | None = None,
    activation: ActivationContext | None = None,
    public_query_validator: PublicQueryValidatorPort | None = None,
    project_context_resolver: AssistantAssignmentContextResolver | None = None,
    daily_update_context_resolver: DailyUpdateContextResolver | None = None,
) -> Callable[[ExecutionRecorderPort], AgentExecutionEngine]:
    """Compose hub-and-spoke Harnesses without opening a database transaction."""
    agent_actor_resolver = CurrentAgentActorResolver(actor_resolver)
    recording_gateway = AgentRecordingModelGateway(
        gateway=model_gateway,
        transaction_factory=transaction_factory,
    )

    class ScopedReadTools:
        async def execute(self, request: ToolExecutionRequest) -> ToolExecutionResult:
            if request.tool_id == "risk.read" and risk_tool_executor is not None:
                return await risk_tool_executor.execute(request)
            return await work_tool_executor.execute(request)

    harnesses: Mapping[AgentId, AgentHarness] = {
        AgentId.WORK_INTELLIGENCE: _ScopedAgentHarness(
            WorkIntelligenceHarness(
                model_gateway=BudgetedToolLoopGateway(recording_gateway),
                tool_executor=BudgetedSpecialistTools(ScopedReadTools()),
            )
        ),
        AgentId.PLANNING: _ScopedAgentHarness(
            PlanningAgentHarness(
                model_gateway=BudgetedToolLoopGateway(recording_gateway),
                tool_executor=planning_tool_executor or InactivePlanningToolExecutor(),
                actor_resolver=agent_actor_resolver,
            )
        ),
        AgentId.ASSIGNMENT: _ScopedAgentHarness(
            AssignmentAgentHarness(
                model_gateway=BudgetedToolLoopGateway(recording_gateway),
                tool_executor=BudgetedSpecialistTools(
                    assignment_tool_executor or InactiveAssignmentToolExecutor()
                ),
                actor_resolver=agent_actor_resolver,
            )
        ),
    }

    if risk_tool_executor is not None:
        harnesses = {
            **harnesses,
            AgentId.RISK: _ScopedAgentHarness(
                RiskHarness(
                    model_gateway=BudgetedToolLoopGateway(
                        BudgetedDailyGateway(recording_gateway, daily_usage_store)
                        if daily_usage_store is not None
                        else recording_gateway
                    ),
                    tool_executor=BudgetedSpecialistTools(risk_tool_executor),
                    actor_resolver=agent_actor_resolver,
                ),
                usage_store=daily_usage_store,
            ),
        }

    if daily_update_tool_executor is not None and daily_usage_store is not None:
        harnesses = {
            **harnesses,
            AgentId.DAILY_UPDATE: _ScopedAgentHarness(
                DailyUpdateHarness(
                    model_gateway=BudgetedToolLoopGateway(
                        BudgetedDailyGateway(
                            recording_gateway,
                            daily_usage_store,
                            image_token_bound=daily_image_token_bound,
                        )
                    ),
                    tool_executor=BudgetedSpecialistTools(daily_update_tool_executor),
                    actor_resolver=agent_actor_resolver,
                ),
                usage_store=daily_usage_store,
            ),
        }

    if reporting_tool_executor is not None:
        harnesses = {
            **harnesses,
            AgentId.REPORTING: _ScopedAgentHarness(
                ReportingHarness(
                    model_gateway=recording_gateway,
                    tool_executor=reporting_tool_executor,
                    actor_resolver=agent_actor_resolver,
                    usage=reporting_usage,
                ),
                reporting_usage_factory=reporting_usage_factory,
            ),
        }

    if (
        capability_enabled("retrieval.search_web", activation)
        and retrieval_tools is not None
        and retrieval_usage is not None
    ):

        class ScopedRetrieve:
            async def run(self, handoff: AgentHandoff) -> AgentResult:
                run_id = uuid5(NAMESPACE_URL, f"agent-run:{handoff.idempotency_key}")
                with agent_model_scope(handoff.actor.organization_id, run_id):
                    return await RetrieveHarness(
                        model_gateway=recording_gateway,
                        tool_executor=retrieval_tools,
                        usage_port=await retrieval_usage(handoff),
                        actor_resolver=agent_actor_resolver,
                        activation=activation,
                    ).run(handoff)

        harnesses = {**harnesses, AgentId.RETRIEVE: _ScopedAgentHarness(ScopedRetrieve())}

    async def resolve_chat_context(
        value: OrchestratorInput, plan: ExecutionPlan
    ) -> ActiveConversationContext:
        return await resolve_planned_chat_context(
            value,
            plan,
            actors=actor_resolver,
            assignment=project_context_resolver,
            daily_update=daily_update_context_resolver,
            assignment_command_gateway=recording_gateway,
        )

    def factory(recorder: ExecutionRecorderPort) -> AgentExecutionEngine:
        specialists = DurableSpecialistRunner(recorder=recorder, harnesses=harnesses)
        orchestrator = _ScopedOrchestrator(
            OrchestratorHarness(
                model_gateway=recording_gateway,
                registry=registry,
                policy_guard=PolicyGuard(),
                actor_resolver=agent_actor_resolver,
                specialists=specialists,
                automation_tools=automation_tool_executor,
                activation=activation,
                public_query_validator=public_query_validator,
                chat_context_resolver=resolve_chat_context,
            )
        )
        return AgentExecutionEngine(orchestrator)

    return factory


class AgentJobExecutor(Protocol):
    async def execute_job(self, *, job: AssistantJob, actor: AuthenticatedActor) -> None: ...


class AssistantAgentRuntime:
    """Narrow adapter injected into the Assistant application service."""

    def __init__(self, executor: AgentJobExecutor) -> None:
        self._executor = executor

    async def execute_job(self, *, job: AssistantJob, actor: AuthenticatedActor) -> None:
        await self._executor.execute_job(job=job, actor=actor)


class AssistantTurnExecutor:
    """Build one durable Orchestrator execution without an enclosing transaction."""

    def __init__(
        self,
        *,
        transaction_factory: AssistantTransactionFactory,
        registry: AgentRegistry,
        engine_factory: Callable[[ExecutionRecorderPort], AgentExecutionEngine],
        block_projector: Any = None,
        planning_drafts: PlanningDraftService | None = None,
        planning_runs: PlanningRunService | None = None,
        progressive_planning_enabled: bool = False,
        trace_sink: SpanSink | None = None,
        retrieval_runtime: RetrievalRuntime | None = None,
        activation: ActivationContext | None = None,
    ) -> None:
        self._retrieval_runtime, self._activation = retrieval_runtime, activation
        self._block_projector = block_projector
        self._planning_drafts, self._planning_runs = planning_drafts, planning_runs
        self._progressive_enabled = progressive_planning_enabled
        self._trace_sink = trace_sink
        self._transactions = transaction_factory
        self._registry = registry
        self._engine_factory = engine_factory

    async def execute_job(self, *, job: AssistantJob, actor: AuthenticatedActor) -> None:
        with retrieval_job_scope(job):
            await self._execute_scoped_job(job=job, actor=actor)

    async def _execute_scoped_job(self, *, job: AssistantJob, actor: AuthenticatedActor) -> None:
        async with trace_session(
            self._trace_sink if job.organization_id == actor.organization_id else None,
            organization_id=actor.organization_id,
            orchestration_run_id=job.orchestration_run_id,
        ) as span:
            span.capture_inputs({"conversation_id": job.conversation_id, "turn_id": job.turn_id})
            status = await self._execute_job(job=job, actor=actor)
            if status is not None:
                span.set_status(status)

    async def _execute_job(self, *, job: AssistantJob, actor: AuthenticatedActor) -> str | None:
        async with self._transactions(actor) as transaction:
            run = await transaction.repository.begin_orchestration(job=job)
            snapshot = await transaction.repository.get_conversation_snapshot(
                actor=actor, conversation_id=job.conversation_id
            )
            await transaction.commit()
        if run.status in {
            OrchestrationRunStatus.COMPLETED,
            OrchestrationRunStatus.AWAITING_INPUT,
            OrchestrationRunStatus.AWAITING_HUMAN,
        }:
            return
        if snapshot is None:
            raise RuntimeError("ASSISTANT_CONVERSATION_NOT_FOUND")
        turn = next((item for item in snapshot.turns if item.id == job.turn_id), None)
        if turn is None or run.turn_id != turn.id:
            raise RuntimeError("ASSISTANT_EXECUTION_CONTEXT_INVALID")
        excerpts: list[ConversationExcerpt] = []
        active_planning = resolve_ambient_planning_context(snapshot.messages)
        if active_planning is not None and active_planning.workflow_version == "3.0.0":
            try:
                if active_planning.draft_id is not None and self._planning_drafts is not None:
                    latest = await self._planning_drafts.get_snapshot(
                        actor=actor, draft_id=active_planning.draft_id
                    )
                    active_planning = active_planning.model_copy(
                        update={
                            "draft_version": latest.current_version,
                            "draft_fingerprint": latest.fingerprint,
                        }
                    )
                elif self._planning_runs is not None:
                    latest_run = await self._planning_runs.get_workflow_run(
                        actor=actor, run_id=active_planning.workflow_run_id
                    )
                    if latest_run.requested_by_membership_id != actor.membership_id:
                        raise ValueError("planning context owner changed")
                    active_planning = active_planning.model_copy(
                        update={"workflow_status": latest_run.status.value}
                    )
                else:
                    active_planning = None
            except (PlanningRunDomainError, ValueError):
                active_planning = None
        pending_followup = None
        raw_pending = run.checkpoint.get("pending_followup")
        if isinstance(raw_pending, dict):
            try:
                pending_followup = PendingFollowup.model_validate(raw_pending)
            except ValueError:
                pending_followup = None
        active_team = resolve_ambient_team_context(
            snapshot.messages,
            pending_followup=pending_followup,
        )
        for message in snapshot.messages[-12:]:
            text = "\n".join(
                str(block.get("text", ""))
                for block in message.content_blocks
                if block.get("kind") == "text"
            ).strip()
            role = message.role.value
            if text and role == "USER":
                excerpts.append(ConversationExcerpt(role="USER", text=text))
            elif text and role == "ASSISTANT":
                excerpts.append(ConversationExcerpt.from_assistant(text))
            if message.id == turn.user_message_id and role == "USER":
                for block in message.content_blocks:
                    action = (
                        block.get("action")
                        if block.get("kind") == "accepted_card_action"
                        else block
                    )
                    if not isinstance(action, dict):
                        continue
                    trusted_action = cast(dict[str, object], action)
                    action_kind = trusted_action.get("kind")
                    requested_operation: Literal[
                        "RESUME_INPUT", "REVISE", "UPDATE_DRAFT", "PREPARE_ACTION"
                    ]
                    if action_kind in {"PLANNING_DRAFT_UPDATE", "PLANNING_DRAFT_PREPARE"}:
                        from datetime import date

                        if self._planning_drafts is None:
                            raise RuntimeError("PLANNING_CONTEXT_UNAVAILABLE")
                        selected = await self._planning_drafts.get_snapshot(
                            actor=actor, draft_id=UUID(str(trusted_action["draft_id"]))
                        )
                        if (
                            str(selected.workflow_run_id) != str(trusted_action["workflow_run_id"])
                            or selected.current_version != trusted_action["draft_version"]
                        ):
                            raise RuntimeError("RESOURCE_VERSION_MISMATCH")
                        active_planning = ActivePlanningContext(
                            workflow_run_id=selected.workflow_run_id,
                            workflow_status="DRAFT_AVAILABLE",
                            workflow_version="3.0.0",
                            proposal_id=None,
                            draft_id=selected.draft_id,
                            draft_version=selected.current_version,
                            draft_fingerprint=selected.fingerprint,
                            requested_operation="PREPARE_ACTION"
                            if action_kind == "PLANNING_DRAFT_PREPARE"
                            else "UPDATE_DRAFT",
                            anchor_date=date.fromisoformat(str(trusted_action["anchor_date"]))
                            if trusted_action.get("anchor_date")
                            else None,
                        )
                        break
                    if action_kind == "PLANNING_INPUT":
                        requested_operation = "RESUME_INPUT"
                    elif action_kind == "PLANNING_REVISE":
                        requested_operation = "REVISE"
                    else:
                        if action_kind != "TEAM_REVISE" or active_team is None:
                            continue
                        try:
                            recommendation_id = UUID(str(trusted_action["recommendation_id"]))
                            raw_version = trusted_action["recommendation_version"]
                            if not isinstance(raw_version, int):
                                continue
                            recommendation_version = raw_version
                        except (KeyError, TypeError, ValueError):
                            continue
                        if (
                            active_team.recommendation_id != recommendation_id
                            or active_team.recommendation_version != recommendation_version
                        ):
                            continue
                        active_team = active_team.model_copy(
                            update={"requested_operation": "REVISE_TEAM"}
                        )
                        break
                    try:
                        workflow_run_id = UUID(str(trusted_action["workflow_run_id"]))
                        proposal_id = (
                            UUID(str(trusted_action["proposal_id"]))
                            if trusted_action.get("proposal_id") is not None
                            else None
                        )
                    except (KeyError, ValueError):
                        continue
                    expected_version = trusted_action.get("expected_version")
                    if expected_version is not None and not isinstance(expected_version, int):
                        continue
                    proposal_version = expected_version
                    active_planning = ActivePlanningContext(
                        workflow_run_id=workflow_run_id,
                        workflow_status=(
                            "WAITING_FOR_DECISION"
                            if requested_operation == "REVISE"
                            else "NEEDS_INPUT"
                        ),
                        proposal_id=proposal_id,
                        proposal_version=proposal_version,
                        proposal_status=(
                            "READY_FOR_DECISION" if requested_operation == "REVISE" else None
                        ),
                        requested_operation=requested_operation,
                    )
                    break
        recorder = PostgreSQLExecutionRecorder(
            transaction_factory=self._transactions,
            registry=self._registry,
            job=job,
            block_projector=self._block_projector,
            actor=actor,
            activation=self._activation,
            retrieval_replay_validator=self._retrieval_runtime,
        )
        root_run_id = await recorder.ensure_orchestrator_run()
        await recorder.append_public_blocks(
            job.conversation_id,
            job.turn_id,
            (
                ActivityResponseBlock(
                    label_key="assistant.turn.running",
                    status="RUNNING",
                    agent_id=AgentId.ORCHESTRATOR,
                ),
            ),
            f"assistant:{job.turn_id}:running",
        )
        with report_chat_job_scope(job):
            output = await self._engine_factory(recorder).execute(
                orchestration_run_id=job.orchestration_run_id,
                value=OrchestratorInput(
                    orchestration_run_id=job.orchestration_run_id,
                    conversation_id=job.conversation_id,
                    turn_id=job.turn_id,
                    message=turn.objective,
                    locale=turn.locale,
                    actor=ActorReference(
                        membership_id=actor.membership_id,
                        organization_id=actor.organization_id,
                    ),
                    active_context=ActiveConversationContext(
                        progressive_planning_enabled=self._progressive_enabled,
                        recent_messages=tuple(excerpts),
                        active_planning=active_planning,
                        active_team=active_team,
                    ),
                ),
                recorder=recorder,
            )
        await recorder.finish_orchestrator_run(root_run_id, output)
        safe_error = "ORCHESTRATOR_MANUAL_FALLBACK" if output.status.value == "FAILED" else None
        async with self._transactions(actor) as transaction:
            await recorder.check_claim(transaction.repository)
            await transaction.repository.finish_orchestration(
                job=job,
                status=output.status.value,
                stop_reason=output.stop_reason,
                safe_error_code=safe_error,
            )
            await transaction.commit()
        return output.status.value
