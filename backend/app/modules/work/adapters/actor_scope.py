"""Transaction-local scope for Project and Task operations."""

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.identity.domain.auth import AuthenticatedActor


async def activate_actor(session: AsyncSession, actor: AuthenticatedActor) -> None:
    # Assume the restricted role before binding both settings in the same round trip.
    await session.execute(text("SET LOCAL ROLE app_runtime"))
    await session.execute(
        text(
            "SELECT set_config('app.organization_id', :org, true), "
            "set_config('app.membership_id', :member, true)"
        ),
        {"org": str(actor.organization_id), "member": str(actor.membership_id)},
    )
