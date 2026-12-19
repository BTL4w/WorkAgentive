"""Admission is optional. Continued use of pinned Skills requires live authority."""

from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from app.modules.assistant.domain.session import SessionError
from app.modules.identity.domain.auth import AuthenticatedActor
from work_management_ai.runtime.specialist_skills import SkillBinding


class SkillPolicyError(SessionError):
    @property
    def safe_error_code(self) -> str:
        return str(self)


@dataclass(frozen=True, slots=True)
class SkillPolicySnapshot:
    revision: int
    release_id: str | None
    admit_new: bool
    blocked_refs: frozenset[str]
    blocked_digests: frozenset[str]
    # A list of denials alone cannot prove the tenant has policy for every pin.
    covered_refs: frozenset[str]
    organization_id: UUID
    membership_id: UUID

    def require_current(
        self, actor: AuthenticatedActor, binding: SkillBinding, refs: tuple[str, ...]
    ) -> None:
        """An ordinary pause or change of release does not invalidate existing work."""
        pins = {pin.ref: pin for pin in binding.pins}
        if (
            self.organization_id != actor.organization_id
            or self.membership_id != actor.membership_id
            or self.revision < 1
            or not set(refs) <= self.covered_refs
            or not set(refs) <= pins.keys()
        ):
            raise SkillPolicyError("SKILL_POLICY_UNAVAILABLE")
        for ref in refs:
            pin = pins[ref]
            if ref in self.blocked_refs or self.blocked_digests.intersection(
                (binding.catalog_sha256, pin.manifest_sha256, pin.bundle_sha256)
            ):
                raise SkillPolicyError("SKILL_REVOKED")


class SkillPolicyPort(Protocol):
    async def read(self, actor: AuthenticatedActor) -> SkillPolicySnapshot: ...

    async def require_current(
        self, actor: AuthenticatedActor, binding: SkillBinding, refs: tuple[str, ...]
    ) -> None: ...
