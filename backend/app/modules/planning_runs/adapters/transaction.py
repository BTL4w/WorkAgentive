"""Transaction boundary implementation for AI planning runs."""

from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Self
from uuid import UUID

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, AsyncSessionTransaction, async_sessionmaker

from app.core.config import get_settings
from app.core.execution_fence import (
    assert_child_job_effect_fence,
    assert_execution_fence,
    child_job_actor,
)
from app.modules.assistant.domain.models import AssistantJob, AssistantJobClaimLost
from app.modules.identity.adapters.active_scope import active_actor_scope
from app.modules.identity.domain.auth import AuthenticatedActor
from app.modules.optimization.adapters.event_hints import EventHints
from app.modules.optimization.application.wakeup import WakeupPort
from app.modules.planning_runs.adapters.repository import PostgreSQLPlanningRunRepository
from app.modules.planning_runs.application.ports import (
    PlanningRunRepository,
    PlanningRunTransaction,
)

_CARD_CLAIM: ContextVar[tuple[AuthenticatedActor, AssistantJob] | None] = ContextVar(
    "planning_card_claim", default=None
)


@contextmanager
def planning_card_claim(actor: AuthenticatedActor, job: AssistantJob) -> Generator[None]:
    token = _CARD_CLAIM.set((actor, job))
    try:
        yield
    finally:
        _CARD_CLAIM.reset(token)


async def _assert_planning_card_claim(session: AsyncSession) -> None:
    claim = _CARD_CLAIM.get()
    if claim is None:
        return
    from app.modules.assistant.adapters.repository import PostgreSQLAssistantRepository

    actor, job = claim
    if (actor.organization_id, actor.membership_id) != (
        job.organization_id,
        job.requester_membership_id,
    ):
        raise AssistantJobClaimLost("ASSISTANT_JOB_CLAIM_LOST")
    active = await session.scalar(
        select(func.lock_active_membership(actor.organization_id, actor.membership_id))
    )
    if not active or not await session.scalar(select(active_actor_scope(actor, manager=True))):
        raise AssistantJobClaimLost("ACTOR_CONTEXT_UNAVAILABLE")
    await PostgreSQLAssistantRepository(session).assert_job_claim(job=job)


class PostgreSQLPlanningRunTransaction(PlanningRunTransaction):
    """Async PostgreSQL transaction manager enforcing RLS tenant context and app_runtime role."""

    def __init__(
        self,
        session: AsyncSession,
        organization_id: UUID,
        membership_id: UUID | None = None,
        reporting_timezone: str = "UTC",
        wakeup: WakeupPort | None = None,
    ) -> None:
        self._session = session
        self._organization_id = organization_id
        self._membership_id = membership_id
        self._repository = PostgreSQLPlanningRunRepository(session, reporting_timezone)
        self._transaction: AsyncSessionTransaction | None = None
        self._hints = EventHints(session, wakeup)

    @property
    def repository(self) -> PlanningRunRepository:
        if self._transaction is None or not self._transaction.is_active:
            raise RuntimeError(
                "Planning run repository is unavailable outside an active transaction."
            )
        return self._repository

    @property
    def session(self) -> AsyncSession:
        return self._session

    async def commit(self) -> None:
        if self._transaction is None:
            raise RuntimeError("Planning run transaction is not active.")
        await assert_execution_fence(self._session)
        await _assert_planning_card_claim(self._session)
        await self._transaction.commit()
        await self._hints.committed()

    async def rollback(self) -> None:
        if self._transaction is None:
            raise RuntimeError("Planning run transaction is not active.")
        await self._transaction.rollback()
        self._hints.discard()

    async def __aenter__(self) -> Self:
        if self._transaction is not None:
            raise RuntimeError("Planning run transaction cannot be entered more than once.")
        self._transaction = self._session.begin()
        try:
            await self._transaction.__aenter__()
            await self._session.execute(text("SET LOCAL ROLE app_runtime"))
            await self._session.execute(
                text("SELECT set_config('app.ai_raw_retention_days',:days,true)"),
                {"days": str(get_settings().ai_raw_context_retention_days)},
            )
            await self._session.execute(
                text("SELECT set_config('app.organization_id', :org_id, true)"),
                {"org_id": str(self._organization_id)},
            )
            if self._membership_id:
                await self._session.execute(
                    text("SELECT set_config('app.membership_id', :mem_id, true)"),
                    {"mem_id": str(self._membership_id)},
                )
                await assert_child_job_effect_fence(self._session)
        except BaseException:
            await self._session.close()
            raise
        return self

    async def __aexit__(
        self,
        exc_type: object,
        exc_val: object,
        exc_tb: object,
    ) -> None:
        transaction = self._transaction
        if transaction is None:
            raise RuntimeError("Planning run transaction was not entered.")
        try:
            if exc_type is None and transaction.is_active:
                try:
                    await assert_execution_fence(self._session)
                    await _assert_planning_card_claim(self._session)
                except BaseException:
                    await transaction.rollback()
                    self._hints.discard()
                    raise
            await transaction.__aexit__(exc_type, exc_val, exc_tb)
            if exc_type is None:
                await self._hints.committed()
            else:
                self._hints.discard()
        finally:
            await self._session.close()


class PostgreSQLPlanningRunTransactionFactory:
    """Factory creating tenant-scoped planning run transactions."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        reporting_timezone: str = "UTC",
        *,
        wakeup: WakeupPort | None = None,
    ) -> None:
        self._reporting_timezone = reporting_timezone
        self._session_factory = session_factory
        self._wakeup = wakeup

    def __call__(self, context: AuthenticatedActor | UUID) -> PlanningRunTransaction:
        if isinstance(context, UUID):
            context = child_job_actor(context) or context
        session = self._session_factory(close_resets_only=False)
        if isinstance(context, AuthenticatedActor):
            return PostgreSQLPlanningRunTransaction(
                session=session,
                organization_id=context.organization_id,
                membership_id=context.membership_id,
                reporting_timezone=self._reporting_timezone,
                wakeup=self._wakeup,
            )
        return PostgreSQLPlanningRunTransaction(
            session=session,
            organization_id=context,
            reporting_timezone=self._reporting_timezone,
            wakeup=self._wakeup,
        )
