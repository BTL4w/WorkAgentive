"""Authorize organization setup, enforce optimistic revision and own the transaction."""

from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from datetime import UTC, datetime
from typing import Protocol
from zoneinfo import ZoneInfo

from app.modules.identity.domain.auth import AuthenticatedActor
from app.modules.organization.domain.configuration import (
    ConfigurationGroup,
    InvalidOrganizationSetup,
    OrganizationConfigurationSnapshot,
    OrganizationSetupSnapshot,
    PatchOrganizationSetup,
    ResolvedOrganizationSetup,
    SaveOrganizationSetup,
)
from app.modules.organization.domain.working_calendar import CalendarSnapshot, CalendarWindow


class ConfigurationForbidden(Exception):
    """The actor does not have live authority for this operation."""


class ConfigurationNotFound(Exception):
    """The tenant's configuration has not been provisioned."""


class ConfigurationConflict(Exception):
    def __init__(self, current_revision: int) -> None:
        super().__init__("ORGANIZATION_REVISION_CONFLICT")
        self.current_revision = current_revision


class OrganizationConfigurationRepository(Protocol):
    async def require_actor(self, *, admin: bool) -> None: ...
    async def lock_setup(self) -> None: ...
    async def read_current(self) -> OrganizationConfigurationSnapshot: ...
    async def read_setup(self) -> OrganizationSetupSnapshot: ...
    async def read_calendar_snapshot(self, window: CalendarWindow) -> CalendarSnapshot: ...
    async def save_setup(
        self,
        command: ResolvedOrganizationSetup,
        *,
        previous: OrganizationSetupSnapshot,
        changed_groups: tuple[ConfigurationGroup, ...],
        at: datetime,
        request_id: str,
    ) -> OrganizationSetupSnapshot: ...


class ConfigurationTransactions(Protocol):
    def __call__(
        self, actor: AuthenticatedActor, *, write: bool = False
    ) -> AbstractAsyncContextManager[OrganizationConfigurationRepository]: ...


class OrganizationConfigurationService:
    def __init__(
        self,
        transactions: ConfigurationTransactions,
        *,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._transactions = transactions
        self._clock = clock or (lambda: datetime.now(UTC))

    async def read_current(self, *, actor: AuthenticatedActor) -> OrganizationConfigurationSnapshot:
        async with self._transactions(actor) as repository:
            await repository.require_actor(admin=False)
            return await repository.read_current()

    async def read_setup(self, *, actor: AuthenticatedActor) -> OrganizationSetupSnapshot:
        async with self._transactions(actor) as repository:
            await repository.require_actor(admin=True)
            return await repository.read_setup()

    async def save_setup(
        self,
        *,
        actor: AuthenticatedActor,
        command: SaveOrganizationSetup | PatchOrganizationSetup,
        request_id: str,
    ) -> OrganizationSetupSnapshot:
        async with self._transactions(actor, write=True) as repository:
            await repository.lock_setup()
            await repository.require_actor(admin=True)
            current = await repository.read_setup()
            resolved = current.resolve_setup(command)
            changed_groups = current.changed_groups(resolved)
            if not changed_groups:
                return current
            if command.expected_revision != current.revision:
                raise ConfigurationConflict(current.revision)

            at = self._clock()
            if (
                resolved.calendar is not None
                and resolved.localization is not None
                and (selected_id := resolved.calendar.holiday_calendar_version_id) is not None
                and (
                    current.calendar is None
                    or selected_id != current.calendar.holiday_calendar_version_id
                )
            ):
                selected = next(
                    (entry for entry in current.holiday_catalog if entry.id == selected_id), None
                )
                if selected is None:
                    raise InvalidOrganizationSetup(
                        "calendar.holiday_calendar_version_id", "HOLIDAY_CALENDAR_NOT_FOUND"
                    )
                today = at.astimezone(ZoneInfo(resolved.localization.timezone)).date()
                if not selected.coverage_start <= today <= selected.coverage_end:
                    raise InvalidOrganizationSetup(
                        "calendar.holiday_calendar_version_id", "HOLIDAY_COVERAGE_UNAVAILABLE"
                    )

            return await repository.save_setup(
                resolved,
                previous=current,
                changed_groups=changed_groups,
                at=at,
                request_id=request_id,
            )
