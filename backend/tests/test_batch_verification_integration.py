"""Batch verification must re-read scoped data on every authorization."""

import os
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock, patch
from uuid import uuid4

import pytest
from sqlalchemy import text

from app.modules.assistant.adapters.candidate_access import CandidateAccess
from app.modules.assistant.adapters.risk_tools import RiskToolAdapter
from app.modules.assistant.adapters.transaction import PostgreSQLAssistantTransactionFactory
from app.modules.assistant.adapters.work_tools import WorkToolExecutor
from app.modules.assistant.application.context_service import ContextReadService, fingerprint
from app.modules.identity.adapters.auth_repository import SqlAlchemyAuthTransactionFactory
from app.modules.identity.application.current_actor_service import CurrentActorService
from app.modules.organization.domain.roles import MembershipRole
from app.modules.risk.adapters.repository import RiskTransactions
from app.modules.risk.application.read_service import RiskReadService
from app.modules.work.adapters.project_repository import SqlAlchemyProjectTransactionFactory
from app.modules.work.adapters.task_repository import SqlAlchemyTaskTransactionFactory
from app.modules.work.application.project_service import ProjectService
from app.modules.work.application.task_service import TaskService
from tests.parallel_t0 import seed
from tests.test_orchestrator_session_log_integration import Journal
from tests.test_orchestrator_session_log_integration import journal as journal
from tests.test_orchestrator_tool_loop_worker_integration import make_job_due, seed_manager
from work_management_ai.runtime.contracts import ContextReference
from work_management_ai.runtime.tool_catalog import CatalogAccess
from work_management_ai.runtime.tool_pipeline import ToolPolicyError

pytestmark = [
    pytest.mark.integration,
    pytest.mark.asyncio,
    pytest.mark.skipif(os.getenv("RUN_POSTGRES_INTEGRATION") != "1", reason="PostgreSQL opt-in"),
]


async def test_batch_checks_each_observation_and_reloads_on_next_guard(journal: Journal) -> None:
    engine, sessions, actor, _, scope, _, _, job_id = journal
    ids = await seed(engine, sessions, actor, "BC")
    transactions = PostgreSQLAssistantTransactionFactory(sessions)
    await make_job_due(engine, scope.organization_id, job_id)
    now = datetime.now(UTC)
    async with transactions(scope.organization_id) as tx:
        job = await tx.repository.claim_job(
            organization_id=scope.organization_id,
            worker_id="test",
            now=now,
            lease_until=now + timedelta(minutes=2),
        )
        assert job is not None and job.id == job_id
        await tx.commit()
    projects = ProjectService(SqlAlchemyProjectTransactionFactory(sessions))
    tasks = TaskService(SqlAlchemyTaskTransactionFactory(sessions))
    contexts = ContextReadService(
        actors=CurrentActorService(SqlAlchemyAuthTransactionFactory(sessions)),
        projects=projects,
        cursor_key=b"x" * 32,
    )
    work = WorkToolExecutor(
        actor_resolver=Mock(),
        tool_registry=Mock(),
        task_service=tasks,
        project_service=projects,
        planning_service=Mock(),
    )
    reads = RiskReadService(RiskTransactions(sessions))
    risk = RiskToolAdapter(actors=Mock(), tasks=tasks, reads=reads)
    access = CandidateAccess(
        facts=CatalogAccess(
            scope=scope,
            role="MANAGER",
            enabled=True,
            permission_revision="test",
            activation_revision="test",
            allowed_tools=frozenset(),
            active_tools=frozenset(),
            allowed_skills=frozenset(),
        ),
        actor=actor,
        job=job,
        transactions=transactions,
        contexts=contexts,
        model_ref="test",
        reference_check=work.verify_reference,
        task_reference_check=work.verify_task_references,
        risk_reference_check=risk.verify_references,
    )

    def ref(kind: str, key: str, digest: str) -> ContextReference:
        return ContextReference(
            reference_id=uuid4(),
            organization_id=actor.organization_id,
            resource_id=ids[key],
            resource_type=kind,
            version=1,
            observed_at=now,
            fingerprint=digest,
        )

    risks = tuple(
        [
            ref("RISK_CONTEXT", key, (await reads.read(actor, ids[key])).fingerprint)
            for key in ("B1", "C1")
        ]
    )
    with patch.object(reads, "read_many", wraps=reads.read_many) as risk_reads:
        await access.assert_refs(scope, risks)
        risk_reads.assert_awaited_once()
        for update in (
            {"version": 2},
            {"fingerprint": "bad"},
            {"fingerprint": None},
            {"organization_id": uuid4()},
        ):
            with pytest.raises(ToolPolicyError, match="CONTEXT_DENIED"):
                await access.assert_refs(scope, (risks[0].model_copy(update=update), *risks))

    refs: list[ContextReference] = []
    for name in "BC":
        snapshot = await contexts.read_project(
            actor=actor, reference=ids[name], sections=("overview",)
        )
        refs.append(ref("project", name, snapshot.projects[0].fingerprint))
        key = name + "1"
        fields: dict[str, object] = dict(
            title=key, project_id=str(ids[name]), status="IN_PROGRESS", due_date=None
        )
        # Both the legacy and the current projection are valid.
        if name == "C":
            fields.update(description=None, is_assigned=True)
        refs.append(ref("TASK", key, fingerprint(fields)))
    batch = tuple(refs)
    with (
        patch.object(projects, "get_projects", wraps=projects.get_projects) as project_reads,
        patch.object(tasks, "get_tasks", wraps=tasks.get_tasks) as task_reads,
    ):
        await access.assert_refs(scope, batch)
        project_reads.assert_awaited_once()
        task_reads.assert_awaited_once()
        with pytest.raises(ToolPolicyError, match="CONTEXT_DENIED"):
            await access.assert_refs(
                scope, (*batch, refs[0].model_copy(update={"organization_id": uuid4()}))
            )
        project_reads.assert_awaited_once()
        task_reads.assert_awaited_once()

    for index, code in ((0, "CONTEXT_STALE"), (1, "CONTEXT_DENIED")):
        for update in ({"version": 2}, {"fingerprint": "bad"}, {"resource_id": uuid4()}):
            with pytest.raises(ToolPolicyError, match=code):
                await access.assert_refs(scope, (*batch, refs[index].model_copy(update=update)))
    # A Work PROJECT needs its own projection, even alongside two overviews.
    work_project = ref("PROJECT", "B", fingerprint({"name": "Pilot B", "description": ""}))
    await access.assert_refs(scope, (*batch, work_project))
    with pytest.raises(ToolPolicyError, match="CONTEXT_DENIED"):
        await access.assert_refs(
            scope, (*batch, refs[0].model_copy(update={"resource_type": "PROJECT"}))
        )
    # Change data without bumping versions. Each guard must compare live fingerprints.
    async with engine.begin() as conn:
        await conn.execute(text("UPDATE tasks SET title='Changed' WHERE id=:id"), {"id": ids["C1"]})
    with pytest.raises(ToolPolicyError, match="CONTEXT_DENIED"):
        await access.assert_refs(scope, risks)
    with pytest.raises(ToolPolicyError, match="CONTEXT_DENIED"):
        await access.assert_refs(scope, batch)
    async with engine.begin() as conn:
        await conn.execute(
            text("UPDATE projects SET name='Changed' WHERE id=:id"), {"id": ids["B"]}
        )
    with pytest.raises(ToolPolicyError, match="CONTEXT_STALE"):
        await access.assert_refs(scope, batch)
    async with engine.begin() as conn:
        await conn.execute(
            text("UPDATE memberships SET role='EMPLOYEE' WHERE id=:id"), {"id": actor.membership_id}
        )
    with pytest.raises(ToolPolicyError, match="CONTEXT_DENIED"):
        await access.assert_refs(scope, batch)


async def test_batch_filters_foreign_and_unassigned_rows_across_chunks(journal: Journal) -> None:
    engine, sessions, actor, *_ = journal
    ids = await seed(engine, sessions, actor, "BC")
    ids.update(await seed(engine, sessions, await seed_manager(engine, uuid4(), uuid4()), "X"))
    projects = ProjectService(SqlAlchemyProjectTransactionFactory(sessions))
    tasks = TaskService(SqlAlchemyTaskTransactionFactory(sessions))
    missing = tuple(uuid4() for _ in range(128))
    project_ids = (ids["B"], ids["B"], *missing, ids["X"], ids["C"])
    task_ids = (ids["B1"], ids["B1"], *missing, ids["X1"], ids["C1"])
    assert set(await projects.get_projects(actor=actor, project_ids=project_ids)) == {
        ids["B"],
        ids["C"],
    }
    assert set(await tasks.get_tasks(actor=actor, task_ids=task_ids)) == {ids["B1"], ids["C1"]}
    async with engine.begin() as conn:
        await conn.execute(
            text("UPDATE tasks SET assignee_membership_id=NULL WHERE project_id=:id"),
            {"id": ids["B"]},
        )
        await conn.execute(
            text("UPDATE memberships SET role='EMPLOYEE' WHERE id=:id"), {"id": actor.membership_id}
        )
    assert not await tasks.get_tasks(actor=actor, task_ids=task_ids)
    assert not await projects.get_projects(actor=actor, project_ids=project_ids)
    employee = replace(actor, role=MembershipRole.EMPLOYEE)
    assert set(await projects.get_projects(actor=employee, project_ids=project_ids)) == {ids["C"]}
    assert set(await tasks.get_tasks(actor=employee, task_ids=task_ids)) == {ids["C1"]}


@pytest.mark.parametrize("rollback", [False, True])
async def test_work_role_and_both_actor_settings_are_transaction_local(
    journal: Journal, rollback: bool
) -> None:
    from sqlalchemy.ext.asyncio import AsyncSession

    from app.modules.work.adapters.actor_scope import activate_actor

    engine, _, actor, *_ = journal
    other = await seed_manager(engine, uuid4(), uuid4())
    scope = text(
        "SELECT current_user, nullif(current_setting('app.organization_id', true), ''), "
        "nullif(current_setting('app.membership_id', true), '')"
    )
    async with engine.connect() as connection, AsyncSession(connection) as session:
        prior = (await session.execute(scope)).one()
        for member in (actor, other):
            await activate_actor(session, member)
            assert (await session.execute(scope)).one() == (
                "app_runtime",
                str(member.organization_id),
                str(member.membership_id),
            )
        if rollback:
            await session.rollback()
        else:
            await session.commit()
        assert (await session.execute(scope)).one() == prior
