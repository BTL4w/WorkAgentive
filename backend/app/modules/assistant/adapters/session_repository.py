"""SQLAlchemy private journal adapter; every operation is transaction/tenant scoped."""

from dataclasses import asdict, fields
from datetime import datetime
from typing import Self
from uuid import UUID

from sqlalchemy import bindparam, func, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import aliased, load_only

from app.modules.assistant.adapters.database_models import (
    AssistantConversationModel,
    AssistantJobModel,
    AssistantMessageModel,
    AssistantTurnModel,
    OrchestrationRunModel,
)
from app.modules.assistant.adapters.session_models import (
    OrchestrationRuntimeStateModel as StateRow,
)
from app.modules.assistant.adapters.session_models import (
    OrchestrationSessionEventModel as EventRow,
)
from app.modules.assistant.adapters.session_models import (
    OrchestrationSessionPayloadModel as PayloadRow,
)
from app.modules.assistant.adapters.session_usage_models import OrchestrationUsageModel
from app.modules.assistant.adapters.transaction import PostgreSQLAssistantTransactionFactory
from app.modules.assistant.domain.models import AssistantTurnStatus, OrchestrationRunStatus
from app.modules.assistant.domain.session import (
    PayloadHeader,
    RuntimeState,
    SessionError,
    SessionEvent,
    SessionLease,
    SessionPayload,
    SessionPins,
    SessionScope,
    StoredSessionEvent,
)
from app.modules.assistant.domain.session_usage import POOL_ID
from app.modules.feedback.adapters.payload_models import RetentionPayloadModel
from app.modules.feedback.adapters.payload_repository import live_payload
from app.modules.identity.adapters.active_scope import organization_is_active
from app.modules.identity.adapters.database_models import UserModel
from app.modules.identity.domain.auth import AuthenticatedActor
from app.modules.organization.adapters.database_models import MembershipModel
from work_management_ai.runtime.session_history import PriorTurn
from work_management_ai.runtime.tool_loop_contracts import PayloadReference, RunScope

# Prepare the repeated statement shapes outside the critical section. Always
# execute against the current transaction, locking job then state before sampling time.
_STATE = select(StateRow).where(
    StateRow.organization_id == bindparam("org"),
    StateRow.orchestration_run_id == bindparam("run"),
)
_LOCK_STATE = _STATE.with_for_update()
_LOCK_JOB = (
    select(AssistantJobModel.lease_until)
    .where(
        AssistantJobModel.organization_id == bindparam("org"),
        AssistantJobModel.id == bindparam("job"),
        AssistantJobModel.orchestration_run_id == bindparam("run"),
        AssistantJobModel.turn_id == bindparam("turn"),
        AssistantJobModel.conversation_id == bindparam("conversation"),
        AssistantJobModel.requester_membership_id == bindparam("member"),
        AssistantJobModel.status == "RUNNING",
        AssistantJobModel.locked_by == bindparam("worker"),
        AssistantJobModel.attempt_count == bindparam("attempt"),
    )
    .with_for_update()
)
_RETENTION_WINDOW = select(func.clock_timestamp(), RetentionPayloadModel.expires_at).where(
    RetentionPayloadModel.organization_id == bindparam("org"),
    RetentionPayloadModel.storage_kind == "orchestration_runs",
    RetentionPayloadModel.owner_id == bindparam("run"),
    RetentionPayloadModel.purged_at.is_(None),
)


class PostgreSQLSessionRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def authorize(
        self, scope: SessionScope, actor: AuthenticatedActor, *, lock: bool = False
    ) -> bool:
        r, t, c, m, u = (
            OrchestrationRunModel,
            AssistantTurnModel,
            AssistantConversationModel,
            MembershipModel,
            UserModel,
        )
        statement = (
            select(r.id)
            .join(t, (r.organization_id == t.organization_id) & (r.turn_id == t.id))
            .join(c, (t.organization_id == c.organization_id) & (t.conversation_id == c.id))
            .join(m, (m.organization_id == r.organization_id) & (m.id == r.actor_membership_id))
            .join(u, u.id == m.user_id)
            .where(
                r.organization_id == scope.organization_id,
                r.id == scope.orchestration_run_id,
                r.turn_id == scope.turn_id,
                r.actor_membership_id == scope.membership_id,
                t.actor_membership_id == scope.membership_id,
                c.id == scope.conversation_id,
                c.owner_membership_id == scope.membership_id,
                m.is_active.is_(True),
                u.is_active.is_(True),
                m.user_id == actor.user_id,
                organization_is_active(scope.organization_id),
            )
        )
        if lock:
            statement = statement.with_for_update(of=r)
        return await self.session.scalar(statement) is not None

    async def now(self) -> datetime:
        value = await self.session.scalar(select(func.clock_timestamp()))
        assert isinstance(value, datetime)
        return value

    async def prior_turns(
        self, scope: RunScope, *, before_message_id: UUID
    ) -> tuple[PriorTurn, ...]:
        """Select journal references in chat order without loading payload bodies."""
        message, turn, run = AssistantMessageModel, AssistantTurnModel, OrchestrationRunModel
        start, final = aliased(EventRow), aliased(EventRow)
        request, response = aliased(PayloadRow), aliased(PayloadRow)
        before_sequence = (
            select(message.sequence)
            .where(
                message.organization_id == scope.organization_id,
                message.conversation_id == scope.conversation_id,
                message.id == before_message_id,
            )
            .scalar_subquery()
        )
        final_sequence = (
            select(func.max(EventRow.sequence))
            .where(
                EventRow.organization_id == StateRow.organization_id,
                EventRow.orchestration_run_id == StateRow.orchestration_run_id,
                EventRow.kind == "turn.completed",
                EventRow.agent_run_id.is_(None),
            )
            .correlate(StateRow)
            .scalar_subquery()
        )
        rows = await self.session.execute(
            select(StateRow.turn_id, StateRow.orchestration_run_id, request, response)
            .select_from(StateRow)
            .join(
                run,
                (run.organization_id == StateRow.organization_id)
                & (run.id == StateRow.orchestration_run_id),
            )
            .join(
                turn,
                (turn.organization_id == StateRow.organization_id) & (turn.id == StateRow.turn_id),
            )
            .join(
                message,
                (message.organization_id == turn.organization_id)
                & (message.id == turn.user_message_id),
            )
            .join(
                start,
                (start.organization_id == StateRow.organization_id)
                & (start.orchestration_run_id == StateRow.orchestration_run_id)
                & (start.sequence == 1)
                & (start.kind == "turn.started"),
            )
            .join(
                final,
                (final.organization_id == StateRow.organization_id)
                & (final.orchestration_run_id == StateRow.orchestration_run_id)
                & (final.sequence == final_sequence),
            )
            .join(
                request,
                (request.organization_id == start.organization_id)
                & (request.id == start.payload_id),
            )
            .join(
                response,
                (response.organization_id == final.organization_id)
                & (response.id == final.payload_id),
            )
            .options(
                load_only(
                    request.id,
                    request.organization_id,
                    request.fingerprint,
                    request.expires_at,
                    raiseload=True,
                ),
                load_only(
                    response.id,
                    response.organization_id,
                    response.fingerprint,
                    response.expires_at,
                    raiseload=True,
                ),
            )
            .where(
                StateRow.organization_id == scope.organization_id,
                StateRow.conversation_id == scope.conversation_id,
                StateRow.membership_id == scope.membership_id,
                turn.status == AssistantTurnStatus.COMPLETED.value,
                run.status == OrchestrationRunStatus.COMPLETED.value,
                message.sequence < before_sequence,
            )
            .order_by(message.sequence)
        )

        def reference(payload: PayloadRow) -> PayloadReference:
            return PayloadReference(
                payload_id=payload.id,
                organization_id=payload.organization_id,
                fingerprint=payload.fingerprint,
                expires_at=payload.expires_at,
            )

        return tuple(
            PriorTurn(
                scope=scope.model_copy(update={"turn_id": turn_id, "orchestration_run_id": run_id}),
                request_ref=reference(question),
                response_ref=reference(answer),
            )
            for turn_id, run_id, question, answer in rows
        )

    async def state(self, scope: SessionScope, *, lock: bool = False) -> RuntimeState | None:
        row = await self.session.scalar(
            _LOCK_STATE if lock else _STATE,
            {"org": scope.organization_id, "run": scope.orchestration_run_id},
        )
        if row is None:
            return None
        pins = SessionPins(**{f.name: getattr(row, f.name) for f in fields(SessionPins)})
        lease = None
        if row.lease_id is not None:
            assert (
                row.lease_job_id is not None
                and row.lease_owner is not None
                and row.lease_until is not None
            )
            lease = SessionLease(
                scope,
                row.lease_id,
                row.lease_job_id,
                row.lease_owner,
                row.fence,
                row.lease_until,
                row.lease_job_attempt,
            )
        return RuntimeState(
            scope,
            pins,
            row.sequence,
            row.checkpoint_sequence,
            row.checkpoint_payload_id,
            lease,
            row.fence,
        )

    async def create_state(self, state: RuntimeState) -> None:
        self.session.add(StateRow(**asdict(state.scope), **asdict(state.pins)))
        await self.session.flush()

    async def initialize_budget(self, scope: SessionScope, limits: dict[str, int]) -> None:
        from app.modules.assistant.application.session_service import fingerprint

        if limits["total_tool_calls"] > 12:
            # The caller holds the authorized run lock. Trust only its saved release.
            from app.modules.assistant.adapters.skill_release import (
                WORK_GOAL_PIN,
                WORK_GOAL_RELEASE,
                approved_release,
            )
            from app.modules.assistant.application.driver_admission import PinnedDriver
            from app.modules.assistant.domain.session import SessionError

            run = OrchestrationRunModel
            raw = await self.session.scalar(
                select(run.execution_plan["driver_pin"]).where(
                    run.organization_id == scope.organization_id,
                    run.id == scope.orchestration_run_id,
                )
            )
            pin = PinnedDriver.from_saved(raw)
            if (
                pin.skill_release != approved_release(WORK_GOAL_RELEASE)
                or WORK_GOAL_PIN not in pin.specialist_versions
            ):
                raise SessionError("BUDGET_LIMITS_INVALID")

        self.session.add(
            OrchestrationUsageModel(
                organization_id=scope.organization_id,
                orchestration_run_id=scope.orchestration_run_id,
                operation_id=POOL_ID,
                kind="POOL",
                amount=limits,
                fingerprint=fingerprint(limits),
                fence=0,
                started_at=await self.now(),
                closed=False,
            )
        )
        await self.session.flush()

    async def save_state(self, state: RuntimeState) -> None:
        row = await self.session.scalar(
            select(StateRow).where(
                StateRow.organization_id == state.scope.organization_id,
                StateRow.orchestration_run_id == state.scope.orchestration_run_id,
            )
        )
        if row is None:
            raise SessionError("SESSION_NOT_FOUND")
        row.sequence = state.sequence
        row.checkpoint_sequence = state.checkpoint_sequence
        row.checkpoint_payload_id = state.checkpoint_payload_id
        row.fence = state.fence
        lease = state.lease
        row.lease_id = lease.lease_id if lease else None
        row.lease_job_id = lease.job_id if lease else None
        row.lease_job_attempt = lease.job_attempt if lease else None
        row.lease_owner = lease.worker_id if lease else None
        row.lease_until = lease.expires_at if lease else None
        await self.session.flush()

    async def job_matches(self, scope: SessionScope, job_id: UUID) -> bool:
        j = AssistantJobModel
        return (
            await self.session.scalar(
                select(j.id).where(
                    j.organization_id == scope.organization_id,
                    j.id == job_id,
                    j.orchestration_run_id == scope.orchestration_run_id,
                    j.turn_id == scope.turn_id,
                    j.conversation_id == scope.conversation_id,
                    j.requester_membership_id == scope.membership_id,
                    j.status.in_(("QUEUED", "RUNNING")),
                )
            )
            is not None
        )

    async def lock_job_expiry(
        self, scope: SessionScope, job_id: UUID, worker_id: str, attempt: int
    ) -> datetime | None:
        return await self.session.scalar(
            _LOCK_JOB,
            {
                "org": scope.organization_id,
                "run": scope.orchestration_run_id,
                "turn": scope.turn_id,
                "conversation": scope.conversation_id,
                "member": scope.membership_id,
                "job": job_id,
                "worker": worker_id,
                "attempt": attempt,
            },
        )

    async def put_payload(self, payload: SessionPayload) -> None:
        self.session.add(PayloadRow(**asdict(payload)))
        await self.session.flush()

    async def payload(self, scope: SessionScope, payload_id: UUID) -> SessionPayload | None:
        row = await self.session.scalar(
            select(PayloadRow).where(
                PayloadRow.organization_id == scope.organization_id,
                PayloadRow.orchestration_run_id == scope.orchestration_run_id,
                PayloadRow.id == payload_id,
            )
        )
        return (
            None
            if row is None
            else SessionPayload(**{f.name: getattr(row, f.name) for f in fields(SessionPayload)})
        )

    async def retention_deadline(self, scope: SessionScope) -> datetime:
        _, deadline = await self.retention_window(scope)
        return deadline

    async def retention_window(self, scope: SessionScope) -> tuple[datetime, datetime]:
        """Read the database clock and the live run deadline in the same statement."""
        result = await self.session.execute(
            _RETENTION_WINDOW, {"org": scope.organization_id, "run": scope.orchestration_run_id}
        )
        row = result.one_or_none()
        if row is None or row[1] <= row[0]:
            raise SessionError("CONTEXT_EXPIRED")
        return row[0], row[1]

    async def payload_headers(
        self, scope: SessionScope, ids: set[UUID], *, live: bool
    ) -> dict[UUID, PayloadHeader]:
        if not ids:
            return {}
        p = PayloadRow
        query = select(p.id, p.organization_id, p.fingerprint, p.expires_at).where(
            p.organization_id == scope.organization_id,
            p.orchestration_run_id == scope.orchestration_run_id,
            p.id.in_(ids),
        )
        if live:
            query = query.where(
                p.expires_at > func.clock_timestamp(),
                live_payload(p, "orchestration_session_payloads"),
            )
        return {
            row.id: PayloadHeader(row.id, row.organization_id, row.fingerprint, row.expires_at)
            for row in await self.session.execute(query)
        }

    async def payload_live(self, scope: SessionScope, payload_id: UUID) -> bool:
        return (
            await self.session.scalar(
                select(PayloadRow.id).where(
                    PayloadRow.organization_id == scope.organization_id,
                    PayloadRow.orchestration_run_id == scope.orchestration_run_id,
                    PayloadRow.id == payload_id,
                    PayloadRow.expires_at > func.clock_timestamp(),
                    live_payload(PayloadRow, "orchestration_session_payloads"),
                )
            )
            is not None
        )

    @staticmethod
    def _event(scope: SessionScope, row: EventRow) -> StoredSessionEvent:
        return StoredSessionEvent(
            scope,
            row.sequence,
            row.occurred_at,
            SessionEvent(**{f.name: getattr(row, f.name) for f in fields(SessionEvent)}),
            row.fingerprint,
        )

    async def event(self, scope: SessionScope, event_id: UUID) -> StoredSessionEvent | None:
        row = await self.session.scalar(
            select(EventRow).where(
                EventRow.organization_id == scope.organization_id,
                EventRow.orchestration_run_id == scope.orchestration_run_id,
                EventRow.event_id == event_id,
            )
        )
        return None if row is None else self._event(scope, row)

    async def events(
        self, scope: SessionScope, *, after: int = 0, invocation_id: UUID | None = None
    ) -> tuple[StoredSessionEvent, ...]:
        query = (
            select(EventRow)
            .where(
                EventRow.organization_id == scope.organization_id,
                EventRow.orchestration_run_id == scope.orchestration_run_id,
                EventRow.sequence > after,
            )
            .order_by(EventRow.sequence)
        )
        if invocation_id is not None:
            query = query.where(EventRow.invocation_id == invocation_id)
        return tuple(self._event(scope, row) for row in (await self.session.scalars(query)).all())

    async def append_event(self, event: StoredSessionEvent) -> None:
        self.session.add(
            EventRow(
                organization_id=event.scope.organization_id,
                orchestration_run_id=event.scope.orchestration_run_id,
                sequence=event.sequence,
                occurred_at=event.occurred_at,
                fingerprint=event.fingerprint,
                **asdict(event.event),
            )
        )
        await self.session.flush()
        # The caller has already fenced this state. Only advance its cursor.
        # Keep the insert visible to the database's journal consistency trigger.
        advanced = await self.session.scalar(
            update(StateRow)
            .where(
                StateRow.organization_id == event.scope.organization_id,
                StateRow.orchestration_run_id == event.scope.orchestration_run_id,
                StateRow.sequence == event.sequence - 1,
            )
            .values(sequence=event.sequence)
            .returning(StateRow.sequence)
        )
        if advanced != event.sequence:
            raise SessionError("SEQUENCE_CONFLICT")


class PostgreSQLSessionTransaction:
    def __init__(self, factory: PostgreSQLAssistantTransactionFactory, actor: AuthenticatedActor):
        self._inner = factory(actor)
        self.repository = PostgreSQLSessionRepository(self._inner.session)

    async def __aenter__(self) -> Self:
        try:
            await self._inner.__aenter__()
        except SQLAlchemyError:
            raise SessionError("SESSION_STORAGE_FAILED") from None
        return self

    async def commit(self) -> None:
        await self._inner.commit()

    async def __aexit__(self, exc_type: object, exc_val: object, exc_tb: object) -> None:
        try:
            await self._inner.__aexit__(exc_type, exc_val, exc_tb)
        except SQLAlchemyError:
            raise SessionError("SESSION_STORAGE_FAILED") from None
        if isinstance(exc_val, SQLAlchemyError):
            raise SessionError("SESSION_STORAGE_FAILED") from None


class PostgreSQLSessionTransactionFactory:
    def __init__(self, sessions: async_sessionmaker[AsyncSession]):
        self._factory = PostgreSQLAssistantTransactionFactory(sessions)

    def __call__(self, actor: AuthenticatedActor) -> PostgreSQLSessionTransaction:
        return PostgreSQLSessionTransaction(self._factory, actor)
