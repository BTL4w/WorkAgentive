"""Project only verified Planning previews from the owner's completed chat turns."""

from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.assistant.adapters.database_models import (
    AgentRunModel,
    AssistantConversationModel,
    AssistantTurnModel,
    OrchestrationRunModel,
    WeekMoveReceiptModel,
)
from app.modules.assistant.domain.week_moves import WeekMoveCard, pending_card
from app.modules.identity.adapters.active_scope import active_actor_scope
from app.modules.identity.domain.auth import AuthenticatedActor
from app.modules.organization.domain.roles import MembershipRole
from app.modules.work.adapters.actor_scope import activate_actor
from work_management_ai.tools.planning.week_move import WeekMovePlan


@dataclass(frozen=True)
class PendingMove:
    turn: UUID
    plan: WeekMovePlan
    card: WeekMoveCard


async def reviews(
    db: AsyncSession,
    actor: AuthenticatedActor,
    conversation_id: UUID,
    *,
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
    preview = agent.typed_output["typed_output"]["week_move_review"]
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
                agent.agent_id == "planning",
                agent.status == "COMPLETED",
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
            plan = WeekMovePlan.model_validate(data)
        except ValidationError:
            continue
        card = pending_card(agent_id, plan, created, now)
        pending[turn_id] = PendingMove(turn_id, plan, card)
    if not pending:
        return []
    receipt = WeekMoveReceiptModel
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
            card = WeekMoveCard.model_validate(
                {
                    **item.card.model_dump(),
                    "status": saved.status,
                    "applied_version": saved.applied_version,
                }
            )
            pending[item.turn] = PendingMove(item.turn, item.plan, card)
    return list(pending.values())
