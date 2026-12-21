"""Current-authority reads and exact source fingerprint verification."""

from uuid import UUID

from app.modules.identity.domain.auth import AuthenticatedActor
from app.modules.progress.domain.blockers import BlockerError
from app.modules.risk.application.ports import RiskTransactionPort
from app.modules.risk.domain.read_context import RiskReadContext


class RiskReadService:
    def __init__(self, transactions: RiskTransactionPort):
        self.transactions = transactions

    async def read(
        self, actor: AuthenticatedActor, task_id: UUID, expected_fingerprint: str | None = None
    ) -> RiskReadContext:
        return (await self.read_many(actor, {task_id: expected_fingerprint}))[task_id]

    async def read_many(
        self, actor: AuthenticatedActor, expected: dict[UUID, str | None]
    ) -> dict[UUID, RiskReadContext]:
        """Read a bounded set in one transaction. Never return a partially verified set."""
        if not 1 <= len(expected) <= 20:
            raise BlockerError("RISK_CONTEXT_LIMIT", 422)
        contexts: dict[UUID, RiskReadContext] = {}
        async with self.transactions(actor) as repo:
            for task_id, fingerprint in expected.items():
                value = await repo.read_context(task_id)
                if value.task_id != task_id or (
                    fingerprint is not None and value.fingerprint != fingerprint
                ):
                    raise BlockerError("RISK_CONTEXT_CHANGED", 409)
                contexts[task_id] = value
        return contexts
