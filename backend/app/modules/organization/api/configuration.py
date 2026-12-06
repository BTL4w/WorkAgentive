"""Authenticated endpoints for current organization and administrator setup."""

from datetime import datetime
from typing import Annotated, Any, Never, cast
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, computed_field

from app.api.errors import ApplicationError, ErrorResponse, FieldError
from app.modules.identity.api.dependencies import ActorDependency
from app.modules.organization.application.configuration_service import (
    ConfigurationConflict,
    ConfigurationForbidden,
    ConfigurationNotFound,
    OrganizationConfigurationService,
)
from app.modules.organization.domain.configuration import (
    SUPPORTED_CURRENCIES,
    CalendarException,
    Currency,
    HolidayCatalogEntry,
    InvalidOrganizationSetup,
    Localization,
    OrganizationConfigurationSnapshot,
    OrganizationIdentity,
    OrganizationSetupSnapshot,
    PatchOrganizationSetup,
    SaveOrganizationSetup,
    SetupStatus,
    WorkingCalendar,
    Workspace,
)

router = APIRouter(prefix="/organization/current", tags=["organization"])
_READ_RESPONSES: dict[int | str, dict[str, Any]] = {
    401: {"model": ErrorResponse},
    403: {"model": ErrorResponse},
    404: {"model": ErrorResponse},
}
_WRITE_RESPONSES: dict[int | str, dict[str, Any]] = {
    **_READ_RESPONSES,
    409: {"model": ErrorResponse},
    422: {"model": ErrorResponse},
}


class OrganizationSummary(BaseModel):
    id: UUID
    name: str
    slug: str


class CurrentOrganizationResponse(BaseModel):
    organization: OrganizationSummary
    workspace: Workspace
    timezone: str | None
    setup_status: SetupStatus
    revision: int

    @classmethod
    def from_snapshot(
        cls, snapshot: OrganizationConfigurationSnapshot
    ) -> "CurrentOrganizationResponse":
        org = snapshot.organization
        return cls(
            organization=OrganizationSummary(id=org.id, name=org.name, slug=org.slug),
            workspace=snapshot.workspace,
            timezone=snapshot.localization.timezone if snapshot.localization is not None else None,
            setup_status=snapshot.setup_status,
            revision=snapshot.revision,
        )


class WorkingCalendarResponse(WorkingCalendar):
    @computed_field
    @property
    def break_duration_minutes(self) -> int:
        return super().break_duration_minutes

    @computed_field
    @property
    def standard_daily_minutes(self) -> int:
        return super().standard_daily_minutes

    @computed_field
    @property
    def standard_daily_hours(self) -> float:
        return self.standard_daily_minutes / 60


class OrganizationSetupResponse(BaseModel):
    organization: OrganizationIdentity
    workspace: Workspace
    localization: Localization | None
    calendar: WorkingCalendarResponse | None
    calendar_exceptions: tuple[CalendarException, ...]
    holiday_calendar: HolidayCatalogEntry | None
    holiday_catalog: tuple[HolidayCatalogEntry, ...]
    supported_currencies: tuple[Currency, ...]
    setup_status: SetupStatus
    setup_completed_at: datetime | None
    settings_updated_at: datetime
    revision: int

    @classmethod
    def from_snapshot(cls, snapshot: OrganizationSetupSnapshot) -> "OrganizationSetupResponse":
        calendar = snapshot.calendar
        return cls(
            organization=snapshot.organization,
            workspace=snapshot.workspace,
            localization=snapshot.localization,
            calendar=WorkingCalendarResponse.model_validate(calendar.model_dump())
            if calendar is not None
            else None,
            calendar_exceptions=snapshot.calendar_exceptions,
            holiday_calendar=snapshot.holiday_calendar,
            holiday_catalog=snapshot.holiday_catalog,
            supported_currencies=SUPPORTED_CURRENCIES,
            setup_status=snapshot.setup_status,
            setup_completed_at=snapshot.setup_completed_at,
            settings_updated_at=snapshot.settings_updated_at,
            revision=snapshot.revision,
        )


def _configuration_service(request: Request) -> OrganizationConfigurationService:
    return cast(
        OrganizationConfigurationService, request.app.state.organization_configuration_service
    )


ServiceDependency = Annotated[OrganizationConfigurationService, Depends(_configuration_service)]


def _raise_api_error(
    error: ConfigurationForbidden
    | ConfigurationNotFound
    | ConfigurationConflict
    | InvalidOrganizationSetup,
) -> Never:
    if isinstance(error, ConfigurationForbidden):
        raise ApplicationError(
            status_code=403, code="FORBIDDEN", message_key="common.error.forbidden"
        ) from error
    if isinstance(error, ConfigurationNotFound):
        raise ApplicationError(
            status_code=404,
            code="ORGANIZATION_CONFIGURATION_NOT_FOUND",
            message_key="common.error.notFound",
        ) from error
    if isinstance(error, ConfigurationConflict):
        raise ApplicationError(
            status_code=409,
            code="ORGANIZATION_REVISION_CONFLICT",
            message_key="common.error.conflict",
            details={"current_revision": error.current_revision},
        ) from error
    raise ApplicationError(
        status_code=422,
        code="VALIDATION_FAILED",
        message_key="common.error.validation",
        field_errors=[
            FieldError(
                field=error.field,
                code=error.code,
                message_key="validation.invalid",
            )
        ],
    ) from error


@router.get("", response_model=CurrentOrganizationResponse, responses=_READ_RESPONSES)
async def read_current(
    actor: ActorDependency, service: ServiceDependency
) -> CurrentOrganizationResponse:
    try:
        return CurrentOrganizationResponse.from_snapshot(await service.read_current(actor=actor))
    except (ConfigurationForbidden, ConfigurationNotFound) as error:
        _raise_api_error(error)


@router.get("/setup", response_model=OrganizationSetupResponse, responses=_READ_RESPONSES)
async def read_setup(
    actor: ActorDependency, service: ServiceDependency
) -> OrganizationSetupResponse:
    try:
        return OrganizationSetupResponse.from_snapshot(await service.read_setup(actor=actor))
    except (ConfigurationForbidden, ConfigurationNotFound) as error:
        _raise_api_error(error)


@router.put(
    "/setup",
    response_model=OrganizationSetupResponse,
    responses=_WRITE_RESPONSES,
)
async def save_setup(
    command: SaveOrganizationSetup,
    actor: ActorDependency,
    service: ServiceDependency,
    request: Request,
) -> OrganizationSetupResponse:
    return await _write_setup(command, actor, service, request)


@router.patch("/setup", response_model=OrganizationSetupResponse, responses=_WRITE_RESPONSES)
async def patch_setup(
    command: PatchOrganizationSetup,
    actor: ActorDependency,
    service: ServiceDependency,
    request: Request,
) -> OrganizationSetupResponse:
    return await _write_setup(command, actor, service, request)


async def _write_setup(
    command: SaveOrganizationSetup | PatchOrganizationSetup,
    actor: ActorDependency,
    service: ServiceDependency,
    request: Request,
) -> OrganizationSetupResponse:
    try:
        snapshot = await service.save_setup(
            actor=actor, command=command, request_id=str(request.state.request_id)
        )
    except (
        ConfigurationForbidden,
        ConfigurationNotFound,
        ConfigurationConflict,
        InvalidOrganizationSetup,
    ) as error:
        _raise_api_error(error)
    return OrganizationSetupResponse.from_snapshot(snapshot)
