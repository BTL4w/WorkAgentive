"""Read and revalidate only the Project graph used by a schedule review."""

from collections import defaultdict
from datetime import UTC, date, datetime
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.identity.adapters.active_scope import active_actor_scope
from app.modules.identity.domain.auth import AuthenticatedActor
from app.modules.organization.domain.roles import MembershipRole
from app.modules.planning_runs.adapters.database_models import ProposalVersionModel
from app.modules.planning_runs.application.run_service import fingerprint
from app.modules.planning_runs.domain.live_plan_change import (
    DeliverableProgress,
    LiveCriterionProgress,
    LiveDeliverableProgress,
    LivePlanReadSet,
    LivePlanWriteSet,
    LiveTaskProgress,
    ScheduleDeliverableImpact,
    ScheduleDependencyImpact,
    ScheduleDependencyRead,
    ScheduleMilestoneRead,
    ScheduleRepairFinding,
    ScheduleRepairPreview,
    ScheduleRepairScope,
    ScheduleTaskChange,
    ScheduleTaskRead,
    ScheduleTaskVersion,
    ScheduleValues,
    ScheduleWeekRead,
)
from app.modules.planning_runs.domain.models import (
    PlanningRunForbiddenError,
    PlanningRunNotFoundError,
    ProposalStaleError,
    ProposalValidationError,
)
from app.modules.progress.adapters.blocker_models import BlockerModel
from app.modules.progress.adapters.completion_models import TaskCompletionCheckModel
from app.modules.progress.adapters.progress_repository import capture_project_baselines
from app.modules.work.adapters.database_models import (
    ProjectModel,
    TaskModel,
    TaskStatusTransitionModel,
)
from app.modules.work.domain.approved_plan_outline import ApprovedPlanOutlineV1
from app.modules.work.domain.tasks import TaskStatus
from app.modules.work.planning.adapters.database_models import (
    AcceptanceCriterionModel,
    MilestoneModel,
    ProjectWeekModel,
    TaskDependencyModel,
)
from app.modules.work.planning.domain.project_weeks import ProjectWeekStatus
from work_management_ai.workflows.planning.planning_assessment import (
    LivePlanSnapshot,
    assess_completion,
    deliverable_branches,
    forecast_plan,
)


async def approved_project_deadline(
    session: AsyncSession, organization_id: UUID, outline: ApprovedPlanOutlineV1 | None
) -> date | None:
    if outline is None:
        return None
    deadline = await session.scalar(
        select(ProposalVersionModel.content["project"]["due_date"].as_string()).where(
            ProposalVersionModel.organization_id == organization_id,
            ProposalVersionModel.proposal_id == outline.proposal_id,
            ProposalVersionModel.version_number == outline.proposal_version,
        )
    )
    return date.fromisoformat(deadline) if deadline is not None else None


class LivePlanRepairRepository:
    """Use the caller's transaction and serialize graph reads with supported writers."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def _authorize(self, actor: AuthenticatedActor) -> None:
        if actor.role not in {MembershipRole.ADMIN, MembershipRole.MANAGER}:
            raise PlanningRunForbiddenError
        if not await self.session.scalar(select(active_actor_scope(actor, manager=True))):
            raise PlanningRunForbiddenError

    async def lock_actor(self, actor: AuthenticatedActor) -> None:
        if not await self.session.scalar(
            select(func.lock_active_membership(actor.organization_id, actor.membership_id))
        ):
            raise PlanningRunForbiddenError
        await self._authorize(actor)

    async def lock_project(self, actor: AuthenticatedActor, project_id: UUID) -> ProjectModel:
        await self._authorize(actor)
        project = await self.session.scalar(
            select(ProjectModel)
            .where(
                ProjectModel.organization_id == actor.organization_id, ProjectModel.id == project_id
            )
            # Non-key plan edits still serialize with writers while report FKs can read the key.
            .with_for_update(key_share=True)
            .execution_options(populate_existing=True)
        )
        if project is None:
            raise PlanningRunNotFoundError
        # Assignment approvals lock the Project before candidate memberships.
        await self.lock_actor(actor)
        return project

    async def read_deliverable_progress(
        self, actor: AuthenticatedActor, project_id: UUID
    ) -> DeliverableProgress:
        await self._authorize(actor)
        organization_id = actor.organization_id
        project = await self.session.scalar(
            select(ProjectModel).where(
                ProjectModel.organization_id == organization_id,
                ProjectModel.id == project_id,
            )
        )
        if project is None:
            raise PlanningRunNotFoundError
        captured_at = datetime.now(UTC)
        if project.approved_plan_outline is None:
            return DeliverableProgress(
                project_id=project_id, captured_at=captured_at, outline_available=False
            )
        approved = ApprovedPlanOutlineV1.model_validate(project.approved_plan_outline)
        mapped_task_ids = tuple(approved.task_ids_by_plan_item.values())
        tasks = {
            row.id: row
            for row in await self.session.scalars(
                select(TaskModel).where(
                    TaskModel.organization_id == organization_id,
                    TaskModel.project_id == project_id,
                    TaskModel.id.in_(mapped_task_ids),
                )
            )
        }
        latest = (
            select(TaskStatusTransitionModel.task_id, TaskStatusTransitionModel.id)
            .where(
                TaskStatusTransitionModel.organization_id == organization_id,
                TaskStatusTransitionModel.task_id.in_(mapped_task_ids),
            )
            .distinct(TaskStatusTransitionModel.task_id)
            .order_by(
                TaskStatusTransitionModel.task_id,
                TaskStatusTransitionModel.task_version_after.desc(),
            )
            .subquery()
        )
        blocked_by_predecessor: dict[UUID, list[UUID]] = defaultdict(list)
        predecessors = await self.session.execute(
            select(TaskDependencyModel.successor_task_id, TaskDependencyModel.predecessor_task_id)
            .join(TaskModel, TaskModel.id == TaskDependencyModel.predecessor_task_id)
            .where(
                TaskDependencyModel.organization_id == organization_id,
                TaskDependencyModel.successor_task_id.in_(tasks),
                TaskModel.project_id == project_id,
                TaskModel.status != TaskStatus.DONE,
            )
            .order_by(
                TaskDependencyModel.successor_task_id, TaskDependencyModel.predecessor_task_id
            )
        )
        for task_id, predecessor_id in predecessors.tuples():
            blocked_by_predecessor[task_id].append(predecessor_id)
        criteria_by_task: dict[UUID, list[LiveCriterionProgress]] = defaultdict(list)
        blockers_by_task: dict[UUID, list[UUID]] = defaultdict(list)
        blocker_rows = await self.session.execute(
            select(BlockerModel.task_id, BlockerModel.id)
            .where(
                BlockerModel.organization_id == organization_id,
                BlockerModel.task_id.in_(tasks),
                BlockerModel.archived.is_(False),
                BlockerModel.status != "RESOLVED",
            )
            .order_by(BlockerModel.task_id, BlockerModel.id)
        )
        for task_id, blocker_id in blocker_rows.tuples():
            blockers_by_task[task_id].append(blocker_id)
        rows = await self.session.execute(
            select(AcceptanceCriterionModel, TaskCompletionCheckModel.id)
            .outerjoin(latest, latest.c.task_id == AcceptanceCriterionModel.task_id)
            .outerjoin(
                TaskCompletionCheckModel,
                (
                    TaskCompletionCheckModel.organization_id
                    == AcceptanceCriterionModel.organization_id
                )
                & (TaskCompletionCheckModel.task_id == AcceptanceCriterionModel.task_id)
                & (TaskCompletionCheckModel.transition_id == latest.c.id)
                & (TaskCompletionCheckModel.criterion_id == AcceptanceCriterionModel.id)
                & (TaskCompletionCheckModel.criterion_version == AcceptanceCriterionModel.version)
                & TaskCompletionCheckModel.confirmed.is_(True),
            )
            .where(
                AcceptanceCriterionModel.organization_id == organization_id,
                AcceptanceCriterionModel.task_id.in_(tasks),
            )
            .order_by(
                AcceptanceCriterionModel.task_id,
                AcceptanceCriterionModel.position,
                AcceptanceCriterionModel.id,
            )
        )
        for criterion, check_id in rows.tuples():
            evidence = check_id if tasks[criterion.task_id].status is TaskStatus.DONE else None
            criteria_by_task[criterion.task_id].append(
                LiveCriterionProgress(
                    criterion_id=criterion.id,
                    statement=criterion.text,
                    status="ATTESTED" if evidence else "MISSING_EVIDENCE",
                    completion_check_id=evidence,
                )
            )

        branches = deliverable_branches(approved.outline)
        deliverables: list[LiveDeliverableProgress] = []
        for deliverable in approved.outline.deliverables:
            branch = branches[deliverable.id]
            mapped = tuple(
                LiveTaskProgress(
                    task_id=task_id,
                    plan_item_id=plan_id,
                    title=tasks[task_id].title,
                    status=tasks[task_id].status,
                    project_week_id=tasks[task_id].project_week_id,
                    due_date=tasks[task_id].due_date,
                    estimated_effort_hours=tasks[task_id].estimated_effort_hours,
                    criteria=tuple(criteria_by_task[task_id]),
                    open_blocker_ids=tuple(blockers_by_task[task_id]),
                    blocking_predecessor_ids=tuple(blocked_by_predecessor[task_id]),
                )
                for plan_id, task_id in approved.task_ids_by_plan_item.items()
                if plan_id in branch and task_id in tasks
            )
            # Task attestations are reported above. The approved outline has no
            # verified binding from those attestations to a deliverable outcome.
            deliverables.append(
                LiveDeliverableProgress(
                    deliverable_id=deliverable.id,
                    title=deliverable.title,
                    requiredness=deliverable.requiredness,
                    condition_met=deliverable.condition_met,
                    remaining_plan_item_ids=tuple(
                        item_id for item_id in approved.remaining_item_ids if item_id in branch
                    ),
                    criteria=tuple(
                        LiveCriterionProgress(
                            criterion_id=criterion.id,
                            statement=criterion.statement,
                            status="MISSING_EVIDENCE",
                            requiredness=criterion.requiredness,
                        )
                        for criterion in deliverable.acceptance_criteria
                    ),
                    tasks=mapped,
                )
            )
        progress = DeliverableProgress(
            project_id=project_id,
            captured_at=captured_at,
            outline_available=True,
            deliverables=tuple(deliverables),
            success_criteria=tuple(
                LiveCriterionProgress(
                    criterion_id=criterion.id,
                    statement=criterion.statement,
                    status="MISSING_EVIDENCE",
                    requiredness=criterion.requiredness,
                )
                for criterion in approved.outline.success_criteria
            ),
        )
        # Task attestations do not verify outcome criteria. There is currently no
        # approved outcome-attestation source or reviewed comparison cohort.
        return progress.model_copy(
            update={
                "completion_assessment": assess_completion(approved, progress),
                "forecast": forecast_plan(
                    LivePlanSnapshot(
                        organization_id=organization_id,
                        project_id=project_id,
                        captured_at=captured_at,
                    ),
                    (),
                ),
            }
        )

    async def build_schedule_repair(
        self,
        actor: AuthenticatedActor,
        project_id: UUID,
        requested_scope: ScheduleRepairScope,
        candidate_patch: tuple[ScheduleTaskChange, ...],
    ) -> ScheduleRepairPreview:
        project = await self.lock_project(actor, project_id)
        outline = (
            ApprovedPlanOutlineV1.model_validate(project.approved_plan_outline)
            if project.approved_plan_outline is not None
            else None
        )
        approved_deadline = await approved_project_deadline(
            self.session, actor.organization_id, outline
        )
        target_ids = {change.task_id for change in candidate_patch}
        scope_tasks = set(requested_scope.task_ids)
        scope_weeks = set(requested_scope.week_ids)
        if (
            not target_ids
            or len(target_ids) != len(candidate_patch)
            or not target_ids <= scope_tasks
        ):
            raise ProposalValidationError("SCHEDULE_REPAIR_TARGET_OUTSIDE_SCOPE")

        organization_id = actor.organization_id
        edges = tuple(
            ScheduleDependencyRead(predecessor_id=left, successor_id=right)
            for left, right in (
                await self.session.execute(
                    select(
                        TaskDependencyModel.predecessor_task_id,
                        TaskDependencyModel.successor_task_id,
                    )
                    .join(TaskModel, TaskModel.id == TaskDependencyModel.predecessor_task_id)
                    .where(
                        TaskDependencyModel.organization_id == organization_id,
                        TaskModel.organization_id == organization_id,
                        TaskModel.project_id == project_id,
                    )
                    .order_by(
                        TaskDependencyModel.predecessor_task_id,
                        TaskDependencyModel.successor_task_id,
                    )
                )
            ).tuples()
        )
        successors: dict[UUID, set[UUID]] = {}
        for edge in edges:
            successors.setdefault(edge.predecessor_id, set()).add(edge.successor_id)
        affected = set(target_ids)
        frontier = list(target_ids)
        while frontier:
            additional = successors.get(frontier.pop(), set()) - affected
            affected.update(additional)
            frontier.extend(additional)
        incident = tuple(
            edge
            for edge in edges
            if edge.predecessor_id in affected or edge.successor_id in affected
        )
        task_ids = affected | {edge.predecessor_id for edge in incident}
        tasks = {
            row.id: row
            for row in await self.session.scalars(
                select(TaskModel)
                .where(
                    TaskModel.organization_id == organization_id,
                    TaskModel.project_id == project_id,
                    TaskModel.id.in_(task_ids),
                )
                .order_by(TaskModel.id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        }
        if task_ids != tasks.keys():
            raise ProposalValidationError("SCHEDULE_REPAIR_TASK_UNAVAILABLE")

        weeks = {
            row.id: ScheduleWeekRead(
                week_id=row.id, start_date=row.start_date, end_date=row.end_date, status=row.status
            )
            for row in await self.session.scalars(
                select(ProjectWeekModel)
                .where(
                    ProjectWeekModel.organization_id == organization_id,
                    ProjectWeekModel.project_id == project_id,
                    ProjectWeekModel.id.in_(scope_weeks),
                )
                .order_by(ProjectWeekModel.id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        }
        if scope_weeks != weeks.keys():
            raise ProposalValidationError("SCHEDULE_REPAIR_WEEK_UNAVAILABLE")

        milestone_ids = {tasks[task_id].milestone_id for task_id in target_ids} - {None}
        milestones = {
            row.id: ScheduleMilestoneRead(milestone_id=row.id, target_date=row.target_date)
            for row in await self.session.scalars(
                select(MilestoneModel)
                .where(
                    MilestoneModel.organization_id == organization_id,
                    MilestoneModel.project_id == project_id,
                    MilestoneModel.id.in_(milestone_ids),
                )
                .order_by(MilestoneModel.id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        }
        changes: list[ScheduleTaskVersion] = []
        findings: list[ScheduleRepairFinding] = []
        for patch in sorted(candidate_patch, key=lambda item: item.task_id):
            task = tasks[patch.task_id]
            before = ScheduleValues.model_validate(task, from_attributes=True)
            after = ScheduleValues.model_validate(
                {**before.model_dump(), **patch.model_dump(exclude_unset=True, exclude={"task_id"})}
            )
            source_week, destination_week = before.project_week_id, after.project_week_id
            if (
                source_week is None
                or destination_week is None
                or source_week not in weeks
                or destination_week not in weeks
            ):
                raise ProposalValidationError("SCHEDULE_REPAIR_WEEK_OUTSIDE_SCOPE")
            if before == after:
                raise ProposalValidationError("SCHEDULE_REPAIR_NO_CHANGE")
            changes.append(
                ScheduleTaskVersion(
                    task_id=task.id,
                    title=task.title,
                    expected_version=task.version,
                    before=before,
                    after=after,
                )
            )
            week = weeks[destination_week]
            milestone = milestones.get(task.milestone_id) if task.milestone_id else None
            codes: list[str] = []
            if after.due_date is None or after.estimated_effort_hours is None:
                codes.append("SCHEDULE_DETAILS_REQUIRED")
            if approved_deadline and after.due_date and after.due_date > approved_deadline:
                codes.append("SCHEDULE_APPROVED_DEADLINE_EXCEEDED")
            if task.status is TaskStatus.DONE:
                codes.append("SCHEDULE_TASK_DONE")
            if ProjectWeekStatus.COMPLETED in {weeks[source_week].status, week.status}:
                codes.append("SCHEDULE_WEEK_CLOSED")
            if after.due_date and not week.start_date <= after.due_date <= week.end_date:
                codes.append("SCHEDULE_DUE_OUTSIDE_WEEK")
            if (
                after.due_date
                and milestone
                and milestone.target_date
                and after.due_date > milestone.target_date
            ):
                codes.append("SCHEDULE_DUE_AFTER_MILESTONE")
            findings.extend(
                ScheduleRepairFinding(code=code, status="BLOCKED", task_ids=(task.id,))
                for code in codes
            )
            if (
                before.estimated_effort_hours != after.estimated_effort_hours
                or source_week != destination_week
            ):
                findings.append(
                    ScheduleRepairFinding(
                        code="SCHEDULE_CAPACITY_EVIDENCE_UNAVAILABLE",
                        status="INCONCLUSIVE",
                        task_ids=(task.id,),
                    )
                )

        due_dates = {task.id: task.due_date for task in tasks.values()}
        due_dates.update({change.task_id: change.after.due_date for change in changes})
        impacts: list[ScheduleDependencyImpact] = []
        for edge in incident:
            if tasks[edge.successor_id].status is TaskStatus.DONE:
                continue
            predecessor_status = tasks[edge.predecessor_id].status
            left, right = due_dates[edge.predecessor_id], due_dates[edge.successor_id]
            gap = (
                (right - left).days
                if left is not None
                and right is not None
                and predecessor_status is not TaskStatus.DONE
                else None
            )
            impacts.append(
                ScheduleDependencyImpact(
                    predecessor_id=edge.predecessor_id,
                    successor_id=edge.successor_id,
                    due_date_gap_days=gap,
                    predecessor_status=predecessor_status,
                )
            )
            if gap is not None and gap < 0:
                findings.append(
                    ScheduleRepairFinding(
                        code="SCHEDULE_DEPENDENCY_DATE_CONFLICT",
                        status="BLOCKED",
                        task_ids=(edge.predecessor_id, edge.successor_id),
                    )
                )
            elif predecessor_status is not TaskStatus.DONE:
                findings.append(
                    ScheduleRepairFinding(
                        code="SCHEDULE_DEPENDENCY_TIMING_UNVERIFIED",
                        status="INCONCLUSIVE",
                        task_ids=(edge.predecessor_id, edge.successor_id),
                    )
                )

        affected_deliverables: tuple[ScheduleDeliverableImpact, ...] = ()
        if outline is not None:
            branches = deliverable_branches(outline.outline)
            affected_plan_items = {
                plan_id
                for plan_id, task_id in outline.task_ids_by_plan_item.items()
                if task_id in affected
            }
            affected_deliverables = tuple(
                ScheduleDeliverableImpact(deliverable_id=item.id, title=item.title)
                for item in outline.outline.deliverables
                if branches[item.id] & affected_plan_items
            )

        projection = LivePlanReadSet(
            incident_task_ids=tuple(sorted(affected)),
            tasks=tuple(
                ScheduleTaskRead(
                    task_id=task.id,
                    project_week_id=task.project_week_id if task.id in target_ids else None,
                    due_date=task.due_date
                    if task.id in target_ids or task.status is not TaskStatus.DONE
                    else None,
                    status=task.status,
                    milestone_id=task.milestone_id if task.id in target_ids else None,
                )
                for task in tasks.values()
            ),
            weeks=tuple(weeks.values()),
            milestones=tuple(milestones.values()),
            incident_dependencies=incident,
            approved_deadline=approved_deadline,
            digest="0" * 64,
        )
        return ScheduleRepairPreview(
            project_id=project_id,
            scope=ScheduleRepairScope(
                task_ids=tuple(sorted(scope_tasks)), week_ids=tuple(sorted(scope_weeks))
            ),
            read_set=projection.model_copy(
                update={
                    "digest": fingerprint(
                        "live-schedule-read", projection.model_dump(mode="json", exclude={"digest"})
                    )
                }
            ),
            write_set=LivePlanWriteSet(tasks=tuple(changes)),
            affected_task_ids=tuple(sorted(affected)),
            dependency_impact=tuple(impacts),
            affected_deliverables=affected_deliverables,
            findings=tuple(findings),
        )

    async def verify_schedule_repair(
        self, actor: AuthenticatedActor, approved_review: ScheduleRepairPreview
    ) -> None:
        if not approved_review.can_approve:
            raise ProposalValidationError("SCHEDULE_REPAIR_BLOCKED")
        patch = tuple(
            ScheduleTaskChange.model_validate(
                {
                    "task_id": change.task_id,
                    **{
                        key: value
                        for key, value in change.after.model_dump().items()
                        if change.before.model_dump()[key] != value
                    },
                }
            )
            for change in approved_review.write_set.tasks
        )
        try:
            current = await self.build_schedule_repair(
                actor, approved_review.project_id, approved_review.scope, patch
            )
        except (PlanningRunNotFoundError, ProposalValidationError) as error:
            raise ProposalStaleError("SCHEDULE_REPAIR_CONTEXT_CHANGED") from error
        if current != approved_review:
            raise ProposalStaleError("SCHEDULE_REPAIR_CONTEXT_CHANGED")

    async def apply_schedule_repair(
        self,
        actor: AuthenticatedActor,
        approved_review: ScheduleRepairPreview,
        now: datetime,
        *,
        request_id: str,
        idempotency_key: str,
    ) -> tuple[UUID, ...]:
        await self.verify_schedule_repair(actor, approved_review)
        changed_weeks = frozenset(
            week_id
            for change in approved_review.write_set.tasks
            for week_id in (change.before.project_week_id, change.after.project_week_id)
            if week_id is not None
        )
        await capture_project_baselines(
            self.session,
            actor,
            approved_review.project_id,
            request_id=request_id,
            idempotency_key=idempotency_key,
            week_ids=changed_weeks,
        )
        task_ids: list[UUID] = []
        for change in approved_review.write_set.tasks:
            row = await self.session.get(TaskModel, change.task_id)
            if row is None or row.version != change.expected_version:
                raise ProposalStaleError("SCHEDULE_REPAIR_CONTEXT_CHANGED")
            row.project_week_id = change.after.project_week_id
            row.due_date = change.after.due_date
            row.estimated_effort_hours = change.after.estimated_effort_hours
            row.version += 1
            row.updated_by_membership_id = actor.membership_id
            row.updated_at = now
            task_ids.append(row.id)
        await self.session.flush()
        await capture_project_baselines(
            self.session,
            actor,
            approved_review.project_id,
            kind="APPROVED",
            request_id=request_id,
            idempotency_key=idempotency_key,
            week_ids=changed_weeks,
        )
        return tuple(task_ids)
