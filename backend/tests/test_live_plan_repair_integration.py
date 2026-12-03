"""Live review compares the schedule it used and incident dependency predicates."""

import asyncio
import json
import os
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import date
from typing import Any
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient, Response
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from app.core.config import Settings
from app.core.database import create_database_engine, create_session_factory
from app.main import create_app
from app.modules.identity.api.dependencies import get_authenticated_actor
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
from app.modules.planning_runs.application.proposal_service import ProposalService
from app.modules.planning_runs.domain.live_plan_change import (
    ScheduleRepairScope,
    ScheduleTaskChange,
)
from app.modules.planning_runs.domain.models import (
    PlanningRunForbiddenError,
    ProposalStaleError,
    ProposalValidationError,
)
from app.modules.progress.adapters.progress_repository import (
    SqlAlchemyProgressRepository,
    capture_project_baselines,
)
from app.modules.risk.adapters.repository import RiskTransactions
from app.modules.risk.application.risk_service import RiskService
from app.modules.work.planning.adapters.manual_repository import SqlAlchemyManualPlanningRepository
from app.modules.work.planning.application.manual_service import MilestoneDateInvariantError
from app.modules.work.planning.domain.dependencies import TaskDependencyDraft
from app.modules.work.planning.domain.milestones import MilestonePatch
from tests.test_planning_draft_api_integration import seed
from tests.test_risk_api_integration import Model as RiskModel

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


async def wait_for_lock(holder: PostgreSQLPlanningRunTransaction, waiter_pid: int) -> None:
    holder_pid = await holder.session.scalar(text("SELECT pg_backend_pid()"))
    while not await holder.session.scalar(  # noqa: ASYNC110
        text("SELECT :holder = ANY(pg_blocking_pids(:waiter))"),
        {"holder": holder_pid, "waiter": waiter_pid},
    ):
        await asyncio.sleep(0.01)


@pytest.mark.asyncio
async def test_risk_replan_and_live_schedule_prepare_share_project_lock_order(
    project: LiveProject,
) -> None:
    risks = RiskService(RiskTransactions(create_session_factory(project.engine)), RiskModel())
    await risks.request_refresh(project.actor, project.target, str(uuid4()))
    assert await risks.run_once(project.actor)
    async with RiskTransactions(create_session_factory(project.engine))(project.actor) as repo:
        context = await repo.read_context(project.target)
    assert context.state == "READY"
    binding: dict[str, object] = {
        "task_id": project.target,
        "risk_assessment_id": context.risk_assessment_id,
        "fingerprint": context.fingerprint,
        "observation_ids": [item.id for item in context.observations],
        "affected_week_ids": context.affected_week_ids,
    }

    async with project.engine.begin() as risk_connection:
        risk_pid = await risk_connection.scalar(text("SELECT pg_backend_pid()"))
        assert isinstance(risk_pid, int)
        service = ProposalService(
            transaction_factory=PostgreSQLPlanningRunTransactionFactory(
                async_sessionmaker(
                    risk_connection,
                    expire_on_commit=False,
                    join_transaction_mode="create_savepoint",
                )
            ),
            runtime=PlanningAIRuntime(),
        )
        async with (
            asyncio.timeout(10),
            asyncio.TaskGroup() as concurrent,
            project.transaction() as live,
        ):
            await live.session.execute(
                text("SELECT id FROM projects WHERE id=:id FOR UPDATE"), {"id": project.project}
            )
            risk_request = concurrent.create_task(
                service.request_risk_revision(
                    actor=project.actor,
                    risk_context=binding,
                    instruction="Review the remaining schedule",
                    locale="en",
                    request_id="risk-replan",
                    idempotency_key="risk-replan",
                )
            )
            # Let Risk reach its actual lock wait before Live requests Membership.
            await wait_for_lock(live, risk_pid)
            review = await live.repository.prepare_live_schedule_repair(
                actor=project.actor,
                project_id=project.project,
                scope=ScheduleRepairScope(task_ids=(project.target,), week_ids=(project.week,)),
                patch=(ScheduleTaskChange(task_id=project.target, due_date=date(2026, 12, 11)),),
                request_id="live-prepare",
                idempotency_key="live-prepare",
            )
            assert review.approval_id is not None
        assert not risk_request.result().replayed


@pytest.mark.asyncio
async def test_weekly_progress_and_live_repair_share_project_lock_order(
    project: LiveProject,
) -> None:
    async with project.transaction() as setup_tx:
        await capture_project_baselines(setup_tx.session, project.actor, project.project)

    async with project.transaction() as progress:
        progress_pid = await progress.session.scalar(text("SELECT pg_backend_pid()"))
        assert isinstance(progress_pid, int)
        async with (
            asyncio.timeout(10),
            asyncio.TaskGroup() as concurrent,
            project.transaction() as live,
        ):
            await live.session.execute(
                text("SELECT id FROM projects WHERE id=:id FOR UPDATE"), {"id": project.project}
            )
            snapshot = concurrent.create_task(
                SqlAlchemyProgressRepository(progress.session, project.actor).get(
                    project.project, project.week
                )
            )
            await wait_for_lock(live, progress_pid)
            await LivePlanRepairRepository(live.session).lock_project(
                project.actor, project.project
            )
        assert snapshot.result() is not None


@pytest.mark.asyncio
async def test_live_plan_lock_allows_report_project_foreign_key_check(project: LiveProject) -> None:
    async with project.transaction() as live:
        live_pid = await live.session.scalar(text("SELECT pg_backend_pid()"))
        assert isinstance(live_pid, int)
        async with (
            asyncio.timeout(10),
            asyncio.TaskGroup() as concurrent,
            project.transaction() as report,
        ):
            await report.session.execute(
                text("SELECT public.lock_active_membership(:org, :member)"),
                {"org": project.actor.organization_id, "member": project.actor.membership_id},
            )
            lock = concurrent.create_task(
                LivePlanRepairRepository(live.session).lock_project(project.actor, project.project)
            )
            await wait_for_lock(report, live_pid)
            # A report's Project foreign key takes KEY SHARE while actor authorization is held.
            await report.session.execute(text("SET LOCAL lock_timeout = '500ms'"))
            assert (
                await report.session.scalar(
                    text("SELECT id FROM projects WHERE id=:id FOR KEY SHARE"),
                    {"id": project.project},
                )
                == project.project
            )
        assert lock.result().id == project.project
        async with project.transaction() as report:
            await report.session.execute(
                text("SELECT id FROM projects WHERE id=:id FOR KEY SHARE"),
                {"id": project.project},
            )
            await live.session.execute(text("SET LOCAL lock_timeout = '500ms'"))
            await capture_project_baselines(live.session, project.actor, project.project)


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


@dataclass(frozen=True)
class OutlineItems:
    deliverable: UUID
    package: UUID
    predecessor: UUID
    next_task: UUID
    sibling: UUID


async def seed_structural_outline(
    project: LiveProject,
    *,
    dependency: bool = True,
    package_contains_materialized_task: bool = True,
) -> OutlineItems:
    items = OutlineItems(*(uuid4() for _ in range(5)))
    predecessor_parent = items.package if package_contains_materialized_task else items.deliverable
    work = [
        (items.package, items.deliverable, "WORK_PACKAGE", "Release"),
        (items.predecessor, predecessor_parent, "TASK", "T2"),
        (items.next_task, items.package, "TASK", "Verify release"),
        (items.sibling, items.deliverable, "TASK", "Check accessibility"),
    ]
    outline: dict[str, object] = {
        "proposal_id": str(uuid4()),
        "proposal_version": 1,
        "approval_id": str(uuid4()),
        "draft_binding": {
            "draft_id": str(uuid4()),
            "draft_version": 1,
            "fingerprint": "a" * 64,
        },
        "review_fingerprint": "b" * 64,
        "remaining_item_ids": [str(items.package), str(items.next_task), str(items.sibling)],
        "task_ids_by_plan_item": {str(items.predecessor): str(project.target)},
        "milestone_ids_by_plan_item": {},
        "outline": {
            "objective": "Release a supported product",
            "scope_in": [],
            "scope_out": [],
            "success_criteria": [],
            "milestones": [],
            "review_checkpoints": [],
            "deliverables": [
                {
                    "id": str(items.deliverable),
                    "title": "Release",
                    "expected_outcome": None,
                    "requiredness": "REQUIRED",
                    "condition": None,
                    "acceptance_criteria": [],
                }
            ],
            "work_items": [
                {
                    "id": str(item),
                    "parent_id": str(parent),
                    "kind": kind,
                    "title": title,
                    "maturity": "OUTLINED",
                    "acceptance_criteria": [],
                }
                for item, parent, kind, title in work
            ],
            "dependencies": [
                {
                    "predecessor_id": str(items.predecessor),
                    "successor_id": str(items.next_task),
                }
            ]
            if dependency
            else [],
        },
    }
    async with project.engine.begin() as connection:
        await connection.execute(
            text("UPDATE projects SET approved_plan_outline=CAST(:outline AS jsonb) WHERE id=:id"),
            {"id": project.project, "outline": json.dumps(outline)},
        )
    return items


async def read_structural_outline(project: LiveProject) -> dict[str, Any]:
    async with project.engine.connect() as connection:
        return await connection.scalar(
            text("SELECT approved_plan_outline FROM projects WHERE id=:id"), {"id": project.project}
        )


def structural_client(project: LiveProject) -> AsyncClient:
    app = create_app(
        settings=Settings(environment="test"),
        proposal_service=ProposalService(
            transaction_factory=PostgreSQLPlanningRunTransactionFactory(
                create_session_factory(project.engine)
            ),
            runtime=PlanningAIRuntime(),
        ),
    )
    app.dependency_overrides[get_authenticated_actor] = lambda: project.actor
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def prepare_structural(
    project: LiveProject,
    *,
    outline_ids: tuple[UUID, ...] = (),
    task_ids: tuple[UUID, ...] = (),
    patch: list[dict[str, object]],
    key: str = "prepare-structural",
) -> Response:
    async with structural_client(project) as http:
        return await http.post(
            f"/api/v1/projects/{project.project}/structural-repairs/prepare",
            headers={"Idempotency-Key": key},
            json={
                "scope": {
                    "outline_item_ids": list(map(str, outline_ids)),
                    "task_ids": list(map(str, task_ids)),
                    "week_ids": [str(project.week)],
                },
                "patch": patch,
            },
        )


def create_unassigned(item: UUID, project: LiveProject) -> dict[str, object]:
    return {
        "kind": "create_unassigned_task",
        "item_id": str(item),
        "project_week_id": str(project.week),
        "estimated_effort_hours": 3,
    }


def structural_dependency(predecessor: UUID, successor: UUID) -> dict[str, object]:
    return {
        "kind": "add_dependency",
        "predecessor": {"kind": "task", "id": str(predecessor)},
        "successor": {"kind": "task", "id": str(successor)},
    }


async def seed_structural_task(project: LiveProject, title: str) -> UUID:
    task_id = uuid4()
    async with project.engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO tasks (id,organization_id,project_id,project_week_id,title,status,"
                "created_by_membership_id,updated_by_membership_id) "
                "SELECT :id,organization_id,project_id,project_week_id,:title,'TO_DO',"
                "created_by_membership_id,updated_by_membership_id FROM tasks WHERE id=:source"
            ),
            {"id": task_id, "title": title, "source": project.target},
        )
    return task_id


async def seed_structural_milestone(project: LiveProject, deliverable_id: UUID) -> UUID:
    milestone, plan_item = uuid4(), uuid4()
    outline = await read_structural_outline(project)
    outline["outline"]["milestones"] = [
        {"id": str(plan_item), "title": "Release target", "deliverable_ids": [str(deliverable_id)]}
    ]
    outline["milestone_ids_by_plan_item"] = {str(plan_item): str(milestone)}
    async with project.engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO milestones (id,organization_id,project_id,name,target_date,position,"
                "created_by_membership_id,updated_by_membership_id) VALUES "
                "(:id,:org,:project,'Release target','2026-12-10',1,:actor,:actor)"
            ),
            {
                "id": milestone,
                "org": project.actor.organization_id,
                "project": project.project,
                "actor": project.actor.membership_id,
            },
        )
        await connection.execute(
            text("UPDATE projects SET approved_plan_outline=CAST(:outline AS jsonb) WHERE id=:id"),
            {"id": project.project, "outline": json.dumps(outline)},
        )
    return milestone


@pytest.mark.asyncio
async def test_next_horizon_keeps_project_and_maps_new_task_once(project: LiveProject) -> None:
    items = await seed_structural_outline(project)
    before = await read_structural_outline(project)
    response = await prepare_structural(
        project,
        outline_ids=(items.next_task,),
        task_ids=(project.target,),
        patch=[create_unassigned(items.next_task, project)],
    )
    assert response.status_code == 200, response.text
    prepared = response.json()
    assert await read_structural_outline(project) == before
    async with structural_client(project) as http:
        pending = await http.get(f"/api/v1/projects/{project.project}/structural-repairs/pending")
        assert pending.json() == [prepared]
    approval_id = UUID(prepared["approval_id"])
    first, second = await asyncio.gather(project.approve(approval_id), project.approve(approval_id))
    assert sorted(result.replayed for result in (first, second)) == [False, True]
    assert first.created == second.created
    assert first.created.project_id == project.project
    (task_id,) = first.created.task_ids
    after = await read_structural_outline(project)
    assert after["proposal_id"] == before["proposal_id"]
    assert after["task_ids_by_plan_item"] == {
        **before["task_ids_by_plan_item"],
        str(items.next_task): str(task_id),
    }
    assert str(items.next_task) not in after["remaining_item_ids"]
    assert str(items.sibling) in after["remaining_item_ids"]
    assert str(items.package) in after["remaining_item_ids"]
    async with project.engine.connect() as connection:
        row = (
            await connection.execute(
                text(
                    "SELECT project_id, assignee_membership_id, project_week_id, status "
                    "FROM tasks WHERE id=:id"
                ),
                {"id": task_id},
            )
        ).one()
        assert tuple(row) == (project.project, None, project.week, "TO_DO")
        assert (
            await connection.scalar(
                text("SELECT count(*) FROM tasks WHERE project_id=:id"), {"id": project.project}
            )
            == 3
        )


@pytest.mark.asyncio
async def test_existing_incomplete_predecessor_keeps_successor_blocked_after_materialization(
    project: LiveProject,
) -> None:
    items = await seed_structural_outline(project)
    response = await prepare_structural(
        project,
        outline_ids=(items.next_task,),
        task_ids=(project.target,),
        patch=[create_unassigned(items.next_task, project)],
    )
    assert response.status_code == 200, response.text
    prepared = response.json()
    assert {finding["code"] for finding in prepared["review"]["findings"]} == {
        "STRUCTURAL_DEPENDENCY_TIMING_UNVERIFIED",
        "STRUCTURAL_CAPACITY_EVIDENCE_UNAVAILABLE",
    }
    assert prepared["review"]["readiness"] == [
        {
            "item_id": str(items.next_task),
            "status": "BLOCKED",
            "blocking_predecessors": [str(project.target)],
        }
    ]
    applied = await project.approve(UUID(prepared["approval_id"]))
    async with project.engine.connect() as connection:
        edge = (
            await connection.execute(
                text(
                    "SELECT predecessor_task_id, successor_task_id "
                    "FROM task_dependencies WHERE id=:id"
                ),
                {"id": applied.created.dependency_ids[0]},
            )
        ).one()
        assert tuple(edge) == (project.target, applied.created.task_ids[0])
    async with project.transaction() as tx:
        progress = await tx.repository.read_deliverable_progress(
            actor=project.actor,
            project_id=project.project,
        )
    successor = next(
        task
        for task in progress.deliverables[0].tasks
        if task.task_id == applied.created.task_ids[0]
    )
    assert successor.blocking_predecessor_ids == (project.target,)


@pytest.mark.asyncio
async def test_next_horizon_rejects_due_date_before_incomplete_predecessor(
    project: LiveProject,
) -> None:
    items = await seed_structural_outline(project)
    response = await prepare_structural(
        project,
        outline_ids=(items.next_task,),
        task_ids=(project.target,),
        patch=[{**create_unassigned(items.next_task, project), "due_date": "2026-12-09"}],
    )

    assert response.status_code == 422, response.text
    assert response.json()["error"]["details"]["reason_code"] == (
        "STRUCTURAL_DEPENDENCY_DATE_CONFLICT"
    )


@pytest.mark.asyncio
async def test_next_horizon_rejects_week_before_prerequisite_week(project: LiveProject) -> None:
    items = await seed_structural_outline(project)
    later_week = uuid4()
    async with project.engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO project_weeks (id,organization_id,project_id,week_number,start_date,"
                "end_date,objective,status,created_by_membership_id,updated_by_membership_id) "
                "SELECT :id,organization_id,project_id,2,'2026-12-14','2026-12-20',"
                "objective,status,created_by_membership_id,updated_by_membership_id "
                "FROM project_weeks WHERE id=:source"
            ),
            {"id": later_week, "source": project.week},
        )
        await connection.execute(
            text("UPDATE tasks SET project_week_id=:week, due_date=NULL WHERE id=:id"),
            {"id": project.target, "week": later_week},
        )

    response = await prepare_structural(
        project,
        outline_ids=(items.next_task,),
        task_ids=(project.target,),
        patch=[create_unassigned(items.next_task, project)],
    )
    assert response.status_code == 422, response.text
    assert response.json()["error"]["details"]["reason_code"] == (
        "STRUCTURAL_DEPENDENCY_DATE_CONFLICT"
    )


@pytest.mark.asyncio
async def test_next_horizon_respects_the_deliverables_bound_milestone(project: LiveProject) -> None:
    items = await seed_structural_outline(project, dependency=False)
    milestone = await seed_structural_milestone(project, items.deliverable)

    too_late = await prepare_structural(
        project,
        outline_ids=(items.next_task,),
        patch=[{**create_unassigned(items.next_task, project), "due_date": "2026-12-11"}],
    )
    assert too_late.status_code == 422, too_late.text

    response = await prepare_structural(
        project,
        outline_ids=(items.next_task,),
        patch=[{**create_unassigned(items.next_task, project), "due_date": "2026-12-09"}],
    )
    assert response.status_code == 200, response.text
    prepared = response.json()
    assert prepared["review"]["write_set"]["new_tasks"][0]["milestone_id"] == str(milestone)
    result = await project.approve(UUID(prepared["approval_id"]))
    async with project.engine.connect() as connection:
        actual = await connection.scalar(
            text("SELECT milestone_id FROM tasks WHERE id=:id"), {"id": result.created.task_ids[0]}
        )
    assert actual == milestone


@pytest.mark.asyncio
async def test_structural_dependency_rechecks_predecessor_due_date_at_approval(
    project: LiveProject,
) -> None:
    await seed_structural_outline(project)
    before = await read_structural_outline(project)
    response = await prepare_structural(
        project,
        task_ids=(project.target, project.unrelated),
        patch=[
            {
                "kind": "add_dependency",
                "predecessor": {"kind": "task", "id": str(project.target)},
                "successor": {"kind": "task", "id": str(project.unrelated)},
            }
        ],
    )
    assert response.status_code == 200, response.text
    async with project.engine.begin() as connection:
        await connection.execute(
            text("UPDATE tasks SET due_date='2026-12-12', version=version+1 WHERE id=:id"),
            {"id": project.target},
        )

    with pytest.raises(ProposalStaleError):
        await project.approve(UUID(response.json()["approval_id"]))
    assert await read_structural_outline(project) == before


@pytest.mark.asyncio
async def test_structural_update_rechecks_cycle_on_combined_graph(project: LiveProject) -> None:
    await seed_structural_outline(project)
    response = await prepare_structural(
        project,
        task_ids=(project.target, project.unrelated),
        patch=[
            {
                "kind": "add_dependency",
                "predecessor": {"kind": "task", "id": str(project.target)},
                "successor": {"kind": "task", "id": str(project.unrelated)},
            }
        ],
    )
    assert response.status_code == 200, response.text
    async with project.transaction() as tx:
        await add_dependency(project, tx)
    with pytest.raises(ProposalStaleError):
        await project.approve(UUID(response.json()["approval_id"]))


@pytest.mark.asyncio
async def test_structural_review_stales_when_successor_closure_changes(
    project: LiveProject,
) -> None:
    await seed_structural_outline(project)
    downstream = await seed_structural_task(project, "Downstream")
    final = await seed_structural_task(project, "Final")

    async def add(predecessor: UUID, successor: UUID) -> None:
        async with project.transaction() as tx:
            await SqlAlchemyManualPlanningRepository(tx.session).create_dependency(
                actor=project.actor,
                draft=TaskDependencyDraft.create(
                    predecessor_task_id=predecessor, successor_task_id=successor
                ),
                request_id="add-edge",
                idempotency_key=str(predecessor),
                request_fingerprint=str(successor),
            )

    await add(project.unrelated, downstream)
    response = await prepare_structural(
        project,
        task_ids=(project.target, project.unrelated),
        patch=[structural_dependency(project.target, project.unrelated)],
    )
    assert response.status_code == 200, response.text
    await add(downstream, final)
    with pytest.raises(ProposalStaleError):
        await project.approve(UUID(response.json()["approval_id"]))


@pytest.mark.asyncio
async def test_unmapped_dependency_keeps_approved_outline_source(project: LiveProject) -> None:
    items = await seed_structural_outline(project)
    other = await seed_structural_task(project, "Unrelated successor")
    before = await read_structural_outline(project)
    horizon = await prepare_structural(
        project,
        outline_ids=(items.next_task,),
        task_ids=(project.target,),
        patch=[create_unassigned(items.next_task, project)],
    )
    edge = await prepare_structural(
        project,
        task_ids=(project.unrelated, other),
        patch=[structural_dependency(project.unrelated, other)],
        key="prepare-unrelated-edge",
    )
    assert horizon.status_code == edge.status_code == 200
    await project.approve(UUID(edge.json()["approval_id"]))

    assert await read_structural_outline(project) == before
    applied = await project.approve(UUID(horizon.json()["approval_id"]))
    assert len(applied.created.task_ids) == 1


@pytest.mark.asyncio
async def test_defer_preserves_history_and_required_deliverable(project: LiveProject) -> None:
    items = await seed_structural_outline(project)
    before = await read_structural_outline(project)
    response = await prepare_structural(
        project,
        outline_ids=(items.sibling,),
        patch=[{"kind": "defer_outline", "item_id": str(items.sibling)}],
    )
    assert response.status_code == 200, response.text
    await project.approve(UUID(response.json()["approval_id"]))
    after = await read_structural_outline(project)
    assert after["deferred_item_ids"] == [str(items.sibling)]
    assert str(items.sibling) in after["remaining_item_ids"]
    assert after["outline"]["deliverables"][0]["requiredness"] == "REQUIRED"
    assert [item["id"] for item in after["outline"]["work_items"]] == [
        item["id"] for item in before["outline"]["work_items"]
    ]


@pytest.mark.asyncio
async def test_defer_work_package_requires_scope_for_affected_children(
    project: LiveProject,
) -> None:
    items = await seed_structural_outline(project, package_contains_materialized_task=False)
    patch: list[dict[str, object]] = [{"kind": "defer_outline", "item_id": str(items.package)}]
    response = await prepare_structural(project, outline_ids=(items.package,), patch=patch)
    assert response.status_code == 422, response.text
    assert response.json()["error"]["details"]["reason_code"] == "STRUCTURAL_DEFER_OUTSIDE_SCOPE"

    scope = (items.package, items.next_task)
    response = await prepare_structural(project, outline_ids=scope, patch=patch)
    assert response.status_code == 200, response.text
    await project.approve(UUID(response.json()["approval_id"]))
    after = await read_structural_outline(project)
    assert set(after["deferred_item_ids"]) == set(map(str, scope))


@pytest.mark.asyncio
async def test_materialized_task_cancel_is_unavailable_under_current_policy(
    project: LiveProject,
) -> None:
    items = await seed_structural_outline(project)
    before = await read_structural_outline(project)
    response = await prepare_structural(
        project,
        outline_ids=(items.predecessor,),
        patch=[{"kind": "defer_outline", "item_id": str(items.predecessor)}],
    )
    assert response.status_code == 422, response.text
    assert await read_structural_outline(project) == before


@pytest.mark.asyncio
async def test_refine_creates_child_and_can_materialize_in_a_second_review(
    project: LiveProject,
) -> None:
    items = await seed_structural_outline(project)
    child_id, criterion_id = uuid4(), uuid4()
    response = await prepare_structural(
        project,
        outline_ids=(items.package, child_id),
        patch=[
            {
                "kind": "refine_outline",
                "parent_id": str(items.package),
                "item_id": str(child_id),
                "item_kind": "TASK",
                "title": "Check rollback",
                "acceptance_criterion": "A rollback can be observed in staging",
                "acceptance_criterion_id": str(criterion_id),
            }
        ],
    )
    assert response.status_code == 200, response.text
    prepared = response.json()
    competing = await prepare_structural(
        project,
        outline_ids=(items.sibling,),
        patch=[{"kind": "defer_outline", "item_id": str(items.sibling)}],
        key="prepare-competing-review",
    )
    assert competing.status_code == 200, competing.text

    await project.approve(UUID(prepared["approval_id"]))
    with pytest.raises(ProposalStaleError):
        await project.approve(UUID(competing.json()["approval_id"]))
    follow_up = await prepare_structural(
        project,
        outline_ids=(child_id,),
        patch=[create_unassigned(child_id, project)],
        key="prepare-materialize-child",
    )
    assert follow_up.status_code == 200, follow_up.text
    follow_up_body = follow_up.json()
    source = follow_up_body["review"]["read_set"]["outline_source"]
    assert source["approval_id"] == prepared["approval_id"]
    assert source["proposal_id"] == prepared["proposal_id"]
    result = await project.approve(UUID(follow_up_body["approval_id"]))
    (created_task,) = result.created.task_ids
    (created_criterion,) = result.created.acceptance_criterion_ids
    async with project.engine.connect() as connection:
        evidence = (
            await connection.execute(
                text("SELECT task_id, text FROM acceptance_criteria WHERE id=:id"),
                {"id": created_criterion},
            )
        ).one()
    assert tuple(evidence) == (created_task, "A rollback can be observed in staging")
    after = await read_structural_outline(project)
    assert after["task_ids_by_plan_item"][str(child_id)] == str(created_task)
    assert after["task_ids_by_plan_item"][str(items.predecessor)] == str(project.target)
    assert str(items.sibling) in after["remaining_item_ids"]
    assert str(items.next_task) in after["remaining_item_ids"]


@pytest.mark.asyncio
async def test_dependency_reversal_records_one_approved_baseline(project: LiveProject) -> None:
    await seed_structural_outline(project)
    async with project.transaction() as tx:
        await add_dependency(project, tx)
    left, right = (
        {"kind": "task", "id": str(task)} for task in (project.unrelated, project.target)
    )
    response = await prepare_structural(
        project,
        task_ids=(project.target, project.unrelated),
        patch=[
            {"kind": "add_dependency", "predecessor": right, "successor": left},
            {"kind": "remove_dependency", "predecessor": left, "successor": right},
        ],
    )
    assert response.status_code == 200, response.text
    prepared = response.json()
    graph_diff = prepared["review"]["write_set"]
    assert graph_diff["removed_dependencies"][0]["expected_version"] == 1
    assert graph_diff["added_dependencies"] == [{"predecessor": right, "successor": left}]
    result = await project.approve(UUID(prepared["approval_id"]))
    assert len(result.created.dependency_ids) == 1
    async with project.engine.connect() as connection:
        rows = await connection.execute(
            text(
                "SELECT kind, payload FROM weekly_plan_baselines "
                "WHERE project_week_id=:week ORDER BY sequence"
            ),
            {"week": project.week},
        )
        original, revised = rows.all()
    assert original.kind == "MANUAL"
    assert revised.kind == "APPROVED"
    before = {item["task_id"]: item["predecessor_ids"] for item in original.payload["task_entries"]}
    after = {item["task_id"]: item["predecessor_ids"] for item in revised.payload["task_entries"]}
    assert before == {str(project.target): [str(project.unrelated)], str(project.unrelated): []}
    assert after == {str(project.target): [], str(project.unrelated): [str(project.target)]}


@pytest.mark.asyncio
async def test_project_bound_scope_rejects_cross_tenant_task(project: LiveProject) -> None:
    await seed_structural_outline(project)
    foreign, _ = await seed(project.engine)
    project_id, task_id = uuid4(), uuid4()
    async with project.engine.begin() as connection:
        params = {
            "organization": foreign.organization_id,
            "actor": foreign.membership_id,
            "project": project_id,
            "task": task_id,
        }
        await connection.execute(
            text(
                "INSERT INTO projects (id,organization_id,name,created_by_membership_id,"
                "updated_by_membership_id) VALUES (:project,:organization,'Foreign',:actor,:actor)"
            ),
            params,
        )
        await connection.execute(
            text(
                "INSERT INTO tasks (id,organization_id,project_id,title,status,"
                "created_by_membership_id,updated_by_membership_id) VALUES "
                "(:task,:organization,:project,'Foreign task','TO_DO',:actor,:actor)"
            ),
            params,
        )
    response = await prepare_structural(
        project,
        task_ids=(task_id, project.target),
        patch=[
            {
                "kind": "add_dependency",
                "predecessor": {"kind": "task", "id": str(task_id)},
                "successor": {"kind": "task", "id": str(project.target)},
            }
        ],
    )
    assert response.status_code == 422, response.text
    assert response.json()["error"]["details"]["reason_code"] == "STRUCTURAL_TASK_SCOPE_INVALID"


@pytest.mark.asyncio
async def test_existing_outline_prerequisite_outside_projection_blocks_prepare(
    project: LiveProject,
) -> None:
    items = await seed_structural_outline(project)
    async with project.engine.begin() as connection:
        await connection.execute(
            text(
                "UPDATE projects SET approved_plan_outline=jsonb_set("
                "approved_plan_outline,'{outline,dependencies,0,predecessor_id}',"
                "to_jsonb(CAST(:predecessor AS text))) WHERE id=:project"
            ),
            {"predecessor": str(items.sibling), "project": project.project},
        )
    response = await prepare_structural(
        project, outline_ids=(items.next_task,), patch=[create_unassigned(items.next_task, project)]
    )
    assert response.status_code == 422, response.text
    assert (
        response.json()["error"]["details"]["reason_code"]
        == "STRUCTURAL_PREREQUISITE_OUTSIDE_PROJECTION"
    )
