"""Live review compares the schedule it used and incident dependency predicates."""

import asyncio
import os
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import date
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.config import Settings
from app.core.database import create_database_engine, create_session_factory
from app.modules.identity.domain.auth import AuthenticatedActor
from app.modules.planning_runs.adapters.ai_runtime import PlanningAIRuntime
from app.modules.planning_runs.adapters.live_plan_repair import LivePlanRepairRepository
from app.modules.planning_runs.adapters.transaction import (
    PostgreSQLPlanningRunTransaction,
    PostgreSQLPlanningRunTransactionFactory,
)
from app.modules.planning_runs.application.approval_ports import (
    ApprovalDecision,
    ApprovalDecisionResult,
)
from app.modules.planning_runs.application.approval_service import ApprovalService
from app.modules.planning_runs.domain.live_plan_change import (
    ScheduleRepairScope,
    ScheduleTaskChange,
)
from app.modules.planning_runs.domain.models import (
    PlanningRunForbiddenError,
    ProposalStaleError,
    ProposalValidationError,
)
from app.modules.work.planning.adapters.manual_repository import SqlAlchemyManualPlanningRepository
from app.modules.work.planning.application.manual_service import MilestoneDateInvariantError
from app.modules.work.planning.domain.dependencies import TaskDependencyDraft
from app.modules.work.planning.domain.milestones import MilestonePatch
from tests.test_planning_draft_api_integration import seed

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(os.getenv("RUN_POSTGRES_INTEGRATION") != "1", reason="requires PostgreSQL"),
]


@dataclass(frozen=True)
class LiveProject:
    engine: AsyncEngine
    actor: AuthenticatedActor
    project: UUID
    week: UUID
    target: UUID
    unrelated: UUID

    def transaction(self) -> PostgreSQLPlanningRunTransaction:
        return PostgreSQLPlanningRunTransaction(
            create_session_factory(self.engine)(),
            self.actor.organization_id,
            self.actor.membership_id,
        )

    def approvals(self) -> ApprovalService:
        return ApprovalService(
            transaction_factory=PostgreSQLPlanningRunTransactionFactory(
                create_session_factory(self.engine)
            ),
            runtime=PlanningAIRuntime(),
        )

    async def approve(self, approval_id: UUID) -> ApprovalDecisionResult:
        return await self.approvals().decide(
            actor=self.actor,
            approval_id=approval_id,
            decision=ApprovalDecision.APPROVE,
            expected_proposal_version=1,
            reason=None,
            request_id="confirm",
            idempotency_key="confirm",
        )


@pytest_asyncio.fixture
async def project() -> AsyncIterator[LiveProject]:
    engine = create_database_engine(Settings(environment="test"))
    try:
        actor, _ = await seed(engine)
        project_id, week, target, unrelated = (uuid4() for _ in range(4))
        params = {
            "org": actor.organization_id,
            "actor": actor.membership_id,
            "project": project_id,
            "week": week,
        }
        async with engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO projects (id,organization_id,name,created_by_membership_id,"
                    "updated_by_membership_id) VALUES (:project,:org,'Live project',:actor,:actor)"
                ),
                params,
            )
            await connection.execute(
                text(
                    "INSERT INTO project_weeks (id,organization_id,project_id,week_number,"
                    "start_date,end_date,objective,status,created_by_membership_id,"
                    "updated_by_membership_id) VALUES "
                    "(:week,:org,:project,1,'2026-12-07','2026-12-13','Release','ACTIVE',:actor,:actor)"
                ),
                params,
            )
            for task, title in ((target, "T2"), (unrelated, "T9")):
                await connection.execute(
                    text(
                        "INSERT INTO tasks (id,organization_id,project_id,project_week_id,title,"
                        "status,due_date,estimated_effort_hours,created_by_membership_id,"
                        "updated_by_membership_id) VALUES "
                        "(:task,:org,:project,:week,:title,'TO_DO','2026-12-10',4,:actor,:actor)"
                    ),
                    {**params, "task": task, "title": title},
                )
        yield LiveProject(engine, actor, project_id, week, target, unrelated)
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_unrelated_description_change_does_not_stale_review(project: LiveProject) -> None:
    async with project.transaction() as tx:
        prepared = await tx.repository.prepare_live_schedule_repair(
            actor=project.actor,
            project_id=project.project,
            scope=ScheduleRepairScope(task_ids=(project.target,), week_ids=(project.week,)),
            patch=(ScheduleTaskChange(task_id=project.target, due_date=date(2026, 12, 11)),),
            request_id="prepare",
            idempotency_key="prepare",
        )
    assert prepared.approval_id is not None
    unrelated_task_query = text("SELECT to_jsonb(tasks) FROM tasks WHERE id=:task")
    unrelated_task = {"task": project.unrelated}
    async with project.engine.begin() as connection:
        await connection.execute(
            text("UPDATE tasks SET description='New notes', version=version+1 WHERE id=:task"),
            unrelated_task,
        )
        unrelated_before_apply = await connection.scalar(unrelated_task_query, unrelated_task)
    assert unrelated_before_apply is not None
    results = await asyncio.gather(
        project.approve(prepared.approval_id), project.approve(prepared.approval_id)
    )
    assert sorted(result.replayed for result in results) == [False, True]
    for result in results:
        assert result.schedule_repair is not None
        assert result.schedule_repair.updated_task_ids == (project.target,)
    async with project.engine.connect() as connection:
        rows = await connection.execute(
            text(
                "SELECT title, due_date, version FROM tasks "
                "WHERE project_id=:project ORDER BY title"
            ),
            {"project": project.project},
        )
        assert rows.all() == [("T2", date(2026, 12, 11), 2), ("T9", date(2026, 12, 10), 2)]
        assert (
            await connection.scalar(unrelated_task_query, unrelated_task) == unrelated_before_apply
        )


@pytest.mark.asyncio
async def test_new_incident_dependency_invalidates_review_even_when_target_version_matches(
    project: LiveProject,
) -> None:
    async with project.transaction() as tx:
        prepared = await tx.repository.prepare_live_schedule_repair(
            actor=project.actor,
            project_id=project.project,
            scope=ScheduleRepairScope(task_ids=(project.target,), week_ids=(project.week,)),
            patch=(ScheduleTaskChange(task_id=project.target, due_date=date(2026, 12, 11)),),
            request_id="prepare",
            idempotency_key="prepare",
        )
    assert prepared.approval_id is not None
    async with project.transaction() as tx:
        await add_dependency(project, tx)
    with pytest.raises(ProposalStaleError):
        await project.approve(prepared.approval_id)
    async with project.engine.connect() as connection:
        assert (
            await connection.scalar(
                text("SELECT version FROM tasks WHERE id=:id"), {"id": project.target}
            )
            == 1
        )
        assert (
            await connection.scalar(
                text("SELECT status FROM approvals WHERE id=:id"), {"id": prepared.approval_id}
            )
            == "SUPERSEDED"
        )


@pytest.mark.asyncio
async def test_revoked_manager_cannot_apply_live_review(project: LiveProject) -> None:
    async with project.transaction() as tx:
        prepared = await tx.repository.prepare_live_schedule_repair(
            actor=project.actor,
            project_id=project.project,
            scope=ScheduleRepairScope(task_ids=(project.target,), week_ids=(project.week,)),
            patch=(ScheduleTaskChange(task_id=project.target, due_date=date(2026, 12, 11)),),
            request_id="prepare",
            idempotency_key="prepare",
        )
    assert prepared.approval_id is not None
    async with project.engine.begin() as connection:
        await connection.execute(
            text("UPDATE memberships SET is_active=false WHERE id=:id"),
            {"id": project.actor.membership_id},
        )
    with pytest.raises(PlanningRunForbiddenError):
        await project.approve(prepared.approval_id)


async def add_dependency(project: LiveProject, tx: PostgreSQLPlanningRunTransaction) -> None:
    await SqlAlchemyManualPlanningRepository(tx.session).create_dependency(
        actor=project.actor,
        draft=TaskDependencyDraft.create(
            predecessor_task_id=project.unrelated, successor_task_id=project.target
        ),
        request_id="dependency",
        idempotency_key="dependency",
        request_fingerprint="dependency",
    )


@pytest.mark.asyncio
async def test_incident_dependency_writer_waits_during_apply(project: LiveProject) -> None:
    scope = ScheduleRepairScope(task_ids=(project.target,), week_ids=(project.week,))
    patch = (ScheduleTaskChange(task_id=project.target, due_date=date(2026, 12, 11)),)
    async with project.transaction() as tx:
        prepared = await tx.repository.prepare_live_schedule_repair(
            actor=project.actor,
            project_id=project.project,
            scope=scope,
            patch=patch,
            request_id="prepare",
            idempotency_key="prepare",
        )
    async with project.transaction() as tx:
        await tx.repository.decide_approval_mutation(
            actor=project.actor,
            approval_id=prepared.approval_id,
            decision=ApprovalDecision.APPROVE,
            expected_proposal_version=1,
            runtime=PlanningAIRuntime(),
            reason=None,
            request_id="approve",
            idempotency_key="approve",
            request_fingerprint="approve",
        )
        with pytest.raises(DBAPIError) as captured:
            async with project.transaction() as writer:
                await writer.session.execute(text("SET LOCAL lock_timeout = '200ms'"))
                await add_dependency(project, writer)
        assert getattr(captured.value.orig, "sqlstate", None) == "55P03"
    async with project.transaction() as writer:
        await add_dependency(project, writer)


@pytest.mark.asyncio
async def test_schedule_prepare_uses_assignment_project_before_membership_lock_order(
    project: LiveProject,
) -> None:
    session_pid = asyncio.Future[int]()

    async def prepare() -> None:
        async with project.transaction() as tx:
            pid = await tx.session.scalar(text("SELECT pg_backend_pid()"))
            assert isinstance(pid, int)
            session_pid.set_result(pid)
            review = await tx.repository.prepare_live_schedule_repair(
                actor=project.actor,
                project_id=project.project,
                scope=ScheduleRepairScope(task_ids=(project.target,), week_ids=(project.week,)),
                patch=(ScheduleTaskChange(task_id=project.target, due_date=date(2026, 12, 11)),),
                request_id="prepare",
                idempotency_key="prepare",
            )
            assert review.approval_id is not None

    async with asyncio.TaskGroup() as concurrent, project.engine.begin() as assignment:
        await assignment.execute(
            text("SELECT id FROM projects WHERE id=:id FOR UPDATE"), {"id": project.project}
        )
        concurrent.create_task(prepare())
        async with asyncio.timeout(5):
            pid = await session_pid
            # PostgreSQL exposes blocking as a query, not an asyncio event.
            while not await assignment.scalar(  # noqa: ASYNC110
                text("SELECT cardinality(pg_blocking_pids(:pid))"), {"pid": pid}
            ):
                await asyncio.sleep(0.01)
        await assignment.execute(text("SET LOCAL lock_timeout = '300ms'"))
        await assignment.execute(
            text("SELECT id FROM memberships WHERE id=:id FOR NO KEY UPDATE"),
            {"id": project.actor.membership_id},
        )


@pytest.mark.asyncio
async def test_shortening_milestone_after_live_apply_rechecks_task_dates(
    project: LiveProject,
) -> None:
    milestone = uuid4()
    async with project.engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO milestones (id,organization_id,project_id,name,target_date,position,"
                "created_by_membership_id,updated_by_membership_id) VALUES "
                "(:id,:org,:project,'Launch','2026-12-13',1,:actor,:actor)"
            ),
            {
                "id": milestone,
                "org": project.actor.organization_id,
                "project": project.project,
                "actor": project.actor.membership_id,
            },
        )
        await connection.execute(
            text("UPDATE tasks SET milestone_id=:milestone WHERE id=:id"),
            {"milestone": milestone, "id": project.target},
        )
    async with project.transaction() as tx:
        prepared = await tx.repository.prepare_live_schedule_repair(
            actor=project.actor,
            project_id=project.project,
            scope=ScheduleRepairScope(task_ids=(project.target,), week_ids=(project.week,)),
            patch=(ScheduleTaskChange(task_id=project.target, due_date=date(2026, 12, 12)),),
            request_id="prepare",
            idempotency_key="prepare",
        )
    assert prepared.approval_id is not None

    async def edit_milestone(tx: PostgreSQLPlanningRunTransaction) -> None:
        await SqlAlchemyManualPlanningRepository(tx.session).update_milestone(
            actor=project.actor,
            milestone_id=milestone,
            expected_version=1,
            patch=MilestonePatch.create(target_date=date(2026, 12, 11), target_date_supplied=True),
            request_id="milestone",
            idempotency_key="milestone",
            request_fingerprint="milestone",
        )

    async with project.transaction() as tx:
        await tx.repository.decide_approval_mutation(
            actor=project.actor,
            approval_id=prepared.approval_id,
            decision=ApprovalDecision.APPROVE,
            expected_proposal_version=1,
            runtime=PlanningAIRuntime(),
            reason=None,
            request_id="approve",
            idempotency_key="approve",
            request_fingerprint="approve",
        )
        with pytest.raises(DBAPIError) as error:
            async with project.transaction() as writer:
                await writer.session.execute(text("SET LOCAL lock_timeout = '200ms'"))
                await edit_milestone(writer)
        assert getattr(error.value.orig, "sqlstate", None) == "55P03"
    with pytest.raises(MilestoneDateInvariantError):
        async with project.transaction() as tx:
            await edit_milestone(tx)


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["week_closed", "reopened"])
async def test_live_schedule_review_stales_when_work_state_changes(
    project: LiveProject, change: str
) -> None:
    async with project.transaction() as tx:
        review = await LivePlanRepairRepository(tx.session).build_schedule_repair(
            project.actor,
            project.project,
            ScheduleRepairScope(task_ids=(project.target,), week_ids=(project.week,)),
            (ScheduleTaskChange(task_id=project.target, due_date=date(2026, 12, 11)),),
        )
    async with project.engine.begin() as connection:
        if change == "week_closed":
            await connection.execute(
                text("UPDATE project_weeks SET status='COMPLETED' WHERE id=:id"),
                {"id": project.week},
            )
        else:
            for status in ("IN_PROGRESS", "DONE", "IN_PROGRESS"):
                await connection.execute(
                    text(
                        "UPDATE tasks SET status=CAST(:status AS task_status), "
                        "version=version+1 WHERE id=:id"
                    ),
                    {"id": project.target, "status": status},
                )
    async with project.transaction() as tx:
        with pytest.raises(ProposalStaleError):
            await LivePlanRepairRepository(tx.session).verify_schedule_repair(project.actor, review)


@pytest.mark.asyncio
async def test_reschedule_across_bound_weeks_with_unverified_capacity(project: LiveProject) -> None:
    later_week = uuid4()
    actual_snapshot = uuid4()
    async with project.engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO project_weeks (id,organization_id,project_id,week_number,"
                "start_date,end_date,objective,status,created_by_membership_id,"
                "updated_by_membership_id) VALUES "
                "(:week,:org,:project,2,'2026-12-14','2026-12-20','Release','PLANNED',:actor,:actor)"
            ),
            {
                "week": later_week,
                "org": project.actor.organization_id,
                "project": project.project,
                "actor": project.actor.membership_id,
            },
        )
        await connection.execute(
            text("UPDATE tasks SET assignee_membership_id=:actor WHERE id=:target"),
            {"actor": project.actor.membership_id, "target": project.target},
        )
        await connection.execute(
            text("UPDATE tasks SET status='DONE' WHERE id=:unrelated"),
            {"unrelated": project.unrelated},
        )
        await connection.execute(
            text(
                "INSERT INTO weekly_actual_snapshots (id,organization_id,project_week_id,"
                "owner_membership_id,kind,captured_at,payload) "
                "VALUES (:id,:org,:week,:actor,'CURRENT',now(),'{\"actuals\": []}'::jsonb)"
            ),
            {
                "id": actual_snapshot,
                "org": project.actor.organization_id,
                "week": project.week,
                "actor": project.actor.membership_id,
            },
        )
    patch = (
        ScheduleTaskChange(
            task_id=project.target, project_week_id=later_week, due_date=date(2026, 12, 15)
        ),
    )
    async with project.transaction() as tx:
        with pytest.raises(ProposalValidationError, match="WEEK_OUTSIDE_SCOPE"):
            await LivePlanRepairRepository(tx.session).build_schedule_repair(
                project.actor,
                project.project,
                ScheduleRepairScope(task_ids=(project.target,), week_ids=(project.week,)),
                patch,
            )
    async with project.transaction() as tx:
        prepared = await tx.repository.prepare_live_schedule_repair(
            actor=project.actor,
            project_id=project.project,
            scope=ScheduleRepairScope(
                task_ids=(project.target,), week_ids=(project.week, later_week)
            ),
            patch=patch,
            request_id="move",
            idempotency_key="move",
        )
        review = prepared.review
        assert review.can_approve
        assert review.findings[0].status == "INCONCLUSIVE"
        assert review.write_set.tasks[0].after.project_week_id == later_week
    assert prepared.approval_id is not None
    async with project.transaction() as tx:
        pending = await tx.repository.list_pending_schedule_repairs(
            actor=project.actor, project_id=project.project
        )
        assert pending == (prepared,)
    await project.approve(prepared.approval_id)
    async with project.engine.connect() as connection:
        baselines = await connection.execute(
            text(
                "SELECT project_week_id, sequence, kind, payload FROM weekly_plan_baselines "
                "WHERE project_week_id IN (:earlier,:later) ORDER BY sequence"
            ),
            {"earlier": project.week, "later": later_week},
        )
        observed = {
            (week, sequence): (kind, {entry["task_id"] for entry in payload["task_entries"]})
            for week, sequence, kind, payload in baselines
        }
        assert observed == {
            (project.week, 1): ("MANUAL", {str(project.target), str(project.unrelated)}),
            (later_week, 1): ("MANUAL", set()),
            (project.week, 2): ("APPROVED", {str(project.unrelated)}),
            (later_week, 2): ("APPROVED", {str(project.target)}),
        }
        rows = await connection.execute(
            text(
                "SELECT id, project_week_id, assignee_membership_id, status, version FROM tasks "
                "WHERE project_id=:project ORDER BY title"
            ),
            {"project": project.project},
        )
        assert rows.all() == [
            (project.target, later_week, project.actor.membership_id, "TO_DO", 2),
            (project.unrelated, project.week, None, "DONE", 1),
        ]
        actuals = await connection.execute(
            text(
                "SELECT id, project_week_id, payload FROM weekly_actual_snapshots "
                "WHERE project_week_id IN (:earlier,:later)"
            ),
            {"earlier": project.week, "later": later_week},
        )
        assert actuals.all() == [(actual_snapshot, project.week, {"actuals": []})]
