"""Project only verified task change previews from the owner's completed chat turns."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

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
from app.modules.assistant.domain.week_moves import (
    ReassignmentCard,
    WeekMoveCard,
    WeekMoveDecision,
    pending_card,
    transfer_card,
)
from app.modules.feedback.adapters.payload_repository import live_payload
from app.modules.identity.adapters.active_scope import active_actor_scope
from app.modules.identity.domain.auth import AuthenticatedActor
from app.modules.organization.domain.roles import MembershipRole
from app.modules.people_capacity.adapters.reassignment import load_transfer_snapshot
from app.modules.people_capacity.adapters.simulation import SimulationRepository
from app.modules.people_capacity.application.reassignment import compare_options
from app.modules.people_capacity.application.week_move_policy import review_plan
from app.modules.work.adapters.actor_scope import activate_actor
from app.modules.work.adapters.database_models import ProjectModel
from app.modules.work.adapters.task_repository import SqlAlchemyTaskRepository
from app.modules.work.application.task_ports import TaskRepository
from app.modules.work.application.task_service import TaskService
from work_management_ai.agents.assignment.reassignment import ReassignmentPlan
from work_management_ai.tools.planning.simulation import SimulationInput, SimulationMove
from work_management_ai.tools.planning.week_move import WeekMovePlan


@dataclass(frozen=True)
class PendingMove:
    turn: UUID
    agent_run_id: UUID
    plan: WeekMovePlan | ReassignmentPlan
    card: WeekMoveCard | ReassignmentCard


async def reviews(
    db: AsyncSession,
    actor: AuthenticatedActor,
    conversation_id: UUID,
    *,
    transfer: bool = False,
    lock: bool = False,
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
    preview = data_column["transfer"]["review"] if transfer else data_column["week_move_review"]
    rows = (
        await db.execute(
            select(turn.id, agent.id, agent.created_at, preview)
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
                preview.is_not(None),
            )
            .order_by(agent.created_at.desc(), agent.id.desc())
        )
    ).all()
    now = datetime.now(UTC)
    pending: dict[UUID, PendingMove] = {}
    for turn_id, agent_id, created, data in rows:
        if turn_id in pending:
            continue
        try:
            if transfer:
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
    receipt = ReassignmentReceiptModel if transfer else WeekMoveReceiptModel
    decisions = await db.scalars(
        select(receipt).where(
            receipt.organization_id == org,
            receipt.actor_membership_id == member,
            receipt.id.in_([p.card.id for p in pending.values()]),
        )
    )
    by_id = {r.id: r for r in decisions}
    for item in pending.values():
        if saved := by_id.get(item.card.id):
            card = type(item.card).model_validate(
                {
                    **item.card.model_dump(),
                    "status": saved.status,
                    "applied_version": saved.applied_version,
                }
            )
            pending[item.turn] = PendingMove(item.turn, item.agent_run_id, item.plan, card)
    return list(pending.values())


@dataclass(frozen=True)
class TaskReviewService:
    sessions: async_sessionmaker[AsyncSession]
    transfer: bool = False

    async def cards(
        self, actor: AuthenticatedActor, conversation_id: UUID
    ) -> dict[UUID, WeekMoveCard | ReassignmentCard]:
        async with self.sessions.begin() as db:
            return {
                item.turn: item.card
                for item in await reviews(db, actor, conversation_id, transfer=self.transfer)
            }

    async def decide(
        self,
        actor: AuthenticatedActor,
        conversation_id: UUID,
        card_id: UUID,
        decision: WeekMoveDecision,
        request_id: str,
    ) -> WeekMoveCard | ReassignmentCard | None:
        async with self.sessions.begin() as db:
            await db.execute(text("SET TRANSACTION ISOLATION LEVEL SERIALIZABLE"))
            items = await reviews(db, actor, conversation_id, transfer=self.transfer, lock=True)
            item = next((p for p in items if p.card.id == card_id), None)
            if not item:
                return None
            card = item.card
            if card.status != "PENDING":
                return card
            version = None
            if decision.decision == "APPROVE":
                version = await self._apply(db, actor, item, request_id)
                status = "APPLIED" if version is not None else "STALE"
            else:
                status = "REJECTED" if decision.decision == "REJECT" else "REVISE"
            values = dict(
                id=card_id,
                organization_id=actor.organization_id,
                actor_membership_id=actor.membership_id,
                task_id=item.plan.task_id,
                status=status,
                applied_version=version,
            )
            if isinstance(item.plan, ReassignmentPlan):
                db.add(
                    ReassignmentReceiptModel(
                        **values,
                        source_id=item.plan.source_id,
                        target_id=item.plan.target_id,
                        agent_run_id=item.agent_run_id,
                    )
                )
            else:
                db.add(WeekMoveReceiptModel(**values))
            return type(card).model_validate(
                {**card.model_dump(), "status": status, "applied_version": version}
            )

    async def _apply(
        self, db: AsyncSession, actor: AuthenticatedActor, item: PendingMove, request_id: str
    ) -> int | None:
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
            return None
        if isinstance(plan, ReassignmentPlan):
            snapshot = await load_transfer_snapshot(
                SimulationRepository(self.sessions),
                db,
                actor.organization_id,
                project,
                plan.project_version,
                plan.scope.week,
            )
            if not snapshot or compare_options(snapshot, plan.scope).review != plan:
                return None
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
                return None
        if datetime.now(UTC) >= item.card.expires_at:
            return None

        @asynccontextmanager
        async def bound_transaction() -> AsyncGenerator[TaskRepository]:
            yield SqlAlchemyTaskRepository(db)

        result = await TaskService(bound_transaction).update_task(
            actor=actor,
            task_id=plan.task_id,
            expected_version=plan.task_version,
            project_week_id=plan.target_id if isinstance(plan, WeekMovePlan) else None,
            project_week_supplied=isinstance(plan, WeekMovePlan),
            title=None,
            title_supplied=False,
            description=None,
            description_supplied=False,
            assignee_membership_id=plan.target_id if isinstance(plan, ReassignmentPlan) else None,
            assignee_supplied=isinstance(plan, ReassignmentPlan),
            due_date=None,
            due_date_supplied=False,
            request_id=request_id,
            idempotency_key=f"reassign:{item.card.id}"
            if isinstance(plan, ReassignmentPlan)
            else f"week-move:{item.card.id}",
        )
        return result.task.version
