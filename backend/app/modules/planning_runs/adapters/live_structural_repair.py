"""Project-locked structural reviews and their atomic Work Domain writes."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.identity.domain.auth import AuthenticatedActor
from app.modules.planning_runs.adapters.live_plan_repair import (
    LivePlanRepairRepository,
    approved_project_deadline,
)
from app.modules.planning_runs.application.approval_ports import CreatedBusinessIds
from app.modules.planning_runs.application.run_service import fingerprint
from app.modules.planning_runs.domain.live_plan_change import (
    ScheduleDeliverableImpact,
    ScheduleWeekRead,
)
from app.modules.planning_runs.domain.live_structural_change import (
    AddDependency,
    CreateUnassignedTask,
    DeferOutline,
    ExistingStructuralDependency,
    RefineOutline,
    RemoveDependency,
    StructuralChange,
    StructuralDependency,
    StructuralEndpoint,
    StructuralFinding,
    StructuralMilestoneRead,
    StructuralNewTask,
    StructuralOutlineSource,
    StructuralReadSet,
    StructuralRepairPreview,
    StructuralRepairScope,
    StructuralRepairValidationError,
    StructuralTaskRead,
    StructuralWriteSet,
)
from app.modules.planning_runs.domain.models import ProposalStaleError, ProposalValidationError
from app.modules.progress.adapters.progress_repository import capture_project_baselines
from app.modules.work.adapters.database_models import ProjectModel, TaskModel
from app.modules.work.adapters.task_repository import SqlAlchemyTaskRepository
from app.modules.work.domain.approved_plan_outline import (
    ApprovedOutlineRevision,
    ApprovedPlanOutlineV1,
)
from app.modules.work.domain.tasks import TaskDraft, TaskError, TaskStatus
from app.modules.work.planning.adapters.database_models import (
    MilestoneModel,
    ProjectWeekModel,
    TaskDependencyModel,
)
from app.modules.work.planning.adapters.manual_repository import SqlAlchemyManualPlanningRepository
from app.modules.work.planning.domain.acceptance_criteria import (
    AcceptanceCriterionDraft,
    AcceptanceCriterionError,
)
from app.modules.work.planning.domain.dependencies import (
    TaskDependencyDraft,
    would_create_dependency_cycle,
)
from app.modules.work.planning.domain.project_weeks import ProjectWeekStatus
from work_management_ai.schemas.adaptive_planning import DraftDependency
from work_management_ai.workflows.planning.adaptive_materialization import (
    ExistingTaskRef,
    MaterializationScope,
    ReadinessEvidence,
    SharedCriterion,
    SharedWorkItem,
    derive_execution_readiness,
)

type Edge = tuple[StructuralEndpoint, StructuralEndpoint]


def _only[T](patch: tuple[StructuralChange, ...], kind: type[T]) -> Iterable[T]:
    return (change for change in patch if isinstance(change, kind))


def _task_draft(project_id: UUID, task: StructuralNewTask) -> TaskDraft:
    return TaskDraft.create(
        project_id=project_id,
        project_week_id=task.project_week_id,
        milestone_id=task.milestone_id,
        title=task.item.title,
        description=None,
        assignee_membership_id=None,
        required_skill_labels=(),
        estimated_effort_hours=task.estimated_effort_hours,
        due_date=task.due_date,
    )


@dataclass(frozen=True)
class OutlineChanges:
    approved: ApprovedPlanOutlineV1
    items: dict[UUID, SharedWorkItem]
    new_items: tuple[SharedWorkItem, ...]
    deferred_items: tuple[SharedWorkItem, ...]
    selected: set[UUID]

    @classmethod
    def build(
        cls,
        approved: ApprovedPlanOutlineV1,
        scope: StructuralRepairScope,
        patch: tuple[StructuralChange, ...],
    ) -> OutlineChanges:
        outline = approved.outline
        items = {item.id: item for item in outline.work_items}
        deliverable_ids = {item.id for item in outline.deliverables}
        remaining = set(approved.remaining_item_ids)
        deferred = set(approved.deferred_item_ids)
        scoped = set(scope.outline_item_ids)
        new_ids = {change.item_id for change in _only(patch, RefineOutline)}
        if not scoped <= items.keys() | deliverable_ids | new_ids:
            raise StructuralRepairValidationError("STRUCTURAL_OUTLINE_SCOPE_INVALID")
        used_ids = (
            items.keys()
            | deliverable_ids
            | {item.id for item in outline.milestones}
            | {item.id for item in outline.success_criteria}
            | {
                criterion.id
                for item in (*outline.work_items, *outline.deliverables)
                for criterion in item.acceptance_criteria
            }
        )
        new_items: list[SharedWorkItem] = []
        for change in _only(patch, RefineOutline):
            parent = items.get(change.parent_id)
            allowed_parent = change.parent_id in deliverable_ids or (
                parent is not None
                and parent.kind == "WORK_PACKAGE"
                and parent.id in remaining
                and parent.id not in deferred
            )
            if not allowed_parent or change.parent_id not in scoped:
                raise StructuralRepairValidationError("STRUCTURAL_REFINEMENT_PARENT_UNAVAILABLE")
            if change.item_id in used_ids:
                raise StructuralRepairValidationError("STRUCTURAL_PLAN_ITEM_ID_EXISTS")
            used_ids.add(change.item_id)
            criterion_id, statement = change.acceptance_criterion_id, change.acceptance_criterion
            if (criterion_id is None) != (statement is None) or criterion_id in used_ids:
                raise StructuralRepairValidationError("STRUCTURAL_CRITERION_INVALID")
            criteria: tuple[SharedCriterion, ...] = ()
            if criterion_id is not None and statement is not None:
                used_ids.add(criterion_id)
                criteria = (
                    SharedCriterion(
                        id=criterion_id,
                        statement=statement,
                        verification=None,
                        requiredness="REQUIRED",
                    ),
                )
            item = SharedWorkItem(
                id=change.item_id,
                parent_id=change.parent_id,
                kind=change.item_kind,
                title=change.title,
                maturity="OUTLINED",
                acceptance_criteria=criteria,
            )
            items[item.id] = item
            new_items.append(item)
            remaining.add(item.id)

        children: dict[UUID, list[UUID]] = defaultdict(list)
        for item in items.values():
            children[item.parent_id].append(item.id)
        newly_deferred: set[UUID] = set()
        for change in _only(patch, DeferOutline):
            if change.item_id in approved.task_ids_by_plan_item:
                raise StructuralRepairValidationError("STRUCTURAL_KEEP_MATERIALIZED_TASK")
            if (
                change.item_id not in scoped
                or change.item_id not in remaining
                or (
                    change.item_id in deferred
                    or change.item_id in newly_deferred
                    or change.item_id in new_ids
                )
            ):
                raise StructuralRepairValidationError("STRUCTURAL_DEFER_TARGET_UNAVAILABLE")
            branch = {change.item_id}
            pending = [change.item_id]
            while pending:
                parent_id = pending.pop()
                for child_id in children[parent_id]:
                    if child_id not in branch:
                        branch.add(child_id)
                        pending.append(child_id)
            if not branch <= remaining or branch & (
                approved.task_ids_by_plan_item.keys() | new_ids
            ):
                raise StructuralRepairValidationError("STRUCTURAL_KEEP_MATERIALIZED_TASK")
            to_defer = branch - deferred
            if not to_defer <= scoped:
                raise StructuralRepairValidationError("STRUCTURAL_DEFER_OUTSIDE_SCOPE")
            newly_deferred.update(to_defer)

        selected: set[UUID] = set()
        for change in _only(patch, CreateUnassignedTask):
            item_id = change.item_id
            item = items.get(item_id)
            if (
                item_id not in scoped
                or item_id not in remaining
                or item_id in selected
                or item_id in deferred
                or item_id in newly_deferred
                or item_id in approved.task_ids_by_plan_item
                or item is None
                or item.kind != "TASK"
            ):
                raise StructuralRepairValidationError("STRUCTURAL_TASK_TARGET_UNAVAILABLE")
            selected.add(item_id)

        return cls(
            approved=approved.model_copy(
                update={
                    "remaining_item_ids": tuple(
                        item for item in items if item in remaining - selected
                    ),
                    "deferred_item_ids": tuple(
                        item for item in items if item in deferred | newly_deferred
                    ),
                    "outline": outline.model_copy(update={"work_items": tuple(items.values())}),
                }
            ),
            items=items,
            new_items=tuple(new_items),
            deferred_items=tuple(item for item in items.values() if item.id in newly_deferred),
            selected=selected,
        )

    def deliverable_ids(self, changed_ids: set[UUID]) -> set[UUID]:
        visited: set[UUID] = set()
        deliverable_ids = {item.id for item in self.approved.outline.deliverables}
        reached: set[UUID] = set()
        for changed in changed_ids:
            current = changed
            while current in self.items and current not in visited:
                visited.add(current)
                current = self.items[current].parent_id
            if current in deliverable_ids:
                reached.add(current)
        return reached


class StructuralGraph:
    def __init__(
        self,
        outline: OutlineChanges,
        scope: StructuralRepairScope,
        tasks: dict[UUID, TaskModel],
        dependencies: Iterable[TaskDependencyModel],
    ) -> None:
        self.outline = outline
        self.scope = scope
        self.tasks = tasks
        self.business_by_item = outline.approved.task_ids_by_plan_item
        self.item_by_business = {task: item for item, task in self.business_by_item.items()}
        self.project_edges: dict[Edge, TaskDependencyModel] = {
            (
                StructuralEndpoint(kind="task", id=row.predecessor_task_id),
                StructuralEndpoint(kind="task", id=row.successor_task_id),
            ): row
            for row in dependencies
        }
        self.outline_edges = {
            (edge.predecessor_id, edge.successor_id)
            for edge in outline.approved.outline.dependencies
        }
        self.additions: dict[Edge, StructuralDependency] = {}
        self.removals: dict[Edge, ExistingStructuralDependency] = {}
        self.touched_tasks: set[UUID] = set()
        self.existing_refs: dict[UUID, ExistingTaskRef] = {}

    def _resolve(
        self, endpoint: StructuralEndpoint, *, inherited: bool = False
    ) -> StructuralEndpoint:
        if endpoint.kind == "plan_item":
            if not inherited and endpoint.id not in self.scope.outline_item_ids:
                raise StructuralRepairValidationError("STRUCTURAL_DEPENDENCY_OUTSIDE_SCOPE")
            if endpoint.id in self.outline.selected:
                return endpoint
            task_id = self.business_by_item.get(endpoint.id)
            if task_id is None or task_id not in self.tasks:
                raise StructuralRepairValidationError("STRUCTURAL_PREREQUISITE_OUTSIDE_PROJECTION")
            task = self.tasks[task_id]
            self.existing_refs[endpoint.id] = ExistingTaskRef(
                plan_item_id=endpoint.id,
                task_id=task_id,
                project_id=task.project_id,
                finish_date=task.due_date,
            )
            endpoint = StructuralEndpoint(kind="task", id=task_id)
        if endpoint.id not in self.scope.task_ids or endpoint.id not in self.tasks:
            raise StructuralRepairValidationError("STRUCTURAL_DEPENDENCY_OUTSIDE_SCOPE")
        self.touched_tasks.add(endpoint.id)
        return endpoint

    def _plan_id(self, endpoint: StructuralEndpoint) -> UUID | None:
        return (
            endpoint.id if endpoint.kind == "plan_item" else self.item_by_business.get(endpoint.id)
        )

    def _validate_successor(self, endpoint: StructuralEndpoint) -> None:
        if endpoint.kind == "task" and self.tasks[endpoint.id].status != TaskStatus.TO_DO:
            raise StructuralRepairValidationError("STRUCTURAL_KEEP_STARTED_SUCCESSOR")

    @staticmethod
    def _snapshot(edge: Edge, row: TaskDependencyModel) -> ExistingStructuralDependency:
        return ExistingStructuralDependency(
            predecessor=edge[0],
            successor=edge[1],
            dependency_id=row.id,
            expected_version=row.version,
        )

    def build(self, patch: tuple[StructuralChange, ...]) -> None:
        for change in _only(patch, RemoveDependency):
            edge = (self._resolve(change.predecessor), self._resolve(change.successor))
            self._validate_successor(edge[1])
            row = self.project_edges.get(edge)
            if row is None or edge in self.removals:
                raise StructuralRepairValidationError("STRUCTURAL_DEPENDENCY_MISSING")
            self.removals[edge] = self._snapshot(edge, row)
            left, right = map(self._plan_id, edge)
            if left is not None and right is not None:
                self.outline_edges.discard((left, right))

        for change in _only(patch, AddDependency):
            edge = (self._resolve(change.predecessor), self._resolve(change.successor))
            self._add(edge)
            left, right = map(self._plan_id, edge)
            if left is not None and right is not None:
                self.outline_edges.add((left, right))

        for left, right in sorted(self.outline_edges):
            selected = self.outline.selected
            if right not in selected and (
                left not in selected or right not in self.business_by_item
            ):
                continue
            edge = (
                self._resolve(StructuralEndpoint(kind="plan_item", id=left), inherited=True),
                self._resolve(StructuralEndpoint(kind="plan_item", id=right), inherited=True),
            )
            if edge not in self.additions:
                self._add(edge)

        combined = {
            ((left.kind, left.id), (right.kind, right.id))
            for left, right in self.project_edges.keys() - self.removals.keys()
        }
        for left, right in self.additions:
            left_key, right_key = (left.kind, left.id), (right.kind, right.id)
            if would_create_dependency_cycle(combined, left_key, right_key):
                raise StructuralRepairValidationError("STRUCTURAL_DEPENDENCY_CYCLE")
            combined.add((left_key, right_key))
        original_outline_edges = {
            (edge.predecessor_id, edge.successor_id)
            for edge in self.outline.approved.outline.dependencies
        }
        for left, right in self.outline_edges - original_outline_edges:
            if would_create_dependency_cycle(self.outline_edges, left, right):
                raise StructuralRepairValidationError("STRUCTURAL_OUTLINE_DEPENDENCY_CYCLE")

    def _add(self, edge: Edge) -> None:
        self._validate_successor(edge[1])
        if edge in self.project_edges or edge in self.additions:
            raise StructuralRepairValidationError("STRUCTURAL_DEPENDENCY_EXISTS")
        self.additions[edge] = StructuralDependency(predecessor=edge[0], successor=edge[1])

    def affected_task_ids(self) -> set[UUID]:
        successors: dict[tuple[str, UUID], set[tuple[str, UUID]]] = defaultdict(set)
        for left, right in (
            self.project_edges.keys() - self.removals.keys()
        ) | self.additions.keys():
            successors[left.kind, left.id].add((right.kind, right.id))
        affected = {
            (right.kind, right.id) for _, right in self.additions.keys() | self.removals.keys()
        }
        pending = list(affected)
        while pending:
            neighbors = successors[pending.pop()] - affected
            affected.update(neighbors)
            pending.extend(neighbors)
        return self.touched_tasks | {task_id for kind, task_id in affected if kind == "task"}

    def incident_edges(self, task_ids: set[UUID]) -> tuple[ExistingStructuralDependency, ...]:
        return tuple(
            self._snapshot(edge, row)
            for edge, row in self.project_edges.items()
            if edge[0].id in task_ids or edge[1].id in task_ids
        )

    def pending_edges(self) -> tuple[Edge, ...]:
        return tuple(
            edge
            for edge in self.additions
            if edge[0].kind == "plan_item" or self.tasks[edge[0].id].status != TaskStatus.DONE
        )

    def validate_dependency_dates(
        self,
        pending_edges: tuple[Edge, ...],
        new_tasks: tuple[StructuralNewTask, ...],
        weeks: dict[UUID, ProjectWeekModel],
    ) -> None:
        by_item = {task.item.id: task for task in new_tasks}

        def timing(endpoint: StructuralEndpoint) -> tuple[date | None, ProjectWeekModel | None]:
            task = by_item[endpoint.id] if endpoint.kind == "plan_item" else self.tasks[endpoint.id]
            week = weeks.get(task.project_week_id) if task.project_week_id is not None else None
            return task.due_date, week

        for predecessor, successor in pending_edges:
            left, left_week = timing(predecessor)
            right, right_week = timing(successor)
            left = left or (left_week.start_date if left_week is not None else None)
            right = right or (right_week.end_date if right_week is not None else None)
            if left is not None and right is not None and right < left:
                raise StructuralRepairValidationError("STRUCTURAL_DEPENDENCY_DATE_CONFLICT")

    def readiness(self, item_id: UUID) -> ReadinessEvidence:
        return ReadinessEvidence(
            prerequisites={
                left.id: left.kind == "task" and self.tasks[left.id].status == TaskStatus.DONE
                for left, right in self.additions
                if right.kind == "plan_item" and right.id == item_id
            }
        )


class LiveStructuralRepairRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def build(
        self,
        actor: AuthenticatedActor,
        project: ProjectModel,
        scope: StructuralRepairScope,
        patch: tuple[StructuralChange, ...],
    ) -> tuple[StructuralRepairPreview, ApprovedPlanOutlineV1]:
        project_id = project.id
        if project.approved_plan_outline is None:
            raise StructuralRepairValidationError("STRUCTURAL_APPROVED_OUTLINE_REQUIRED")
        approved = ApprovedPlanOutlineV1.model_validate(project.approved_plan_outline)
        outline = OutlineChanges.build(approved, scope, patch)
        selected_deliverables = outline.deliverable_ids(outline.selected)
        if any(
            deliverable.id in selected_deliverables
            and deliverable.requiredness == "CONDITIONAL"
            and deliverable.condition_met is not True
            for deliverable in approved.outline.deliverables
        ):
            raise StructuralRepairValidationError("STRUCTURAL_DELIVERABLE_CONDITION_UNCONFIRMED")
        organization_id = actor.organization_id
        tasks = {
            task.id: task
            for task in await self.session.scalars(
                select(TaskModel)
                .where(
                    TaskModel.organization_id == organization_id,
                    TaskModel.project_id == project_id,
                    TaskModel.id.in_(scope.task_ids),
                )
                .order_by(TaskModel.id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        }
        if not set(scope.task_ids) <= tasks.keys():
            raise StructuralRepairValidationError("STRUCTURAL_TASK_SCOPE_INVALID")
        edges = await self.session.scalars(
            select(TaskDependencyModel)
            .join(TaskModel, TaskModel.id == TaskDependencyModel.predecessor_task_id)
            .where(
                TaskDependencyModel.organization_id == organization_id,
                TaskModel.project_id == project_id,
            )
            .order_by(
                TaskDependencyModel.predecessor_task_id, TaskDependencyModel.successor_task_id
            )
        )
        graph = StructuralGraph(outline, scope, tasks, edges)
        graph.build(patch)
        milestone_ids_by_item = approved.milestone_ids_by_plan_item
        milestones_by_deliverable: dict[UUID, set[UUID]] = defaultdict(set)
        for milestone in approved.outline.milestones:
            milestone_id = milestone_ids_by_item.get(milestone.id)
            if milestone_id is not None:
                for deliverable_id in milestone.deliverable_ids:
                    milestones_by_deliverable[deliverable_id].add(milestone_id)
        task_milestones: dict[UUID, UUID] = {}
        for item_id in outline.selected:
            candidates = {
                milestone_id
                for deliverable_id in outline.deliverable_ids({item_id})
                for milestone_id in milestones_by_deliverable[deliverable_id]
            }
            if len(candidates) == 1:
                (task_milestones[item_id],) = candidates
        used_milestones = set(task_milestones.values())
        milestones = {
            row.id: StructuralMilestoneRead(
                milestone_id=row.id, name=row.name, target_date=row.target_date
            )
            for row in await self.session.scalars(
                select(MilestoneModel)
                .where(
                    MilestoneModel.organization_id == organization_id,
                    MilestoneModel.project_id == project_id,
                    MilestoneModel.id.in_(used_milestones),
                )
                .order_by(MilestoneModel.id)
            )
        }
        if used_milestones != milestones.keys():
            raise StructuralRepairValidationError("STRUCTURAL_MILESTONE_UNAVAILABLE")
        new_tasks = tuple(
            StructuralNewTask(
                item=outline.items[change.item_id],
                project_week_id=change.project_week_id,
                due_date=change.due_date,
                estimated_effort_hours=change.estimated_effort_hours,
                milestone_id=task_milestones.get(change.item_id),
            )
            for change in _only(patch, CreateUnassignedTask)
        )
        task_weeks = {task.project_week_id for task in new_tasks}
        if not task_weeks <= set(scope.week_ids):
            raise StructuralRepairValidationError("STRUCTURAL_TASK_WEEK_OUTSIDE_SCOPE")
        successor_weeks = {
            week_id
            for _, right in graph.additions.keys() | graph.removals.keys()
            if right.kind == "task" and (week_id := tasks[right.id].project_week_id) is not None
        }
        write_weeks = task_weeks | successor_weeks
        pending_edges = graph.pending_edges()
        dated_tasks = {
            endpoint.id for edge in pending_edges for endpoint in edge if endpoint.kind == "task"
        }
        timing_weeks = {
            week_id
            for task_id in dated_tasks
            if (week_id := tasks[task_id].project_week_id) is not None
        }
        week_ids = write_weeks | timing_weeks
        weeks = {
            week.id: week
            for week in await self.session.scalars(
                select(ProjectWeekModel).where(
                    ProjectWeekModel.organization_id == organization_id,
                    ProjectWeekModel.project_id == project_id,
                    ProjectWeekModel.id.in_(week_ids | set(scope.week_ids)),
                )
            )
        }
        if not (week_ids | set(scope.week_ids)) <= weeks.keys() or any(
            weeks[week].status == ProjectWeekStatus.COMPLETED for week in write_weeks
        ):
            raise StructuralRepairValidationError("STRUCTURAL_TASK_WEEK_UNAVAILABLE")
        graph.validate_dependency_dates(pending_edges, new_tasks, weeks)
        deadline = (
            await approved_project_deadline(self.session, organization_id, approved)
            if new_tasks
            else None
        )
        for task in new_tasks:
            week = weeks[task.project_week_id]
            if task.due_date is not None and not week.start_date <= task.due_date <= week.end_date:
                raise StructuralRepairValidationError("STRUCTURAL_TASK_DUE_DATE_UNAVAILABLE")
            latest = task.due_date or week.end_date
            if deadline is not None and latest > deadline:
                raise StructuralRepairValidationError("STRUCTURAL_TASK_AFTER_DEADLINE")
            milestone = milestones.get(task.milestone_id) if task.milestone_id is not None else None
            if (
                milestone is not None
                and milestone.target_date is not None
                and latest > milestone.target_date
            ):
                raise StructuralRepairValidationError("STRUCTURAL_TASK_AFTER_MILESTONE")
            _task_draft(project_id, task)
            criteria = [
                AcceptanceCriterionDraft.create(
                    task_id=task.item.id, text=item.statement, position=index
                )
                for index, item in enumerate(task.item.acceptance_criteria, start=1)
            ]
            if len({criterion.text for criterion in criteria}) != len(criteria):
                raise StructuralRepairValidationError("STRUCTURAL_DUPLICATE_CRITERION")

        materialization = None
        if task_weeks:
            horizon_days = (
                max(weeks[week].end_date for week in task_weeks)
                - min(weeks[week].start_date for week in task_weeks)
            ).days + 1
            materialization = MaterializationScope(
                project_id=project_id,
                horizon_days=horizon_days,
                selected_item_ids=tuple(task.item.id for task in new_tasks),
            )
        source = approved.structural_revision or approved
        changed_items = {item.id for item in (*outline.new_items, *outline.deferred_items)}
        changed_items.update(outline.selected)
        affected_task_ids = graph.affected_task_ids()
        changed_items.update(
            graph.item_by_business[task]
            for task in affected_task_ids
            if task in graph.item_by_business
        )
        affected_deliverables = outline.deliverable_ids(changed_items)
        findings = [
            StructuralFinding(code="STRUCTURAL_DEPENDENCY_TIMING_UNVERIFIED", affected=edge)
            for edge in pending_edges
        ]
        if new_tasks:
            findings.append(
                StructuralFinding(
                    code="STRUCTURAL_CAPACITY_EVIDENCE_UNAVAILABLE",
                    affected=tuple(
                        StructuralEndpoint(kind="plan_item", id=task.item.id) for task in new_tasks
                    ),
                )
            )
        review = StructuralRepairPreview(
            project_id=project_id,
            scope=scope,
            patch=patch,
            materialization_scope=materialization,
            existing_tasks=tuple(graph.existing_refs[item] for item in sorted(graph.existing_refs)),
            read_set=StructuralReadSet(
                outline_source=StructuralOutlineSource(
                    proposal_id=source.proposal_id,
                    proposal_version=source.proposal_version,
                    approval_id=source.approval_id,
                    digest=fingerprint(
                        "approved_project_outline", approved.model_dump(mode="json")
                    ),
                ),
                tasks=tuple(
                    StructuralTaskRead(
                        task_id=task_id,
                        title=tasks[task_id].title,
                        status=tasks[task_id].status,
                        project_week_id=tasks[task_id].project_week_id,
                        due_date=tasks[task_id].due_date if task_id in dated_tasks else None,
                    )
                    for task_id in sorted(graph.touched_tasks)
                ),
                weeks=tuple(
                    ScheduleWeekRead(
                        week_id=week,
                        start_date=weeks[week].start_date,
                        end_date=weeks[week].end_date,
                        status=weeks[week].status,
                    )
                    for week in sorted(week_ids)
                ),
                incident_dependencies=graph.incident_edges(affected_task_ids),
                milestones=tuple(milestones.values()),
                approved_deadline=deadline,
            ),
            write_set=StructuralWriteSet(
                new_items=outline.new_items,
                deferred_items=outline.deferred_items,
                new_tasks=new_tasks,
                added_dependencies=tuple(graph.additions.values()),
                removed_dependencies=tuple(graph.removals.values()),
                baseline_week_ids=tuple(sorted(write_weeks)),
            ),
            affected_deliverables=tuple(
                ScheduleDeliverableImpact(deliverable_id=item.id, title=item.title)
                for item in approved.outline.deliverables
                if item.id in affected_deliverables
            ),
            affected_task_ids=tuple(sorted(affected_task_ids)),
            readiness=tuple(
                derive_execution_readiness(task.item.id, graph.readiness(task.item.id))
                for task in new_tasks
            ),
            findings=tuple(findings),
        )
        original_edges = {
            (edge.predecessor_id, edge.successor_id) for edge in approved.outline.dependencies
        }
        if graph.outline_edges == original_edges:
            return review, outline.approved
        updated_outline = outline.approved.outline.model_copy(
            update={
                "dependencies": tuple(
                    DraftDependency[UUID](predecessor_id=left, successor_id=right)
                    for left, right in sorted(graph.outline_edges)
                )
            }
        )
        return review, outline.approved.model_copy(update={"outline": updated_outline})

    async def apply(
        self,
        actor: AuthenticatedActor,
        review: StructuralRepairPreview,
        revision: ApprovedOutlineRevision,
        *,
        request_id: str,
    ) -> CreatedBusinessIds:
        project = await LivePlanRepairRepository(self.session).lock_project(
            actor, review.project_id
        )
        try:
            current, outline = await self.build(actor, project, review.scope, review.patch)
        except (AcceptanceCriterionError, ProposalValidationError, TaskError, ValueError) as error:
            raise ProposalStaleError from error
        if current != review:
            raise ProposalStaleError

        changed_weeks = frozenset(current.write_set.baseline_week_ids)
        if changed_weeks:
            await capture_project_baselines(
                self.session,
                actor,
                project.id,
                request_id=request_id,
                idempotency_key=str(revision.approval_id),
                week_ids=changed_weeks,
            )
        tasks = SqlAlchemyTaskRepository(self.session)
        manual = SqlAlchemyManualPlanningRepository(self.session)
        mapping = dict(outline.task_ids_by_plan_item)
        task_ids: list[UUID] = []
        criteria_ids: list[UUID] = []
        added_ids: list[UUID] = []

        def mutation(kind: str, *ids: UUID) -> dict[str, str]:
            key = fingerprint(kind, {"approval": revision.approval_id, "ids": ids})
            return {"request_id": request_id, "idempotency_key": key, "request_fingerprint": key}

        for new in current.write_set.new_tasks:
            result = await tasks.create_task(
                actor=actor,
                draft=_task_draft(project.id, new),
                capture_baseline=False,
                **mutation("task", new.item.id),
            )
            task_id = result.task.id
            mapping[new.item.id] = task_id
            task_ids.append(task_id)
            for index, criterion in enumerate(new.item.acceptance_criteria, start=1):
                created = await manual.create_acceptance_criterion(
                    actor=actor,
                    draft=AcceptanceCriterionDraft.create(
                        task_id=task_id, text=criterion.statement, position=index
                    ),
                    **mutation("criterion", criterion.id),
                )
                criteria_ids.append(created.resource.id)
        for edge in current.write_set.removed_dependencies:
            await manual.delete_dependency(
                actor=actor,
                dependency_id=edge.dependency_id,
                expected_version=edge.expected_version,
                capture_baseline=False,
                **mutation("remove_dependency", edge.dependency_id),
            )
        for edge in current.write_set.added_dependencies:
            left = (
                mapping[edge.predecessor.id]
                if edge.predecessor.kind == "plan_item"
                else edge.predecessor.id
            )
            right = (
                mapping[edge.successor.id]
                if edge.successor.kind == "plan_item"
                else edge.successor.id
            )
            created = await manual.create_dependency(
                actor=actor,
                draft=TaskDependencyDraft.create(predecessor_task_id=left, successor_task_id=right),
                capture_baseline=False,
                **mutation("add_dependency", left, right),
            )
            added_ids.append(created.resource.id)

        if changed_weeks:
            await capture_project_baselines(
                self.session,
                actor,
                project.id,
                kind="APPROVED",
                request_id=request_id,
                idempotency_key=str(revision.approval_id),
                week_ids=changed_weeks,
            )
        updated = outline.model_copy(update={"task_ids_by_plan_item": mapping})
        if updated != ApprovedPlanOutlineV1.model_validate(project.approved_plan_outline):
            project.approved_plan_outline = updated.model_copy(
                update={"structural_revision": revision}
            ).model_dump(mode="json")
            project.version += 1
            project.updated_by_membership_id = actor.membership_id
            project.updated_at = datetime.now(UTC)
        return CreatedBusinessIds(
            project_id=project.id,
            task_ids=tuple(task_ids),
            dependency_ids=tuple(added_ids),
            acceptance_criterion_ids=tuple(criteria_ids),
        )
