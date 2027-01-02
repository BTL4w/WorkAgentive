"""Project only verified task change previews from the owner's completed chat turns."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import cast
from uuid import UUID, uuid5

from pydantic import ValidationError
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.modules.assistant.adapters.database_models import (
    AgentRunModel,
    AssistantConversationModel,
    AssistantTurnModel,
    OrchestrationRunModel,
    ReassignmentReceiptModel,
    WeekMoveReceiptModel,
)
from app.modules.assistant.domain.schedule_preview import schedule_preview
from app.modules.assistant.domain.week_moves import (
    ReassignmentCard,
    SplitCard,
    TeamCard,
    WeekMoveCard,
    WeekMoveDecision,
    pending_card,
    split_card,
    team_card,
    transfer_card,
)
from app.modules.assistant.domain.workload_view import PresentedPreview, present, workload_preview
from app.modules.feedback.adapters.payload_repository import live_payload
from app.modules.identity.adapters.active_scope import active_actor_scope
from app.modules.identity.domain.auth import AuthenticatedActor
from app.modules.organization.domain.roles import MembershipRole
from app.modules.people_capacity.adapters.reassignment import load_transfer_snapshot
from app.modules.people_capacity.adapters.simulation import SimulationRepository
from app.modules.people_capacity.application.decomposition import simulate_split, source_for_split
from app.modules.people_capacity.application.reassignment import compare_options
from app.modules.people_capacity.application.team_balance import compare_team
from app.modules.people_capacity.application.week_move_policy import review_plan
from app.modules.work.adapters.actor_scope import activate_actor
from app.modules.work.adapters.database_models import ProjectModel
from app.modules.work.adapters.task_repository import SqlAlchemyTaskRepository
from app.modules.work.application.task_ports import TaskRepository
from app.modules.work.application.task_service import TaskService
from work_management_ai.agents.assignment.reassignment import (
    BoundChange,
    CurrentWorkload,
    ReassignmentPlan,
    TeamPlan,
)
from work_management_ai.agents.planning.decomposition import (
    Breakdown,
    SplitPlan,
)
from work_management_ai.tools.planning.simulation import SimulationInput, SimulationMove
from work_management_ai.tools.planning.week_move import WeekMovePlan


@dataclass(frozen=True)
class PendingMove:
    turn: UUID
    agent_run_id: UUID
    plan: WeekMovePlan | ReassignmentPlan | TeamPlan | SplitPlan
    card: WeekMoveCard | ReassignmentCard | TeamCard | SplitCard

    def changes(self) -> tuple[tuple[UUID, BoundChange], ...]:
        """Keep legacy IDs. Each team edit has its own immutable task receipt."""
        plan = self.plan
        if isinstance(plan, SplitPlan):
            return tuple(
                (
                    uuid5(self.card.id, f"part-{i}"),
                    BoundChange(
                        task_id=plan.task_id,
                        task_version=plan.task_version,
                        source_id=plan.source_id,
                        target_id=mid,
                        move_week=False,
                    ),
                )
                for i, mid in enumerate(plan.owner_ids)
            )
        if isinstance(plan, TeamPlan):
            return tuple((uuid5(self.card.id, str(e.task_id)), e) for e in plan.edits)
        return (
            (
                self.card.id,
                BoundChange(
                    task_id=plan.task_id,
                    task_version=plan.task_version,
                    source_id=plan.source_id,
                    target_id=plan.target_id,
                    move_week=isinstance(plan, WeekMovePlan),
                ),
            ),
        )


async def reviews(
    db: AsyncSession,
    actor: AuthenticatedActor,
    conversation_id: UUID,
    *,
    transfer: bool = False,
    lock: bool = False,
    tables: dict[UUID, PresentedPreview] | None = None,
) -> list[PendingMove]:
    if actor.role not in (MembershipRole.MANAGER, MembershipRole.ADMIN):
        return []
    await activate_actor(db, actor)
    org, member = actor.organization_id, actor.membership_id
    conversation = AssistantConversationModel
    owner = select(conversation.id).where(
        conversation.id == conversation_id,
        conversation.organization_id == org,
        conversation.owner_membership_id == member,
        conversation.status == "ACTIVE",
        active_actor_scope(actor, manager=True),
    )
    if not await db.scalar(owner.with_for_update() if lock else owner):
        return []
    agent, run, turn = AgentRunModel, OrchestrationRunModel, AssistantTurnModel
    data_column = agent.typed_output["typed_output"]
    preview = data_column["transfer"] if transfer else data_column["week_move_review"]
    if transfer and tables is None:
        preview = preview["review"]
    include_schedule = not transfer and tables is not None
    if include_schedule or (transfer and tables is not None):
        preview = data_column
    rows = (
        await db.execute(
            select(
                turn.id,
                agent.id,
                agent.created_at,
                preview,
                agent.version_metadata["workload_layout"],
            )
            .select_from(agent)
            .join(run, run.id == agent.orchestration_run_id)
            .join(turn, turn.id == run.turn_id)
            .where(
                agent.organization_id == org,
                run.organization_id == org,
                turn.organization_id == org,
                turn.conversation_id == conversation_id,
                turn.actor_membership_id == member,
                run.actor_membership_id == member,
                run.status == "COMPLETED",
                agent.agent_id == ("assignment" if transfer else "planning"),
                agent.status == "COMPLETED",
                turn.status == "COMPLETED",
                live_payload(agent, "agent_runs"),
                live_payload(run, "orchestration_runs"),
                live_payload(turn, "assistant_turns"),
                data_column.has_any(text("ARRAY['week_move_review','exploration','simulation']"))
                if include_schedule
                else data_column.has_any(text("ARRAY['transfer','current_workload']"))
                if transfer and tables is not None
                else preview.is_not(None),
            )
            .order_by(agent.created_at.desc(), agent.id.desc())
        )
    ).all()
    now = datetime.now(UTC)
    pending: dict[UUID, PendingMove] = {}
    for turn_id, agent_id, created, data, layout in rows:
        if include_schedule and tables is not None and isinstance(data, dict):
            output = cast(dict[str, object], data)
            data = output.get("week_move_review")
            if data is None:
                if turn_id not in tables:
                    try:
                        schedule = schedule_preview(output)
                    except ValidationError:
                        continue
                    if schedule:
                        tables[turn_id] = present(schedule, layout)
                continue
        if transfer and tables is not None and isinstance(data, dict):
            output = cast(dict[str, object], data)
            if "current_workload" in output:
                if turn_id not in tables and "transfer" not in output:
                    try:
                        current = CurrentWorkload.model_validate(output["current_workload"])
                    except ValidationError:
                        continue
                    tables[turn_id] = present(current, layout)
                continue
            data = output.get("transfer")
            if not isinstance(data, dict):
                continue
            if turn_id not in tables:
                try:
                    view = workload_preview(cast(dict[str, object], data))
                except ValidationError:
                    continue
                if view is not None:
                    tables[turn_id] = present(view, layout)
            data = cast(dict[str, object], data).get("review")
            if data is None:
                continue
        if turn_id in pending:
            continue
        try:
            if transfer and isinstance(data, dict) and "owner_ids" in data:
                plan = SplitPlan.model_validate(data)
                card = split_card(agent_id, plan, created, now)
            elif transfer and isinstance(data, dict) and "edits" in data:
                plan = TeamPlan.model_validate(data)
                card = team_card(agent_id, plan, created, now)
            elif transfer:
                plan = ReassignmentPlan.model_validate(data)
                card = transfer_card(agent_id, plan, created, now)
            else:
                plan = WeekMovePlan.model_validate(data)
                card = pending_card(agent_id, plan, created, now)
        except ValidationError:
            continue
        pending[turn_id] = PendingMove(turn_id, agent_id, plan, card)
    if not pending:
        return []
    by_id: dict[UUID, WeekMoveReceiptModel | ReassignmentReceiptModel] = {}
    for move, receipt in ((True, WeekMoveReceiptModel), (False, ReassignmentReceiptModel)):
        ids = [
            rid
            for item in pending.values()
            for rid, edit in item.changes()
            if edit.move_week == move
        ]
        if ids:
            decisions = await db.scalars(
                select(receipt).where(
                    receipt.organization_id == org,
                    receipt.actor_membership_id == member,
                    receipt.id.in_(ids),
                )
            )
            by_id.update({r.id: r for r in decisions})
    for item in list(pending.values()):
        changes = item.changes()
        saved = [by_id[rid] for rid, _ in changes if rid in by_id]
        if not saved:
            continue
        if len(saved) != len(changes) or len({r.status for r in saved}) != 1:
            # Never reoffer a partially recorded decision.
            pending.pop(item.turn)
            continue
        versions = [r.applied_version for r in saved if r.applied_version is not None]
        fields = (
            {"applied_versions": versions}
            if isinstance(item.card, (TeamCard, SplitCard))
            else {"applied_version": saved[0].applied_version}
        )
        card = type(item.card).model_validate(
            {**item.card.model_dump(), "status": saved[0].status, **fields}
        )
        pending[item.turn] = PendingMove(item.turn, item.agent_run_id, item.plan, card)
    return list(pending.values())


@dataclass(frozen=True)
class TaskReviewService:
    sessions: async_sessionmaker[AsyncSession]
    transfer: bool = False

    async def cards(
        self, actor: AuthenticatedActor, conversation_id: UUID
    ) -> tuple[
        dict[UUID, WeekMoveCard | ReassignmentCard | TeamCard | SplitCard],
        dict[UUID, PresentedPreview],
    ]:
        tables: dict[UUID, PresentedPreview] = {}
        async with self.sessions.begin() as db:
            items = await reviews(db, actor, conversation_id, transfer=self.transfer, tables=tables)
            return {item.turn: item.card for item in items}, tables

    async def decide(
        self,
        actor: AuthenticatedActor,
        conversation_id: UUID,
        card_id: UUID,
        decision: WeekMoveDecision,
        request_id: str,
    ) -> WeekMoveCard | ReassignmentCard | TeamCard | SplitCard | None:
        async with self.sessions.begin() as db:
            await db.execute(text("SET TRANSACTION ISOLATION LEVEL SERIALIZABLE"))
            items = await reviews(db, actor, conversation_id, transfer=self.transfer, lock=True)
            item = next((p for p in items if p.card.id == card_id), None)
            if not item:
                return None
            card = item.card
            if card.status != "PENDING":
                return card
            versions: tuple[int, ...] = ()
            if decision.decision == "APPROVE":
                versions = await self._apply(db, actor, item, request_id)
                status = "APPLIED" if versions else "STALE"
            else:
                status = "REJECTED" if decision.decision == "REJECT" else "REVISE"
            for index, (rid, edit) in enumerate(item.changes()):
                values = dict(
                    id=rid,
                    organization_id=actor.organization_id,
                    actor_membership_id=actor.membership_id,
                    task_id=edit.task_id,
                    status=status,
                    applied_version=versions[index] if versions else None,
                )
                if edit.move_week:
                    db.add(WeekMoveReceiptModel(**values))
                else:
                    db.add(
                        ReassignmentReceiptModel(
                            **values,
                            source_id=edit.source_id,
                            target_id=edit.target_id,
                            agent_run_id=item.agent_run_id,
                        )
                    )
            fields = (
                {"applied_versions": versions}
                if isinstance(card, (TeamCard, SplitCard))
                else {"applied_version": versions[0] if versions else None}
            )
            return type(card).model_validate({**card.model_dump(), "status": status, **fields})

    async def _apply(
        self, db: AsyncSession, actor: AuthenticatedActor, item: PendingMove, request_id: str
    ) -> tuple[int, ...]:
        plan = item.plan
        project = await db.scalar(
            select(ProjectModel.id)
            .where(
                ProjectModel.organization_id == actor.organization_id,
                ProjectModel.id == plan.project_id,
                ProjectModel.version == plan.project_version,
            )
            .with_for_update()
        )
        if not project:
            return ()
        if isinstance(plan, SplitPlan):
            snapshot = await load_transfer_snapshot(
                SimulationRepository(self.sessions),
                db,
                actor.organization_id,
                project,
                plan.project_version,
                plan.option.week,
            )
            if snapshot is None:
                return ()
            source = await source_for_split(
                db, actor.organization_id, snapshot, plan.option.task, plan.request
            )
            if (
                isinstance(source, str)
                or simulate_split(
                    snapshot, source, plan.request, Breakdown(parts=plan.option.parts), True
                ).review
                != plan
                or datetime.now(UTC) >= item.card.expires_at
            ):
                return ()
            return await SqlAlchemyTaskRepository(db).create_parts(
                actor, plan, item.card.id, request_id
            )
        if isinstance(plan, (ReassignmentPlan, TeamPlan)):
            snapshot = await load_transfer_snapshot(
                SimulationRepository(self.sessions),
                db,
                actor.organization_id,
                project,
                plan.project_version,
                plan.scope.week,
                plan.scope.team_balance.target_week if plan.scope.team_balance else None,
            )
            compare = compare_team if isinstance(plan, TeamPlan) else compare_options
            if not snapshot or compare(snapshot, plan.scope).review != plan:
                return ()
        else:
            request = SimulationInput(
                project_ref=project,
                baseline_version=plan.project_version,
                moves=(SimulationMove(task_title=plan.task_title, target_week=plan.target_week),),
            )
            loaded = await SimulationRepository(self.sessions).load_in_scope(
                db, actor.organization_id, project, request
            )
            if not loaded or review_plan(loaded[0], loaded[1][0]) != plan:
                return ()
        if datetime.now(UTC) >= item.card.expires_at:
            return ()

        return await apply_whole_edits(db, actor, item.changes(), request_id)


async def apply_whole_edits(
    db: AsyncSession,
    actor: AuthenticatedActor,
    changes: tuple[tuple[UUID, BoundChange], ...],
    request_id: str,
) -> tuple[int, ...]:
    @asynccontextmanager
    async def bound_transaction() -> AsyncGenerator[TaskRepository]:
        yield SqlAlchemyTaskRepository(db)

    service = TaskService(bound_transaction)
    versions: list[int] = []
    for rid, edit in changes:
        result = await service.update_task(
            actor=actor,
            task_id=edit.task_id,
            expected_version=edit.task_version,
            project_week_id=edit.target_id if edit.move_week else None,
            project_week_supplied=edit.move_week,
            title=None,
            title_supplied=False,
            description=None,
            description_supplied=False,
            assignee_membership_id=None if edit.move_week else edit.target_id,
            assignee_supplied=not edit.move_week,
            due_date=None,
            due_date_supplied=False,
            request_id=request_id,
            idempotency_key=f"week-move:{rid}" if edit.move_week else f"reassign:{rid}",
        )
        versions.append(result.task.version)
    return tuple(versions)
