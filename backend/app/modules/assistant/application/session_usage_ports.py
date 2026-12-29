"""Application-owned durable budget storage; same transaction as lease fencing."""

from contextlib import AbstractAsyncContextManager
from datetime import datetime
from typing import Protocol
from uuid import UUID

from app.modules.assistant.application.session_ports import SessionRepository
from app.modules.assistant.domain.session import SessionScope
from app.modules.assistant.domain.session_usage import ChildJobKind, JobClaim, UsageEntry
from app.modules.identity.domain.auth import AuthenticatedActor


class UsageRepository(SessionRepository, Protocol):
    async def lock_job_actor(self, scope: SessionScope, actor: AuthenticatedActor) -> None: ...
    async def usage_entries(
        self, scope: SessionScope, *, settling: UUID | None = None
    ) -> tuple[UsageEntry, ...]:
        """For settlement, return the operation (even if closed) and its open interval members."""
        ...

    async def allocation_entries(
        self, scope: SessionScope, allocations: tuple[UUID, ...], *, include: tuple[UUID, ...]
    ) -> tuple[UsageEntry, ...]:
        """Read the holds, all their charges and explicit operation IDs for conflict checks."""
        ...

    async def insert_usage(self, scope: SessionScope, entry: UsageEntry) -> None: ...
    async def settle_usage(self, scope: SessionScope, entry: UsageEntry) -> None: ...
    async def update_interval_fence(
        self, scope: SessionScope, operation_id: UUID, fence: int
    ) -> None: ...
    async def close_allocation(self, scope: SessionScope, operation_id: UUID) -> None: ...
    async def has_job(self, scope: SessionScope, allocation_id: UUID) -> bool: ...
    async def bind_job(
        self,
        scope: SessionScope,
        allocation_id: UUID,
        kind: ChildJobKind,
        job_id: UUID,
    ) -> None: ...
    async def guard_job(
        self, scope: SessionScope, allocation_id: UUID, claim: JobClaim
    ) -> datetime: ...


class UsageTransaction(Protocol):
    @property
    def repository(self) -> UsageRepository: ...
    async def commit(self) -> None: ...


class UsageTransactionFactory(Protocol):
    def __call__(
        self, actor: AuthenticatedActor
    ) -> AbstractAsyncContextManager[UsageTransaction]: ...
