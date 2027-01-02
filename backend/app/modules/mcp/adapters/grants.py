"""Bind transaction-local authorization context before querying grants."""

from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.modules.identity.domain.auth import AuthenticatedActor
from app.modules.mcp.adapters.database_models import Grant
from app.modules.work.adapters.actor_scope import activate_actor


def owned(actor: AuthenticatedActor):
    return (
        Grant.user_id == actor.user_id,
        Grant.organization_id == actor.organization_id,
        Grant.membership_id == actor.membership_id,
        Grant.revoked_at.is_(None),
    )


class Grants:
    def __init__(self, sessions: async_sessionmaker[AsyncSession], issuer: str):
        self.sessions = sessions
        self.issuer = issuer

    async def bind(self, db: AsyncSession, subject: str, client: str):
        await db.execute(
            text(
                "SELECT set_config('app.mcp_issuer',:issuer,true), "
                "set_config('app.mcp_subject',:subject,true),set_config('app.mcp_client',:client,true)"
            ),
            dict(issuer=self.issuer, subject=subject, client=client),
        )
        return (
            Grant.issuer == self.issuer,
            Grant.subject == subject,
            Grant.client_id == client,
            Grant.revoked_at.is_(None),
        )

    async def lookup(self, subject: str, client: str) -> Grant | None:
        async with self.sessions() as db:
            await db.execute(text("SET LOCAL ROLE app_runtime"))
            key = await self.bind(db, subject, client)
            return await db.scalar(select(Grant).where(*key, Grant.expires_at > func.now()))

    async def active(self, actor: AuthenticatedActor) -> list[Grant]:
        async with self.sessions() as db:
            await activate_actor(db, actor)
            return list(
                await db.scalars(select(Grant).where(*owned(actor), Grant.expires_at > func.now()))
            )

    async def revoke(self, actor: AuthenticatedActor, grant_id: UUID) -> None:
        async with self.sessions.begin() as db:
            await activate_actor(db, actor)
            await db.execute(
                update(Grant)
                .where(*owned(actor), Grant.id == grant_id)
                .values(revoked_at=func.now())
            )

    async def link(self, actor: AuthenticatedActor, subject: str, client: str) -> None:
        async with self.sessions.begin() as db:
            await activate_actor(db, actor)
            key = await self.bind(db, subject, client)
            await db.execute(
                update(Grant)
                .where(*key, Grant.expires_at <= func.now())
                .values(revoked_at=func.now())
            )
            db.add(
                Grant(
                    issuer=self.issuer,
                    subject=subject,
                    client_id=client,
                    organization_id=actor.organization_id,
                    user_id=actor.user_id,
                    membership_id=actor.membership_id,
                    scopes=["work:read"],
                    expires_at=datetime.now(UTC) + timedelta(hours=8),
                )
            )
