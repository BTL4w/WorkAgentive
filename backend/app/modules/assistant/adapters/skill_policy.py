"""Tenant policy shared by Assistant API and workers, with no process cache."""

import re

from sqlalchemy import select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.assistant.adapters.database_models import SpecialistSkillPolicyModel as Policy
from app.modules.assistant.adapters.transaction import PostgreSQLAssistantTransactionFactory
from app.modules.assistant.application.skill_policy import SkillPolicyError, SkillPolicySnapshot
from app.modules.identity.adapters.active_scope import active_actor_scope
from app.modules.identity.domain.auth import AuthenticatedActor
from app.modules.organization.adapters.database_models import MembershipModel
from app.modules.organization.domain.roles import MembershipRole
from work_management_ai.runtime.specialist_skills import SkillBinding


async def _lock_member(session: AsyncSession, actor: AuthenticatedActor) -> None:
    active = await session.scalar(
        text("SELECT public.lock_active_membership(:org, :member)"),
        {"org": actor.organization_id, "member": actor.membership_id},
    )
    if not active:
        raise SkillPolicyError("SKILL_POLICY_DENIED")


async def read_snapshot(
    session: AsyncSession, actor: AuthenticatedActor, *, lock: bool = False
) -> SkillPolicySnapshot:
    current = active_actor_scope(actor).where(MembershipModel.role == actor.role)
    query = (
        select(Policy)
        .where(Policy.organization_id == actor.organization_id, current)
        .order_by(Policy.ref)
    )
    if lock:
        # Serialize publication with revocations until the message transaction commits.
        await _lock_member(session, actor)
        query = query.with_for_update(read=True)
    rows = (await session.scalars(query)).all()
    releases = {row.release_id for row in rows}
    release = releases.pop() if len(releases) == 1 else None
    return SkillPolicySnapshot(
        organization_id=actor.organization_id,
        membership_id=actor.membership_id,
        # Each per-ref CAS increments exactly one revision. Rows cannot be deleted.
        revision=sum(row.revision for row in rows),
        release_id=release,
        admit_new=release is not None and all(row.admit_new for row in rows),
        covered_refs=frozenset(row.ref for row in rows),
        blocked_refs=frozenset(row.ref for row in rows if row.blocked),
        blocked_digests=frozenset(digest for row in rows for digest in row.blocked_digests),
    )


class PostgreSQLSkillPolicy:
    def __init__(self, transactions: PostgreSQLAssistantTransactionFactory) -> None:
        self._transactions = transactions

    async def read(self, actor: AuthenticatedActor) -> SkillPolicySnapshot:
        try:
            async with self._transactions(actor) as tx:
                return await read_snapshot(tx.session, actor)
        except (SQLAlchemyError, OSError, TimeoutError):
            raise SkillPolicyError("SKILL_POLICY_UNAVAILABLE") from None

    async def require_current(
        self, actor: AuthenticatedActor, binding: SkillBinding, refs: tuple[str, ...]
    ) -> None:
        (await self.read(actor)).require_current(actor, binding, refs)

    async def configure(
        self,
        actor: AuthenticatedActor,
        *,
        ref: str,
        expected_revision: int,
        release_id: str | None,
        admit_new: bool,
        reason_code: str,
        blocked: bool | None = None,
        blocked_digests: frozenset[str] | None = None,
    ) -> int:
        """Admin CAS. Changing admission alone must never clear an emergency block."""
        if actor.role != MembershipRole.ADMIN:
            raise SkillPolicyError("SKILL_POLICY_DENIED")
        if (
            type(expected_revision) is not int
            or expected_revision < 0
            or not re.fullmatch(r"[a-z][a-z0-9_.-]*@(0|[1-9][0-9]*)", ref)
            or not re.fullmatch(r"[A-Z][A-Z0-9_]{0,99}", reason_code)
            or (release_id is not None and not re.fullmatch(r"[a-zA-Z0-9_.-]{1,100}", release_id))
            or (admit_new and release_id is None)
            or any(not re.fullmatch(r"[a-f0-9]{64}", value) for value in blocked_digests or ())
        ):
            raise SkillPolicyError("SKILL_POLICY_INVALID")
        values: dict[str, object] = {
            "revision": expected_revision + 1,
            "release_id": release_id,
            "admit_new": admit_new,
            "reason_code": reason_code,
        }
        if not expected_revision or blocked is not None:
            values["blocked"] = blocked or False
        if not expected_revision or blocked_digests is not None:
            values["blocked_digests"] = sorted(blocked_digests or ())
        if expected_revision == 0:
            statement = (
                insert(Policy)
                .values(organization_id=actor.organization_id, ref=ref, **values)
                .on_conflict_do_nothing()
            )
        else:
            statement = (
                update(Policy)
                .where(
                    Policy.organization_id == actor.organization_id,
                    Policy.ref == ref,
                    Policy.revision == expected_revision,
                )
                .values(**values)
            )
        async with self._transactions(actor) as tx:
            await _lock_member(tx.session, actor)
            if not await tx.repository.is_current_actor(actor):
                raise SkillPolicyError("SKILL_POLICY_DENIED")
            revision = await tx.session.scalar(statement.returning(Policy.revision))
            if revision is None:
                raise SkillPolicyError("SKILL_POLICY_CONFLICT")
            await tx.commit()
            return revision
