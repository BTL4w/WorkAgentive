"""Characterize the actor and project boundaries before enabling parallel delegation."""

import os
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text

from app.core.config import Settings
from app.core.database import create_database_engine, create_session_factory
from app.modules.assistant.adapters.agent_runtime import build_agent_registry
from app.modules.assistant.adapters.work_tools import WorkToolExecutor
from app.modules.identity.adapters.auth_repository import SqlAlchemyAuthTransactionFactory
from app.modules.identity.adapters.current_actor import CurrentActorResolver
from app.modules.identity.application.current_actor_service import CurrentActorService
from app.modules.work.adapters.project_repository import SqlAlchemyProjectTransactionFactory
from app.modules.work.adapters.task_repository import SqlAlchemyTaskTransactionFactory
from app.modules.work.application.project_service import ProjectService
from app.modules.work.application.task_service import TaskService
from app.modules.work.planning.adapters.manual_repository import (
    SqlAlchemyManualPlanningTransactionFactory,
)
from app.modules.work.planning.application.manual_service import ManualPlanningService
from tests.parallel_t0 import seed
from tests.test_orchestrator_tool_loop_worker_integration import seed_manager
from work_management_ai.agents.work_intelligence.investigation_skill import GOAL_WORK_MANIFEST
from work_management_ai.agents.work_intelligence.tool_loop import (
    WorkInvestigation,
)
from work_management_ai.runtime.contracts import (
    ActorReference,
    AgentBudget,
    AgentHandoffV2,
    ContextReference,
    DelegationBrief,
    JsonValue,
    ToolExecutionRequest,
    ToolExecutionResult,
)
from work_management_ai.runtime.manifests import GoalDirectedAgentManifest, load_yaml_resource


@pytest.mark.integration
@pytest.mark.asyncio
@pytest.mark.skipif(os.getenv("RUN_POSTGRES_INTEGRATION") != "1", reason="requires PostgreSQL")
async def test_work_project_scope_and_backend_boundary() -> None:
    engine = create_database_engine(Settings(environment="test"))
    try:
        actor = await seed_manager(engine, uuid4(), uuid4())
        sessions = create_session_factory(engine)
        ids = await seed(engine, sessions, actor, "BC")
        ids.update(await seed(engine, sessions, await seed_manager(engine, uuid4(), uuid4()), "X"))
        edge = uuid4()
        async with engine.begin() as c:
            await c.execute(
                text("""
                INSERT INTO task_dependencies
                (id,organization_id,predecessor_task_id,successor_task_id,
                 created_by_membership_id,updated_by_membership_id)
                VALUES (:id,:org,:src,:dst,:m,:m)
            """),
                dict(
                    id=edge,
                    org=actor.organization_id,
                    src=ids["C1"],
                    dst=ids["C2"],
                    m=actor.membership_id,
                ),
            )
        backend = WorkToolExecutor(
            actor_resolver=CurrentActorResolver(
                CurrentActorService(SqlAlchemyAuthTransactionFactory(sessions))
            ),
            tool_registry=build_agent_registry()[1],
            task_service=TaskService(SqlAlchemyTaskTransactionFactory(sessions)),
            project_service=ProjectService(SqlAlchemyProjectTransactionFactory(sessions)),
            planning_service=ManualPlanningService(
                SqlAlchemyManualPlanningTransactionFactory(sessions)
            ),
        )
        manifest = load_yaml_resource(
            "work_management_ai.agents.work_intelligence",
            GOAL_WORK_MANIFEST,
            GoalDirectedAgentManifest,
        )
        principal = ActorReference(
            organization_id=actor.organization_id, membership_id=actor.membership_id
        )
        project = ContextReference(
            reference_id=uuid4(),
            organization_id=actor.organization_id,
            resource_type="PROJECT",
            resource_id=ids["B"],
            version=1,
            observed_at=datetime.now(UTC),
        )
        handoff = AgentHandoffV2(
            actor=principal,
            target_agent_id=manifest.agent.id,
            target_agent_version=manifest.agent.version,
            context_references=(project,),
            locale="en",
            timezone="Asia/Ho_Chi_Minh",
            source_turn_ref=uuid4(),
            parent_agent_run_id=uuid4(),
            orchestration_run_id=uuid4(),
            step_id="work",
            idempotency_key=str(uuid4()),
            brief=DelegationBrief(objective="Review Pilot B", expected_result="Task evidence"),
            budget=AgentBudget(max_iterations=3, max_tool_calls=8, timeout_seconds=90),
        )
        work = WorkInvestigation(handoff, manifest, backend, None, None)

        async def read(tool: str, **args: JsonValue) -> ToolExecutionResult:
            result = await backend.execute(
                ToolExecutionRequest(
                    agent_run_id=work.run_id,
                    tool_id="work." + tool,
                    tool_version="1.0.0",
                    call_id=str(uuid4()),
                    actor=principal,
                    typed_input=args,
                    idempotency_key=str(uuid4()),
                )
            )
            assert result.status == "SUCCEEDED"
            return result

        b, c_id, x = (str(ids[key]) for key in "BCX")
        for tool in ("search_tasks", "read_project_tasks", "read_project_dependencies"):
            assert work.target_in_scope("work." + tool, {"project_id": b})
            assert not work.target_in_scope("work." + tool, {"project_id": c_id})
        assert not work.target_in_scope("work.read_my_tasks", {})
        assert not work.target_in_scope("work.read_dependency_graph", {"task_id": str(ids["C1"])})
        visible: set[UUID] = set()
        for page in (1, 2):
            result = await read("read_project_tasks", project_id=b, page=page, limit=1)
            visible.update(r.resource_id for r in result.evidence)
            assert result.typed_output["next_page"] == (2 if page == 1 else None)
        assert visible == {ids["B1"], ids["B2"]}
        assert not (await read("search_tasks", project_id=b, title="C1")).evidence
        for tool in ("read_project_tasks", "search_tasks"):
            hidden = await read(
                tool, project_id=x, **({"title": "X1"} if tool == "search_tasks" else {})
            )
            assert hidden.typed_output["resolution"] == "NOT_FOUND" and not hidden.evidence
        assert not (await read("read_project_dependencies", project_id=b)).evidence
        # T0 characterization only. The backend enforces actor visibility and
        # currently receives no independent branch scope for an individual edge.
        args: dict[str, JsonValue] = {"resource_type": "DEPENDENCY", "reference": str(edge)}
        assert work.target_in_scope("work.read_resource", args)
        relation = await read("read_resource", **args)
        assert [r.resource_id for r in relation.evidence] == [edge]
    finally:
        await engine.dispose()
