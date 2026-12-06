"""Validated organization configuration and revisioned read snapshots."""

import re
from datetime import date, datetime, time
from typing import Annotated, Literal, Self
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
    field_validator,
    model_validator,
)

type OrganizationStatus = Literal["ACTIVE", "INACTIVE"]
type SetupStatus = Literal["PENDING", "COMPLETED"]
type ConfigurationGroup = Literal[
    "profile", "workspace", "localization", "calendar", "calendar_exceptions"
]
type Currency = Literal["USD", "VND"]
SUPPORTED_CURRENCIES: tuple[Currency, ...] = ("VND", "USD")
_TEXT = r"^[^\x00]*$"
_WEEKDAY = Annotated[int, Field(strict=True, ge=1, le=7)]


def _blank_as_none(value: object) -> object:
    return None if isinstance(value, str) and not value.strip() else value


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


class _ProfileFields(_ConfigurationValue):
    description: Annotated[
        str | None, Field(max_length=2000, pattern=_TEXT), BeforeValidator(_blank_as_none)
    ] = None
    size_range: Literal["1_10", "11_50", "51_200", "201_500", "501_1000", "1001_PLUS"] | None = None
    logo_url: Annotated[_OptionalWebURL, BeforeValidator(_blank_as_none)] = None
    website: Annotated[_OptionalWebURL, BeforeValidator(_blank_as_none)] = None


class OrganizationProfileInput(_ProfileFields):
    industry: Annotated[str, Field(min_length=1, max_length=120, pattern=_TEXT)]


class OrganizationIdentity(_ProfileFields):
    id: UUID
    name: str
    slug: str
    industry: str | None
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


class SaveOrganizationSetup(_ConfigurationValue):
    expected_revision: Annotated[int, Field(strict=True, gt=0)]
    profile: OrganizationProfileInput
    workspace_name: Annotated[str, Field(min_length=1, max_length=120, pattern=_TEXT)]
    localization: Localization
    calendar: WorkingCalendar
    calendar_exceptions: Annotated[tuple[CalendarException, ...], Field(max_length=366)]

    @field_validator("calendar_exceptions")
    @classmethod
    def sort_unique_exceptions(
        cls, value: tuple[CalendarException, ...]
    ) -> tuple[CalendarException, ...]:
        if len({day.local_date for day in value}) != len(value):
            raise ValueError("Each exception date must be unique")
        return tuple(sorted(value, key=lambda day: day.local_date))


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

    def changed_groups(self, command: SaveOrganizationSetup) -> tuple[ConfigurationGroup, ...]:
        fields = set(OrganizationProfileInput.model_fields)
        changes: dict[ConfigurationGroup, bool] = {
            "profile": self.organization.model_dump(include=fields) != command.profile.model_dump(),
            "workspace": self.workspace.name != command.workspace_name,
            "localization": self.localization != command.localization,
            "calendar": self.calendar != command.calendar,
            "calendar_exceptions": self.calendar_exceptions != command.calendar_exceptions,
        }
        return tuple(group for group, changed in changes.items() if changed)
