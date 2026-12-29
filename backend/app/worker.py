"""Background worker entrypoint for processing jobs and outbox events."""

import asyncio
import contextlib
import logging
import signal
import sys
from collections.abc import AsyncGenerator, Sequence
from datetime import UTC, datetime
from typing import NoReturn, Protocol
from uuid import UUID

from langsmith import tracing_context  # pyright: ignore[reportUnknownVariableType]
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import get_settings
from app.core.smaller_llm import build_smaller_llm_gateway
from app.core.tracing import build_trace_adapter
from app.modules.assistant.adapters.agent_runtime import (
    AgentRecordingModelGateway,
    AssistantAgentRuntime,
    AssistantTurnExecutor,
    build_agent_registry,
    build_execution_engine_factory,
)
from app.modules.assistant.adapters.assignment_tools import (
    AssignmentApplicationService,
    AssistantAssignmentContextResolver,
    AssistantAssignmentToolAdapter,
)
from app.modules.assistant.adapters.automation_tools import AutomationToolAdapter
from app.modules.assistant.adapters.daily_update_tools import (
    DailyUpdateContextResolver,
    DailyUpdateToolAdapter,
)
from app.modules.assistant.adapters.planning_tools import AssistantPlanningToolAdapter
from app.modules.assistant.adapters.report_chat_usage import ReportChatUsageFactory
from app.modules.assistant.adapters.session_cache import EncryptedSessionCache
from app.modules.assistant.adapters.title_gateway import MockTitleGateway
from app.modules.assistant.adapters.transaction import PostgreSQLAssistantTransactionFactory
from app.modules.assistant.adapters.work_tools import RecordingToolExecutor, WorkToolExecutor
from app.modules.assistant.application.execution_service import AssistantExecutionService
from app.modules.assistant.application.job_service import AssistantJobService
from app.modules.assistant.application.projection_service import AssistantProjectionService
from app.modules.assistant.application.title_service import ConversationTitleService
from app.modules.assistant.domain.session import SessionError
from app.modules.automations.adapters.repository import ScheduleTransactions
from app.modules.automations.adapters.scheduler import Scheduler
from app.modules.automations.application.schedule_service import ScheduleService
from app.modules.feedback.adapters.evaluation_policy import EvaluationPolicy
from app.modules.feedback.adapters.evaluation_repository import EvaluationTransactions
from app.modules.feedback.adapters.outbox_consumer import FeedbackOutboxPublisher
from app.modules.feedback.adapters.payload_repository import RetentionTransactions
from app.modules.feedback.application.evaluation_service import EvaluationService
from app.modules.feedback.application.retention_service import RetentionService
from app.modules.identity.adapters.auth_repository import SqlAlchemyAuthTransactionFactory
from app.modules.identity.adapters.current_actor import CurrentActorResolver
from app.modules.identity.application.current_actor_service import CurrentActorService
from app.modules.optimization.adapters.redis_cache import RedisReadCache
from app.modules.optimization.adapters.redis_runtime import RedisRuntime, create_redis_runtime
from app.modules.optimization.application.wakeup import (
    WakeupPort,
    WakeupScope,
    WakeupSubscription,
    subscribe_or_poll,
)
from app.modules.organization.adapters.member_repository import SqlAlchemyMemberTransactionFactory
from app.modules.organization.application.member_service import MemberService
from app.modules.people_capacity.adapters.repository import (
    SqlAlchemyPeopleCapacityTransactionFactory,
)
from app.modules.people_capacity.adapters.workload_cache import build_workload_cache
from app.modules.people_capacity.application.service import PeopleCapacityService
from app.modules.planning_runs.adapters.ai_runtime import (
    PlanningAIRuntime,
    build_model_gateway,
    build_planning_job_handlers,
)
from app.modules.planning_runs.adapters.transaction import PostgreSQLPlanningRunTransactionFactory
from app.modules.planning_runs.application.job_service import JobService
from app.modules.planning_runs.application.outbox_service import (
    OutboxService,
)
from app.modules.planning_runs.application.proposal_service import ProposalService
from app.modules.planning_runs.application.run_service import PlanningRunService
from app.modules.progress.adapters.blocker_repository import SqlAlchemyBlockerTransactions
from app.modules.progress.adapters.daily_update_runtime import (
    build_daily_services,
    image_token_bound,
)
from app.modules.progress.adapters.evidence_repository import SqlAlchemyEvidenceTransactionFactory
from app.modules.progress.adapters.filesystem_storage import FilesystemEvidenceStorage
from app.modules.progress.application.blocker_service import BlockerService
from app.modules.progress.application.evidence_service import EvidenceService
from app.modules.reporting.adapters.generation_repository import GenerationTransactions
from app.modules.reporting.adapters.narrative_runtime import ReportNarrativeRuntime
from app.modules.reporting.adapters.outbox_consumer import ReportingOutboxPublisher
from app.modules.reporting.adapters.summary_repository import (
    SummaryReportingPublisher,
    SummaryReportTransactions,
)
from app.modules.reporting.application.job_service import ReportJobService
from app.modules.reporting.application.summary_report_service import SummaryReportService
from app.modules.risk.adapters.outbox_consumer import RiskOutboxPublisher, RiskWorker
from app.modules.risk.adapters.repository import RiskTransactions
from app.modules.risk.application.risk_service import RiskService
from app.modules.work.adapters.project_repository import SqlAlchemyProjectTransactionFactory
from app.modules.work.adapters.task_repository import SqlAlchemyTaskTransactionFactory
from app.modules.work.application.project_service import ProjectService
from app.modules.work.application.task_service import TaskService
from app.modules.work.planning.adapters.manual_repository import (
    SqlAlchemyManualPlanningTransactionFactory,
)
from app.modules.work.planning.application.manual_service import ManualPlanningService
from app.modules.work.planning.assignment.adapters.recommendation_repository import (
    SqlAlchemyRecommendationTransactionFactory,
)
from app.modules.work.planning.assignment.adapters.repository import (
    SqlAlchemyExplicitAssignmentTransactionFactory,
    SqlAlchemyTeamRequirementTransactionFactory,
)
from app.modules.work.planning.assignment.application.assignment_service import (
    ExplicitTaskAssignmentService,
)
from app.modules.work.planning.assignment.application.recommendation_service import (
    TeamRecommendationService,
)
from app.modules.work.planning.assignment.application.requirement_service import (
    TeamRequirementService,
)
from work_management_ai.agents.risk.assessment import RiskAssessmentAgent
from work_management_ai.observability.langsmith_adapter import LangSmithTraceAdapter
from work_management_ai.runtime.activation import ActivationContext, capability_enabled
from work_management_ai.runtime.agent_registry import AgentRegistry
from work_management_ai.runtime.tool_registry import ToolRegistry

logger = logging.getLogger(__name__)


class _OutboxRunner(Protocol):
    async def dispatch_once(self, worker_id: str, organization_id: UUID) -> bool: ...


class _AssistantRunner(Protocol):
    async def run_once(self, *, worker_id: str, organization_id: UUID) -> bool: ...


class _PlanningRunner(Protocol):
    async def run_once(self, worker_id: str, organization_id: UUID) -> bool: ...


class _ProjectionRunner(Protocol):
    async def project_once(self, *, organization_id: UUID, limit: int = 50) -> int: ...


async def process_tenant_once(
    *,
    worker_id: str,
    organization_id: UUID,
    outbox_service: _OutboxRunner,
    assistant_job_service: _AssistantRunner,
    planning_job_service: _PlanningRunner,
    projection_service: _ProjectionRunner | None = None,
    title_job_service: _AssistantRunner | None = None,
    continuation_job_service: _AssistantRunner | None = None,
    risk_job_service: _AssistantRunner | None = None,
    summary_job_service: _AssistantRunner | None = None,
    reporting_job_service: _AssistantRunner | None = None,
    evaluation_job_service: _AssistantRunner | None = None,
    retention_service: RetentionService | None = None,
) -> bool:
    """Process bounded Task-8 work in fair fixed order."""
    if retention_service is not None:
        try:
            await retention_service.purge_once(
                organization_id=organization_id, now=datetime.now(UTC)
            )
        except Exception:
            logger.exception("Retention cleanup failed for organization %s", organization_id)
    # Separate job filter and task: naming cannot hold up the current answer.
    title_task = (
        asyncio.create_task(
            title_job_service.run_once(
                worker_id=worker_id,
                organization_id=organization_id,
            )
        )
        if title_job_service is not None
        else None
    )
    processed = False
    try:
        processed = await outbox_service.dispatch_once(worker_id, organization_id) or processed
    except Exception:
        logger.exception("Error processing outbox for organization %s", organization_id)
    try:
        processed = (
            await assistant_job_service.run_once(
                worker_id=worker_id, organization_id=organization_id
            )
            or processed
        )
    except Exception:
        logger.exception("Error processing Assistant jobs for organization %s", organization_id)
    try:
        processed = await planning_job_service.run_once(worker_id, organization_id) or processed
    except Exception:
        logger.exception("Error processing Planning jobs for organization %s", organization_id)
    if projection_service is not None:
        try:
            processed = (
                bool(
                    await projection_service.project_once(
                        organization_id=organization_id,
                        limit=50,
                    )
                )
                or processed
            )
        except Exception:
            logger.exception(
                "Error projecting linked Planning workflows for organization %s",
                organization_id,
            )
    if continuation_job_service is not None:
        try:
            processed = (
                await continuation_job_service.run_once(
                    worker_id=worker_id, organization_id=organization_id
                )
                or processed
            )
        except Exception:
            logger.exception("Error continuing Assistant work for organization %s", organization_id)
    if risk_job_service is not None:
        try:
            processed = (
                await risk_job_service.run_once(
                    worker_id=worker_id, organization_id=organization_id
                )
                or processed
            )
        except Exception:
            logger.exception("Error processing risk jobs for organization %s", organization_id)
    if summary_job_service is not None:
        try:
            processed = (
                await summary_job_service.run_once(
                    worker_id=worker_id, organization_id=organization_id
                )
                or processed
            )
        except Exception:
            logger.exception(
                "Error processing daily summaries for organization %s", organization_id
            )
    if reporting_job_service is not None:
        try:
            processed = (
                await reporting_job_service.run_once(
                    worker_id=worker_id, organization_id=organization_id
                )
                or processed
            )
        except Exception:
            logger.exception("Error processing report jobs for organization %s", organization_id)
    if evaluation_job_service is not None:
        try:
            processed = (
                await evaluation_job_service.run_once(
                    worker_id=worker_id, organization_id=organization_id
                )
                or processed
            )
        except Exception:
            logger.exception(
                "Error processing evaluation jobs for organization %s", organization_id
            )
    if title_task is not None:
        try:
            processed = await title_task or processed
        except Exception:
            logger.exception("Error processing naming jobs for organization %s", organization_id)
    return processed


class WorkerWakeups:
    """Bounded coalesced wake-up; a signal only schedules another allowed SQL scan."""

    def __init__(self, subscriptions: Sequence[WakeupSubscription]):
        self._subscriptions = subscriptions

    async def wait(self, *, timeout_seconds: float) -> None:
        if not self._subscriptions:
            await asyncio.sleep(timeout_seconds)
            return
        clock = asyncio.get_running_loop().time
        deadline = clock() + timeout_seconds
        tasks = {
            asyncio.create_task(
                sub.wait(timeout_seconds=timeout_seconds), name="worker-wakeup-wait"
            )
            for sub in self._subscriptions
        }
        try:
            done, _ = await asyncio.wait(
                tasks, timeout=timeout_seconds, return_when=asyncio.FIRST_COMPLETED
            )
            if not any(not task.cancelled() and task.exception() is None for task in done):
                await asyncio.sleep(max(0, deadline - clock()))
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)


@contextlib.asynccontextmanager
async def worker_wakeups(
    port: WakeupPort | None, organization_ids: Sequence[UUID]
) -> AsyncGenerator[WorkerWakeups]:
    async with contextlib.AsyncExitStack() as subscriptions:
        waits: list[WakeupSubscription] = []
        if port is not None:
            # Remaining allowed tenants still participate in the regular SQL scan.
            for org in tuple(dict.fromkeys(organization_ids))[:1000]:
                waits.append(
                    await subscriptions.enter_async_context(
                        subscribe_or_poll(port, WakeupScope(org, "job.ready", org))
                    )
                )
        yield WorkerWakeups(waits)


def build_worker_registry(
    activation: ActivationContext, *, work_skill_candidate: bool = False
) -> tuple[AgentRegistry, ToolRegistry]:
    from app.modules.assistant.adapters.tool_loop_runtime import register_candidate_specialists

    try:
        registry, tools = build_agent_registry(
            activation=activation, work_skill_candidate=work_skill_candidate
        )
    except SessionError as exc:
        if not work_skill_candidate or str(exc) != "DRIVER_PIN_MISMATCH":
            raise
        logger.warning("Work Skill release unavailable. Retaining existing Specialist versions.")
        work_skill_candidate = False
        registry, tools = build_agent_registry(activation=activation)
    register_candidate_specialists(
        registry,
        retrieval_enabled=capability_enabled("retrieval.search_web", activation),
        work_skill_candidate=work_skill_candidate,
    )
    return registry, tools


async def _run_worker() -> None:
    async with contextlib.AsyncExitStack() as resources:
        trace_adapter = build_trace_adapter(get_settings())
        if trace_adapter is not None:
            resources.push_async_callback(trace_adapter.close)
        redis_runtime = create_redis_runtime(get_settings())
        resources.push_async_callback(redis_runtime.aclose)
        with tracing_context(enabled=False):
            await _run_worker_with_tracing(trace_adapter, redis_runtime, resources)


async def _run_worker_with_tracing(
    trace_adapter: LangSmithTraceAdapter | None,
    redis_runtime: RedisRuntime,
    resources: contextlib.AsyncExitStack,
) -> None:
    settings = get_settings()
    worker_id = settings.worker_id
    organization_ids = settings.worker_organization_ids

    if not organization_ids:
        logger.warning(
            "No worker_organization_ids configured. "
            "Worker is idle and will not process any tenants. "
            "Set APP_WORKER_ORGANIZATION_IDS in your environment."
        )

    # Initialize database
    engine = create_async_engine(
        settings.database_url,
        echo=settings.debug,
        pool_size=10,
        max_overflow=20,
    )
    resources.push_async_callback(engine.dispose)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    retention_service = RetentionService(RetentionTransactions(session_factory))
    planning_transaction_factory = PostgreSQLPlanningRunTransactionFactory(
        session_factory,
        reporting_timezone=settings.reporting_timezone,
        wakeup=redis_runtime.wakeup,
    )
    assistant_transaction_factory = PostgreSQLAssistantTransactionFactory(
        session_factory, wakeup=redis_runtime.wakeup
    )
    current_actor = CurrentActorService(SqlAlchemyAuthTransactionFactory(session_factory))
    actor_resolver = CurrentActorResolver(current_actor)

    scopes = set(organization_ids)

    from app.modules.assistant.adapters.retrieval_planning import PlanningRetrievalContext
    from app.modules.planning_runs.adapters.project_context import PlanningProjectContextReader
    from app.modules.retrieval.adapters.composition import build_retrieval_budgets

    planning_retrieval = PlanningRetrievalContext(
        sessions=session_factory, budgets=build_retrieval_budgets(settings, session_factory)
    )
    # Initialize services
    risk_job_service = RiskWorker(
        session_factory,
        RiskService(
            RiskTransactions(session_factory, settings.reporting_timezone),
            RiskAssessmentAgent(build_model_gateway(settings)),
        ),
        actor_resolver,
    )
    outbox_service = OutboxService(
        transaction_factory=planning_transaction_factory,
        publisher=FeedbackOutboxPublisher(
            ReportingOutboxPublisher(
                RiskOutboxPublisher(risk_job_service),
                SummaryReportingPublisher(
                    SummaryReportService(
                        SummaryReportTransactions(session_factory, settings.reporting_timezone)
                    ),
                    actor_resolver,
                ),
            )
        ),
        organization_scopes=scopes,
        lease_seconds=settings.worker_lease_seconds,
    )
    evaluation_job_service = EvaluationService(
        EvaluationTransactions(session_factory, settings.reporting_timezone),
        policy=EvaluationPolicy(settings),
    )
    reporting_job_service = ReportJobService(
        GenerationTransactions(session_factory, settings.reporting_timezone),
        ReportNarrativeRuntime(
            sessions=session_factory,
            actors=actor_resolver,
            gateway=build_model_gateway(settings),
            timezone=settings.reporting_timezone,
        ),
    )
    from app.modules.retrieval.adapters.composition import build_retrieval_runtime
    from app.modules.retrieval.adapters.transaction import RetrievalActivationPolicy

    retrieval_activation = RetrievalActivationPolicy(lambda: settings).context()
    registry, tool_registry = build_worker_registry(
        retrieval_activation, work_skill_candidate=settings.environment == "test"
    )
    retrieval_runtime = build_retrieval_runtime(
        redis_runtime=redis_runtime,
        settings=settings,
        sessions=session_factory,
        actors=actor_resolver,
        tools=tool_registry,
        transactions=assistant_transaction_factory,
    )
    # Existing Assistant drivers admit their current contract. The job handler
    # reads the persisted workflow pin for jobs admitted through the Planning API.
    planning_runtime = PlanningAIRuntime(progressive_enabled=settings.progressive_planning_enabled)
    from app.modules.planning_runs.adapters.draft_repository import build_draft_transaction_factory
    from app.modules.planning_runs.application.draft_service import PlanningDraftService

    planning_drafts = PlanningDraftService(
        transaction_factory=build_draft_transaction_factory(
            planning_transaction_factory,
            runtime=planning_runtime,
            timezone=settings.reporting_timezone,
        )
    )
    planning_run_service = PlanningRunService(
        transaction_factory=planning_transaction_factory,
        runtime=planning_runtime,
    )
    proposal_service = ProposalService(
        transaction_factory=planning_transaction_factory,
        runtime=planning_runtime,
    )
    task_service = TaskService(SqlAlchemyTaskTransactionFactory(session_factory))
    member_service = MemberService(SqlAlchemyMemberTransactionFactory(session_factory))
    manual_planning_service = ManualPlanningService(
        SqlAlchemyManualPlanningTransactionFactory(session_factory)
    )
    project_service = ProjectService(SqlAlchemyProjectTransactionFactory(session_factory))
    people_capacity_service = PeopleCapacityService(
        SqlAlchemyPeopleCapacityTransactionFactory(session_factory),
        workload_cache=build_workload_cache(settings, session_factory, redis_runtime),
    )
    requirement_service = TeamRequirementService(
        SqlAlchemyTeamRequirementTransactionFactory(session_factory)
    )
    recommendation_service = TeamRecommendationService(
        SqlAlchemyRecommendationTransactionFactory(session_factory)
    )
    planning_project_context = PlanningProjectContextReader(
        project_service, manual_planning_service, recommendation_service, people_capacity_service
    )
    planning_job_service = JobService(
        transaction_factory=planning_transaction_factory,
        handlers=build_planning_job_handlers(
            settings,
            planning_transaction_factory,
            actor_resolver,
            trace_adapter=trace_adapter,
            retrieval_context=planning_retrieval,
            candidate_sessions=session_factory,
            project_context=planning_project_context,
        ),
        organization_scopes=scopes,
        lease_seconds=settings.worker_lease_seconds,
    )
    explicit_assignment_service = ExplicitTaskAssignmentService(
        SqlAlchemyExplicitAssignmentTransactionFactory(session_factory)
    )
    work_tool_backend = WorkToolExecutor(
        evidence_transactions=assistant_transaction_factory,
        blocker_service=BlockerService(SqlAlchemyBlockerTransactions(session_factory)),
        actor_resolver=actor_resolver,
        tool_registry=tool_registry,
        task_service=task_service,
        project_service=project_service,
        planning_service=manual_planning_service,
        project_progress=proposal_service,
    )
    work_tool_executor = RecordingToolExecutor(
        transaction_factory=assistant_transaction_factory,
        tool_registry=tool_registry,
        backend=work_tool_backend,
    )
    planning_tool_executor = RecordingToolExecutor(
        transaction_factory=assistant_transaction_factory,
        tool_registry=tool_registry,
        backend=AssistantPlanningToolAdapter(
            actor_resolver=actor_resolver,
            assistant_transaction_factory=assistant_transaction_factory,
            planning_run_service=planning_run_service,
            proposal_service=proposal_service,
            planning_drafts=planning_drafts,
            retrieval_context=planning_retrieval,
        ),
    )
    assignment_application = AssignmentApplicationService(
        actor_resolver=actor_resolver,
        requirements=requirement_service,
        recommendations=recommendation_service,
        assignments=explicit_assignment_service,
        people_capacity=people_capacity_service,
        planning=manual_planning_service,
        members=member_service,
    )
    assignment_tool_executor = RecordingToolExecutor(
        transaction_factory=assistant_transaction_factory,
        tool_registry=tool_registry,
        backend=AssistantAssignmentToolAdapter(application=assignment_application),
    )
    automation_tools = RecordingToolExecutor(
        transaction_factory=assistant_transaction_factory,
        tool_registry=tool_registry,
        backend=AutomationToolAdapter(
            actors=actor_resolver, schedules=ScheduleService(ScheduleTransactions(session_factory))
        ),
    )
    summary_scheduler = Scheduler(session_factory, actor_resolver)
    model_gateway = build_model_gateway(settings)
    daily_updates, daily_assessments, daily_usage = build_daily_services(
        sessions=session_factory,
        settings=settings,
        gateway=AgentRecordingModelGateway(
            gateway=model_gateway, transaction_factory=assistant_transaction_factory
        ),
        evidence=EvidenceService(
            SqlAlchemyEvidenceTransactionFactory(session_factory),
            FilesystemEvidenceStorage(settings.evidence_storage_root),
        ),
    )
    daily_tools = RecordingToolExecutor(
        transaction_factory=assistant_transaction_factory,
        tool_registry=tool_registry,
        backend=DailyUpdateToolAdapter(
            actors=actor_resolver, updates=daily_updates, assessments=daily_assessments
        ),
    )
    from app.modules.assistant.adapters.risk_tools import RiskBlockProjector, RiskToolAdapter
    from app.modules.planning_runs.adapters.review_signals import PlanningRiskReviewSignals
    from app.modules.risk.application.read_service import RiskReadService
    from work_management_ai.workflows.planning.planning_review_signals import REVIEW_SIGNAL_RESOURCE

    risk_review_signals = (
        PlanningRiskReviewSignals(planning_transaction_factory, settings.reporting_timezone)
        if settings.planning_risk_review_signals_enabled
        else None
    )
    risk_backend = RiskToolAdapter(
        actors=actor_resolver,
        tasks=task_service,
        reads=RiskReadService(RiskTransactions(session_factory, settings.reporting_timezone)),
        review_signals=risk_review_signals,
    )
    from work_management_ai.runtime.contracts import ActorReference, ToolExecutorPort

    async def verify_work_risks(
        reference: ActorReference, expected: dict[UUID, tuple[int, str]]
    ) -> ToolExecutorPort:
        return RecordingToolExecutor(
            transaction_factory=assistant_transaction_factory,
            tool_registry=tool_registry,
            backend=await risk_backend.verify_many(reference, expected),
        )

    risk_tools = RecordingToolExecutor(
        transaction_factory=assistant_transaction_factory,
        tool_registry=tool_registry,
        backend=risk_backend,
    )
    from app.modules.assistant.adapters.report_projection import ReportStatusContexts
    from app.modules.assistant.adapters.reporting_tools import (
        ChatReportingToolAdapter,
        ReportBlockProjector,
    )
    from app.modules.reporting.adapters.transaction import ReportTransactions
    from app.modules.reporting.application.chat_service import ReportChatService
    from app.modules.reporting.application.report_service import ReportService

    chat_reports = ReportService(ReportTransactions(session_factory, settings.reporting_timezone))
    status_contexts = ReportStatusContexts(session_factory, settings.reporting_timezone)
    chat_tools = RecordingToolExecutor(
        transaction_factory=assistant_transaction_factory,
        tool_registry=tool_registry,
        backend=ChatReportingToolAdapter(
            actors=actor_resolver,
            service=ReportChatService(reports=chat_reports, projects=project_service),
            contexts=status_contexts,
        ),
    )
    report_projector = ReportBlockProjector(
        reports=chat_reports,
        contexts=status_contexts,
        previous=RiskBlockProjector(
            RiskReadService(RiskTransactions(session_factory, settings.reporting_timezone)),
            risk_review_signals,
        ),
    )
    from app.modules.assistant.adapters.planning_projection import PlanningBlockProjector

    planning_projector = PlanningBlockProjector(
        drafts=planning_drafts, transactions=planning_transaction_factory, previous=report_projector
    )
    from app.modules.assistant.adapters.retrieval_projection import RetrievalBlockProjector

    retrieval_projector = RetrievalBlockProjector(retrieval_runtime.budgets, planning_projector)
    assignment_contexts = AssistantAssignmentContextResolver(
        tasks=task_service,
        members=member_service,
        projects=project_service,
        command_gateway=model_gateway,
    )
    daily_update_contexts = DailyUpdateContextResolver(tasks=task_service, updates=daily_updates)
    turn_executor = AssistantTurnExecutor(
        trace_sink=trace_adapter,
        transaction_factory=assistant_transaction_factory,
        registry=registry,
        engine_factory=build_execution_engine_factory(
            model_gateway=model_gateway,
            registry=registry,
            actor_resolver=actor_resolver,
            work_tool_executor=work_tool_executor,
            transaction_factory=assistant_transaction_factory,
            planning_tool_executor=planning_tool_executor,
            assignment_tool_executor=assignment_tool_executor,
            daily_update_tool_executor=daily_tools,
            risk_tool_executor=risk_tools,
            reporting_tool_executor=chat_tools,
            reporting_usage_factory=ReportChatUsageFactory(session_factory),
            retrieval_tools=retrieval_runtime,
            retrieval_usage=retrieval_runtime.usage,
            public_query_validator=retrieval_runtime,
            project_context_resolver=assignment_contexts,
            daily_update_context_resolver=daily_update_contexts,
            activation=retrieval_activation,
            automation_tool_executor=automation_tools,
            daily_usage_store=daily_usage,
            daily_image_token_bound=image_token_bound(settings),
        ),
        block_projector=retrieval_projector,
        retrieval_runtime=retrieval_runtime,
        activation=retrieval_activation,
        planning_drafts=planning_drafts,
        planning_runs=planning_run_service,
        progressive_planning_enabled=settings.progressive_planning_enabled,
    )
    from app.modules.assistant.adapters.adaptive_planning_goals import PlanningReferences
    from app.modules.assistant.adapters.candidate_specialists import CandidateSpecialists
    from app.modules.assistant.adapters.planning_card_actions import PlanningCardActionHandler
    from app.modules.assistant.adapters.skill_policy import PostgreSQLSkillPolicy
    from app.modules.assistant.adapters.tool_loop_runtime import (
        DriverAdmission,
        ToolLoopTurnExecutor,
        build_candidate_artifacts,
        build_native_gateway,
    )
    from app.modules.identity.domain.auth import AuthenticatedActor
    from app.modules.progress.domain.blockers import BlockerError
    from work_management_ai.runtime.contracts import ContextReference

    candidate = build_candidate_artifacts()
    native_gateway = build_native_gateway(settings)
    from app.modules.progress.domain.daily_updates import DailyUpdateError

    planning_references = PlanningReferences(
        transactions=assistant_transaction_factory,
        runs=planning_run_service,
        drafts=planning_drafts,
        proposals=proposal_service,
    )
    adaptive_planning_runs = PlanningRunService(
        transaction_factory=planning_transaction_factory,
        runtime=PlanningAIRuntime(adaptive_enabled=True),
    )
    goal_backends = CandidateSpecialists(
        sessions=session_factory,
        registry=registry,
        tools=candidate.tools,
        actors=actor_resolver,
        gateway=model_gateway,
        native_gateway=native_gateway,
        work=work_tool_executor,
        planning=planning_tool_executor,
        assignment=assignment_tool_executor,
        assignment_contexts=assignment_contexts,
        daily_update=daily_tools,
        daily_update_contexts=daily_update_contexts,
        risk=risk_backend,
        recorded_risk=risk_tools,
        risk_checks=verify_work_risks,
        reporting=chat_tools,
        automation=automation_tools,
        retrieval=retrieval_runtime,
        activation=retrieval_activation,
        timezone=settings.reporting_timezone,
        planning_references=planning_references,
        adaptive_planning_runs=adaptive_planning_runs,
        planning_project_context=planning_project_context,
    )

    async def verify_candidate_ref(actor: AuthenticatedActor, ref: ContextReference) -> bool:
        if ref.resource_type == REVIEW_SIGNAL_RESOURCE:
            return risk_review_signals is not None and await risk_review_signals.verify_reference(
                actor, ref
            )
        if ref.resource_type == "WORKLOAD":
            return await assignment_application.verify_workload_reference(
                actor, ref, project_service
            )
        if ref.resource_type == "RISK_CONTEXT" and ref.fingerprint is not None:
            try:
                current = await risk_backend.reads.read(actor, ref.resource_id, ref.fingerprint)
            except BlockerError:
                return False
            return current.task_version == ref.version
        if ref.resource_type == "DAILY_UPDATE_DRAFT":
            try:
                draft = await daily_updates.get_draft(actor, ref.resource_id)
            except DailyUpdateError:
                return False
            return draft.version == ref.version and draft.confirmed_update_id is None
        if ref.resource_type == "MEMBERSHIP" and actor.role.value in {"MANAGER", "ADMIN"}:
            return (
                await actor_resolver.resolve(
                    organization_id=actor.organization_id,
                    membership_id=ref.resource_id,
                )
                is not None
            )
        return await work_tool_backend.verify_reference(actor, ref)

    candidate_executor = ToolLoopTurnExecutor(
        sessions=session_factory,
        transactions=assistant_transaction_factory,
        actors=current_actor,
        admission=DriverAdmission(settings, candidate),
        skill_policy=PostgreSQLSkillPolicy(assistant_transaction_factory),
        artifacts=candidate,
        gateway=native_gateway,
        legacy=AssistantAgentRuntime(turn_executor),
        specialist_registry=registry,
        backend_factory=goal_backends.build,
        activation=retrieval_activation,
        lease_seconds=settings.worker_lease_seconds,
        reference_check=verify_candidate_ref,
        task_reference_check=work_tool_backend.verify_task_references,
        block_projector=retrieval_projector,
        session_cache=EncryptedSessionCache(
            RedisReadCache(redis_runtime.client, redis_runtime.namespace),
            redis_runtime.namespace,
            settings.session_cache_key.get_secret_value(),
        )
        if settings.session_cache_key is not None and redis_runtime.client is not None
        else None,
        answer_preview=redis_runtime.answer_preview,
        planning_cards=PlanningCardActionHandler(
            transactions=assistant_transaction_factory,
            runs=planning_run_service,
            drafts=planning_drafts,
            proposals=proposal_service,
        ),
        planning_references=planning_references,
        retrieval_runtime=retrieval_runtime,
    )
    assistant_execution_service = AssistantExecutionService(
        actor_resolver=actor_resolver,
        runtime=candidate_executor,
    )
    assistant_job_service = AssistantJobService(
        transaction_factory=assistant_transaction_factory,
        handler=assistant_execution_service.execute,
        organization_scopes=scopes,
        lease_seconds=settings.worker_lease_seconds,
    )
    continuation_job_service = AssistantJobService(
        transaction_factory=assistant_transaction_factory,
        handler=assistant_execution_service.execute,
        organization_scopes=scopes,
        lease_seconds=settings.worker_lease_seconds,
        job_type="assistant.turn.resume",
    )
    smaller_llm_gateway = build_smaller_llm_gateway(settings)
    title_execution_service = AssistantExecutionService(
        actor_resolver=actor_resolver,
        runtime=ConversationTitleService(
            transaction_factory=assistant_transaction_factory,
            gateway=MockTitleGateway() if settings.ai_provider == "mock" else smaller_llm_gateway,
            timeout_seconds=settings.ai_title_timeout_seconds,
        ),
    )
    title_job_service = AssistantJobService(
        transaction_factory=assistant_transaction_factory,
        handler=title_execution_service.execute,
        organization_scopes=scopes,
        lease_seconds=settings.worker_lease_seconds,
        job_type="assistant.conversation.title",
    )
    projection_service = AssistantProjectionService(
        transaction_factory=assistant_transaction_factory
    )

    logger.info("Worker %s started", worker_id)

    poll_interval = settings.worker_poll_interval_seconds
    running = True

    def _handle_shutdown() -> None:
        logger.info("Worker shutting down...")
        nonlocal running
        running = False

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, _handle_shutdown)

    wakeups = await resources.enter_async_context(
        worker_wakeups(redis_runtime.wakeup, organization_ids)
    )
    while running:
        if not organization_ids:
            await wakeups.wait(timeout_seconds=poll_interval)
            continue

        processed_any = False

        for org_id in organization_ids:
            if not running:
                break

            processed_any = (
                await process_tenant_once(
                    worker_id=worker_id,
                    organization_id=org_id,
                    outbox_service=outbox_service,
                    assistant_job_service=assistant_job_service,
                    planning_job_service=planning_job_service,
                    projection_service=projection_service,
                    title_job_service=title_job_service,
                    continuation_job_service=continuation_job_service,
                    risk_job_service=risk_job_service,
                    summary_job_service=summary_scheduler,
                    reporting_job_service=reporting_job_service,
                    evaluation_job_service=evaluation_job_service,
                    retention_service=retention_service,
                )
                or processed_any
            )

        if not processed_any and running:
            await wakeups.wait(timeout_seconds=poll_interval)

    logger.info("Worker %s stopped", worker_id)


def main() -> NoReturn:
    """Synchronous entrypoint for the worker script."""

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(_run_worker())

    sys.exit(0)


if __name__ == "__main__":
    main()
