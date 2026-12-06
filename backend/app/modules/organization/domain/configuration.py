"""Validated organization configuration and revisioned read snapshots."""

import re
from dataclasses import dataclass
from datetime import date, datetime, time
from typing import Annotated, Literal, Self
from unicodedata import normalize
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    HttpUrl,
    PlainSerializer,
    computed_field,
    field_validator,
    model_validator,
)

type OrganizationStatus = Literal["ACTIVE", "INACTIVE"]
type SetupStatus = Literal["PENDING", "COMPLETED"]
type ConfigurationGroup = Literal[
    "organization_name", "profile", "workspace", "localization", "calendar", "calendar_exceptions"
]
type Currency = Literal["USD", "VND"]
type OrganizationType = Literal[
    "company",
    "university",
    "research_institution",
    "nonprofit",
    "government",
    "independent_team",
    "other",
]
SUPPORTED_CURRENCIES: tuple[Currency, ...] = ("VND", "USD")
_TEXT = r"^[^\x00]*$"
_WEEKDAY = Annotated[int, Field(strict=True, ge=1, le=7)]


def _blank_as_none(value: object) -> object:
    return None if isinstance(value, str) and not value.strip() else value


def _clean_profile_label(value: object) -> object:
    if isinstance(value, str):
        return normalize("NFC", " ".join(value.split()))
    return value


def _profile_label_key(label: str) -> str:
    return " ".join(normalize("NFKC", label).casefold().split())


def _unique_profile_labels(labels: tuple[str, ...]) -> tuple[str, ...]:
    unique: dict[str, str] = {}
    for label in labels:
        unique.setdefault(_profile_label_key(label), label)
    return tuple(unique.values())


def _https_url(value: HttpUrl) -> HttpUrl:
    if value.scheme != "https" or value.username is not None or value.password is not None:
        raise ValueError("Use an HTTPS URL without credentials")
    if len(str(value)) > 2048:
        raise ValueError("URL exceeds 2048 characters")
    return value


def _minute_time(value: object) -> time:
    if isinstance(value, str) and re.fullmatch(r"[0-9]{2}:[0-9]{2}(?::00)?", value):
        return time.fromisoformat(value)
    if isinstance(value, time) and value.tzinfo is None and not (value.second or value.microsecond):
        return value
    raise ValueError("Use a local time in HH:MM format")


def _local_date(value: object) -> date:
    if isinstance(value, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        return date.fromisoformat(value)
    if type(value) is date:
        return value
    raise ValueError("Use a calendar date in YYYY-MM-DD format")


def _minutes_between(start: time, end: time) -> int:
    return (end.hour - start.hour) * 60 + end.minute - start.minute


def _check_hours(
    start: time | None, end: time | None, break_start: time | None, break_end: time | None
) -> None:
    if start is None or end is None or start >= end:
        raise ValueError("Working hours must start before they end on the same day")
    if break_start is None and break_end is None:
        return
    if (
        break_start is None
        or break_end is None
        or not (
            start <= break_start < break_end <= end and (start < break_start or break_end < end)
        )
    ):
        raise ValueError("The break must be shorter than and within the working interval")


class _ConfigurationValue(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)


def _serialize_minute_time(value: time) -> str:
    return value.isoformat(timespec="minutes")


type _MinuteTime = Annotated[
    time,
    BeforeValidator(_minute_time),
    PlainSerializer(_serialize_minute_time, return_type=str, when_used="json"),
]
type _LocalDate = Annotated[date, BeforeValidator(_local_date)]
type _OptionalWebURL = Annotated[HttpUrl, AfterValidator(_https_url)] | None
type _ProfileLabel = Annotated[
    str, Field(min_length=1, max_length=120, pattern=_TEXT), BeforeValidator(_clean_profile_label)
]
type _ProfileLabels = Annotated[tuple[_ProfileLabel, ...], AfterValidator(_unique_profile_labels)]


class _ProfileFields(_ConfigurationValue):
    description: Annotated[
        str | None, Field(max_length=2000, pattern=_TEXT), BeforeValidator(_blank_as_none)
    ] = None
    size_range: Literal["1_10", "11_50", "51_200", "201_500", "501_1000", "1001_PLUS"] | None = None
    logo_url: Annotated[_OptionalWebURL, BeforeValidator(_blank_as_none)] = None
    website: Annotated[_OptionalWebURL, BeforeValidator(_blank_as_none)] = None


class OrganizationProfileInput(_ProfileFields):
    industry: Annotated[str, Field(min_length=1, max_length=120, pattern=_TEXT)]


class OrganizationProfilePatch(_ProfileFields):
    organization_type: OrganizationType | None = None
    industries: _ProfileLabels = ()
    business_activities: _ProfileLabels = ()


class OrganizationProfile(_ProfileFields):
    organization_type: OrganizationType | None
    industries: tuple[str, ...]
    business_activities: tuple[str, ...]

    @computed_field
    @property
    def industry(self) -> str | None:
        return self.industries[0] if self.industries else None


class OrganizationIdentity(OrganizationProfile):
    id: UUID
    name: str
    slug: str
    status: OrganizationStatus
    created_at: datetime
    updated_at: datetime


class Workspace(_ConfigurationValue):
    id: UUID
    name: str


class Localization(_ConfigurationValue):
    timezone: Annotated[str, Field(min_length=1, max_length=100)]
    default_locale: Literal["vi-VN", "en-US"]
    default_language: Literal["vi", "en"]
    date_format: Literal["DD/MM/YYYY", "MM/DD/YYYY", "YYYY-MM-DD"]
    time_format: Literal["12h", "24h"]
    currency: Currency
    week_starts_on: _WEEKDAY

    @field_validator("timezone")
    @classmethod
    def validate_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ValueError, ZoneInfoNotFoundError) as exc:
            raise ValueError("Use an IANA timezone") from exc
        return value

    @model_validator(mode="after")
    def check_locale(self) -> Self:
        if (self.default_locale, self.default_language) not in {("vi-VN", "vi"), ("en-US", "en")}:
            raise ValueError("Default language must match the selected locale")
        return self


class WorkingCalendar(_ConfigurationValue):
    working_days: Annotated[tuple[_WEEKDAY, ...], Field(min_length=1, max_length=7)]
    working_hours_start: _MinuteTime
    working_hours_end: _MinuteTime
    break_start: _MinuteTime | None = None
    break_end: _MinuteTime | None = None
    holiday_calendar_version_id: UUID | None

    @field_validator("working_days")
    @classmethod
    def sort_unique_days(cls, value: tuple[int, ...]) -> tuple[int, ...]:
        if len(set(value)) != len(value):
            raise ValueError("Each weekday can be selected only once")
        return tuple(sorted(value))

    @model_validator(mode="after")
    def check_hours(self) -> Self:
        _check_hours(
            self.working_hours_start, self.working_hours_end, self.break_start, self.break_end
        )
        return self

    @property
    def break_duration_minutes(self) -> int:
        if self.break_start is None or self.break_end is None:
            return 0
        return _minutes_between(self.break_start, self.break_end)

    @property
    def standard_daily_minutes(self) -> int:
        return (
            _minutes_between(self.working_hours_start, self.working_hours_end)
            - self.break_duration_minutes
        )


class CalendarException(_ConfigurationValue):
    local_date: _LocalDate
    kind: Literal["WORKING", "NON_WORKING"]
    label: Annotated[
        str | None, Field(max_length=160, pattern=_TEXT), BeforeValidator(_blank_as_none)
    ] = None
    working_hours_start: _MinuteTime | None = None
    working_hours_end: _MinuteTime | None = None
    break_start: _MinuteTime | None = None
    break_end: _MinuteTime | None = None

    @model_validator(mode="after")
    def check_hours(self) -> Self:
        hours = self.working_hours_start, self.working_hours_end, self.break_start, self.break_end
        if self.kind == "WORKING":
            _check_hours(*hours)
        elif any(value is not None for value in hours):
            raise ValueError("A non-working day cannot include working hours")
        return self


def _sort_unique_exceptions(value: tuple[CalendarException, ...]) -> tuple[CalendarException, ...]:
    if len({day.local_date for day in value}) != len(value):
        raise ValueError("Each exception date must be unique")
    return tuple(sorted(value, key=lambda day: day.local_date))


type _CalendarExceptions = Annotated[
    tuple[CalendarException, ...], Field(max_length=366), AfterValidator(_sort_unique_exceptions)
]


def _require_patch_value(value: object) -> object:
    if value is None:
        raise ValueError("Supply a value or omit the field")
    return value


type _OrganizationName = Annotated[str, Field(min_length=1, max_length=255, pattern=_TEXT)]
type _WorkspaceName = Annotated[str, Field(min_length=1, max_length=120, pattern=_TEXT)]
type _OptionalOrganizationName = Annotated[
    _OrganizationName | None,
    BeforeValidator(_require_patch_value, json_schema_input_type=_OrganizationName),
]


class SaveOrganizationSetup(_ConfigurationValue):
    expected_revision: Annotated[int, Field(strict=True, gt=0)]
    profile: OrganizationProfileInput
    organization_name: _OptionalOrganizationName = Field(default_factory=lambda: None)
    workspace_name: _WorkspaceName
    localization: Localization
    calendar: WorkingCalendar
    calendar_exceptions: _CalendarExceptions


class PatchOrganizationSetup(_ConfigurationValue):
    expected_revision: Annotated[int, Field(strict=True, gt=0)]
    organization_name: _OptionalOrganizationName = Field(default_factory=lambda: None)
    workspace_name: Annotated[
        _WorkspaceName | None,
        BeforeValidator(_require_patch_value, json_schema_input_type=_WorkspaceName),
    ] = Field(default_factory=lambda: None)
    profile: Annotated[
        OrganizationProfilePatch | None,
        BeforeValidator(_require_patch_value, json_schema_input_type=OrganizationProfilePatch),
    ] = Field(default_factory=lambda: None)
    localization: Annotated[
        Localization | None,
        BeforeValidator(_require_patch_value, json_schema_input_type=Localization),
    ] = Field(default_factory=lambda: None)
    calendar: Annotated[
        WorkingCalendar | None,
        BeforeValidator(_require_patch_value, json_schema_input_type=WorkingCalendar),
    ] = Field(default_factory=lambda: None)
    calendar_exceptions: Annotated[
        _CalendarExceptions | None,
        BeforeValidator(_require_patch_value, json_schema_input_type=_CalendarExceptions),
    ] = Field(default_factory=lambda: None)


class InvalidOrganizationSetup(Exception):
    def __init__(self, field: str, code: str) -> None:
        super().__init__(code)
        self.field = field
        self.code = code


@dataclass(frozen=True)
class ResolvedOrganizationSetup:
    organization_name: str
    workspace_name: str
    profile: OrganizationProfile
    localization: Localization | None
    calendar: WorkingCalendar | None
    calendar_exceptions: tuple[CalendarException, ...]


class HolidayCatalogEntry(_ConfigurationValue):
    id: UUID
    calendar_key: str
    version: int
    name: str
    coverage_start: date
    coverage_end: date
    source_reference: str


class OrganizationConfigurationSnapshot(_ConfigurationValue):
    organization: OrganizationIdentity
    workspace: Workspace
    localization: Localization | None
    calendar: WorkingCalendar | None
    holiday_calendar: HolidayCatalogEntry | None
    revision: int
    setup_completed_at: datetime | None
    setup_completed_by_membership_id: UUID | None
    settings_updated_at: datetime

    @property
    def setup_status(self) -> SetupStatus:
        return "COMPLETED" if self.setup_completed_at is not None else "PENDING"


class OrganizationSetupSnapshot(OrganizationConfigurationSnapshot):
    calendar_exceptions: tuple[CalendarException, ...]
    holiday_catalog: tuple[HolidayCatalogEntry, ...]

    def resolve_setup(
        self, command: SaveOrganizationSetup | PatchOrganizationSetup
    ) -> ResolvedOrganizationSetup:
        localization = command.localization or self.localization
        calendar = command.calendar or self.calendar
        if calendar is not None and localization is None:
            raise InvalidOrganizationSetup("localization", "SETUP_SCHEDULE_INCOMPLETE")
        if localization is not None and calendar is None:
            raise InvalidOrganizationSetup("calendar", "SETUP_SCHEDULE_INCOMPLETE")
        if calendar is None and command.calendar_exceptions is not None:
            raise InvalidOrganizationSetup("calendar_exceptions", "SETUP_SCHEDULE_INCOMPLETE")

        profile = self.organization.model_dump(include=set(OrganizationProfile.model_fields))
        if isinstance(command, SaveOrganizationSetup):
            profile.update(command.profile.model_dump(exclude={"industry"}))
            if self.organization.industry != command.profile.industry:
                profile["industries"] = _unique_profile_labels(
                    (command.profile.industry, *self.organization.industries[1:])
                )
        elif command.profile is not None:
            profile.update(command.profile.model_dump(exclude_unset=True))

        return ResolvedOrganizationSetup(
            organization_name=command.organization_name or self.organization.name,
            workspace_name=command.workspace_name or self.workspace.name,
            profile=OrganizationProfile.model_validate(profile),
            localization=localization,
            calendar=calendar,
            calendar_exceptions=self.calendar_exceptions
            if command.calendar_exceptions is None
            else command.calendar_exceptions,
        )

    def changed_groups(self, command: ResolvedOrganizationSetup) -> tuple[ConfigurationGroup, ...]:
        fields = set(OrganizationProfile.model_fields)
        changes: dict[ConfigurationGroup, bool] = {
            "organization_name": self.organization.name != command.organization_name,
            "profile": self.organization.model_dump(include=fields)
            != command.profile.model_dump(include=fields),
            "workspace": self.workspace.name != command.workspace_name,
            "localization": self.localization != command.localization,
            "calendar": self.calendar != command.calendar,
            "calendar_exceptions": self.calendar_exceptions != command.calendar_exceptions,
        }
        return tuple(group for group, changed in changes.items() if changed)
