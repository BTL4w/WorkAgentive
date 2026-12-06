"""Tenant-scoped PostgreSQL persistence for organization configuration."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.modules.audit.adapters.database_models import AuditEventModel
from app.modules.audit.domain.events import AuditOutcome
from app.modules.identity.adapters.active_scope import organization_is_active
from app.modules.identity.adapters.database_models import UserModel
from app.modules.identity.domain.auth import AuthenticatedActor
from app.modules.organization.adapters.database_models import (
    HolidayCalendarDateModel,
    HolidayCalendarVersionModel,
    MembershipModel,
    OrganizationCalendarExceptionModel,
    OrganizationModel,
    OrganizationProfileModel,
    OrganizationSettingsModel,
    OrganizationWorkingCalendarModel,
    WorkspaceModel,
)
from app.modules.organization.application.configuration_service import (
    ConfigurationForbidden,
    ConfigurationNotFound,
    OrganizationConfigurationRepository,
)
from app.modules.organization.domain.configuration import (
    CalendarException,
    ConfigurationGroup,
    HolidayCatalogEntry,
    Localization,
    OrganizationConfigurationSnapshot,
    OrganizationIdentity,
    OrganizationSetupSnapshot,
    OrganizationStatus,
    ResolvedOrganizationSetup,
    WorkingCalendar,
    Workspace,
)
from app.modules.organization.domain.roles import MembershipRole
from app.modules.organization.domain.working_calendar import (
    CalendarContext,
    CalendarError,
    CalendarSnapshot,
    CalendarWindow,
    calendar_read_range,
)


async def _set_scope(
    session: AsyncSession, organization_id: UUID, *, membership_id: UUID | None = None
) -> None:
    await session.execute(
        text("""
            SELECT set_config('app.organization_id', :org, true),
                   set_config('app.membership_id', :member, true)
        """),
        {"org": str(organization_id), "member": str(membership_id) if membership_id else ""},
    )


async def _lock_settings(session: AsyncSession, org: UUID) -> OrganizationSettingsModel:
    settings = await session.scalar(
        select(OrganizationSettingsModel)
        .where(OrganizationSettingsModel.organization_id == org)
        .with_for_update()
    )
    if settings is None:
        raise ConfigurationNotFound()
    return settings


class SqlAlchemyOrganizationConfigurationRepository:
    def __init__(self, session: AsyncSession, actor: AuthenticatedActor) -> None:
        self._session = session
        self._actor = actor
        self._org = actor.organization_id

    async def require_actor(self, *, admin: bool) -> None:
        role = await self._session.scalar(
            select(MembershipModel.role)
            .join(UserModel, UserModel.id == MembershipModel.user_id)
            .where(
                MembershipModel.organization_id == self._org,
                MembershipModel.id == self._actor.membership_id,
                MembershipModel.user_id == self._actor.user_id,
                MembershipModel.is_active.is_(True),
                UserModel.is_active.is_(True),
                organization_is_active(self._org),
            )
        )
        if role is None or (admin and role != MembershipRole.ADMIN):
            raise ConfigurationForbidden()

    async def lock_setup(self) -> None:
        # Match the membership lock used by revocations and other member-scoped writers.
        active = await self._session.scalar(
            text("SELECT public.lock_active_membership(:org, :member)"),
            {"org": self._org, "member": self._actor.membership_id},
        )
        if active is not True:
            raise ConfigurationForbidden()
        await _lock_settings(self._session, self._org)

    async def read_current(self) -> OrganizationConfigurationSnapshot:
        row = (
            await self._session.execute(
                select(
                    OrganizationModel,
                    OrganizationProfileModel,
                    OrganizationSettingsModel,
                    WorkspaceModel,
                    OrganizationWorkingCalendarModel,
                    HolidayCalendarVersionModel,
                )
                .select_from(OrganizationModel)
                .join(
                    OrganizationProfileModel,
                    OrganizationProfileModel.organization_id == OrganizationModel.id,
                )
                .join(
                    OrganizationSettingsModel,
                    OrganizationSettingsModel.organization_id == OrganizationModel.id,
                )
                .join(WorkspaceModel, WorkspaceModel.organization_id == OrganizationModel.id)
                .outerjoin(
                    OrganizationWorkingCalendarModel,
                    OrganizationWorkingCalendarModel.organization_id == OrganizationModel.id,
                )
                .outerjoin(
                    HolidayCalendarVersionModel,
                    HolidayCalendarVersionModel.id
                    == OrganizationWorkingCalendarModel.holiday_calendar_version_id,
                )
                .where(OrganizationModel.id == self._org)
                .execution_options(populate_existing=True)
            )
        ).one_or_none()
        if row is None:
            raise ConfigurationNotFound()
        org, profile, settings, workspace, calendar, holiday = row
        identity = OrganizationIdentity.model_validate(
            {
                "id": org.id,
                "name": org.name,
                "slug": org.slug,
                "description": profile.description,
                "organization_type": profile.organization_type,
                "industries": profile.industries,
                "business_activities": profile.business_activities,
                "size_range": profile.size_range,
                "logo_url": profile.logo_url,
                "website": profile.website,
                "status": profile.status,
                "created_at": org.created_at,
                "updated_at": max(org.updated_at, profile.updated_at),
            }
        )
        completed = settings.setup_completed_at is not None
        return OrganizationConfigurationSnapshot(
            organization=identity,
            workspace=Workspace(id=workspace.id, name=workspace.name),
            localization=Localization.model_validate(settings, from_attributes=True)
            if completed
            else None,
            calendar=WorkingCalendar.model_validate(calendar, from_attributes=True)
            if completed and calendar is not None
            else None,
            holiday_calendar=HolidayCatalogEntry.model_validate(holiday, from_attributes=True)
            if completed and holiday is not None
            else None,
            revision=settings.revision,
            setup_completed_at=settings.setup_completed_at,
            setup_completed_by_membership_id=settings.setup_completed_by_membership_id,
            settings_updated_at=settings.updated_at,
        )

    async def read_setup(self) -> OrganizationSetupSnapshot:
        current = await self.read_current()
        exceptions = await self._session.scalars(
            select(OrganizationCalendarExceptionModel)
            .where(OrganizationCalendarExceptionModel.organization_id == self._org)
            .order_by(OrganizationCalendarExceptionModel.local_date)
            .execution_options(populate_existing=True)
        )
        catalog = await self._session.scalars(
            select(HolidayCalendarVersionModel).order_by(
                HolidayCalendarVersionModel.calendar_key, HolidayCalendarVersionModel.version.desc()
            )
        )
        return OrganizationSetupSnapshot(
            organization=current.organization,
            workspace=current.workspace,
            localization=current.localization,
            calendar=current.calendar,
            holiday_calendar=current.holiday_calendar,
            revision=current.revision,
            setup_completed_at=current.setup_completed_at,
            setup_completed_by_membership_id=current.setup_completed_by_membership_id,
            settings_updated_at=current.settings_updated_at,
            calendar_exceptions=tuple(
                CalendarException.model_validate(day, from_attributes=True) for day in exceptions
            ),
            holiday_catalog=tuple(
                HolidayCatalogEntry.model_validate(entry, from_attributes=True) for entry in catalog
            ),
        )

    async def read_calendar_snapshot(self, window: CalendarWindow) -> CalendarSnapshot:
        result = await self._session.execute(
            select(
                OrganizationSettingsModel,
                OrganizationWorkingCalendarModel,
                HolidayCalendarVersionModel,
                func.transaction_timestamp(type_=OrganizationSettingsModel.updated_at.type),
            )
            .select_from(OrganizationSettingsModel)
            .outerjoin(OrganizationWorkingCalendarModel)
            .outerjoin(
                HolidayCalendarVersionModel,
                HolidayCalendarVersionModel.id
                == OrganizationWorkingCalendarModel.holiday_calendar_version_id,
            )
            .where(OrganizationSettingsModel.organization_id == self._org)
        )
        row = result.one_or_none()
        if row is None:
            raise ConfigurationNotFound()
        settings, calendar, catalog, observed_at = row
        if settings.setup_completed_at is None or settings.timezone is None or calendar is None:
            raise CalendarError("CALENDAR_NOT_CONFIGURED")

        context = CalendarContext(
            observed_at=observed_at.astimezone(UTC),
            configuration_revision=settings.revision,
            timezone=settings.timezone,
            holiday_calendar=HolidayCatalogEntry.model_validate(catalog, from_attributes=True)
            if catalog is not None
            else None,
        )
        rules = WorkingCalendar.model_validate(calendar, from_attributes=True)
        days = calendar_read_range(window, ZoneInfo(context.timezone))
        if days is None:
            return CalendarSnapshot(context=context, calendar=rules, exceptions={}, holidays={})

        exceptions = await self._session.scalars(
            select(OrganizationCalendarExceptionModel).where(
                OrganizationCalendarExceptionModel.organization_id == self._org,
                OrganizationCalendarExceptionModel.local_date.between(
                    days.start_date, days.end_date
                ),
            )
        )
        holidays: dict[date, str] = {}
        if catalog is not None:
            holiday_rows = await self._session.execute(
                select(HolidayCalendarDateModel.local_date, HolidayCalendarDateModel.label).where(
                    HolidayCalendarDateModel.holiday_calendar_version_id == catalog.id,
                    HolidayCalendarDateModel.local_date.between(days.start_date, days.end_date),
                )
            )
            holidays = dict(holiday_rows.tuples().all())
        return CalendarSnapshot(
            context=context,
            calendar=rules,
            exceptions={
                entry.local_date: CalendarException.model_validate(entry, from_attributes=True)
                for entry in exceptions
            },
            holidays=holidays,
        )

    async def save_setup(
        self,
        command: ResolvedOrganizationSetup,
        *,
        previous: OrganizationSetupSnapshot,
        changed_groups: tuple[ConfigurationGroup, ...],
        at: datetime,
        request_id: str,
    ) -> OrganizationSetupSnapshot:
        if "organization_name" in changed_groups:
            renamed = await self._session.scalar(
                text("SELECT public.rename_current_organization(:name, :at)"),
                {"name": command.organization_name, "at": at},
            )
            if renamed is not True:
                raise ConfigurationForbidden()
        if "profile" in changed_groups:
            await self._session.execute(
                update(OrganizationProfileModel)
                .where(OrganizationProfileModel.organization_id == self._org)
                .values(**command.profile.model_dump(mode="json"), updated_at=at)
            )
        if "workspace" in changed_groups:
            await self._session.execute(
                update(WorkspaceModel)
                .where(WorkspaceModel.organization_id == self._org)
                .values(name=command.workspace_name, updated_at=at)
            )

        revision = previous.revision + 1
        localization = command.localization
        settings = (
            update(OrganizationSettingsModel)
            .where(OrganizationSettingsModel.organization_id == self._org)
            .values(revision=revision, updated_at=at)
        )
        if localization is not None and "localization" in changed_groups:
            settings = settings.values(**localization.model_dump())
        if localization is not None and previous.setup_completed_at is None:
            settings = settings.values(
                setup_completed_at=at,
                setup_completed_by_membership_id=self._actor.membership_id,
            )
        await self._session.execute(settings)
        if command.calendar is not None and "calendar" in changed_groups:
            hours = command.calendar.model_dump()
            await self._session.execute(
                insert(OrganizationWorkingCalendarModel)
                .values(organization_id=self._org, **hours, created_at=at, updated_at=at)
                .on_conflict_do_update(
                    index_elements=[OrganizationWorkingCalendarModel.organization_id],
                    set_={**hours, "updated_at": at},
                )
            )
        if "calendar_exceptions" in changed_groups:
            await self._save_exceptions(
                previous.calendar_exceptions, command.calendar_exceptions, at
            )

        self._session.add(
            AuditEventModel(
                id=uuid4(),
                organization_id=self._org,
                actor_membership_id=self._actor.membership_id,
                action="organization.setup.save",
                outcome=AuditOutcome.SUCCEEDED,
                resource_type="ORGANIZATION",
                resource_id=self._org,
                request_id=request_id,
                before_data={"revision": previous.revision},
                after_data={"revision": revision, "changed_groups": list(changed_groups)},
            )
        )
        await self._session.flush()
        return await self.read_setup()

    async def _save_exceptions(
        self,
        previous: tuple[CalendarException, ...],
        updated: tuple[CalendarException, ...],
        at: datetime,
    ) -> None:
        old = {entry.local_date: entry for entry in previous}
        new_dates = {entry.local_date for entry in updated}
        removed = old.keys() - new_dates
        if removed:
            await self._session.execute(
                delete(OrganizationCalendarExceptionModel).where(
                    OrganizationCalendarExceptionModel.organization_id == self._org,
                    OrganizationCalendarExceptionModel.local_date.in_(removed),
                )
            )
        changed = [
            {**entry.model_dump(), "organization_id": self._org, "created_at": at, "updated_at": at}
            for entry in updated
            if old.get(entry.local_date) != entry
        ]
        if changed:
            statement = insert(OrganizationCalendarExceptionModel).values(changed)
            await self._session.execute(
                statement.on_conflict_do_update(
                    index_elements=[
                        OrganizationCalendarExceptionModel.organization_id,
                        OrganizationCalendarExceptionModel.local_date,
                    ],
                    set_={
                        "kind": statement.excluded.kind,
                        "label": statement.excluded.label,
                        "working_hours_start": statement.excluded.working_hours_start,
                        "working_hours_end": statement.excluded.working_hours_end,
                        "break_start": statement.excluded.break_start,
                        "break_end": statement.excluded.break_end,
                        "updated_at": at,
                    },
                )
            )


class SqlAlchemyOrganizationConfigurationTransactions:
    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = sessions

    @asynccontextmanager
    async def __call__(
        self, actor: AuthenticatedActor, *, write: bool = False
    ) -> AsyncGenerator[OrganizationConfigurationRepository]:
        async with self._sessions.begin() as session:
            if not write:
                await session.execute(
                    text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
                )
            await session.execute(text("SET LOCAL ROLE app_runtime"))
            await _set_scope(session, actor.organization_id, membership_id=actor.membership_id)
            yield SqlAlchemyOrganizationConfigurationRepository(session, actor)


async def set_organization_status(
    session: AsyncSession,
    *,
    organization_id: UUID,
    status: OrganizationStatus,
    request_id: str,
) -> int:
    """Apply a tenant lifecycle change in an operator-owned transaction."""
    await session.execute(text("SET LOCAL ROLE migration_owner"))
    await _set_scope(session, organization_id)
    settings = await _lock_settings(session, organization_id)
    profile = await session.get(OrganizationProfileModel, organization_id)
    if profile is None:
        raise ConfigurationNotFound()
    if profile.status == status:
        return settings.revision

    at = await session.scalar(select(func.clock_timestamp()))
    assert isinstance(at, datetime)
    prior_status = profile.status
    prior_revision = settings.revision
    profile.status = status
    profile.updated_at = at
    settings.revision += 1
    settings.updated_at = at
    session.add(
        AuditEventModel(
            id=uuid4(),
            organization_id=organization_id,
            actor_membership_id=None,
            action="organization.status.set",
            outcome=AuditOutcome.SUCCEEDED,
            resource_type="ORGANIZATION",
            resource_id=organization_id,
            request_id=request_id,
            before_data={"revision": prior_revision, "status": prior_status},
            after_data={"revision": settings.revision, "status": status},
        )
    )
    return settings.revision
