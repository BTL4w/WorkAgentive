"""Decision identity, lease takeover and Work guidance on a real PostgreSQL ledger."""

import asyncio
import os
from dataclasses import replace
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from sqlalchemy import text

from app.core.database import create_session_factory
from app.modules.assistant.adapters.candidate_specialists import CandidateSpecialists
from app.modules.assistant.adapters.session_usage import PostgreSQLRunBudget
from app.modules.assistant.adapters.skill_decisions import PostgreSQLSkillDecisions
from app.modules.assistant.adapters.skill_policy import PostgreSQLSkillPolicy
from app.modules.assistant.adapters.skill_release import (
    WORK_ADAPTIVE_RELEASE,
    WORK_AGENT_PIN,
    WORK_AUTO_RELEASE,
    WORK_FORCED_RELEASE,
    WORK_GOAL_RELEASE,
    approved_release,
)
from app.modules.assistant.adapters.tool_loop_runtime import (
    DriverAdmission,
    ToolLoopTurnExecutor,
    build_candidate_artifacts,
)
from app.modules.assistant.adapters.transaction import PostgreSQLAssistantTransactionFactory
from app.modules.assistant.application.execution_service import AssistantExecutionService
from app.modules.assistant.application.job_service import AssistantJobService
from app.modules.assistant.domain.session import SessionError
from app.modules.identity.adapters.auth_repository import SqlAlchemyAuthTransactionFactory
from app.modules.identity.application.current_actor_service import CurrentActorService
from app.modules.retrieval.adapters.transaction import RetrievalActivationPolicy
from app.worker import build_worker_registry
from tests.test_orchestrator_session_log_integration import Journal
from tests.test_orchestrator_session_log_integration import journal as journal
from tests.test_skill_policy_integration import Pilot, seed_operator, submit_trial
from tests.test_skill_policy_integration import pilot as pilot
from work_management_ai.agents.orchestrator.tool_loop_contracts import ModelFinalResponse
from work_management_ai.agents.work_intelligence.investigation_skill import (
    WorkSkillTrial,
    work_skill_registry,
)
from work_management_ai.agents.work_intelligence.tests.test_skill_access import (
    gateway,
    investigation,
)
from work_management_ai.model_gateway.contracts import ModelUsage
from work_management_ai.model_gateway.mock import MockModelGateway
from work_management_ai.runtime.run_budget import (
    CandidateBudget,
    ChildAllocation,
    UsageReservation,
)
from work_management_ai.runtime.specialist_skills import load_verified
from work_management_ai.runtime.specialist_tool_loop import SpecialistLoopStop
from work_management_ai.runtime.tool_loop_contracts import ToolLoopUsage

pytestmark = [
    pytest.mark.integration,
    pytest.mark.asyncio,
    pytest.mark.skipif(os.getenv("RUN_POSTGRES_INTEGRATION") != "1", reason="requires PostgreSQL"),
]

RELEASE = approved_release(WORK_FORCED_RELEASE)
BINDING = RELEASE.bindings[0]
STEP = BINDING.operation
REF = BINDING.pins[0].ref


@pytest_asyncio.fixture
async def child(journal: Journal) -> tuple[CandidateBudget, UUID]:
    engine, sessions, actor, _, scope, lease, _, _ = journal
    policy = PostgreSQLSkillPolicy(PostgreSQLAssistantTransactionFactory(sessions))
    await policy.configure(
        await seed_operator(sessions, actor),
        ref=REF,
        expected_revision=0,
        release_id=WORK_FORCED_RELEASE,
        admit_new=True,
        reason_code="TEST",
    )
    run_id = investigation().run_id
    async with engine.begin() as conn:
        await conn.execute(
            text("""
            INSERT INTO agent_runs(id,organization_id,orchestration_run_id,agent_id,agent_version,
                manifest_fingerprint,capability,typed_input,budget,status)
            VALUES (:id,:org,:run,'work_intelligence','1.4.0',:fp,
                    'orchestration.goal','{}','{}','RUNNING')
        """),
            dict(
                id=run_id,
                org=scope.organization_id,
                run=scope.orchestration_run_id,
                fp=WORK_AGENT_PIN.fingerprint,
            ),
        )
    store = PostgreSQLRunBudget(sessions, actor)
    allocation = uuid4()
    await store.allocate_child(
        scope,
        ChildAllocation(
            allocation_id=allocation,
            allowance=ToolLoopUsage(
                total_model_requests=3, total_tool_calls=1, segments=1, active_seconds=180
            ),
        ),
        lease=lease,
    )
    interval = await store.reserve(
        scope, UsageReservation(kind="INTERVAL", allocation_id=allocation), lease=lease
    )
    return CandidateBudget(
        scope, lease, store, interval.reservation.operation_id, allocation
    ), run_id


def decisions(journal: Journal, child: tuple[CandidateBudget, UUID]) -> PostgreSQLSkillDecisions:
    _, sessions, actor, *_ = journal
    return PostgreSQLSkillDecisions(sessions, actor, *child, RELEASE)


async def takeover(
    journal: Journal, child: tuple[CandidateBudget, UUID]
) -> tuple[CandidateBudget, UUID]:
    engine, _, _, recorder, scope, _, _, job = journal
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE orchestration_runtime_states SET lease_until=now()-interval '1 second' "
                "WHERE orchestration_run_id=:id"
            ),
            {"id": scope.orchestration_run_id},
        )
    lease = await recorder.claim(scope, job_id=job, worker_id="worker-b", lease_seconds=60)
    # The full worker test below exercises the app_runtime takeover trigger.
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE orchestration_usage SET fence=:fence "
                "WHERE orchestration_run_id=:run AND operation_id=:interval"
            ),
            {
                "fence": lease.fencing_token,
                "run": scope.orchestration_run_id,
                "interval": child[0].interval_id,
            },
        )
    return replace(child[0], lease=lease), child[1]


async def test_claim_race_and_lost_lease(
    journal: Journal, child: tuple[CandidateBudget, UUID]
) -> None:
    a, b = decisions(journal, child), decisions(journal, child)
    claims = await asyncio.gather(a.claim(STEP, BINDING), b.claim(STEP, BINDING))
    assert sorted(c.status for c in claims) == ["BUSY", "OWNED"]
    other = decisions(journal, await takeover(journal, child))
    assert (await other.claim(STEP, BINDING)).status == "OWNED"
    with pytest.raises(SessionError, match="LEASE_LOST"):
        await a.claim(STEP, BINDING)


@pytest.mark.parametrize("reserved", [False, True])
async def test_retry_after_selection(
    journal: Journal, child: tuple[CandidateBudget, UUID], reserved: bool
) -> None:
    budget, run_id = child
    first = decisions(journal, child)
    trial = WorkSkillTrial(BINDING, True, first)
    if reserved:
        claim = await first.claim(STEP, BINDING)
        await budget.store.reserve(
            budget.scope,
            UsageReservation(
                kind="MODEL",
                operation_id=claim.reservation_id,
                allocation_id=budget.allocation_id,
                interval_id=budget.interval_id,
            ),
            lease=budget.lease,
        )
    else:
        await trial.select()
    retry = decisions(journal, await takeover(journal, child))
    if reserved:
        assert (await retry.claim(STEP, BINDING)).status == "FAILED"
        assert (await retry.claim(STEP, BINDING)).status == "FAILED"
        return
    replay = WorkSkillTrial(BINDING, True, retry)
    for _ in range(2):
        context = await replay.select()
        assert context.refs == (REF,)
        await replay.load(context, investigation().manifest)
    async with journal[0].connect() as conn:
        rows = (
            await conn.execute(
                text("SELECT status,typed_output FROM skill_invocations WHERE agent_run_id=:id"),
                {"id": run_id},
            )
        ).all()
        assert len(rows) == 1 and rows[0].status == "SUCCEEDED"
        assert set(rows[0].typed_output) == {"digest"}


@pytest.mark.parametrize("during_load", [False, True])
async def test_revoked_after_read(
    journal: Journal, child: tuple[CandidateBudget, UUID], during_load: bool
) -> None:
    _, sessions, actor, *_ = journal
    trial = WorkSkillTrial(BINDING, True, decisions(journal, child))
    context = await trial.select()
    receipt = await trial.port.begin_load(REF, "SKILL.md")
    if not during_load:
        await trial.load(context, investigation().manifest)
    policy = PostgreSQLSkillPolicy(PostgreSQLAssistantTransactionFactory(sessions))
    await policy.configure(
        await seed_operator(sessions, actor),
        ref=REF,
        expected_revision=1,
        release_id=WORK_FORCED_RELEASE,
        admit_new=False,
        blocked=True,
        reason_code="REVOKED",
    )
    with pytest.raises(SessionError, match="SKILL_REVOKED"):
        await trial.port.finish_load(receipt, "SUCCEEDED", "a" * 64)
    async with journal[0].connect() as conn:
        status = await conn.scalar(
            text("SELECT status FROM skill_invocations WHERE id=:id"), {"id": receipt}
        )
        assert status == ("REJECTED" if during_load else "SUCCEEDED")
    with pytest.raises(SessionError, match="SKILL_REVOKED"):
        await trial.select()
    with pytest.raises(SessionError, match="SKILL_REVOKED"):
        await trial.port.require_current((REF,))


@pytest.mark.parametrize(
    "stage",
    [
        "auto",
        "adaptive",
        "adaptive_response",
        "goal",
        "goal_response",
        "settled",
        "loading",
        "loaded",
        "revoke",
        "dispatch",
        "response",
        "claimed",
    ],
)
async def test_worker_restart_at_skill_boundary(
    pilot: Pilot, stage: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A second worker runs the actual pinned Work harness, never a second selection."""
    goal = stage in ("goal", "goal_response")
    adaptive = goal or stage in ("adaptive", "adaptive_response")
    if adaptive:
        stage = "loaded" if stage in ("adaptive", "goal") else "response"
    release_id = WORK_AUTO_RELEASE if stage == "auto" else WORK_FORCED_RELEASE
    if adaptive:
        release_id = WORK_GOAL_RELEASE if goal else WORK_ADAPTIVE_RELEASE
    await pilot.policy.configure(
        pilot.operator,
        ref=REF,
        expected_revision=0,
        release_id=release_id,
        admit_new=True,
        reason_code="ENABLE",
    )
    sessions = create_session_factory(pilot.engine)
    txs = PostgreSQLAssistantTransactionFactory(sessions)
    artifacts = build_candidate_artifacts()
    admission = DriverAdmission(pilot.settings, artifacts, demo_release_id=release_id)
    run, contract = await submit_trial(txs, pilot.actor, admission, pilot.policy)
    assert contract == "2.1"
    actors = CurrentActorService(SqlAlchemyAuthTransactionFactory(sessions))
    activation = RetrievalActivationPolicy(lambda: pilot.settings).context()
    registry, _ = build_worker_registry(activation, work_skill_candidate=True)
    model = MockModelGateway(
        fixtures={},
        tool_sequence_fixtures={
            f"orchestrator.tool_loop:{run}": (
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
                    "final": ModelFinalResponse.from_markdown("Which project?").model_dump(
                        mode="json"
                    )
                },
            )
        },
    )
    native = gateway()
    if adaptive:
        native = MockModelGateway(
            fixtures={
                "work_intelligence.en.step:1": {
                    "final": {
                        "question_kind": "RISK",
                        "sources": [],
                        "exhaustive": False,
                        "limitations": [],
                        "clarification_question": "Which project?",
                        "requested_handoff": None,
                    }
                }
            }
        )
    backends = CandidateSpecialists(
        sessions=sessions,
        registry=registry,
        tools=artifacts.tools,
        actors=actors,
        gateway=native,
        native_gateway=native,
        work=Mock(),
        planning=Mock(),
        assignment=Mock(),
        assignment_contexts=Mock(),
        daily_update=Mock(),
        daily_update_contexts=Mock(),
        risk=Mock(),
        recorded_risk=Mock(),
        reporting=Mock(),
        automation=Mock(),
        retrieval=None,
        activation=activation,
        timezone="UTC",
    )

    def worker() -> AssistantJobService:
        executor = ToolLoopTurnExecutor(
            sessions=sessions,
            transactions=txs,
            actors=actors,
            admission=admission,
            artifacts=artifacts,
            gateway=model,
            specialist_registry=registry,
            skill_policy=pilot.policy,
            backend_factory=backends.build,
        )
        return AssistantJobService(
            transaction_factory=txs,
            handler=AssistantExecutionService(actor_resolver=actors, runtime=executor).execute,
            organization_scopes={pilot.actor.organization_id},
        )

    boundary = {
        "settled": "settle",
        "auto": "settle",
        "loading": "begin_load",
        "loaded": "finish_load",
        "revoke": "finish_load",
        "dispatch": "dispatch",
        "response": "finish_request",
        "claimed": "claim",
    }[stage]
    method = getattr(PostgreSQLSkillDecisions, boundary)

    async def stop(*args: object, **kwargs: object) -> None:
        await method(*args, **kwargs)
        raise asyncio.CancelledError

    with monkeypatch.context() as patch:
        patch.setattr(PostgreSQLSkillDecisions, boundary, stop)
        with pytest.raises(asyncio.CancelledError):
            await worker().run_once(
                worker_id="worker-a", organization_id=pilot.actor.organization_id
            )
    assert len(native.step_requests) == int(stage == "response")
    async with pilot.engine.begin() as conn:
        assert await conn.scalar(
            text(
                "SELECT amount->>'total_tool_calls' FROM orchestration_usage "
                "WHERE orchestration_run_id=:run AND kind='POOL'"
            ),
            {"run": run},
        ) == ("24" if goal else "12")
        for table in ("assistant_jobs", "orchestration_runtime_states"):
            await conn.execute(
                text(
                    f"UPDATE {table} SET lease_until=now()-interval '1 second' "
                    "WHERE orchestration_run_id=:run AND lease_until IS NOT NULL"
                ),
                {"run": run},
            )
        first = (
            await conn.execute(
                text(
                    "SELECT decision,reservation_id FROM skill_decisions "
                    "WHERE orchestration_run_id=:run"
                ),
                {"run": run},
            )
        ).one()
    await pilot.policy.configure(
        pilot.operator,
        ref=REF,
        expected_revision=1,
        release_id=release_id,
        admit_new=False,
        blocked=stage == "revoke",
        reason_code="PAUSE",
    )
    with monkeypatch.context() as patch:
        if stage != "claimed":
            patch.setattr(
                PostgreSQLSkillDecisions,
                "settle",
                Mock(side_effect=AssertionError("selected twice")),
            )
        assert await worker().run_once(
            worker_id="worker-b", organization_id=pilot.actor.organization_id
        )
    async with pilot.engine.connect() as conn:
        row = (
            await conn.execute(
                text("""
            SELECT d.*, j.status AS job_status, j.safe_error_code AS job_error,
              (SELECT count(*) FROM skill_invocations i
                  WHERE i.agent_run_id=d.agent_run_id) AS loads
            FROM skill_decisions d JOIN assistant_jobs j ON j.id=d.job_id
            WHERE d.orchestration_run_id=:run"""),
                {"run": run},
            )
        ).one()
        if stage == "claimed":
            assert first.decision is None and row.decision["revision"] == 2
        else:
            assert (row.decision, row.reservation_id) == tuple(first)
        assert row.loads == (0 if stage == "auto" else 1)
        if stage in ("dispatch", "response", "revoke"):
            messages = (
                await conn.scalars(
                    text("""
                SELECT m.content_blocks FROM assistant_messages m
                JOIN assistant_jobs j ON j.organization_id=m.organization_id
                  AND j.turn_id=m.turn_id
                WHERE j.id=:job AND m.role='ASSISTANT'
            """),
                    {"job": row.job_id},
                )
            ).all()
            assert len(messages) == len(messages[0]) == 1
            assert messages[0][0]["kind"] == "safe_error"
        if stage in ("dispatch", "response"):
            assert row.safe_error_code == "SKILL_ATTEMPT_UNCERTAIN"
            assert len(native.step_requests) == int(stage == "response") and len(row.requests) == 1
            assert row.job_status == "COMPLETED", row.job_error
            assert (
                await conn.scalar(
                    text("SELECT stop_reason FROM agent_runs WHERE id=:id"),
                    {"id": row.agent_run_id},
                )
                == "SKILL_ATTEMPT_UNCERTAIN"
            )
            assert len(model.step_requests) == 1
            return
        if stage == "revoke":
            assert row.job_error == "SKILL_REVOKED"
            assert not native.step_requests and not row.requests and len(model.step_requests) == 1
            return
        assert row.job_status == "COMPLETED", row.job_error
        assert len(native.step_requests) == len(row.requests) == 1
        request = row.requests[0]
        assert request["status"] == "SUCCEEDED"
        assert (
            set(request["digests"])
            == set(row.decision["accepted_refs"])
            == (set() if stage == "auto" else {REF})
        )
        (block,) = load_verified(BINDING, (REF,), work_skill_registry())
        system = native.step_requests[0].items[0].content
        assert isinstance(system, str)
        assert system.count(block.text) == (0 if stage == "auto" else 1)
        if stage != "auto":
            assert request["digests"][REF] == block.digest
        assert block.text not in str(row.requests)
        assert "Which project?" not in str(row.requests)
        assert (
            await conn.scalar(
                text(
                    "SELECT count(*) FROM orchestration_usage WHERE orchestration_run_id=:run "
                    "AND kind='MODEL' AND closed AND allocation_id IS NOT NULL"
                ),
                {"run": run},
            )
            == 1
        )


@pytest.mark.parametrize("status", ["REJECTED", "FAILED"])
async def test_load_failure_is_terminal(
    journal: Journal,
    child: tuple[CandidateBudget, UUID],
    status: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    trial = WorkSkillTrial(BINDING, True, decisions(journal, child))
    context = await trial.select()
    failure = ValueError if status == "REJECTED" else OSError
    with monkeypatch.context() as patch:
        patch.setattr(
            "work_management_ai.agents.work_intelligence.investigation_skill.load_verified",
            Mock(side_effect=failure("private")),
        )
        with pytest.raises(SpecialistLoopStop, match="WORK_SKILL_UNAVAILABLE"):
            await trial.load(context, investigation().manifest)
    with pytest.raises(SessionError, match="SKILL_LOAD_FAILED"):
        await trial.load(context, investigation().manifest)
    async with journal[0].connect() as conn:
        row = (
            await conn.execute(
                text(
                    "SELECT status,safe_error_code,typed_output "
                    "FROM skill_invocations WHERE agent_run_id=:run"
                ),
                {"run": child[1]},
            )
        ).one()
        assert tuple(row) == (status, "SKILL_LOAD_" + status, None)


async def test_dispatch_requires_receipt_but_allows_omission(
    journal: Journal, child: tuple[CandidateBudget, UUID]
) -> None:
    budget, run_id = child
    port = decisions(journal, child)
    trial = WorkSkillTrial(BINDING, True, port)
    context = await trial.select()
    reservation = UsageReservation(
        kind="MODEL", allocation_id=budget.allocation_id, interval_id=budget.interval_id
    )
    attempt = await budget.store.reserve(budget.scope, reservation, lease=budget.lease)
    with pytest.raises(SessionError, match="SKILL_RECEIPT_MISMATCH"):
        await port.dispatch(reservation.operation_id, (REF,))
    await trial.load(context, investigation().manifest)
    await port.dispatch(reservation.operation_id, ())
    with pytest.raises(SessionError, match="SKILL_REQUEST_INVALID"):
        await port.dispatch(reservation.operation_id, ())
    usage = ModelUsage(25, 5, cost_usd=0.001)
    await budget.store.settle(budget.scope, attempt, usage)
    await port.finish_request(reservation.operation_id, usage, "MODEL_INVALID_OUTPUT")
    async with journal[0].connect() as conn:
        requests = await conn.scalar(
            text("SELECT requests FROM skill_decisions WHERE agent_run_id=:run"), {"run": run_id}
        )
        assert requests and requests[0]["digests"] == {}
        assert requests[0]["status"] == "FAILED"
        assert requests[0]["safe_code"] == "MODEL_INVALID_OUTPUT"
        assert requests[0]["usage"] == {"input_tokens": 25, "output_tokens": 5, "cost_usd": 0.001}


async def test_reject_wrong_child_catalog_and_tenant(
    journal: Journal, child: tuple[CandidateBudget, UUID]
) -> None:
    budget, _ = child
    with pytest.raises(SessionError, match="SKILL_SCOPE_MISMATCH"):
        await decisions(journal, (budget, uuid4())).claim(STEP, BINDING)
    port = decisions(journal, child)
    with pytest.raises(SessionError, match="SKILL_SCOPE_MISMATCH"):
        await port.claim(STEP, BINDING.model_copy(update={"catalog_sha256": "0" * 64}))
    await port.claim(STEP, BINDING)
    factory = PostgreSQLAssistantTransactionFactory(journal[1])
    async with factory(uuid4()) as tx:
        assert (
            await tx.session.scalar(
                text("SELECT count(*) FROM skill_decisions WHERE agent_run_id=:run"),
                {"run": child[1]},
            )
            == 0
        )
