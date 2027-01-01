"""Bind a selection to a completed, owner-visible comparison. Only decisions write tasks."""

import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import Any, Literal
from uuid import UUID, uuid4, uuid5

from pydantic import BaseModel, ValidationError
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.modules.assistant.adapters.database_models import (
    AgentRunModel as Agent,
)
from app.modules.assistant.adapters.database_models import (
    AssistantConversationModel as Conversation,
)
from app.modules.assistant.adapters.database_models import (
    AssistantMessageModel as Message,
)
from app.modules.assistant.adapters.database_models import (
    AssistantTurnModel as Turn,
)
from app.modules.assistant.adapters.database_models import (
    OrchestrationRunModel as Run,
)
from app.modules.assistant.adapters.database_models import (
    WorkloadReviewModel as Review,
)
from app.modules.assistant.adapters.week_moves import apply_whole_edits
from app.modules.assistant.domain.week_moves import REVIEW_TTL, WeekMoveDecision
from app.modules.assistant.domain.workload_view import (
    WorkloadOption,
    WorkloadReview,
    selected_option,
    workload_preview,
)
from app.modules.feedback.adapters.payload_repository import live_payload
from app.modules.identity.adapters.active_scope import active_actor_scope
from app.modules.identity.domain.auth import AuthenticatedActor
from app.modules.organization.domain.roles import MembershipRole
from app.modules.people_capacity.adapters.reassignment import load_transfer_snapshot
from app.modules.people_capacity.adapters.simulation import SimulationRepository
from app.modules.people_capacity.application.reassignment import ReassignmentService
from app.modules.people_capacity.application.team_balance import compare_team
from app.modules.people_capacity.domain.reassignment import TransferSnapshot
from app.modules.work.adapters.actor_scope import activate_actor
from app.modules.work.adapters.database_models import ProjectModel
from app.modules.work.adapters.task_repository import PartCreation, SqlAlchemyTaskRepository
from work_management_ai.agents.assignment.reassignment import (
    BoundChange,
    ReassignmentScope,
    parse_comparison,
)
from work_management_ai.agents.planning.decomposition import SplitAttempt, SplitOption
from work_management_ai.runtime.contracts import ContextReference


class SelectionConflict(Exception):
    """The source, index or saved baseline cannot support this review."""


@dataclass(frozen=True)
class Selection:
    project: ContextReference
    scope: ReassignmentScope
    attempt: SplitAttempt | None
    result: dict[str, Any]
    plan: WorkloadOption | SplitOption

    def card(self, row: Review, name: str) -> WorkloadReview:
        expires = row.created_at + REVIEW_TTL
        status = row.status
        if status == "PENDING" and datetime.now(UTC) >= expires:
            status = "EXPIRED"
        return WorkloadReview.model_validate(
            dict(
                id=row.id,
                project=name,
                week=self.scope.week,
                option=row.option,
                plan=self.plan,
                status=status,
                expires_at=expires,
            )
        )


class _Output(BaseModel):
    transfer_scope: ReassignmentScope
    transfer: dict[str, Any]
    split_attempt: SplitAttempt | None = None


class _Receipt(BaseModel):
    resolved_action: Literal["assignment.analyze_workload"]
    evidence: tuple[ContextReference]
    typed_output: _Output


def selection(actor: AuthenticatedActor, agent: Agent, number: int) -> Selection:
    saved = _Receipt.model_validate(agent.typed_output)
    ref = saved.evidence[0]
    data = saved.typed_output
    scope, result = data.transfer_scope, data.transfer
    if (
        ref.organization_id != actor.organization_id
        or ref.resource_type.upper() != "PROJECT"
        or not ref.version
        or scope.request_review
        or parse_comparison(result, scope).review is not None
    ):
        raise SelectionConflict
    plan = selected_option(workload_preview(result), number)
    if plan is None:
        raise SelectionConflict
    return Selection(ref, scope, data.split_attempt, result, plan)


def _sources(actor: AuthenticatedActor, conversation: UUID):
    org, member = actor.organization_id, actor.membership_id
    return (
        select(Agent, Turn.id)
        .join(Run, Run.id == Agent.orchestration_run_id)
        .join(Turn, Turn.id == Run.turn_id)
        .join(Conversation, Conversation.id == Turn.conversation_id)
        .where(
            Conversation.id == conversation,
            Conversation.organization_id == org,
            Conversation.owner_membership_id == member,
            Conversation.status == "ACTIVE",
            active_actor_scope(actor, manager=True),
            Agent.organization_id == org,
            Run.organization_id == org,
            Turn.organization_id == org,
            Turn.actor_membership_id == member,
            Run.actor_membership_id == member,
            Agent.agent_id == "assignment",
            Agent.status == "COMPLETED",
            Run.status == "COMPLETED",
            Turn.status == "COMPLETED",
            live_payload(Agent, "agent_runs"),
            live_payload(Run, "orchestration_runs"),
            live_payload(Turn, "assistant_turns"),
            Agent.typed_output["typed_output"]["transfer"].is_not(None),
        )
        .order_by(Agent.created_at.desc(), Agent.id.desc())
    )


@dataclass(frozen=True)
class WorkloadReviews:
    sessions: async_sessionmaker[AsyncSession]

    async def _verify(
        self, db: AsyncSession, actor: AuthenticatedActor, chosen: Selection
    ) -> tuple[TransferSnapshot, str] | None:
        ref, scope = chosen.project, chosen.scope
        if not ref.version or not await db.scalar(
            select(ProjectModel.id)
            .where(
                ProjectModel.id == ref.resource_id,
                ProjectModel.organization_id == actor.organization_id,
                ProjectModel.version == ref.version,
            )
            .with_for_update()
        ):
            return None
        repo = SimulationRepository(self.sessions)
        limits = scope.split or scope.team_balance
        if not limits:
            return None
        snapshot = await load_transfer_snapshot(
            repo,
            db,
            actor.organization_id,
            ref.resource_id,
            ref.version,
            scope.week,
            limits.target_week,
        )
        if not snapshot:
            return None
        current = (
            await ReassignmentService(actor, repo).simulate_split_in_session(
                db, snapshot, scope, chosen.attempt
            )
            if scope.split
            else compare_team(snapshot, scope)
        )
        if current != parse_comparison(chosen.result, scope):
            return None
        fingerprint = hashlib.sha256(
            json.dumps(
                [
                    asdict(snapshot),
                    scope.model_dump(mode="json"),
                    chosen.plan.model_dump(mode="json"),
                ],
                sort_keys=True,
                default=str,
            ).encode()
        ).hexdigest()
        return snapshot, fingerprint

    async def prepare(
        self, actor: AuthenticatedActor, conversation: UUID, message: UUID, number: int
    ) -> WorkloadReview | None:
        if actor.role not in (MembershipRole.MANAGER, MembershipRole.ADMIN):
            return None
        async with self.sessions.begin() as db:
            await db.execute(text("SET TRANSACTION ISOLATION LEVEL SERIALIZABLE"))
            await activate_actor(db, actor)
            agent = await db.scalar(
                _sources(actor, conversation)
                .join(Message, Message.turn_id == Turn.id)
                .where(
                    Message.id == message,
                    Message.organization_id == actor.organization_id,
                    Message.conversation_id == conversation,
                    Message.role == "ASSISTANT",
                )
                .limit(1)
                .with_for_update(of=Conversation)
            )
            if agent is None:
                return None
            chosen = selection(actor, agent, number)
            return await self._prepare(db, actor, agent, chosen, number)

    async def previous(
        self,
        actor: AuthenticatedActor,
        turn: UUID,
        run: UUID,
        project: ContextReference,
        number: int,
        *,
        verify_id: UUID | None = None,
    ) -> UUID | None:
        """Resolve only the adjacent assistant message. Verification never creates a card."""
        if actor.role not in (MembershipRole.MANAGER, MembershipRole.ADMIN):
            return None
        async with self.sessions.begin() as db:
            await db.execute(text("SET TRANSACTION ISOLATION LEVEL SERIALIZABLE"))
            await activate_actor(db, actor)
            current = (
                await db.execute(
                    select(Turn.conversation_id, Message.sequence)
                    .join(Message, Message.id == Turn.user_message_id)
                    .join(Run, Run.turn_id == Turn.id)
                    .where(
                        Turn.id == turn,
                        Run.id == run,
                        Turn.organization_id == actor.organization_id,
                        Run.organization_id == actor.organization_id,
                        Turn.actor_membership_id == actor.membership_id,
                        Run.actor_membership_id == actor.membership_id,
                        Message.organization_id == actor.organization_id,
                        Message.conversation_id == Turn.conversation_id,
                        Message.created_by_membership_id == actor.membership_id,
                        Message.role == "USER",
                        *(
                            [Turn.status == "RUNNING", Run.status == "RUNNING"]
                            if verify_id is None
                            else []
                        ),
                    )
                )
            ).one_or_none()
            if not current:
                return None
            conversation, sequence = current
            agent = await db.scalar(
                _sources(actor, conversation)
                .join(Message, Message.turn_id == Turn.id)
                .where(
                    Message.sequence == sequence - 1,
                    Message.role == "ASSISTANT",
                    Message.conversation_id == conversation,
                    Message.organization_id == actor.organization_id,
                )
                .limit(1)
                .with_for_update(of=Conversation)
            )
            if agent is None:
                return None
            chosen = selection(actor, agent, number)
            if (
                chosen.project.resource_id != project.resource_id
                or chosen.project.version != project.version
                or project.organization_id != actor.organization_id
            ):
                return None
            if verify_id is not None:
                return await db.scalar(
                    select(Review.id).where(
                        Review.id == verify_id,
                        Review.agent_run_id == agent.id,
                        Review.actor_membership_id == actor.membership_id,
                        Review.organization_id == actor.organization_id,
                        Review.option == number,
                        Review.status == "PENDING",
                        Review.created_at > datetime.now(UTC) - REVIEW_TTL,
                    )
                )
            card = await self._prepare(db, actor, agent, chosen, number)
            return card.id if card.status == "PENDING" else None

    async def _prepare(
        self,
        db: AsyncSession,
        actor: AuthenticatedActor,
        agent: Agent,
        chosen: Selection,
        number: int,
    ) -> WorkloadReview:
        previous = (
            await db.scalars(
                select(Review)
                .where(
                    Review.agent_run_id == agent.id,
                    Review.organization_id == actor.organization_id,
                    Review.actor_membership_id == actor.membership_id,
                )
                .with_for_update()
            )
        ).all()
        now = datetime.now(UTC)
        for prior in previous:
            if prior.option == number:
                return chosen.card(prior, await self._name(db, chosen))
            if prior.status == "PENDING" and now >= prior.created_at + REVIEW_TTL:
                prior.status, prior.decided_at = "EXPIRED", now
                await db.flush()
            if prior.status in ("PENDING", "APPLIED"):
                raise SelectionConflict
        bound = await self._verify(db, actor, chosen)
        if bound is None:
            raise SelectionConflict
        snapshot, fingerprint = bound
        row = Review(
            id=uuid4(),
            agent_run_id=agent.id,
            organization_id=actor.organization_id,
            actor_membership_id=actor.membership_id,
            option=number,
            fingerprint=fingerprint,
            status="PENDING",
            created_at=now,
        )
        db.add(row)
        return chosen.card(row, snapshot.workload.project_name)

    async def _name(self, db: AsyncSession, chosen: Selection) -> str:
        return (
            await db.scalar(
                select(ProjectModel.name).where(
                    ProjectModel.id == chosen.project.resource_id,
                    ProjectModel.organization_id == chosen.project.organization_id,
                )
            )
            or ""
        )

    async def cards(
        self, actor: AuthenticatedActor, conversation: UUID
    ) -> dict[UUID, WorkloadReview]:
        if actor.role not in (MembershipRole.MANAGER, MembershipRole.ADMIN):
            return {}
        async with self.sessions.begin() as db:
            await activate_actor(db, actor)
            rows = await db.execute(
                _sources(actor, conversation)
                .join(Review, Review.agent_run_id == Agent.id)
                .where(
                    Review.organization_id == actor.organization_id,
                    Review.actor_membership_id == actor.membership_id,
                )
                .add_columns(Review)
                .order_by(Review.created_at.desc())
            )
            cards: dict[UUID, WorkloadReview] = {}
            for agent, turn, row in rows:
                if turn in cards:
                    continue
                try:
                    chosen = selection(actor, agent, row.option)
                    cards[turn] = chosen.card(row, await self._name(db, chosen))
                except (ValidationError, SelectionConflict, KeyError):
                    continue
            return cards

    async def decide(
        self,
        actor: AuthenticatedActor,
        conversation: UUID,
        card_id: UUID,
        decision: WeekMoveDecision,
        request_id: str,
    ) -> WorkloadReview | None:
        if actor.role not in (MembershipRole.MANAGER, MembershipRole.ADMIN):
            return None
        async with self.sessions.begin() as db:
            await db.execute(text("SET TRANSACTION ISOLATION LEVEL SERIALIZABLE"))
            await activate_actor(db, actor)
            record = (
                await db.execute(
                    _sources(actor, conversation)
                    .join(Review, Review.agent_run_id == Agent.id)
                    .where(
                        Review.id == card_id,
                        Review.organization_id == actor.organization_id,
                        Review.actor_membership_id == actor.membership_id,
                    )
                    .add_columns(Review)
                    .with_for_update(of=(Conversation, Review))
                )
            ).one_or_none()
            if record is None:
                return None
            agent, _, row = record
            chosen = selection(actor, agent, row.option)
            name = await self._name(db, chosen)
            if row.status != "PENDING":
                return chosen.card(row, name)
            expires = row.created_at + REVIEW_TTL
            if datetime.now(UTC) >= expires:
                row.status = "EXPIRED"
            elif decision.decision != "APPROVE":
                row.status = "REJECTED" if decision.decision == "REJECT" else "REVISE"
            else:
                bound = await self._verify(db, actor, chosen)
                if datetime.now(UTC) >= expires:
                    row.status = "EXPIRED"
                elif not bound or bound[1] != row.fingerprint:
                    row.status = "STALE"
                else:
                    await _apply(db, actor, chosen, bound[0], row, request_id)
                    row.status = "APPLIED"
            row.decided_at = datetime.now(UTC)
            return chosen.card(row, name)


async def _apply(
    db: AsyncSession,
    actor: AuthenticatedActor,
    chosen: Selection,
    data: TransferSnapshot,
    row: Review,
    request_id: str,
) -> None:
    plan = chosen.plan
    changes = plan.changes if isinstance(plan, WorkloadOption) else ()
    splits = plan.splits if isinstance(plan, WorkloadOption) else (plan,)
    # Simulations exclude ambiguous task titles and member names. Resolve only
    # against this transaction's replay, never against strings supplied by a client.
    tasks = {t.title: t for t in data.workload.tasks}
    members = {m.name: m.id for m in data.team}
    weeks = {w.number: w.week for w in data.workload.weeks}
    titles = [c.task for c in changes] + [s.task for s in splits]
    if (
        len(set(titles)) != len(titles)
        or len(members) != len(data.team)
        or any(sum(t.title == name for t in data.workload.tasks) != 1 for name in titles)
    ):
        raise SelectionConflict
    edits: list[tuple[UUID, BoundChange]] = []
    for change in changes:
        task = tasks[change.task]
        move = change.target_week != change.source_week
        edits.append(
            (
                uuid5(row.id, str(task.id)),
                BoundChange(
                    task_id=task.id,
                    task_version=task.version,
                    move_week=move,
                    source_id=task.week if move else task.member,
                    target_id=weeks[change.target_week] if move else members[change.target],
                ),
            )
        )
    if edits:
        await apply_whole_edits(db, actor, tuple(edits), request_id)
    for split in splits:
        task = tasks[split.task]
        family = PartCreation(
            project_id=task.project_id,
            task_id=task.id,
            task_version=task.version,
            source_id=task.member,
            owner_ids=tuple(members[n] for n in split.owners),
            fingerprint=row.fingerprint,
            option=split,
        )
        versions = await SqlAlchemyTaskRepository(db).create_parts(
            actor, family, uuid5(row.id, str(task.id)), request_id
        )
        if len(versions) != len(split.parts):
            raise SelectionConflict
