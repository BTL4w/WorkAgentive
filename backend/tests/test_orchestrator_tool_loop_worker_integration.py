"""Candidate admission and durable worker execution against PostgreSQL."""

import os
from collections.abc import Awaitable, Callable
from typing import Literal
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.config import Settings
from app.core.database import create_database_engine, create_session_factory
from app.modules.assistant.adapters.agent_runtime import (
    CurrentAgentActorResolver,
    build_agent_registry,
)
from app.modules.assistant.adapters.candidate_access import CandidateAccess
from app.modules.assistant.adapters.child_job_receipts import PostgreSQLChildJobReceipts
from app.modules.assistant.adapters.delegation_tools import (
    BackendDelegationTool,
    PostgreSQLGoalSpecialistRunner,
    PostgreSQLWorkflowWaitVerifier,
)
from app.modules.assistant.adapters.execution_recorder import PostgreSQLExecutionRecorder
from app.modules.assistant.adapters.planning_tools import AssistantPlanningToolAdapter
from app.modules.assistant.adapters.transaction import PostgreSQLAssistantTransactionFactory
from app.modules.assistant.application.execution_service import AssistantExecutionService
from app.modules.assistant.application.job_service import AssistantJobService
from app.modules.assistant.application.projection_service import AssistantProjectionService
from app.modules.assistant.application.service import AssistantService
from app.modules.assistant.domain.models import AssistantJob
from app.modules.identity.adapters.auth_repository import SqlAlchemyAuthTransactionFactory
from app.modules.identity.application.current_actor_service import CurrentActorService
from app.modules.identity.domain.auth import AuthenticatedActor
from app.modules.organization.domain.roles import MembershipRole
from app.modules.planning_runs.adapters.ai_runtime import (
    PlanningAIRuntime,
    build_planning_job_handlers,
)
from app.modules.planning_runs.adapters.transaction import PostgreSQLPlanningRunTransactionFactory
from app.modules.planning_runs.application.job_service import JobService
from app.modules.planning_runs.application.proposal_service import ProposalService
from app.modules.planning_runs.application.run_service import PlanningRunService
from tests.test_orchestrator_session_log_integration import seed_members
from work_management_ai.agents.planning.harness import PlanningAgentHarness
from work_management_ai.model_gateway.contracts import ModelUsage
from work_management_ai.model_gateway.mock import MockModelGateway
from work_management_ai.runtime.context_exploration import ExplorationProjector
from work_management_ai.runtime.contracts import AgentId, JsonValue
from work_management_ai.runtime.delegation import DelegationAdapterV2
from work_management_ai.runtime.run_budget import BudgetedSpecialistTools, BudgetedToolLoopGateway
from work_management_ai.runtime.tool_loop_contracts import RunScope

pytestmark = [
    pytest.mark.integration,
    pytest.mark.asyncio,
    pytest.mark.skipif(os.getenv("RUN_POSTGRES_INTEGRATION") != "1", reason="requires PostgreSQL"),
]


class PlanningSnapshot:
    async def get_proposal_version(
        self, *, actor: AuthenticatedActor, proposal_id: UUID
    ) -> int | None:
        return None


async def test_candidate_worker_loads_all_completed_turns_for_the_same_conversation() -> None:
    from app.modules.assistant.adapters.tool_loop_runtime import (
        DriverAdmission,
        ToolLoopTurnExecutor,
        build_candidate_artifacts,
    )

    organization_id, membership_id = uuid4(), uuid4()
    settings = Settings(
        environment="test",
        ai_provider="mock",
        orchestrator_driver="tool_loop",
        orchestrator_tool_loop_organizations=(organization_id,),
    )
    engine = create_database_engine(settings)
    try:
        async with engine.begin() as connection:
            await seed_members(connection, ((organization_id, membership_id),))
            user_id = await connection.scalar(
                text("SELECT user_id FROM memberships WHERE id=:id"), {"id": membership_id}
            )
        assert isinstance(user_id, UUID)
        actor = AuthenticatedActor(
            user_id=user_id,
            email="actor@example.test",
            display_name="Minh",
            membership_id=membership_id,
            organization_id=organization_id,
            organization_name="Pilot",
            role=MembershipRole.MANAGER,
        )
        sessions = create_session_factory(engine)
        transactions = PostgreSQLAssistantTransactionFactory(sessions)
        actors = CurrentActorService(SqlAlchemyAuthTransactionFactory(sessions))
        artifacts = build_candidate_artifacts()
        admission = DriverAdmission(settings, artifacts)
        service = AssistantService(
            transaction_factory=transactions,
            planning_snapshot=PlanningSnapshot(),
            orchestrator_version="1.0.0",
            orchestrator_fingerprint="legacy",
            driver_admission=admission,
        )
        conversations: list[UUID] = []
        for title in ("Capabilities", "Separate conversation"):
            conversation = await service.create_conversation(
                actor=actor, locale="en", title=title, request_id=title, idempotency_key=title
            )
            conversations.append(conversation.conversation.id)

        async def run_turn(
            conversation_id: UUID,
            question: str,
            answer: str,
            usage: ModelUsage | None = None,
        ) -> list[tuple[str | None, JsonValue]]:
            submitted = await service.post_message(
                actor=actor,
                conversation_id=conversation_id,
                message=question,
                locale="en",
                card_action=None,
                if_match_version=None,
                request_id=question,
                idempotency_key=question,
            )
            key = f"orchestrator.tool_loop:{submitted.run.id}"
            final: dict[str, JsonValue] = {
                "outcome": "ANSWER",
                "summary": "Short summary.",
                "blocks": [{"kind": "text", "text": answer, "citations": []}],
                "artifact_state": "NONE",
                "stop_reason": "ANSWERED",
            }
            gateway = MockModelGateway(
                fixtures={key: {"final": final}},
                usage_fixtures={key: usage} if usage is not None else {},
            )
            executor = ToolLoopTurnExecutor(
                sessions=sessions,
                transactions=transactions,
                actors=actors,
                admission=admission,
                artifacts=artifacts,
                gateway=gateway,
            )
            execution = AssistantExecutionService(actor_resolver=actors, runtime=executor)
            worker = AssistantJobService(
                transaction_factory=transactions,
                handler=execution.execute,
                organization_scopes={organization_id},
            )
            assert await worker.run_once(worker_id="history-test", organization_id=organization_id)
            snapshot = await service.get_conversation(actor=actor, conversation_id=conversation_id)
            assert snapshot.turns[-1].status.value == "COMPLETED"
            (request,) = gateway.step_requests
            return [(item.role, item.content) for item in request.items if item.role != "system"]

        conversation, separate = conversations
        long_answer = "Chi tiết kế hoạch. " * 400 + "Kết thúc."
        assert await run_turn(
            conversation, "Hello", long_answer, ModelUsage(input_tokens=10, output_tokens=7)
        ) == [("user", "Hello")]
        await run_turn(
            conversation,
            "What can Planning do?",
            "1. Create plans\n2. Revise plans.",
            ModelUsage(input_tokens=120, output_tokens=23),
        )
        assert await run_turn(separate, "A private topic", "A separate answer") == [
            ("user", "A private topic")
        ]
        await run_turn(conversation, "How does revision work?", "Start with the current draft.")
        assert await run_turn(
            conversation, "Give me an example.", "Update the launch timeline."
        ) == [
            ("user", "Hello"),
            ("assistant", long_answer),
            ("user", "What can Planning do?"),
            ("assistant", "1. Create plans\n2. Revise plans."),
            ("user", "How does revision work?"),
            ("assistant", "Start with the current draft."),
            ("user", "Give me an example."),
        ]
        snapshot = await service.get_conversation(
            actor=actor, conversation_id=conversation, include_context_usage=True
        )
        assert snapshot.context_usage is not None
        assert snapshot.context_usage.model_ref == "mock:mock"
        assert (snapshot.context_usage.input_tokens, snapshot.context_usage.output_tokens) == (
            120,
            23,
        )
        other = await service.get_conversation(
            actor=actor, conversation_id=separate, include_context_usage=True
        )
        assert other.context_usage is None
    finally:
        await engine.dispose()


@pytest.mark.parametrize("planning", [False, True])
async def test_candidate_worker_executes_the_saved_pin_after_rollback(planning: bool) -> None:
    await run_candidate_turn(planning=planning)


async def run_candidate_turn(
    *,
    planning: bool,
    interrupt: Callable[
        [AsyncEngine, AssistantJob, AssistantJobService, list[Exception]], Awaitable[None]
    ]
    | None = None,
    interrupt_resume: Callable[[AsyncEngine, UUID, UUID, AssistantJobService], Awaitable[None]]
    | None = None,
    lost_model_response: bool = False,
) -> None:
    from app.modules.assistant.adapters.tool_loop_runtime import (
        CandidateBackends,
        DriverAdmission,
        ToolLoopTurnExecutor,
        build_candidate_artifacts,
        register_candidate_specialists,
    )

    organization_id, membership_id = uuid4(), uuid4()
    settings = Settings(
        environment="test",
        ai_provider="mock",
        ai_model="native-test",
        progressive_planning_enabled=True,
        orchestrator_driver="tool_loop",
        orchestrator_tool_loop_organizations=(organization_id,),
    )
    engine = create_database_engine(settings)
    try:
        async with engine.begin() as connection:
            await seed_members(connection, ((organization_id, membership_id),))
            user_id = await connection.scalar(
                text("SELECT user_id FROM memberships WHERE id=:id"), {"id": membership_id}
            )
        assert isinstance(user_id, UUID)
        actor = AuthenticatedActor(
            user_id=user_id,
            email="actor@example.test",
            display_name="Minh",
            membership_id=membership_id,
            organization_id=organization_id,
            organization_name="Pilot",
            role=MembershipRole.MANAGER,
        )
        sessions = create_session_factory(engine)
        transactions = PostgreSQLAssistantTransactionFactory(sessions)
        actors = CurrentActorService(SqlAlchemyAuthTransactionFactory(sessions))
        artifacts = build_candidate_artifacts()
        service = AssistantService(
            transaction_factory=transactions,
            planning_snapshot=PlanningSnapshot(),
            orchestrator_version="1.0.0",
            orchestrator_fingerprint="legacy",
            driver_admission=DriverAdmission(settings, artifacts),
        )
        conversation = await service.create_conversation(
            actor=actor,
            locale="en",
            title="Test",
            request_id="create",
            idempotency_key="create",
        )
        submitted = await service.post_message(
            actor=actor,
            conversation_id=conversation.conversation.id,
            message="Plan a customer launch this week" if planning else "Hello",
            locale="en",
            card_action=None,
            if_match_version=None,
            request_id="turn",
            idempotency_key="turn",
        )
        assert submitted.run.orchestrator_version == "2.0.0"
        key = f"orchestrator.tool_loop:{submitted.run.id}"
        terminal: dict[str, JsonValue] = {
            "final": {
                "outcome": "ANSWER",
                "summary": "Planning draft is ready." if planning else "Hello!",
                "blocks": [
                    {
                        "kind": "text",
                        "text": "Planning draft is ready." if planning else "Hello!",
                        "citations": [],
                    }
                ],
                "artifact_state": "DRAFT_AVAILABLE" if planning else "NONE",
                "stop_reason": "DRAFT_AVAILABLE" if planning else "GREETING_ANSWERED",
            }
        }
        steps: tuple[object, ...] = (terminal,)
        if planning:
            steps = (
                {
                    "tool_call": {
                        "call_id": "planning-once",
                        "name": "delegate_agent",
                        "arguments": {
                            "agent_id": "planning",
                            "objective": "Plan a customer launch this week",
                            "context_ref_ids": [],
                            "constraints": [],
                            "expected_result": "Draft",
                        },
                    }
                },
                terminal,
            )
            if lost_model_response:
                steps = (steps[0], *steps)
        gateway = MockModelGateway(
            fixtures={"planning_agent.en.goal_intake": {"operation": "CREATE"}},
            usage_fixtures={
                key: ModelUsage(input_tokens=10, output_tokens=7),
                "planning_agent.en.goal_intake": ModelUsage(input_tokens=8, output_tokens=4),
            },
            tool_sequence_fixtures={key: steps},
        )
        registry, _ = build_agent_registry()
        register_candidate_specialists(registry, retrieval_enabled=False)
        planning_pin = next(
            pin
            for pin in registry.specialist_pins(goal_directed=True)
            if pin.reference == "planning"
        )
        planning_transactions = PostgreSQLPlanningRunTransactionFactory(sessions)
        planning_runtime = PlanningAIRuntime(progressive_enabled=True)
        planning_runs = PlanningRunService(
            transaction_factory=planning_transactions, runtime=planning_runtime
        )
        harness = PlanningAgentHarness(
            model_gateway=BudgetedToolLoopGateway(gateway),
            tool_executor=BudgetedSpecialistTools(
                AssistantPlanningToolAdapter(
                    actor_resolver=actors,
                    assistant_transaction_factory=transactions,
                    planning_run_service=planning_runs,
                    proposal_service=ProposalService(
                        transaction_factory=planning_transactions, runtime=planning_runtime
                    ),
                )
            ),
            actor_resolver=CurrentAgentActorResolver(actors),
        )

        async def backends(
            candidate_actor: AuthenticatedActor,
            scope: RunScope,
            job: AssistantJob,
            recorder: PostgreSQLExecutionRecorder,
            root_id: UUID,
            access: CandidateAccess,
            projector: ExplorationProjector,
            locale: Literal["vi", "en"],
        ) -> CandidateBackends:
            delegate = DelegationAdapterV2(
                scope=scope,
                parent_agent_run_id=root_id,
                actor_role=candidate_actor.role.value,
                active_phase=5,
                locale=locale,
                timezone="UTC",
                agent_registry=registry,
                specialist_pins=(planning_pin,),
                runners={
                    AgentId.PLANNING: PostgreSQLGoalSpecialistRunner(
                        recorder=recorder,
                        harness=harness,
                        pin=planning_pin,
                    )
                },
                tool_registry=artifacts.tools,
                workflow_verifier=PostgreSQLWorkflowWaitVerifier(
                    session_factory=sessions, actor=candidate_actor
                ),
                child_job_receipts=PostgreSQLChildJobReceipts(
                    sessions=sessions, actor=candidate_actor
                ),
            )
            return CandidateBackends(
                {
                    "delegate_agent@2": BackendDelegationTool(
                        actor=candidate_actor, adapter=delegate
                    )
                },
                specialists=lambda _: delegate.available_specialists(),
            )

        executor = ToolLoopTurnExecutor(
            sessions=sessions,
            transactions=transactions,
            actors=actors,
            admission=DriverAdmission(
                settings.model_copy(update={"orchestrator_driver": "legacy"}), artifacts
            ),
            artifacts=artifacts,
            gateway=gateway,
            backend_factory=backends,
            specialist_registry=registry,
        )
        execution = AssistantExecutionService(actor_resolver=actors, runtime=executor)
        unexpected: list[Exception] = []

        async def execute(*, job: AssistantJob, worker_id: str) -> None:
            try:
                await execution.execute(job=job, worker_id=worker_id)
            except Exception as error:
                unexpected.append(error)
                raise

        worker = AssistantJobService(
            transaction_factory=transactions,
            handler=execute,
            organization_scopes={organization_id},
        )
        if interrupt is not None:
            await interrupt(engine, submitted.job, worker, unexpected)
        assert await worker.run_once(worker_id="candidate-test", organization_id=organization_id)
        assert not await worker.run_once(
            worker_id="candidate-test", organization_id=organization_id
        )
        if unexpected:
            raise unexpected[0]
        if planning:
            async with engine.connect() as connection:
                waiting = (
                    await connection.execute(
                        text("SELECT status, stop_reason FROM orchestration_runs WHERE id=:id"),
                        {"id": submitted.run.id},
                    )
                ).one()
            assert waiting.status == "RUNNING", waiting
            assert len(gateway.step_requests) == 1 + lost_model_response
            delegate_schema = next(
                tool
                for tool in gateway.step_requests[0].tools
                if tool.reference == "delegate_agent@2"
            )
            properties = delegate_schema.parameters["properties"]
            assert isinstance(properties, dict)
            assert set(properties) == {
                "agent_id",
                "objective",
                "context_ref_ids",
                "constraints",
                "expected_result",
            }
            planning_worker = JobService(
                transaction_factory=planning_transactions,
                handlers=build_planning_job_handlers(
                    settings, planning_transactions, actors, candidate_sessions=sessions
                ),
                organization_scopes={organization_id},
            )
            assert await planning_worker.run_once("planning-test", organization_id)
            projection = AssistantProjectionService(transaction_factory=transactions)
            assert await projection.project_once(organization_id=organization_id)
            wake_worker = AssistantJobService(
                transaction_factory=transactions,
                handler=execute,
                organization_scopes={organization_id},
                job_type="assistant.turn.resume",
            )
            if interrupt_resume is not None:
                await interrupt_resume(engine, organization_id, submitted.run.id, wake_worker)
            assert await wake_worker.run_once(
                worker_id="resume-test", organization_id=organization_id
            )
            if unexpected:
                raise unexpected[0]
            assert len(gateway.step_requests) == 2 + lost_model_response
        gateway.assert_complete()
        async with engine.connect() as connection:
            result = await connection.scalar(
                text("SELECT status FROM orchestration_runs WHERE id=:id"),
                {"id": submitted.run.id},
            )
            agent_version = await connection.scalar(
                text(
                    "SELECT agent_version FROM agent_runs WHERE orchestration_run_id=:id "
                    "AND agent_id='orchestrator'"
                ),
                {"id": submitted.run.id},
            )
            if planning:
                closed = await connection.scalar(
                    text("SELECT closed FROM orchestration_waits WHERE owner_run_id=:id"),
                    {"id": submitted.run.id},
                )
                assert closed is True
                if interrupt is not None or interrupt_resume is not None:
                    counts = await connection.execute(
                        text(
                            "SELECT "
                            "(SELECT count(*) FROM agent_runs WHERE orchestration_run_id=:run), "
                            "(SELECT count(*) FROM workflow_runs WHERE organization_id=:org), "
                            "(SELECT count(*) FROM planning_drafts WHERE organization_id=:org), "
                            "(SELECT count(*) FROM proposals WHERE organization_id=:org), "
                            "(SELECT count(*) FROM assistant_messages WHERE turn_id=:turn "
                            "AND role='ASSISTANT'), "
                            "(SELECT count(*) FROM assistant_jobs WHERE orchestration_run_id=:run "
                            "AND job_type='assistant.turn.resume'), "
                            "(SELECT count(*) FROM workflow_jobs WHERE organization_id=:org), "
                            "(SELECT count(*) FROM audit_events WHERE organization_id=:org "
                            "AND action='planning_run.created'), "
                            "(SELECT count(*) FROM orchestration_usage WHERE "
                            "orchestration_run_id=:run AND kind='INTERVAL'), "
                            "(SELECT count(*) FROM orchestration_session_events WHERE "
                            "orchestration_run_id=:run AND kind='tool.started'), "
                            "(SELECT count(*) FROM assistant_events WHERE turn_id=:turn "
                            "AND event_type='assistant.turn.response.v1')"
                        ),
                        {
                            "run": submitted.run.id,
                            "org": organization_id,
                            "turn": submitted.turn.id,
                        },
                    )
                    assert tuple(counts.one()) == (2, 1, 1, 0, 1, 1, 1, 1, 4, 1, 1)
        if unexpected:
            raise unexpected[0]
        assert result == "COMPLETED"
        assert agent_version == "2.0.0"
        if not planning:
            legacy_service = AssistantService(
                transaction_factory=transactions,
                planning_snapshot=PlanningSnapshot(),
                orchestrator_version="1.0.0",
                orchestrator_fingerprint="legacy",
                driver_admission=DriverAdmission(
                    settings.model_copy(update={"orchestrator_driver": "legacy"}), artifacts
                ),
            )
            legacy_turn = await legacy_service.post_message(
                actor=actor,
                conversation_id=conversation.conversation.id,
                message="Hello again",
                locale="en",
                card_action=None,
                if_match_version=None,
                request_id="legacy-turn",
                idempotency_key="legacy-turn",
            )
            assert legacy_turn.run.orchestrator_version == "1.0.0"
            assert "driver_pin" not in legacy_turn.run.execution_plan
    finally:
        await engine.dispose()


@pytest.mark.skipif(os.getenv("RUN_REDIS_INTEGRATION") != "1", reason="requires owned Redis")
@pytest.mark.parametrize("scenario", ["verified", "rejected", "disabled"])
async def test_native_preview_streams_before_the_verified_worker_commit(
    scenario: str, record_property: Callable[[str, object], None]
) -> None:
    import asyncio
    from collections.abc import AsyncIterator
    from contextlib import aclosing
    from time import monotonic

    from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage
    from pydantic import SecretStr

    from app.modules.assistant.adapters.tool_loop_runtime import (
        DriverAdmission,
        ToolLoopTurnExecutor,
        build_candidate_artifacts,
    )
    from app.modules.assistant.application.answer_preview import AnswerPreviewScope
    from app.modules.assistant.application.event_service import AssistantEventService
    from app.modules.optimization.adapters.redis_runtime import create_redis_runtime
    from tests.test_assistant_answer_preview_integration import read_sse_event
    from work_management_ai.model_gateway.openai_tools import OpenAINativeToolGateway

    enabled, reject = scenario != "disabled", scenario == "rejected"
    organization_id, membership_id = uuid4(), uuid4()
    settings = Settings(
        environment="test",
        ai_provider="mock",
        ai_model="native-preview-test",
        orchestrator_driver="tool_loop",
        orchestrator_tool_loop_organizations=(organization_id,),
        assistant_answer_preview_enabled=enabled,
        redis_wakeup_enabled=True,
        redis_url=SecretStr(os.environ["REDIS_TEST_URL"]),
        redis_namespace="worker-" + uuid4().hex[:20],
    )
    engine = create_database_engine(settings)
    redis = create_redis_runtime(settings)
    release = asyncio.Event()
    prefix, suffix = "**Draft prefix**", " completed"

    class Provider:
        attempts = 0

        def bind(self, **kwargs: object) -> "Provider":
            assert "response_format" not in kwargs
            return self

        def bind_tools(self, *_: object, **kwargs: object) -> "Provider":
            assert "response_format" not in kwargs
            assert kwargs.get("stream_usage", False) is enabled
            return self

        async def ainvoke(self, _: list[BaseMessage]) -> AIMessage:
            self.attempts += 1
            return AIMessage(content=prefix + suffix)

        async def astream(self, _: list[BaseMessage]) -> AsyncIterator[AIMessageChunk]:
            assert enabled
            self.attempts += 1
            yield AIMessageChunk(content=prefix)
            await release.wait()
            yield AIMessageChunk(
                content=suffix,
                response_metadata={"finish_reason": "length" if reject else "stop"},
                usage_metadata={"input_tokens": 12, "output_tokens": 7, "total_tokens": 19},
            )

    provider = Provider()

    def factory(**_: object) -> Provider:
        return provider

    try:
        async with engine.begin() as connection:
            await seed_members(connection, ((organization_id, membership_id),))
            user_id = await connection.scalar(
                text("SELECT user_id FROM memberships WHERE id=:id"), {"id": membership_id}
            )
        assert isinstance(user_id, UUID)
        actor = AuthenticatedActor(
            user_id=user_id,
            email="assistant@example.test",
            display_name="Assistant",
            organization_id=organization_id,
            membership_id=membership_id,
            organization_name="Preview test",
            role=MembershipRole.MANAGER,
        )
        sessions = create_session_factory(engine)
        transactions = PostgreSQLAssistantTransactionFactory(sessions, wakeup=redis.wakeup)
        actors = CurrentActorService(SqlAlchemyAuthTransactionFactory(sessions))
        artifacts = build_candidate_artifacts()
        admission = DriverAdmission(settings, artifacts)
        service = AssistantService(
            transaction_factory=transactions,
            planning_snapshot=PlanningSnapshot(),
            orchestrator_version="1.0.0",
            orchestrator_fingerprint="legacy",
            driver_admission=admission,
        )
        created = await service.create_conversation(
            actor=actor, locale="en", title="Preview", request_id="create", idempotency_key="create"
        )
        conversation_id = created.conversation.id
        submitted_at = monotonic()
        draft_elapsed: float | None = None
        submitted = await service.post_message(
            actor=actor,
            conversation_id=conversation_id,
            message="Hello",
            locale="en",
            card_action=None,
            if_match_version=None,
            request_id="submit",
            idempotency_key="submit",
        )
        preview = redis.answer_preview
        assert (preview is not None) == enabled
        executor = ToolLoopTurnExecutor(
            sessions=sessions,
            transactions=transactions,
            actors=actors,
            admission=admission,
            artifacts=artifacts,
            gateway=OpenAINativeToolGateway(
                model_name=settings.ai_model,
                api_key=SecretStr("offline"),
                chat_model_factory=factory,
            ),
            answer_preview=redis.answer_preview,
        )
        worker = AssistantJobService(
            transaction_factory=transactions,
            handler=AssistantExecutionService(actor_resolver=actors, runtime=executor).execute,
            organization_scopes={organization_id},
        )
        events = AssistantEventService(
            transaction_factory=transactions,
            actors=actors,
            wakeup=redis.wakeup,
            preview=redis.answer_preview,
            heartbeat_seconds=0.1,
        )
        async with (
            aclosing(
                events.stream(
                    actor=actor,
                    conversation_id=conversation_id,
                    after_sequence=submitted.event.sequence,
                )
            ) as stream,
            asyncio.TaskGroup() as tasks,
        ):
            assert (await anext(stream)).startswith(": heartbeat")
            if preview is not None:
                assert redis.client is not None
                channel = preview.channel(
                    AnswerPreviewScope(organization_id, membership_id, conversation_id)
                )
                async with asyncio.timeout(3):
                    while True:
                        counters = await redis.client.pubsub_numsub(channel)  # pyright: ignore[reportUnknownMemberType]
                        if counters and counters[0][1]:
                            break
                        await asyncio.sleep(0.01)
            processed = tasks.create_task(
                worker.run_once(worker_id="native-preview-test", organization_id=organization_id)
            )
            try:
                if enabled:
                    draft = await read_sse_event(stream, "assistant.turn.delta.v1")
                    draft_elapsed = monotonic() - submitted_at
                    assert "Draft prefix" in draft and not draft.startswith("id:")
                    snapshot = await service.get_conversation(
                        actor=actor, conversation_id=conversation_id
                    )
                    assert "Draft prefix" not in str(snapshot.messages)
                    assert all(
                        event.event_type != "assistant.turn.delta.v1" for event in snapshot.events
                    )
                    assert not processed.done()
            finally:
                release.set()
            if reject:
                aborted = await read_sse_event(stream, "assistant.turn.delta.v1")
                while '"kind":"abort"' not in aborted:
                    aborted = await read_sse_event(stream, "assistant.turn.delta.v1")
            assert await processed
            canonical = await service.get_conversation(actor=actor, conversation_id=conversation_id)
            canonical_elapsed = monotonic() - submitted_at
            response_events = sum(
                event.event_type == "assistant.turn.response.v1" for event in canonical.events
            )
            assert response_events == 1
            record_property("durable_response_events", response_events)
            record_property("canonical_ms", round(canonical_elapsed * 1000))
            if draft_elapsed is not None:
                assert draft_elapsed < canonical_elapsed
                record_property("draft_ms", round(draft_elapsed * 1000))
            blocks = canonical.messages[-1].content_blocks
            if reject:
                assert blocks[0]["kind"] == "safe_error"
                assert "Draft prefix" not in str(canonical.messages)
                assert provider.attempts == 2
            else:
                assert blocks == ({"kind": "text", "text": "**Draft prefix** completed"},)
                assert provider.attempts == 1
    finally:
        await redis.aclose()
        await engine.dispose()
