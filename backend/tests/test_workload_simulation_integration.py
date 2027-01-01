"""Real PostgreSQL policy and aggregation for a cross-project weekly workload."""

import os
from datetime import UTC, datetime
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from sqlalchemy import text

from app.core.config import Settings
from app.core.database import create_database_engine, create_session_factory
from app.modules.assistant.adapters.adaptive_planning_goals import AssistantAdaptivePlanning
from app.modules.identity.domain.auth import AuthenticatedActor
from app.modules.people_capacity.adapters.simulation import SimulationRepository
from app.modules.people_capacity.application.simulation_service import SimulationService
from tests.test_orchestrator_tool_loop_worker_integration import seed_manager
from work_management_ai.agents.planning.adaptive import AdaptivePlanningHarness
from work_management_ai.model_gateway.mock import MockModelGateway
from work_management_ai.runtime.contracts import (
    ActorReference,
    AgentBudget,
    AgentHandoffV2,
    AgentId,
    ContextReference,
    DelegationBrief,
    InteractionOutcome,
    ResolvedActorContext,
)
from work_management_ai.tools.planning.exploration import ExplorationInput, ExplorationScope
from work_management_ai.tools.planning.simulation import SimulationInput, SimulationMove

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(os.getenv("RUN_POSTGRES_INTEGRATION") != "1", reason="requires PostgreSQL"),
]


async def _check_planning_read(
    service: SimulationService,
    actor: AuthenticatedActor,
    ref: ContextReference,
    request: SimulationInput,
) -> None:
    runs = AsyncMock()
    app = AssistantAdaptivePlanning(actor, Mock(), runs, Mock(), service)
    original = "Nếu chuyển Review của Launch sang tuần kế tiếp thì có quá tải không?"
    resolver = AsyncMock()
    resolver.resolve.return_value = ResolvedActorContext(
        organization_id=actor.organization_id,
        membership_id=actor.membership_id,
        role="MANAGER",
        is_active=True,
    )
    turns = AsyncMock()
    turns.read.return_value = original
    access = AsyncMock()
    harness = AdaptivePlanningHarness(
        model_gateway=MockModelGateway(
            fixtures={
                "planning_agent.vi.adaptive_goal_intake": {
                    "operation": None,
                    "simulate_week_moves": request.model_dump(mode="json"),
                }
            }
        ),
        actor_resolver=resolver,
        access=access,
        source_turns=turns,
        application=app,
        manifest_file="agent.adaptive-skills.v6-local.yaml",
    )
    handoff = AgentHandoffV2(
        orchestration_run_id=uuid4(),
        parent_agent_run_id=uuid4(),
        target_agent_id=AgentId.PLANNING,
        target_agent_version="2.6.1",
        brief=DelegationBrief(objective=original, expected_result="So sánh tải"),
        context_references=(ref,),
        actor=ActorReference(
            organization_id=actor.organization_id, membership_id=actor.membership_id
        ),
        source_turn_ref=uuid4(),
        locale="vi",
        timezone="Asia/Ho_Chi_Minh",
        budget=AgentBudget(
            max_model_attempts=1, max_iterations=1, max_tool_calls=1, timeout_seconds=15
        ),
        step_id="simulate",
        idempotency_key=str(uuid4()),
    )
    result = await harness.run(handoff)
    assert result.interaction_outcome == InteractionOutcome.RESULT_READY
    assert result.tool_calls_used == result.model_attempts_used == 1
    assert not runs.mock_calls and not result.proposed_actions
    assert result.evidence == (ref,)
    assert "0 → 4" in str(result.typed_output["public_summary"])


@pytest.mark.asyncio
async def test_simulation_preserves_unrelated_load_and_checks_version_and_access() -> None:
    engine = create_database_engine(Settings(environment="test"))
    org, member, project, other, w1, w2, extra, task, hidden = (uuid4() for _ in range(9))
    try:
        actor = await seed_manager(engine, org, member)
        foreign = await seed_manager(engine, uuid4(), uuid4())
        params = dict(org=org, m=member, p=project, q=other, a=w1, b=w2, c=extra, t=task, h=hidden)
        async with engine.begin() as conn:
            for sql in (
                """INSERT INTO projects (id,organization_id,name,created_by_membership_id,
                updated_by_membership_id) VALUES (:p,:org,'Launch',:m,:m),
                (:q,:org,'Other',:m,:m)""",
                """INSERT INTO project_weeks (id,organization_id,project_id,week_number,
                start_date,end_date,objective,created_by_membership_id,updated_by_membership_id)
                VALUES (:a,:org,:p,1,'2027-01-04','2027-01-10','First',:m,:m),
                (:b,:org,:p,2,'2027-01-11','2027-01-17','Second',:m,:m),
                (:c,:org,:q,1,'2027-01-11','2027-01-17','Other',:m,:m)""",
                """INSERT INTO tasks (id,organization_id,project_id,project_week_id,title,
                assignee_membership_id,estimated_effort_hours,status,
                created_by_membership_id,updated_by_membership_id)
                VALUES (:t,:org,:p,:a,'Review',:m,6,'TO_DO',:m,:m),
                (:h,:org,:q,:c,'Other work',:m,30,'IN_PROGRESS',:m,:m)""",
                """INSERT INTO capacity_entries (id,organization_id,membership_id,
                kind,hours,effective_from,effective_to)
                VALUES (gen_random_uuid(),:org,:m,'DEFAULT',32,'2027-01-01','2027-12-31')""",
            ):
                await conn.execute(text(sql), params)
        ref = ContextReference(
            reference_id=uuid4(),
            organization_id=org,
            resource_type="project",
            resource_id=project,
            version=1,
            observed_at=datetime.now(UTC),
        )
        request = SimulationInput(
            project_ref=ref.reference_id,
            baseline_version=1,
            moves=(SimulationMove(task_title="Review", target_week="NEXT"),),
        )
        service = SimulationService(SimulationRepository(create_session_factory(engine)))
        await _check_planning_read(service, actor, ref, request)
        result = await service.compare(actor=actor, ref=ref, request=request)
        assert result is not None
        assert [(c.before, c.after, c.overload_after) for c in result.changes] == [
            (6, 0, 0),
            (30, 36, 4),
        ]
        assert str(hidden) not in result.model_dump_json()
        assert "Assistant, tuần 1" in result.summary(True)
        assert "Assistant, week 2" in result.summary(False)
        assert "0 → 4" in result.summary(vi=True)
        discovery = ExplorationInput(
            scope=ExplorationScope(project_ref=ref.reference_id, baseline_version=1, source_week=1),
            options=(),
        )
        first = await service.explore(actor=actor, ref=ref, request=discovery)
        assert first and not first.candidates and not first.incomplete
        assert await service.explore(actor=foreign, ref=ref, request=discovery) is None
        async with engine.begin() as conn:
            await conn.execute(
                text("""INSERT INTO tasks (id,organization_id,project_id,project_week_id,title,
                assignee_membership_id,estimated_effort_hours,status,
                created_by_membership_id,updated_by_membership_id)
                VALUES (gen_random_uuid(),:org,:p,:a,'Import',:m,39,'TO_DO',:m,:m)"""),
                params,
            )
        baseline = await service.explore(actor=actor, ref=ref, request=discovery)
        assert baseline and len(baseline.candidates) == 2
        assert (
            "Other work" not in baseline.model_dump_json()
            and str(hidden) not in baseline.model_dump_json()
        )
        assert baseline.loads[0].display_name == "Assistant"
        assert baseline.loads[0].source == 45 and baseline.loads[0].target == 30
        indices = {c.title: c.index for c in baseline.candidates}
        query = ExplorationInput(
            scope=discovery.scope,
            baseline_fingerprint=baseline.baseline_fingerprint,
            options=((indices["Review"],), (indices["Import"],), tuple(indices.values())),
        )
        compared = await service.explore(actor=actor, ref=ref, request=query)
        assert compared and [
            (t.overload_before, t.overload_after, t.new_target_overload) for t in compared.trials
        ] == [(13, 11, 4), (13, 37, 37), (13, 43, 43)]
        assert (
            await service.explore(
                actor=actor, ref=ref, request=query.model_copy(update={"options": ((3,),)})
            )
            is None
        )
        async with engine.begin() as conn:
            assert (
                await conn.scalar(
                    text("SELECT count(*) FROM tasks WHERE project_week_id=:a"), params
                )
                == 2
            )
            await conn.execute(
                text(
                    "UPDATE tasks SET estimated_effort_hours=38 "
                    "WHERE project_id=:p AND title='Import'"
                ),
                params,
            )
        assert await service.explore(actor=actor, ref=ref, request=query) is None
        assert result.checks[0].deadline == "UNKNOWN"
        async with engine.begin() as conn:
            await conn.execute(text("UPDATE tasks SET due_date='2027-01-10' WHERE id=:t"), params)
        late = await service.compare(actor=actor, ref=ref, request=request)
        assert late and late.checks[0].deadline == "LATE"
        assert "trễ hạn" in late.summary(True)
        fresh = await service.explore(actor=actor, ref=ref, request=discovery)
        assert fresh and fresh.baseline_fingerprint != baseline.baseline_fingerprint
        async with engine.begin() as conn:
            await conn.execute(
                text("""INSERT INTO task_dependencies
                (id,organization_id,predecessor_task_id,successor_task_id,
                 created_by_membership_id,updated_by_membership_id)
                SELECT gen_random_uuid(),:org,:t,id,:m,:m FROM tasks
                WHERE project_id=:p AND title='Import'"""),
                params,
            )
        stale = query.model_copy(update={"baseline_fingerprint": fresh.baseline_fingerprint})
        assert await service.explore(actor=actor, ref=ref, request=stale) is None
        linked = await service.compare(actor=actor, ref=ref, request=request)
        assert linked and linked.checks[0].blocks == 1
        assert "Import" not in linked.model_dump_json()
        updated = await service.explore(actor=actor, ref=ref, request=discovery)
        assert updated
        batch = await service.explore(
            actor=actor,
            ref=ref,
            request=query.model_copy(update={"baseline_fingerprint": updated.baseline_fingerprint}),
        )
        assert batch and batch.trials[0].checks[0].blocks == 1
        assert all(c.uncertain_links == 1 for c in batch.trials[2].checks)
        assert not any(trial.eligible for trial in batch.trials)
        repeated = request.model_copy(update={"moves": request.moves * 2})
        assert await service.compare(actor=actor, ref=ref, request=repeated) is None
        unavailable = request.model_copy(
            update={"moves": (SimulationMove(task_title="Other work", target_week=2),)}
        )
        assert await service.compare(actor=actor, ref=ref, request=unavailable) is None
        assert (
            await service.compare(
                actor=foreign,
                ref=ref.model_copy(update={"organization_id": foreign.organization_id}),
                request=request,
            )
            is None
        )
        async with engine.begin() as conn:
            assert (
                await conn.scalar(text("SELECT project_week_id FROM tasks WHERE id=:t"), params)
                == w1
            )
            await conn.execute(
                text("UPDATE capacity_entries SET hours=40 WHERE organization_id=:org"), params
            )
        changed = await service.compare(actor=actor, ref=ref, request=request)
        assert changed and changed.changes[1].overload_after == 0
        assert changed.baseline_fingerprint != result.baseline_fingerprint
        async with engine.begin() as conn:
            await conn.execute(
                text("UPDATE tasks SET estimated_effort_hours=NULL WHERE id=:h"), params
            )
        partial = await service.compare(actor=actor, ref=ref, request=request)
        assert partial and partial.changes[1].unknown_after == 1
        assert partial.changes[1].overload_after is None
        assert "?" in partial.summary(vi=True)
        # Review -> Import -> Gate -> out-of-project. Only Review is selected.
        gate = uuid4()
        async with engine.begin() as conn:
            for sql in (
                """INSERT INTO tasks (id,organization_id,project_id,project_week_id,title,
                assignee_membership_id,estimated_effort_hours,status,
                created_by_membership_id,updated_by_membership_id)
                VALUES (:gate,:org,:p,:b,'Gate',:m,1,'TO_DO',:m,:m)""",
                """INSERT INTO task_dependencies
                (id,organization_id,predecessor_task_id,successor_task_id,
                 created_by_membership_id,updated_by_membership_id)
                SELECT gen_random_uuid(),:org,id,:gate,:m,:m FROM tasks
                WHERE project_id=:p AND title='Import'""",
                """INSERT INTO task_dependencies
                (id,organization_id,predecessor_task_id,successor_task_id,
                 created_by_membership_id,updated_by_membership_id)
                VALUES (gen_random_uuid(),:org,:gate,:h,:m,:m)""",
            ):
                await conn.execute(text(sql), {**params, "gate": gate})
        chain = await service.compare(actor=actor, ref=ref, request=request)
        assert chain and chain.checks[0].checked_links == 3
        assert chain.checks[0].uncertain_links == 1
        assert all(
            v not in chain.model_dump_json() for v in ("Gate", "Other work", str(hidden), str(gate))
        )
        async with engine.begin() as conn:
            await conn.execute(
                text("UPDATE tasks SET due_date='2027-01-15' WHERE id=:g"), {"g": gate}
            )
        edited = await service.compare(actor=actor, ref=ref, request=request)
        assert edited and edited.baseline_fingerprint != chain.baseline_fingerprint
        async with engine.begin() as conn:
            await conn.execute(text("UPDATE tasks SET status='DONE' WHERE id=:g"), {"g": gate})
        completed = await service.compare(actor=actor, ref=ref, request=request)
        assert completed and completed.checks[0].checked_links == 1
        async with engine.begin() as conn:
            await conn.execute(text("UPDATE memberships SET role='EMPLOYEE' WHERE id=:m"), params)
        assert await service.explore(actor=actor, ref=ref, request=discovery) is None
        assert await service.compare(actor=actor, ref=ref, request=request) is None
        async with engine.begin() as conn:
            await conn.execute(text("UPDATE memberships SET role='MANAGER' WHERE id=:m"), params)
            await conn.execute(text("UPDATE projects SET version=2 WHERE id=:p"), params)
        assert await service.explore(actor=actor, ref=ref, request=discovery) is None
        assert await service.compare(actor=actor, ref=ref, request=request) is None
    finally:
        await engine.dispose()
