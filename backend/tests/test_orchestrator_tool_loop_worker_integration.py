"""Candidate admission and durable worker execution against PostgreSQL."""

import os
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from typing import Any, Literal, cast
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

import pytest
from pydantic import BaseModel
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
    PostgreSQLGoalSourceTurnReader,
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
from work_management_ai.runtime.tool_loop_contracts import RunScope, VersionPin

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


async def seed_manager(
    engine: AsyncEngine, organization_id: UUID, membership_id: UUID
) -> AuthenticatedActor:
    async with engine.begin() as connection:
        await seed_members(connection, ((organization_id, membership_id),))
        user_id = await connection.scalar(
            text("SELECT user_id FROM memberships WHERE id=:id"), {"id": membership_id}
        )
    assert isinstance(user_id, UUID)
    return AuthenticatedActor(
        user_id=user_id,
        email="actor@example.test",
        display_name="Minh",
        membership_id=membership_id,
        organization_id=organization_id,
        organization_name="Pilot",
        role=MembershipRole.MANAGER,
    )


async def make_job_due(engine: AsyncEngine, organization_id: UUID, job_id: UUID) -> None:
    # These fixtures exercise a ready job. A wall clock adjustment between
    # submission and claim must not turn it into a future scheduled job.
    async with engine.begin() as connection:
        await connection.execute(
            text(
                "UPDATE assistant_jobs SET available_at=clock_timestamp()-interval '1 minute' "
                "WHERE organization_id=:org AND id=:job AND status='QUEUED' AND attempt_count=0"
            ),
            {"org": organization_id, "job": job_id},
        )


@pytest.mark.parametrize("work_release", [False, True])
async def test_candidate_worker_loads_completed_turns_and_executes_parallel_reads(
    work_release: bool,
) -> None:
    from app.modules.assistant.adapters.skill_policy import PostgreSQLSkillPolicy
    from app.modules.assistant.adapters.skill_release import WORK_AUTO_RELEASE
    from app.modules.assistant.adapters.tool_loop_runtime import (
        DriverAdmission,
        ToolLoopTurnExecutor,
        build_candidate_artifacts,
    )
    from app.modules.retrieval.adapters.transaction import RetrievalActivationPolicy
    from app.worker import build_worker_registry
    from tests.test_skill_policy_integration import SKILL, seed_operator

    organization_id, membership_id = uuid4(), uuid4()
    settings = Settings(
        environment="test",
        ai_provider="mock",
        orchestrator_driver="tool_loop",
        orchestrator_tool_loop_organizations=(organization_id,),
        orchestrator_investigation_organizations=(organization_id,) if work_release else (),
    )
    engine = create_database_engine(settings)
    try:
        actor = await seed_manager(engine, organization_id, membership_id)
        sessions = create_session_factory(engine)
        transactions = PostgreSQLAssistantTransactionFactory(sessions)
        actors = CurrentActorService(SqlAlchemyAuthTransactionFactory(sessions))
        artifacts = build_candidate_artifacts()
        admission = DriverAdmission(
            settings, artifacts, demo_release_id=WORK_AUTO_RELEASE if work_release else None
        )
        worker_settings = settings.model_copy(update={"orchestrator_driver": "legacy"})
        specialists, _ = build_worker_registry(
            RetrievalActivationPolicy(lambda: worker_settings).context(),
            work_skill_candidate=work_release,
        )
        policy = PostgreSQLSkillPolicy(transactions)
        if work_release:
            await policy.configure(
                await seed_operator(sessions, actor),
                ref=SKILL.ref,
                expected_revision=0,
                release_id=WORK_AUTO_RELEASE,
                admit_new=True,
                reason_code="ENABLE",
            )
        service = AssistantService(
            skill_policy=policy,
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

        measured_runs: list[UUID] = []

        async def run_turn(
            conversation_id: UUID,
            question: str,
            answer: str,
            usage: ModelUsage | None = None,
            *,
            parallel_reads: bool = False,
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
            pin = submitted.run.execution_plan["driver_pin"]
            assert isinstance(pin, dict)
            assert pin["contract_version"] == ("2.1" if work_release else "2.0")
            key = f"orchestrator.tool_loop:{submitted.run.id}"
            final: dict[str, JsonValue] = {
                "outcome": "ANSWER",
                "summary": "Short summary.",
                "blocks": [{"kind": "text", "text": answer, "citations": []}],
                "artifact_state": "NONE",
                "stop_reason": "ANSWERED",
            }
            responses: list[object] = []
            if parallel_reads:
                responses.append(
                    {
                        "tool_calls": [
                            {
                                "call_id": "actor-read",
                                "name": "read_actor_context",
                                "arguments": {"sections": ["identity"]},
                            },
                            {
                                "call_id": "project-read",
                                "name": "explore_projects",
                                "arguments": {
                                    "query": "Launch",
                                    "cursor": None,
                                    "page_size": 5,
                                    "include_overview_if_unique": False,
                                },
                            },
                        ]
                    }
                )
            responses.append({"final": final})
            gateway = MockModelGateway(
                fixtures={},
                tool_sequence_fixtures={key: tuple(responses)},
                usage_fixtures={key: usage} if usage is not None else {},
            )
            executor = ToolLoopTurnExecutor(
                sessions=sessions,
                transactions=transactions,
                actors=actors,
                admission=DriverAdmission(worker_settings, artifacts),
                skill_policy=PostgreSQLSkillPolicy(transactions),
                specialist_registry=specialists,
                artifacts=artifacts,
                gateway=gateway,
            )
            execution = AssistantExecutionService(actor_resolver=actors, runtime=executor)
            worker = AssistantJobService(
                transaction_factory=transactions,
                handler=execution.execute,
                organization_scopes={organization_id},
            )
            await make_job_due(engine, organization_id, submitted.job.id)
            assert await worker.run_once(worker_id="history-test", organization_id=organization_id)
            if usage is not None:
                measured_runs.append(submitted.run.id)
            snapshot = await service.get_conversation(actor=actor, conversation_id=conversation_id)
            assert snapshot.turns[-1].status.value == "COMPLETED"
            gateway.assert_complete()
            if parallel_reads:
                first, second = gateway.step_requests
                assert first.parallel_tool_calls
                assert [
                    (item.kind, item.call.call_id if item.call else item.call_id)
                    for item in second.items
                    if item.kind != "message"
                ] == [
                    ("tool_call", "actor-read"),
                    ("tool_call", "project-read"),
                    ("tool_result", "actor-read"),
                    ("tool_result", "project-read"),
                ]
            request = gateway.step_requests[0]
            if work_release:
                # The restored v16 driver permits only one tool per request.
                assert not request.parallel_tool_calls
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
        await run_turn(
            conversation,
            "How does revision work?",
            "Start with the current draft.",
            parallel_reads=not work_release,
        )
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
        # The clock can step backwards between turns. The later user message
        # must still win over an older turn's measured invocation.
        if work_release:
            first_run, second_run = measured_runs
            async with engine.begin() as connection:
                await connection.execute(
                    text(
                        "UPDATE orchestration_usage SET started_at = "
                        "(SELECT max(started_at) FROM orchestration_usage "
                        "WHERE orchestration_run_id = :first AND kind = 'MODEL') "
                        "- interval '1 second' "
                        "WHERE orchestration_run_id = :second AND kind = 'MODEL'"
                    ),
                    {"first": first_run, "second": second_run},
                )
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


@pytest.mark.parametrize("overflow", [False, True], ids=["compact", "still-too-large"])
async def test_worker_large_work_result(
    overflow: bool, monkeypatch: pytest.MonkeyPatch, record_property: Callable[[str, object], None]
) -> None:
    await _run_work_result(overflow, monkeypatch, record_property)


@pytest.mark.parametrize(("overflow", "restart"), [(False, False), (True, False), (True, True)])
async def test_worker_settles_large_work_clarification(
    overflow: bool,
    restart: bool,
    monkeypatch: pytest.MonkeyPatch,
    record_property: Callable[[str, object], None],
) -> None:
    await _run_work_result(
        overflow,
        monkeypatch,
        record_property,
        restart="overflow" if restart else None,
        clarification=True,
        trial=True,
        investigation=True,
    )


type RecoveryCase = Literal["compact", "overflow", "legacy", "revoked", "stale", "tenant"]


@pytest.mark.parametrize("case", ["compact", "overflow", "legacy", "revoked", "stale", "tenant"])
async def test_worker_recovers_committed_large_child(
    case: RecoveryCase,
    monkeypatch: pytest.MonkeyPatch,
    record_property: Callable[[str, object], None],
) -> None:
    await _run_work_result(case == "overflow", monkeypatch, record_property, restart=case)


@pytest.mark.parametrize("case", ["compact", "revoked", "stale", "tenant"])
async def test_v16_rechecks_work_after_interruption(
    case: RecoveryCase,
    monkeypatch: pytest.MonkeyPatch,
    record_property: Callable[[str, object], None],
) -> None:
    """T17: the same saved child must be usable only while its sources remain valid."""
    await _run_work_result(False, monkeypatch, record_property, restart=case, investigation=True)


async def test_pinned_work_rechecks_source_on_recovery(
    monkeypatch: pytest.MonkeyPatch, record_property: Callable[[str, object], None]
) -> None:
    await _run_work_result(
        False, monkeypatch, record_property, restart="revoked", investigation=True, trial=True
    )


async def _interrupt_work(
    worker: AssistantJobService,
    engine: AsyncEngine,
    job: AssistantJob,
    monkeypatch: pytest.MonkeyPatch,
) -> UUID:
    """Lose the process immediately after the child commits, including its finally blocks."""
    import asyncio

    from app.modules.assistant.adapters.session_usage import PostgreSQLRunBudget
    from work_management_ai.runtime.contracts import GoalDirectedAgentResult
    from work_management_ai.runtime.run_budget import BudgetReceipt
    from work_management_ai.runtime.tool_loop_contracts import RunLease

    finish = PostgreSQLExecutionRecorder.finish_goal_agent_run

    async def stop(
        recorder: PostgreSQLExecutionRecorder, run_id: UUID, result: GoalDirectedAgentResult
    ) -> GoalDirectedAgentResult:
        await finish(recorder, run_id, result)
        raise asyncio.CancelledError

    async def no_close(
        ledger: PostgreSQLRunBudget, scope: RunScope, allocation_id: UUID, *, lease: RunLease
    ) -> None:
        pass

    with monkeypatch.context() as patch:
        patch.setattr(PostgreSQLExecutionRecorder, "finish_goal_agent_run", stop)
        patch.setattr(PostgreSQLRunBudget, "close_child", no_close)
        original = PostgreSQLRunBudget.settle

        async def settle(
            ledger: PostgreSQLRunBudget,
            scope: RunScope,
            receipt: BudgetReceipt,
            usage: ModelUsage | None,
        ) -> None:
            if receipt.reservation.kind != "INTERVAL":
                await original(ledger, scope, receipt, usage)

        patch.setattr(PostgreSQLRunBudget, "settle", settle)
        with pytest.raises(asyncio.CancelledError):
            await worker.run_once(worker_id="lost-worker", organization_id=job.organization_id)

    params = {"run": job.orchestration_run_id, "org": job.organization_id, "job": job.id}
    async with engine.begin() as conn:
        child = (
            await conn.execute(
                text(
                    "SELECT id FROM agent_runs WHERE orchestration_run_id=:run "
                    "AND agent_id='work_intelligence' AND status IN ('COMPLETED','AWAITING_INPUT')"
                ),
                params,
            )
        ).scalar_one()
        assert (
            await conn.scalar(
                text(
                    "SELECT count(*) FROM orchestration_session_events "
                    "WHERE orchestration_run_id=:run "
                    "AND settlement_status IS NOT NULL"
                ),
                params,
            )
            == 0
        )
        assert (
            await conn.scalar(
                text(
                    "SELECT count(*) FROM orchestration_usage WHERE orchestration_run_id=:run "
                    "AND kind='HANDOFF' AND NOT closed"
                ),
                params,
            )
            == 1
        )
        assert (
            await conn.scalar(
                text(
                    "UPDATE assistant_jobs SET lease_until=clock_timestamp()-interval '1 minute' "
                    "WHERE id=:job AND organization_id=:org AND locked_by='lost-worker' "
                    "AND status='RUNNING' RETURNING attempt_count"
                ),
                params,
            )
            == 1
        )
        await conn.execute(
            text(
                "UPDATE orchestration_runtime_states "
                "SET lease_until=clock_timestamp()-interval '1 minute' "
                "WHERE orchestration_run_id=:run AND organization_id=:org"
            ),
            params,
        )
    assert isinstance(child, UUID)
    return child


@pytest.mark.parametrize(
    "profile", ["historical", "grounded", "concise", "review", "focused", "score"]
)
@pytest.mark.parametrize("case", ["compact", "revoked"])
async def test_work_release_recovery_across_rollback(
    profile: Literal["historical", "grounded", "concise", "review", "focused", "score"],
    case: RecoveryCase,
    monkeypatch: pytest.MonkeyPatch,
    record_property: Callable[[str, object], None],
) -> None:
    await _run_work_result(
        False,
        monkeypatch,
        record_property,
        restart=case,
        investigation=True,
        trial=profile in ("grounded", "concise", "review", "focused", "score"),
        profile=profile,
    )


async def test_worker_settles_review_repair_without_repeating_work(
    monkeypatch: pytest.MonkeyPatch, record_property: Callable[[str, object], None]
) -> None:
    await _run_work_result(
        False,
        monkeypatch,
        record_property,
        profile="score",
        investigation=True,
        trial=True,
        repair_review=True,
    )


async def _run_work_result(
    overflow: bool,
    monkeypatch: pytest.MonkeyPatch,
    record_property: Callable[[str, object], None],
    *,
    restart: RecoveryCase | None = None,
    repair_review: bool = False,
    profile: Literal["historical", "grounded", "concise", "review", "focused", "score"]
    | None = None,
    investigation: bool = False,
    trial: bool = False,
    clarification: bool = False,
) -> None:
    """Exercise a real job and child receipt with a byte-exact synthetic Work result."""
    from app.modules.assistant.adapters.candidate_specialists import CandidateReferences
    from app.modules.assistant.adapters.skill_policy import PostgreSQLSkillPolicy
    from app.modules.assistant.adapters.skill_release import WORK_AUTO_RELEASE, WORK_GOAL_RELEASE
    from app.modules.assistant.adapters.tool_loop_runtime import (
        CandidateBackends,
        DriverAdmission,
        ToolLoopTurnExecutor,
        build_candidate_artifacts,
        register_candidate_specialists,
    )
    from tests.test_skill_policy_integration import SKILL, seed_operator
    from work_management_ai.agents.orchestrator.tool_loop_contracts import ModelFinalResponse
    from work_management_ai.evaluation.work_observation import (
        verified_work_observation,
        work_observation,
    )
    from work_management_ai.runtime import delegation
    from work_management_ai.runtime.contracts import (
        AgentHandoffV2,
        AgentRunStatus,
        ContextReference,
        GoalDirectedAgentResult,
        InteractionOutcome,
        VerifierResult,
    )
    from work_management_ai.runtime.tool_pipeline import tool_output_size_bytes
    from work_management_ai.tools.delegation.contracts import DelegateAgentOutputV2

    organization_id, membership_id = uuid4(), uuid4()
    settings = Settings(
        environment="test",
        ai_provider="mock",
        orchestrator_driver="tool_loop",
        orchestrator_tool_loop_organizations=(organization_id,),
        orchestrator_investigation_organizations=(organization_id,) if investigation else (),
        orchestrator_grounded_organizations=(organization_id,) if profile == "grounded" else (),
        orchestrator_concise_organizations=(organization_id,) if profile == "concise" else (),
        orchestrator_review_organizations=(organization_id,) if profile == "review" else (),
        orchestrator_score_organizations=(organization_id,) if profile == "score" else (),
        orchestrator_focused_organizations=(organization_id,) if profile == "focused" else (),
    )
    engine = create_database_engine(settings)
    try:
        actor = await seed_manager(engine, organization_id, membership_id)
        sessions = create_session_factory(engine)
        transactions = PostgreSQLAssistantTransactionFactory(sessions)
        actors = CurrentActorService(SqlAlchemyAuthTransactionFactory(sessions))
        artifacts = build_candidate_artifacts()
        reviewed = profile in ("review", "focused", "score")
        grounded = profile in ("grounded", "concise", "review", "focused", "score")
        release = WORK_GOAL_RELEASE if clarification or grounded else WORK_AUTO_RELEASE
        admission = DriverAdmission(settings, artifacts, demo_release_id=release if trial else None)
        if profile == "historical":
            admission = DriverAdmission(
                settings,
                build_candidate_artifacts(pre_evidence_sets=True),
                demo_release_id=WORK_AUTO_RELEASE,
            )
        elif grounded:
            admission = DriverAdmission(settings, artifacts)
        policy = PostgreSQLSkillPolicy(transactions)
        if trial:
            await policy.configure(
                await seed_operator(sessions, actor),
                ref=SKILL.ref,
                expected_revision=0,
                release_id=release,
                admit_new=True,
                reason_code="ENABLE",
            )
        service = AssistantService(
            skill_policy=policy if trial else None,
            transaction_factory=transactions,
            planning_snapshot=PlanningSnapshot(),
            orchestrator_version="1.0.0",
            orchestrator_fingerprint="legacy",
            driver_admission=admission,
        )
        conversation = await service.create_conversation(
            actor=actor, locale="en", title="Work", request_id="work", idempotency_key="work"
        )
        submitted = await service.post_message(
            actor=actor,
            conversation_id=conversation.conversation.id,
            message="Check blockers",
            locale="en",
            card_action=None,
            if_match_version=None,
            request_id="read",
            idempotency_key="read",
        )
        key = f"orchestrator.tool_loop:{submitted.run.id}"
        responses: tuple[dict[str, JsonValue], ...] = (
            {
                "tool_call": {
                    "call_id": "work",
                    "name": "delegate_agent",
                    "arguments": {
                        "agent_id": "work_intelligence",
                        "objective": "Check blockers",
                        "context_ref_ids": [],
                        "constraints": [],
                        "expected_result": "Evidence",
                    },
                }
            },
            {
                "final": {
                    "outcome": "ANSWER",
                    "summary": "Partial evidence.",
                    "blocks": [
                        {
                            "kind": "text",
                            "text": "More investigation is needed.",
                            "citations": [],
                        }
                    ],
                    "artifact_state": "NONE",
                    "stop_reason": "ANSWERED",
                }
            },
        )
        if clarification:
            responses = (
                responses[0],
                {
                    "final": ModelFinalResponse.from_markdown(
                        "More investigation is needed."
                    ).model_dump(mode="json")
                },
            )
        if reviewed:
            responses = (
                responses[0],
                {"final": "Every task has a score."},
                {
                    "final": {
                        "corrections": [
                            {
                                "issue": "COVERAGE",
                                "call_id": "work",
                                "quote": "Every task has a score.",
                                "replacement": "More investigation is needed.",
                            }
                        ]
                    }
                },
            )
        if repair_review:
            responses = (
                *responses[:-1],
                {
                    "final": {
                        "corrections": [
                            {
                                "issue": "COVERAGE",
                                "call_id": "work",
                                "quote": "Nonexistent span",
                                "replacement": "Rejected edit",
                            }
                        ]
                    }
                },
                responses[-1],
            )
        gateway = MockModelGateway(fixtures={}, tool_sequence_fixtures={key: responses})
        registry, _ = build_agent_registry(work_skill_candidate=trial)
        register_candidate_specialists(
            registry, retrieval_enabled=False, work_skill_candidate=trial
        )
        driver = admission.select(
            actor,
            verified_action=False,
            continuation_source=None,
            policy=await policy.read(actor) if trial else None,
        )
        assert driver is not None
        assert driver.contract_version == ("2.1" if trial else "2.0")
        pin = next(p for p in driver.specialist_versions if p.reference == "work_intelligence")
        coverage: list[JsonValue] = [
            {
                "tool": "work.read_project_tasks",
                "filters": {"page": 1, "limit": 20},
                "resolution": "UNIQUE",
                "read": 20,
                "shown": 10,
                "omitted": 10,
                "next_page": 2,
            }
        ]
        dispatches: list[str] = []
        sizes: list[tuple[int, int]] = []
        allowed: tuple[ContextReference, ...] = ()
        compact = delegation._compact_work_references  # pyright: ignore[reportPrivateUsage]

        def measure(value: DelegateAgentOutputV2) -> DelegateAgentOutputV2:
            result = compact(value)
            sizes.append((tool_output_size_bytes(value), tool_output_size_bytes(result)))
            return result

        monkeypatch.setattr(delegation, "_compact_work_references", measure)

        async def verify(current: AuthenticatedActor, ref: ContextReference) -> bool:
            return current.membership_id == membership_id and ref in allowed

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
            nonlocal allowed
            sample = work_observation(scope, 16_384 if restart == "legacy" else 16_683)
            if overflow and not clarification:
                sample = work_observation(
                    scope, 16_683 + 16_385 - tool_output_size_bytes(compact(sample))
                )
            if clarification:
                assert pin.version == "1.7.0"
                sample = work_observation(scope, 45_000 if overflow else 26_000)
                sample.typed_output.update(
                    needs_clarification=True, clarification_question="Which project?"
                )
            if grounded:
                sample = verified_work_observation(scope, multi_task=reviewed)
            elif investigation:
                sample.typed_output["read_coverage"] = coverage
            if restart == "tenant" and job.attempt_count == 1:
                first, *others = sample.evidence
                sample = sample.model_copy(
                    update={
                        "evidence": (first.model_copy(update={"organization_id": uuid4()}), *others)
                    }
                )
            if job.attempt_count == 1:
                allowed = sample.evidence

            class Work:
                async def run(self, handoff: AgentHandoffV2) -> GoalDirectedAgentResult:
                    dispatches.append(handoff.idempotency_key)
                    return GoalDirectedAgentResult(
                        agent_id=sample.agent_id,
                        agent_version=pin.version,
                        status=AgentRunStatus.AWAITING_INPUT
                        if clarification
                        else AgentRunStatus.COMPLETED,
                        interaction_outcome=InteractionOutcome.NEEDS_INPUT
                        if clarification
                        else None,
                        resolved_action=sample.resolved_action,
                        typed_output=sample.typed_output,
                        evidence=sample.evidence,
                        verifier_results=(
                            VerifierResult(
                                verifier_id="work_grounding", verifier_version="1.0.0", passed=True
                            ),
                        )
                        if grounded
                        else (),
                        stop_reason="WORK_CLARIFICATION_REQUIRED"
                        if clarification
                        else sample.stop_reason,
                    )

            delegate = DelegationAdapterV2(
                scope=scope,
                parent_agent_run_id=root_id,
                actor_role=candidate_actor.role.value,
                locale=locale,
                timezone="UTC",
                agent_registry=registry,
                specialist_pins=(pin,),
                references=CandidateReferences(access, projector),
                runners={
                    AgentId.WORK_INTELLIGENCE: PostgreSQLGoalSpecialistRunner(
                        recorder=recorder,
                        harness=Work(),
                        pin=pin,
                    )
                },
                tool_registry=artifacts.tools,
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
                settings.model_copy(
                    update={
                        "orchestrator_grounded_organizations": (),
                        "orchestrator_concise_organizations": (),
                        "orchestrator_review_organizations": (),
                        "orchestrator_focused_organizations": (),
                        "orchestrator_score_organizations": (),
                    }
                ),
                artifacts,
            )
            if profile
            else admission,
            skill_policy=policy if trial else None,
            artifacts=artifacts,
            gateway=gateway,
            backend_factory=backends,
            specialist_registry=registry,
            reference_check=verify,
        )
        execution = AssistantExecutionService(actor_resolver=actors, runtime=executor)
        worker = AssistantJobService(
            transaction_factory=transactions,
            handler=execution.execute,
            organization_scopes={organization_id},
        )
        params = {"run": submitted.run.id}
        child_id = None
        await make_job_due(engine, organization_id, submitted.job.id)
        if restart:
            child_id = await _interrupt_work(worker, engine, submitted.job, monkeypatch)
            assert len(dispatches) == len(gateway.step_requests) == 1
            if restart == "revoked":
                allowed = ()
            if restart == "stale":
                allowed = tuple(ref.model_copy(update={"version": 2}) for ref in allowed)
        assert await worker.run_once(worker_id="work-test", organization_id=organization_id)
        async with engine.connect() as connection:
            if investigation:
                version = await connection.scalar(
                    text(
                        "SELECT prompt_version FROM orchestration_runtime_states "
                        "WHERE orchestration_run_id=:run"
                    ),
                    params,
                )
                expected_version = {
                    "focused": "v20",
                    "score": "v21",
                    "review": "v19",
                    "concise": "v18",
                    "grounded": "v17",
                }.get(profile or "", "v16")
                assert version == f"orchestrator-tool-loop.{expected_version}"
            job_state = (
                await connection.execute(
                    text(
                        "SELECT status,attempt_count,safe_error_code FROM assistant_jobs "
                        "WHERE orchestration_run_id=:run AND job_type='assistant.turn.execute'"
                    ),
                    params,
                )
            ).one()
            events = (
                await connection.execute(
                    text(
                        "SELECT kind,settlement_status,safe_code "
                        "FROM orchestration_session_events "
                        "WHERE orchestration_run_id=:run ORDER BY sequence"
                    ),
                    params,
                )
            ).all()
            children = (
                await connection.execute(
                    text(
                        "SELECT id,parent_agent_run_id,status FROM agent_runs "
                        "WHERE orchestration_run_id=:run "
                        "AND agent_id='work_intelligence'"
                    ),
                    params,
                )
            ).all()
            handoffs = (
                await connection.execute(
                    text(
                        "SELECT operation_id,closed FROM orchestration_usage "
                        "WHERE orchestration_run_id=:run "
                        "AND kind='HANDOFF'"
                    ),
                    params,
                )
            ).all()
            usage = (
                await connection.execute(
                    text(
                        "SELECT kind,closed,operation_id,attempt_parent,attempt_kind "
                        "FROM orchestration_usage "
                        "WHERE orchestration_run_id=:run AND kind!='POOL'"
                    ),
                    params,
                )
            ).all()
            messages = (
                await connection.scalars(
                    text(
                        "SELECT content_blocks FROM assistant_messages "
                        "WHERE turn_id=:turn AND role='ASSISTANT'"
                    ),
                    {"turn": submitted.turn.id},
                )
            ).all()
        assert tuple(job_state) == ("COMPLETED", 2 if restart else 1, None)
        (child,) = children
        (handoff,) = handoffs
        assert child.status == ("AWAITING_INPUT" if clarification else "COMPLETED")
        assert child.parent_agent_run_id is not None
        assert handoff.closed
        if restart:
            assert child.id == child_id
        assert all(entry.closed for entry in usage)
        assert sum(entry.kind == "MODEL" for entry in usage) == len(gateway.step_requests)
        assert sum(entry.kind == "ALLOCATION" for entry in usage) == 1
        assert len(messages) == 1
        assert len(dispatches) == 1
        if restart in {"revoked", "stale", "tenant"}:
            assert not sizes
            assert [
                (e.kind, e.settlement_status, e.safe_code) for e in events if e.settlement_status
            ] == [("tool.failed", "FAILED", "CONTEXT_REVOKED")]
            assert len(gateway.step_requests) == 1
            assert messages == [
                [
                    {
                        "kind": "safe_error",
                        "code": "CONTEXT_REVOKED",
                        "message_key": "assistant.errors.context_revoked",
                        "manual_fallback": "WORK_VIEW",
                    }
                ]
            ]
            return
        assert messages == [[{"kind": "text", "text": "More investigation is needed."}]]
        assert len(sizes) == 1
        settlements = [e.settlement_status for e in events if e.settlement_status]

        record_property(
            "work_dispatch",
            {
                "case": "S2" if overflow else "S1",
                "run": str(submitted.run.id),
                "parent": str(child.parent_agent_run_id),
                "child": str(child.id),
                "operation": str(handoff.operation_id),
                "output_bytes_before": sizes[0][0],
                "output_bytes_after": sizes[0][1],
                "safe_codes": [e.safe_code for e in events if e.safe_code],
                "attempts": job_state.attempt_count,
                "settlements": settlements,
                "model_requests": len(gateway.step_requests),
            },
        )
        if overflow:
            if clarification:
                assert sizes[0][1] > 32_768
            else:
                assert sizes[0][1] == 16_385
            assert settlements == ["FAILED"]
            assert [(e.kind, e.safe_code) for e in events if e.safe_code] == [
                ("tool.failed", "TOOL_OUTPUT_LIMIT")
            ]
            failure = gateway.step_requests[-1].items[-1]
            assert failure.call_id == "work"
            assert failure.content == {"status": "FAILED", "safe_code": "TOOL_OUTPUT_LIMIT"}
            assert all(
                str(ref.reference_id) not in gateway.step_requests[-1].model_dump_json()
                for ref in allowed
            )
        else:
            if restart == "legacy":
                assert sizes[0] == (16_384, 16_384)
                payload = gateway.step_requests[-1].items[-1].content
                assert isinstance(payload, dict)
                assert payload["artifact_refs"] == payload["evidence"]
            elif grounded:
                payload = gateway.step_requests[1].items[-1].content
                assert isinstance(payload, dict) and payload.get("evidence_set_ref")
            elif investigation:
                assert sizes[0][0] > 16_683
                if clarification:
                    assert 16_384 < sizes[0][1] <= 32_768
                else:
                    assert sizes[0][1] <= 16_384
                payload = gateway.step_requests[-1].items[-1].content
                assert isinstance(payload, dict)
                data = payload["typed_output"]
                assert isinstance(data, dict) and data["read_coverage"] == coverage
                if clarification:
                    assert data["clarification_question"] == "Which project?"
                    assert payload["interaction_outcome"] == "NEEDS_INPUT"
                    assert "evidence_set_ref" not in payload
            else:
                assert sizes[0][0] == 16_683 and sizes[0][1] <= 16_384
            assert settlements == ["COMPLETED"]
            assert len(allowed) == (3 if reviewed else 2 if grounded else 13)
            assert all(
                str(ref.reference_id) in gateway.step_requests[-1].model_dump_json()
                for ref in allowed
            )
        if repair_review:
            assert len(gateway.step_requests) == 4
            original, repair = gateway.step_requests[-2:]
            assert original.model_policy == repair.model_policy == "work_answer_review"
            assert repair.items[:-1] == original.items and not repair.tools
            (attempt,) = [entry for entry in usage if entry.attempt_kind is not None]
            assert attempt.attempt_kind == "REPAIR"
            assert attempt.attempt_parent in {
                entry.operation_id
                for entry in usage
                if entry.kind == "MODEL" and not entry.attempt_kind
            }
        else:
            assert len(gateway.step_requests) == (3 if reviewed else 2)
        gateway.assert_complete()
    finally:
        await engine.dispose()


@pytest.mark.parametrize("planning", [False, True])
async def test_candidate_worker_executes_the_saved_pin_after_rollback(planning: bool) -> None:
    await run_candidate_turn(planning=planning)


@pytest.mark.parametrize("skills", [False, True])
async def test_adaptive_candidate_publishes_exact_draft_after_worker_wake(skills: bool) -> None:
    await run_candidate_turn(planning=True, adaptive=True, skills=skills)


async def test_adaptive_candidate_binds_question_after_worker_wake(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.modules.planning_runs.adapters import adaptive_mock

    def ask_manager(_: object) -> dict[str, object]:
        return {
            "question": {
                "id": "audience",
                "purpose": "DECISIVE",
                "text": "Who is the first audience?",
                "decision_impact": "Choose initial launch scope.",
                "blocking": True,
            }
        }

    monkeypatch.setattr(adaptive_mock, "adaptive_fixture", ask_manager)
    await run_candidate_turn(planning=True, adaptive=True, clarification=True)


async def test_scheduled_proposal_waits_for_dates_and_material_inputs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from test_planning_graph import load_fixture

    from app.modules.planning_runs.adapters import ai_runtime

    gateway = MockModelGateway(
        fixtures={},
        sequence_fixtures={
            "planning.en.intake": (
                {
                    "question": "When should the two weeks of training start?",
                    "start_date": None,
                    "start_source_index": None,
                    "relative_days": None,
                },
                {
                    "question": None,
                    "start_date": "2026-08-10",
                    "start_source_index": 1,
                    "relative_days": None,
                },
                {
                    "question": None,
                    "start_date": "2026-08-10",
                    "start_source_index": None,
                    "relative_days": None,
                },
            ),
            "planning.en.generate": (
                {"question": "Which days can the team train?", "proposal": None},
                {"question": None, "proposal": load_fixture("en")},
            ),
        },
    )

    def build_gateway(_: Settings) -> MockModelGateway:
        return gateway

    monkeypatch.setattr(ai_runtime, "build_model_gateway", build_gateway)
    await run_candidate_turn(planning=True, clarification=True)
    gateway.assert_complete()


async def run_candidate_turn(
    *,
    planning: bool,
    adaptive: bool = False,
    skills: bool = False,
    clarification: bool = False,
    interrupt: Callable[
        [AsyncEngine, AssistantJob, AssistantJobService, list[Exception]], Awaitable[None]
    ]
    | None = None,
    interrupt_resume: Callable[[AsyncEngine, UUID, UUID, AssistantJobService], Awaitable[None]]
    | None = None,
    lost_model_response: bool = False,
) -> None:
    from app.modules.assistant.adapters.adaptive_planning_goals import (
        AssistantAdaptivePlanning,
        PlanningReferences,
    )
    from app.modules.assistant.adapters.planning_card_actions import PlanningCardActionHandler
    from app.modules.assistant.adapters.tool_loop_runtime import (
        CandidateBackends,
        DriverAdmission,
        ToolLoopTurnExecutor,
        build_candidate_artifacts,
        register_candidate_specialists,
    )
    from app.modules.assistant.application.answer_preview import (
        AnswerPreviewFrame,
        AnswerPreviewScope,
    )
    from app.modules.planning_runs.adapters.draft_repository import build_draft_transaction_factory
    from app.modules.planning_runs.application.draft_service import PlanningDraftService
    from work_management_ai.model_gateway.answer_preview import current_answer_preview
    from work_management_ai.model_gateway.tool_contracts import ToolModelRequest, ToolModelResponse

    scheduled_clarification = clarification and not adaptive
    preamble = "I'll help you plan the training."
    planning_brief = (
        "I want four new Support employees to learn to receive, classify, and route tickets. "
        "By the end of week two, at least three must handle a sample correctly within 15 minutes."
        if scheduled_clarification
        else "Plan a customer launch this week"
    )
    organization_id, membership_id = uuid4(), uuid4()
    settings = Settings(
        environment="test",
        ai_provider="mock",
        ai_model="native-test",
        progressive_planning_enabled=not scheduled_clarification,
        adaptive_planning_enabled=adaptive,
        adaptive_planning_skills_enabled=skills,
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
            message=planning_brief if planning else "Hello",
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
                            "objective": "Create a Support training plan starting 2024-01-01"
                            if scheduled_clarification
                            else planning_brief,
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
            fixtures={
                (
                    "planning_agent.en.adaptive_goal_intake"
                    if adaptive
                    else "planning_agent.en.goal_intake"
                ): {"operation": "CREATE"}
            },
            usage_fixtures={
                key: ModelUsage(input_tokens=10, output_tokens=7),
                "planning_agent.en.goal_intake": ModelUsage(input_tokens=8, output_tokens=4),
            },
            tool_sequence_fixtures={
                key: steps[:1] if adaptive or scheduled_clarification else steps
            },
        )

        class StreamingGateway:
            async def generate_step[OutputT: BaseModel](
                self, request: ToolModelRequest[OutputT]
            ) -> ToolModelResponse[OutputT]:
                preview = current_answer_preview(request.response_schema)
                assert preview is not None
                await preview.append(0, "I'll help you")
                await preview.append(0, " plan the training.")
                return await gateway.generate_step(request)

        class PreviewPort:
            def __init__(self) -> None:
                self.frames: list[AnswerPreviewFrame] = []

            async def publish(self, frame: AnswerPreviewFrame) -> bool:
                self.frames.append(frame)
                return True

            def subscribe(
                self, scope: AnswerPreviewScope
            ) -> AbstractAsyncContextManager[AsyncIterator[AnswerPreviewFrame]]:
                raise AssertionError(f"unexpected preview subscription for {scope}")

        preview_port = PreviewPort()
        registry, _ = build_agent_registry()
        register_candidate_specialists(registry, retrieval_enabled=False)
        planning_version = (
            ("2.8.1" if skills else "2.0.0")
            if adaptive
            else next(
                item.version for item in artifacts.specialist_pins if item.reference == "planning"
            )
        )
        planning_entry = registry.resolve(AgentId.PLANNING, planning_version)
        planning_pin = VersionPin(
            reference="planning", version=planning_version, fingerprint=planning_entry.fingerprint
        )
        planning_transactions = PostgreSQLPlanningRunTransactionFactory(sessions)
        planning_runtime = PlanningAIRuntime(
            progressive_enabled=settings.progressive_planning_enabled, adaptive_enabled=adaptive
        )
        planning_runs = PlanningRunService(
            transaction_factory=planning_transactions, runtime=planning_runtime
        )
        proposals = ProposalService(
            transaction_factory=planning_transactions, runtime=planning_runtime
        )
        references = PlanningReferences(
            transactions=transactions,
            runs=planning_runs,
            drafts=PlanningDraftService(
                transaction_factory=build_draft_transaction_factory(
                    planning_transactions, runtime=planning_runtime
                )
            ),
            proposals=proposals,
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
                source_turns=PostgreSQLGoalSourceTurnReader(
                    session_factory=sessions, actor=candidate_actor, scope=scope
                ),
                adaptive_planning=AssistantAdaptivePlanning(actor, references, planning_runs),
            )
            delegate = DelegationAdapterV2(
                scope=scope,
                parent_agent_run_id=root_id,
                actor_role=candidate_actor.role.value,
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
                settings.model_copy(
                    update={
                        "orchestrator_driver": "legacy",
                        "adaptive_planning_enabled": False,
                        "adaptive_planning_skills_enabled": False,
                    }
                ),
                artifacts,
            ),
            artifacts=artifacts,
            gateway=StreamingGateway() if scheduled_clarification else gateway,
            backend_factory=backends,
            specialist_registry=registry,
            answer_preview=preview_port if scheduled_clarification else None,
            planning_cards=PlanningCardActionHandler(
                transactions=transactions,
                runs=planning_runs,
                drafts=references.drafts,
                proposals=proposals,
            ),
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
        await make_job_due(engine, organization_id, submitted.job.id)
        if interrupt is not None:
            await interrupt(engine, submitted.job, worker, unexpected)
        assert await worker.run_once(worker_id="candidate-test", organization_id=organization_id)
        assert not await worker.run_once(
            worker_id="candidate-test", organization_id=organization_id
        )
        if unexpected:
            raise unexpected[0]
        planning_worker = JobService(
            transaction_factory=planning_transactions,
            handlers=build_planning_job_handlers(
                settings, planning_transactions, actors, candidate_sessions=sessions
            ),
            organization_scopes={organization_id},
        )
        projection = AssistantProjectionService(transaction_factory=transactions)
        if planning:
            async with engine.connect() as connection:
                waiting = (
                    await connection.execute(
                        text("SELECT status, stop_reason FROM orchestration_runs WHERE id=:id"),
                        {"id": submitted.run.id},
                    )
                ).one()
            assert waiting.status == "RUNNING", waiting
            if scheduled_clarification:
                assert [frame.kind for frame in preview_port.frames] == ["append", "append"]
                assert "".join(frame.text or "" for frame in preview_port.frames) == preamble
                snapshot = await service.get_conversation(
                    actor=actor, conversation_id=conversation.conversation.id
                )
                assert [
                    block["text"]
                    for message in snapshot.messages
                    if message.role == "ASSISTANT"
                    for block in message.content_blocks
                    if block.get("kind") == "text"
                ] == [preamble]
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
            if skills:
                async with engine.connect() as connection:
                    started_version = await connection.scalar(
                        text(
                            "SELECT payload->>'planning_agent_version' FROM workflow_jobs "
                            "WHERE organization_id=:org AND job_type='planning.start'"
                        ),
                        {"org": organization_id},
                    )
                assert started_version == "2.8.1"
            # As with make_job_due, exercise an immediately claimable start job.
            async with engine.begin() as connection:
                await connection.execute(
                    text(
                        "UPDATE workflow_jobs SET "
                        "available_at=clock_timestamp()-interval '1 minute' "
                        "WHERE organization_id=:org AND job_type='planning.start' "
                        "AND status='QUEUED' AND attempt_count=0"
                    ),
                    {"org": organization_id},
                )
            assert await planning_worker.run_once("planning-test", organization_id)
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
            assert len(gateway.step_requests) == (
                1 if adaptive or scheduled_clarification else 2
            ) + (lost_model_response)
        if clarification:
            snapshot = await service.get_conversation(
                actor=actor, conversation_id=conversation.conversation.id
            )
            (question,) = (
                block
                for message in snapshot.messages
                for block in message.content_blocks
                if block.get("kind") == "question"
            )
            assert question["question"] == (
                "When should the two weeks of training start?"
                if scheduled_clarification
                else "Who is the first audience?"
            )
            context = question["response_context"]
            assert isinstance(context, dict)
            context = cast(dict[str, object], context)
            question_version = context["workflow_run_version"]
            assert type(question_version) is int
            if scheduled_clarification:
                assert all(
                    block.get("kind") != "proposal"
                    for message in snapshot.messages
                    for block in message.content_blocks
                )
            answer = (
                "Start on August 10, 2026."
                if scheduled_clarification
                else "The first audience is new customers."
            )
            resume = await service.post_message(
                actor=actor,
                conversation_id=conversation.conversation.id,
                message=answer,
                locale="en",
                card_action={
                    "kind": "PLANNING_INPUT",
                    "schema_version": "2.0",
                    "workflow_run_id": context["workflow_run_id"],
                },
                if_match_version=question_version,
                request_id="answer",
                idempotency_key="answer",
            )
            assert await worker.run_once(worker_id="answer-test", organization_id=organization_id)
            if unexpected:
                raise unexpected[0]
            async with engine.connect() as connection:
                workflow_job = await connection.scalar(
                    text(
                        "SELECT payload FROM workflow_jobs "
                        "WHERE organization_id=:org AND job_type='planning.resume'"
                    ),
                    {"org": organization_id},
                )
                assert workflow_job is not None
                assert workflow_job["manager_message"] == answer
                status = await connection.scalar(
                    text("SELECT status FROM orchestration_runs WHERE id=:id"),
                    {"id": resume.run.id},
                )
                assert status == "AWAITING_HUMAN"
            if scheduled_clarification:
                async with engine.begin() as connection:
                    workflow_id = UUID(str(context["workflow_run_id"]))
                    persisted_brief = await connection.scalar(
                        text("SELECT input_goal_text FROM workflow_runs WHERE id=:workflow"),
                        {"workflow": workflow_id},
                    )
                    assert persisted_brief == planning_brief
                    await connection.execute(
                        text(
                            "INSERT INTO workflow_checkpoints "
                            "(id, organization_id, workflow_run_id, node, sequence, state) "
                            "SELECT :id, organization_id, workflow_run_id, 'planning_agent', "
                            "sequence+1, state FROM workflow_checkpoints "
                            "WHERE organization_id=:org AND workflow_run_id=:workflow "
                            "ORDER BY sequence DESC LIMIT 1"
                        ),
                        {
                            "id": uuid4(),
                            "org": organization_id,
                            "workflow": workflow_id,
                        },
                    )
                assert await planning_worker.run_once("planning-test", organization_id)
                assert await projection.project_once(organization_id=organization_id)
                snapshot = await service.get_conversation(
                    actor=actor, conversation_id=conversation.conversation.id
                )
                (follow_up,) = (
                    block
                    for message in snapshot.messages
                    for block in message.content_blocks
                    if block.get("kind") == "question"
                    and block.get("question") == "Which days can the team train?"
                )
                assert all(
                    block.get("kind") != "proposal"
                    for message in snapshot.messages
                    for block in message.content_blocks
                )
                follow_up_context = cast(dict[str, object], follow_up["response_context"])
                assert follow_up_context["workflow_run_id"] == str(workflow_id)
                follow_up_version = follow_up_context["workflow_run_version"]
                assert type(follow_up_version) is int and follow_up_version > question_version
                await service.post_message(
                    actor=actor,
                    conversation_id=conversation.conversation.id,
                    message="Monday to Friday.",
                    locale="en",
                    card_action={
                        "kind": "PLANNING_INPUT",
                        "schema_version": "2.0",
                        "workflow_run_id": str(workflow_id),
                    },
                    if_match_version=follow_up_version,
                    request_id="calendar-answer",
                    idempotency_key="calendar-answer",
                )
                assert await worker.run_once(
                    worker_id="answer-test", organization_id=organization_id
                )
                if unexpected:
                    raise unexpected[0]
                assert await planning_worker.run_once("planning-test", organization_id)
                assert await projection.project_once(organization_id=organization_id)
                snapshot = await service.get_conversation(
                    actor=actor, conversation_id=conversation.conversation.id
                )
                (proposal,) = (
                    block
                    for message in snapshot.messages
                    for block in message.content_blocks
                    if block.get("kind") == "proposal"
                )
                assert proposal["workflow_run_id"] == context["workflow_run_id"]
                assert proposal["state"] == "READY_FOR_DECISION"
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
            if adaptive and not clarification:
                card = await connection.scalar(
                    text(
                        "SELECT block FROM assistant_messages m "
                        "CROSS JOIN LATERAL jsonb_array_elements(m.content_blocks) AS block "
                        "WHERE m.turn_id=:turn AND block->>'kind'='planning_draft'"
                    ),
                    {"turn": submitted.turn.id},
                )
                persisted = (
                    await connection.execute(
                        text(
                            "SELECT id, workflow_run_id, current_version_number "
                            "FROM planning_drafts WHERE organization_id=:org"
                        ),
                        {"org": organization_id},
                    )
                ).one()
                assert card is not None
                assert card["draft_id"] == str(persisted.id)
                assert card["workflow_run_id"] == str(persisted.workflow_run_id)
                assert card["draft_version"] == persisted.current_version_number == 1
            if planning:
                closed = await connection.scalar(
                    text("SELECT bool_and(closed) FROM orchestration_waits WHERE owner_run_id=:id"),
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
    from work_management_ai.model_gateway.chat_completions_tools import ChatCompletionsToolGateway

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
            gateway=ChatCompletionsToolGateway(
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


@pytest.mark.parametrize("driver", ["legacy", "tool_loop"])
async def test_same_card_action_routes_precisely_in_both_drivers(
    driver: Literal["legacy", "tool_loop"],
) -> None:
    from datetime import UTC, date, datetime, timedelta

    from app.modules.assistant.adapters.planning_card_actions import (
        BoundPlanningCardAction,
        PlanningCardActionHandler,
    )
    from app.modules.assistant.adapters.skill_policy import PostgreSQLSkillPolicy
    from app.modules.assistant.adapters.skill_release import WORK_AUTO_RELEASE
    from app.modules.assistant.adapters.tool_loop_runtime import (
        DriverAdmission,
        ToolLoopTurnExecutor,
        build_candidate_artifacts,
    )
    from app.modules.assistant.application.driver_admission import PinnedDriver
    from app.modules.assistant.domain.models import AgentRun, AssistantTurn
    from app.modules.planning_runs.adapters.draft_repository import build_draft_transaction_factory
    from app.modules.planning_runs.application.draft_service import PlanningDraftService
    from tests.test_planning_draft_api_integration import seed
    from tests.test_skill_policy_integration import SKILL, seed_operator
    from work_management_ai.schemas.adaptive_planning import PlanningDraftCandidate

    base = Settings(environment="test", ai_provider="mock", adaptive_planning_enabled=True)
    engine = create_database_engine(base)
    try:
        actor, workflow_id = await seed(engine, workflow_version="4.0.0")
        settings = Settings(
            environment="test",
            ai_provider="mock",
            adaptive_planning_enabled=True,
            orchestrator_driver=driver,
            orchestrator_tool_loop_organizations=(actor.organization_id,),
            orchestrator_investigation_organizations=(actor.organization_id,),
        )
        sessions = create_session_factory(engine)
        assistant = PostgreSQLAssistantTransactionFactory(sessions)
        planning = PostgreSQLPlanningRunTransactionFactory(sessions)
        runtime = PlanningAIRuntime()
        drafts = PlanningDraftService(
            transaction_factory=build_draft_transaction_factory(planning, runtime=runtime)
        )
        runs = PlanningRunService(transaction_factory=planning, runtime=runtime)
        proposals = ProposalService(transaction_factory=planning, runtime=runtime)
        receipt = await drafts.save_adaptive_candidate(
            actor=actor,
            run_id=workflow_id,
            candidate=PlanningDraftCandidate.model_validate(
                {
                    "schema_version": "planning-draft-candidate.v1",
                    "horizon_days": 7,
                    "objective": {
                        "value": "Course launch",
                        "status": "USER_STATED",
                        "source_refs": [f"brief:{workflow_id}"],
                    },
                    "deliverables": [
                        {
                            "id": "D",
                            "title": "Course",
                            "requiredness": "REQUIRED",
                            "acceptance_criteria": [
                                {"id": "C", "statement": "Course opens", "requiredness": "REQUIRED"}
                            ],
                        }
                    ],
                    "milestones": [
                        {
                            "id": "M",
                            "title": "Course opens",
                            "deliverable_ids": ["D"],
                            "target_day": 2,
                        }
                    ],
                    "work_items": [
                        {
                            "plan_item_id": "T",
                            "parent_id": "D",
                            "title": "Publish",
                            "kind": "TASK",
                            "maturity": "DETAILED",
                            "schedule": {"start_day": 0, "end_day": 2},
                            "estimated_effort_hours": 4,
                            "acceptance_criteria": [
                                {"id": "TC", "statement": "URL works", "requiredness": "REQUIRED"}
                            ],
                        }
                    ],
                }
            ),
            request_id="fixture",
            idempotency_key="fixture",
        )
        artifacts = build_candidate_artifacts()
        admission = DriverAdmission(settings, artifacts, demo_release_id=WORK_AUTO_RELEASE)
        policy = PostgreSQLSkillPolicy(assistant)
        await policy.configure(
            await seed_operator(sessions, actor),
            ref=SKILL.ref,
            expected_revision=0,
            release_id=WORK_AUTO_RELEASE,
            admit_new=True,
            reason_code="ENABLE",
        )
        service = AssistantService(
            skill_policy=policy,
            transaction_factory=assistant,
            planning_snapshot=PlanningSnapshot(),
            planning_drafts=drafts,
            orchestrator_version="1.0.0",
            orchestrator_fingerprint="legacy",
            driver_admission=admission,
        )
        conversation = await service.create_conversation(
            actor=actor, locale="en", title="Planning", request_id="conv", idempotency_key="conv"
        )
        conversation_id = conversation.conversation.id
        origin = await service.post_message(
            actor=actor,
            conversation_id=conversation_id,
            message="Plan course launch",
            locale="en",
            card_action=None,
            if_match_version=None,
            request_id="origin",
            idempotency_key="origin",
        )
        async with assistant(actor) as tx:
            await tx.repository.begin_orchestration(job=origin.job)
            await tx.repository.append_agent_run(
                run=AgentRun.create(
                    organization_id=actor.organization_id,
                    orchestration_run_id=origin.run.id,
                    agent_id="planning",
                    agent_version="2.0.0",
                    manifest_fingerprint="fixture",
                    capability="planning.create",
                    typed_input={},
                    budget={},
                    workflow_run_id=workflow_id,
                ).mark_running()
            )
            await tx.repository.append_assistant_blocks(
                job=origin.job,
                dedupe_key="draft",
                blocks=(
                    {
                        "kind": "planning_draft",
                        "workflow_run_id": str(workflow_id),
                        "draft_id": str(receipt.binding.draft_id),
                        "draft_version": 1,
                        "summary": "Course launch",
                        "state": "DRAFT_AVAILABLE",
                    },
                ),
            )
            await tx.repository.finish_orchestration(
                job=origin.job,
                status="COMPLETED",
                stop_reason="FIXTURE",
                safe_error_code=None,
            )
            await tx.commit()
        async with engine.begin() as connection:
            await connection.execute(
                text("UPDATE assistant_jobs SET status='COMPLETED' WHERE id=:id"),
                {"id": origin.job.id},
            )
        anchor = date.today() + timedelta(days=7)
        action = {
            "kind": "PLANNING_DRAFT_PREPARE",
            "schema_version": "2.0",
            "workflow_run_id": str(workflow_id),
            "draft_id": str(receipt.binding.draft_id),
            "draft_version": 1,
            "draft_fingerprint": receipt.binding.fingerprint,
            "anchor_date": anchor.isoformat(),
            "adaptive_scope": {
                "horizon_days": 7,
                "selected_item_ids": [str(receipt.id_mapping["T"])],
            },
        }
        submitted = await service.post_message(
            actor=actor,
            conversation_id=conversation_id,
            message="Prepare this draft",
            locale="en",
            card_action=action,
            if_match_version=1,
            request_id="prepare",
            idempotency_key="prepare",
        )
        assert ("driver_pin" in submitted.run.execution_plan) == (driver == "tool_loop")
        if driver == "tool_loop":
            assert (
                PinnedDriver.from_saved(origin.run.execution_plan["driver_pin"]).contract_version
                == "2.1"
            )
            assert (
                PinnedDriver.from_saved(submitted.run.execution_plan["driver_pin"]).contract_version
                == "2.0"
            )
        actors = CurrentActorService(SqlAlchemyAuthTransactionFactory(sessions))

        class NoModel:
            async def execute_job(self, **_: object) -> None:
                pytest.fail("verified Planning card must bypass model classification")

        gateway = MockModelGateway(fixtures={})

        class LoseFirstReceipt(PlanningCardActionHandler):
            lost = False

            async def _perform(
                self,
                actor: AuthenticatedActor,
                turn: AssistantTurn,
                job: AssistantJob,
                bound: BoundPlanningCardAction,
            ) -> tuple[dict[str, object], dict[str, object]]:
                result = await super()._perform(actor, turn, job, bound)
                if not self.lost:
                    self.lost = True
                    raise RuntimeError("lost response after committed prepare")
                return result

        worker_admission = DriverAdmission(
            settings.model_copy(
                update={
                    "orchestrator_driver": "legacy",
                    "adaptive_planning_enabled": False,
                }
            ),
            artifacts,
        )
        executor = ToolLoopTurnExecutor(
            sessions=sessions,
            transactions=assistant,
            actors=actors,
            admission=worker_admission,
            artifacts=artifacts,
            gateway=gateway,
            legacy=NoModel(),
            planning_cards=LoseFirstReceipt(
                transactions=assistant,
                runs=runs,
                drafts=drafts,
                proposals=proposals,
            ),
        )
        now = datetime.now(UTC)
        async with assistant(actor) as tx:
            claimed = await tx.repository.claim_job(
                organization_id=actor.organization_id,
                worker_id="card-test",
                now=now,
                lease_until=now + timedelta(seconds=60),
            )
            await tx.commit()
        assert claimed is not None and claimed.id == submitted.job.id
        with pytest.raises(RuntimeError, match="lost response"):
            await executor.execute_job(job=claimed, actor=actor)
        await executor.execute_job(job=claimed, actor=actor)
        await executor.execute_job(job=claimed, actor=actor)
        snapshot = await runs.get_workflow_run_snapshot(actor=actor, run_id=workflow_id)
        assert snapshot.proposal_version is not None
        review = snapshot.proposal_version.planning_review
        assert review is not None
        assert (review.binding, review.calendar_anchor, review.selected_item_ids) == (
            receipt.binding,
            anchor,
            (receipt.id_mapping["T"],),
        )
        assert sum(event.event_type == "proposal.ready" for event in snapshot.events) == 1
        transcript = await service.get_conversation(actor=actor, conversation_id=conversation_id)
        assert (
            sum(
                block.get("kind") == "planning_run"
                for message in transcript.messages
                if message.turn_id == submitted.turn.id
                for block in message.content_blocks
            )
            == 1
        )
        gateway.assert_complete()
    finally:
        await engine.dispose()


def _checkout_transport(
    monkeypatch: pytest.MonkeyPatch,
    settings: Settings,
    replies: tuple[dict[str, Any], ...],
    counts: list[int],
) -> Settings:
    """Use the real SDK and pinned offline assets, with no network or provider usage."""
    import json
    from pathlib import Path

    import httpx
    from pydantic import SecretStr

    from work_management_ai.model_gateway.deepseek_counter import ENDPOINT, MODEL, DeepSeekCounter

    assets = (
        settings.ai_deepseek_assets
        or Path.home() / ".cache" / "workagentive" / "deepseek-v4.1-flash-1017"
    )
    if not (assets / "tokenizer.json").is_file():
        pytest.skip("requires the verified DeepSeek 1017 assets")
    counter = DeepSeekCounter(assets)

    async def send(
        client: httpx.AsyncClient, request: httpx.Request, **kwargs: object
    ) -> httpx.Response:
        body = json.loads(request.content)
        assert body["provider"]["only"] == [ENDPOINT] and body["reasoning"]["effort"] == "low"
        assert "history_projection" not in str(body)
        count = counter.count({k: body[k] for k in ("model", "messages", "tools") if k in body})
        reply = replies[len(counts)]
        counts.append(count)
        message: dict[str, Any] = {"role": "assistant"}
        if "tool_call" in reply:
            call = reply["tool_call"]
            message["tool_calls"] = [
                dict(
                    id=call["call_id"],
                    type="function",
                    function=dict(
                        name=call["name"],
                        arguments=json.dumps(call["arguments"], ensure_ascii=False),
                    ),
                )
            ]
        else:
            observations = [
                json.loads(m["content"]) for m in body["messages"] if m["role"] == "tool"
            ]
            work = observations[1]["typed_output"]["evidence"]
            if len(replies) == 4:
                assert observations[2]["stop_reason"] == "STORED_RATIONALE_FALLBACK"
                assert observations[2]["typed_output"]["score"] == "72"
                assert len(work) in (23, 24)
            else:
                assert sum(row["fields"].get("score") == "72" for row in work) == 3
            message["content"] = reply["final"]["blocks"][0]["text"]
        return httpx.Response(
            200,
            request=request,
            json={
                "id": "chatcmpl-offline",
                "object": "chat.completion",
                "created": 0,
                "model": MODEL,
                "choices": [
                    {
                        "index": 0,
                        "message": message,
                        "finish_reason": "tool_calls" if "tool_calls" in message else "stop",
                    }
                ],
                "usage": {
                    "prompt_tokens": count,
                    "completion_tokens": 10,
                    "total_tokens": count + 10,
                },
            },
        )

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    return settings.model_copy(
        update=dict(
            ai_provider="openrouter",
            ai_model=MODEL,
            openrouter_api_key=SecretStr("offline"),
            openrouter_endpoint=ENDPOINT,
            openrouter_reasoning_by_policy={"native_tool_calling": "low"},
            ai_model_context_windows={f"openrouter:{MODEL}": 1_048_576},
            ai_deepseek_assets=assets,
        )
    )


@pytest.mark.parametrize(
    ("case", "measured"),
    [
        *((case, False) for case in ("work", "utf8", "scores", "board23", "board24")),
        *((case, True) for case in ("scores", "board23", "board24")),
        ("scores-large", False),
        ("board24-large", False),
    ],
)
async def test_checkout_history_publication(
    case: str, measured: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exercise v16 from admission through the persisted conversation read model."""
    from fixtures.checkout_history import ANSWER, CheckoutTurn, observe_projection

    from app.modules.assistant.adapters.tool_loop_runtime import (
        CandidateBackends,
        DriverAdmission,
        ToolLoopTurnExecutor,
        build_candidate_artifacts,
        build_native_gateway,
        register_candidate_specialists,
    )
    from work_management_ai.runtime.contracts import ContextReference
    from work_management_ai.runtime.manifests import GoalDirectedAgentManifest

    oversized = case.endswith("-large")
    case = case.removesuffix("-large")
    turn = CheckoutTurn(case)
    if oversized:
        turn.message += "ộ" * 3900
    org = uuid4()
    settings = Settings(
        environment="test",
        ai_provider="mock",
        orchestrator_driver="tool_loop",
        orchestrator_tool_loop_organizations=(org,),
        orchestrator_investigation_organizations=(org,),
    )
    counts: list[int] = []
    if measured:
        settings = _checkout_transport(monkeypatch, settings, turn.responses(), counts)
    succeeds = not oversized
    engine = create_database_engine(settings)
    try:
        actor = await seed_manager(engine, org, uuid4())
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
        conversation = await service.create_conversation(
            actor=actor,
            locale="vi",
            title="Checkout",
            request_id="create",
            idempotency_key="create",
        )
        cid = conversation.conversation.id
        submitted = await service.post_message(
            actor=actor,
            conversation_id=cid,
            message=turn.message,
            locale="vi",
            card_action=None,
            if_match_version=None,
            request_id="read",
            idempotency_key="read",
        )
        key = f"orchestrator.tool_loop:{submitted.run.id}"
        turn.objective_ref = uuid5(NAMESPACE_URL, f"candidate-objective:{submitted.turn.id}")
        gateway = MockModelGateway(fixtures={}, tool_sequence_fixtures={key: turn.responses()})
        transport = build_native_gateway(settings) if measured else gateway
        registry, _ = build_agent_registry()
        if case == "board23":
            from work_management_ai.runtime.session_history import HistoryDiagnostics, HistoryLimits

            recorder = PostgreSQLExecutionRecorder(
                transaction_factory=transactions, registry=registry, job=submitted.job
            )
            foreign = RunScope(
                organization_id=uuid4(),
                membership_id=actor.membership_id,
                conversation_id=cid,
                turn_id=submitted.turn.id,
                orchestration_run_id=submitted.run.id,
            )
            with pytest.raises(RuntimeError, match="ORCHESTRATOR_AGENT_RUN_SCOPE_MISMATCH"):
                recorder.observe_history(
                    foreign, HistoryDiagnostics(limits=HistoryLimits(), records=0)
                )
        register_candidate_specialists(registry, retrieval_enabled=False)
        pin = admission.select(actor, verified_action=False, continuation_source=None)
        assert pin is not None
        available: list[tuple[AgentId, str]] = []
        for p in pin.specialist_versions:
            agent = AgentId(p.reference)
            if agent == AgentId.RETRIEVE:
                continue
            manifest = registry.resolve(agent, p.version).manifest
            assert isinstance(manifest, GoalDirectedAgentManifest)
            available.append((agent, manifest.delegation_summary))

        async def backends(*args: object) -> CandidateBackends:
            return CandidateBackends(turn.backends, specialists=lambda _: tuple(sorted(available)))

        async def verify(current: AuthenticatedActor, ref: ContextReference) -> bool:
            return current.membership_id == actor.membership_id and ref in turn.allowed

        def new_worker() -> AssistantJobService:
            executor = ToolLoopTurnExecutor(
                sessions=sessions,
                transactions=transactions,
                actors=actors,
                admission=admission,
                artifacts=artifacts,
                gateway=transport,
                backend_factory=backends,
                specialist_registry=registry,
                reference_check=verify,
            )
            execution = AssistantExecutionService(actor_resolver=actors, runtime=executor)
            return AssistantJobService(
                transaction_factory=transactions,
                handler=execution.execute,
                organization_scopes={org},
            )

        check = (
            None
            if measured
            else observe_projection(monkeypatch, gateway, case, oversized=oversized)
        )
        params = {"org": org, "run": submitted.run.id, "job": submitted.job.id}
        root_query = text(
            "SELECT organization_id,status,usage,manifest_fingerprint FROM agent_runs "
            "WHERE orchestration_run_id=:run AND organization_id=:org AND agent_id='orchestrator'"
        )
        events_query = text(
            "SELECT e.event_id,e.fingerprint,p.fingerprint FROM orchestration_session_events e "
            "JOIN orchestration_session_payloads p ON e.payload_id=p.id "
            "AND p.organization_id=e.organization_id "
            "AND p.orchestration_run_id=e.orchestration_run_id "
            "WHERE e.orchestration_run_id=:run AND e.organization_id=:org ORDER BY e.sequence"
        )
        before = events = None
        intervals = text(
            "SELECT closed FROM orchestration_usage WHERE organization_id=:org "
            "AND orchestration_run_id=:run AND kind='INTERVAL' AND allocation_id IS NULL"
        )
        if oversized:
            import asyncio

            from app.modules.assistant.adapters.repository import PostgreSQLAssistantRepository

            async def interrupt(*args: object, **kwargs: object) -> None:
                raise asyncio.CancelledError

            with monkeypatch.context() as patch:
                if case == "board24":
                    # The root update ran, but the public message has not been inserted.
                    patch.setattr(
                        PostgreSQLAssistantRepository, "append_assistant_blocks", interrupt
                    )
                else:
                    # The transaction committed, but the job has not been acknowledged.
                    patch.setattr(AssistantJobService, "_settle", interrupt)
                with pytest.raises(asyncio.CancelledError):
                    await new_worker().run_once(worker_id="lost", organization_id=org)
            async with engine.begin() as conn:
                before = (await conn.execute(root_query, params)).one()
                assert (await conn.execute(intervals, params)).scalar_one() == (case == "scores")
                assert before.status == ("RUNNING" if case == "board24" else "FAILED")
                assert ("history_projection" in before.usage) == (case == "scores")
                events = (await conn.execute(events_query, params)).all()
                assert events
                await conn.execute(
                    text(
                        "UPDATE assistant_jobs SET lease_until=now()-interval '1 second' "
                        "WHERE organization_id=:org AND id=:job"
                    ),
                    params,
                )
                await conn.execute(
                    text(
                        "UPDATE orchestration_runtime_states "
                        "SET lease_until=now()-interval '1 second' "
                        "WHERE organization_id=:org AND orchestration_run_id=:run"
                    ),
                    params,
                )

        assert await new_worker().run_once(worker_id="checkout", organization_id=org)
        async with engine.connect() as conn:
            root = (await conn.execute(root_query, params)).one()
            assert root.organization_id == org
            assert root.status == ("COMPLETED" if succeeds else "FAILED")
            assert (await conn.execute(intervals, params)).scalar_one() is True
            if before is not None:
                assert before.manifest_fingerprint == root.manifest_fingerprint
                assert events == (await conn.execute(events_query, params)).all()
                if case == "scores":
                    assert root.usage == before.usage
            report = root.usage["history_projection"]
            if measured:
                assert report["method"] == "token_counter"
                assert len(counts) == len(turn.responses())
                assert report["dispatch"]["input_tokens"] == counts[-1]
                assert report["dispatch"]["effective_limit_tokens"] == 48000
                assert report["compacted_calls"] == 0
                assert report["effective_limit_bytes"] == 48000
            else:
                assert report["method"] == "byte_bound"
                assert report["effective_limit_bytes"] == 48000 - sum(
                    report[key]
                    for key in ("prompt_bytes", "schema_bytes", "repair_bytes", "framing_bytes")
                )
            assert report["work_bytes"] > 0
            assert (report["risk_bytes"] > 0) == case.startswith("board")
            if succeeds:
                assert report["omitted_evidence"] == 0
            if not succeeds:
                assert report["current"]["reasons"] == ["input_bytes"]
                assert report["compacted_calls"] == 1
                assert report["current"]["history_bytes"] > report["effective_limit_bytes"]
                assert report["status"] == "HISTORY_LIMIT"
            assert "Sao Mai" not in str(report) and str(org) not in str(report)
            assert all(
                "history_projection" not in request.model_dump_json()
                for request in gateway.step_requests
            )
        snapshot = await service.get_conversation(actor=actor, conversation_id=cid)
        (run,) = snapshot.orchestration_runs
        if check is not None:
            check()
        assert run.id == submitted.run.id
        assert pin.prompt_version == "orchestrator-tool-loop.v16"
        assert {
            p.reference: p.version
            for p in pin.specialist_versions
            if p.reference in ("risk", "work_intelligence")
        } == {"risk": "1.2.0", "work_intelligence": "1.5.0"}
        assert len(snapshot.messages) == 2
        (block,) = snapshot.messages[-1].content_blocks
        if succeeds:
            if not measured:
                gateway.assert_complete()
            assert block == {"kind": "text", "text": ANSWER}
        else:
            assert run.stop_reason == "HISTORY_LIMIT"
            assert run.safe_error_code == "ORCHESTRATOR_MANUAL_FALLBACK"
            assert block["kind"] == "safe_error" and block["code"] == "HISTORY_LIMIT"
            assert len(gateway.step_requests) == len(turn.responses()) - 1
    finally:
        await engine.dispose()


async def test_pinned_context_retry_after_admission_rollback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import json

    import httpx
    from pydantic import SecretStr

    from app.modules.assistant.adapters.tool_loop_runtime import (
        DriverAdmission,
        ToolLoopTurnExecutor,
        build_candidate_artifacts,
        build_native_gateway,
    )
    from app.modules.retrieval.adapters.transaction import RetrievalActivationPolicy
    from app.worker import build_worker_registry
    from work_management_ai.model_gateway.deepseek_counter import AUTO_1214

    org = uuid4()
    profile = AUTO_1214
    settings = Settings(
        environment="test",
        ai_provider="openrouter",
        ai_model=profile.model,
        openrouter_api_key=SecretStr("offline"),
        openrouter_endpoint="",
        openrouter_reasoning_by_policy={profile.policy: "low"},
        ai_model_context_windows={f"openrouter:{profile.model}": profile.window},
        orchestrator_driver="tool_loop",
        orchestrator_tool_loop_organizations=(org,),
        orchestrator_investigation_organizations=(org,),
        orchestrator_context_recovery_organizations=(org,),
        assistant_answer_preview_enabled=False,
    )
    bodies: list[bytes] = []

    async def send(
        client: httpx.AsyncClient, req: httpx.Request, **kwargs: object
    ) -> httpx.Response:
        bodies.append(req.content)
        if len(bodies) == 2:
            return httpx.Response(
                400,
                request=req,
                json={
                    "error": {
                        "code": 400,
                        "metadata": {"error_type": "context_length_exceeded"},
                        "message": "private",
                    }
                },
            )
        return httpx.Response(
            200,
            request=req,
            json={
                "object": "chat.completion",
                "id": "chatcmpl-test",
                "created": 0,
                "model": profile.model,
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {
                            "role": "assistant",
                            "content": "Earlier answer. " * 300
                            if len(bodies) == 1
                            else "A new answer.",
                        },
                    }
                ],
                "usage": {"prompt_tokens": 120, "completion_tokens": 22, "total_tokens": 142},
            },
        )

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    engine = create_database_engine(settings)
    try:
        actor = await seed_manager(engine, org, uuid4())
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
        saved = await service.create_conversation(
            actor=actor, locale="en", title="Recovery", request_id="new", idempotency_key="new"
        )
        conversation = saved.conversation.id
        rollback = settings.model_copy(update={"orchestrator_context_recovery_organizations": ()})
        registry, _ = build_worker_registry(RetrievalActivationPolicy(lambda: rollback).context())
        executor = ToolLoopTurnExecutor(
            sessions=sessions,
            transactions=transactions,
            actors=actors,
            admission=DriverAdmission(rollback, artifacts),
            specialist_registry=registry,
            artifacts=artifacts,
            gateway=build_native_gateway(rollback),
        )
        execution = AssistantExecutionService(actor_resolver=actors, runtime=executor)
        worker = AssistantJobService(
            transaction_factory=transactions, handler=execution.execute, organization_scopes={org}
        )
        for question in ("First topic", "Current objective"):
            submitted = await service.post_message(
                actor=actor,
                conversation_id=conversation,
                message=question,
                locale="en",
                card_action=None,
                if_match_version=None,
                request_id=question,
                idempotency_key=question,
            )
            pin = submitted.run.execution_plan["driver_pin"]
            assert isinstance(pin, dict) and pin["context_recovery"] == {
                "policy": "smaller-prompt-v1",
                "profile": profile.version,
            }
            assert await worker.run_once(worker_id="context-test", organization_id=org)
            snapshot = await service.get_conversation(actor=actor, conversation_id=conversation)
            assert snapshot.turns[-1].status.value == "COMPLETED"
        assert len(bodies) == 3 and len(bodies[2]) < len(bodies[1])
        assert json.loads(bodies[2])["messages"][-1]["content"] == "Current objective"
        async with engine.connect() as conn:
            rows = (
                await conn.execute(
                    text("""
                SELECT operation_id, attempt_parent, attempt_kind, closed FROM orchestration_usage
                WHERE organization_id=:org AND orchestration_run_id=:run AND kind='MODEL'
                ORDER BY attempt_parent NULLS FIRST
            """),
                    dict(org=org, run=submitted.run.id),
                )
            ).all()
        first, retry = rows
        assert first.closed and retry.closed and retry.attempt_kind == "RETRY"
        assert retry.attempt_parent == first.operation_id
    finally:
        await engine.dispose()
