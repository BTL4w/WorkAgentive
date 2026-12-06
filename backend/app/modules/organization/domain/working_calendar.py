"""Evaluate an organization calendar from a consistent configuration snapshot."""

from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal
from zoneinfo import ZoneInfo

from app.modules.organization.domain.configuration import (
    CalendarException,
    HolidayCatalogEntry,
    WorkingCalendar,
)

MAX_CALENDAR_DAYS = 31
MAX_DURATION_DAYS = 366
MAX_SHIFT_WORKING_DAYS = 366
MAX_SHIFT_SCAN_DAYS = 1095

_MINUTE = timedelta(minutes=1)
_SECOND = timedelta(seconds=1)

type CalendarErrorCode = Literal[
    "INVALID_CALENDAR_RANGE",
    "CALENDAR_NOT_CONFIGURED",
    "CALENDAR_RANGE_LIMIT",
    "HOLIDAY_COVERAGE_UNAVAILABLE",
]
type DaySource = Literal["OVERRIDE", "HOLIDAY", "WEEKLY"]
type _Midnight = tuple[datetime, datetime, datetime]


class CalendarError(ValueError):
    def __init__(self, code: CalendarErrorCode, **details: date | int) -> None:
        super().__init__(code)
        self.code = code
        self.details = details


@dataclass(frozen=True)
class DateRange:
    start_date: date
    end_date: date

    def __post_init__(self) -> None:
        if (
            type(self.start_date) is not date
            or type(self.end_date) is not date
            or self.start_date > self.end_date
        ):
            raise CalendarError("INVALID_CALENDAR_RANGE")

    def require_limit(self, max_days: int) -> None:
        if (self.end_date - self.start_date).days + 1 > max_days:
            raise CalendarError("CALENDAR_RANGE_LIMIT", max_days=max_days)

    def __iter__(self) -> Iterator[date]:
        for ordinal in range(self.start_date.toordinal(), self.end_date.toordinal() + 1):
            yield date.fromordinal(ordinal)


@dataclass(frozen=True)
class InstantRange:
    start_at: datetime
    end_at: datetime

    def __post_init__(self) -> None:
        start_at = _utc_minute(self.start_at)
        end_at = _utc_minute(self.end_at)
        if start_at > end_at:
            raise CalendarError("INVALID_CALENDAR_RANGE")
        object.__setattr__(self, "start_at", start_at)
        object.__setattr__(self, "end_at", end_at)


@dataclass(frozen=True)
class DateShift:
    start_date: date
    working_days: int

    def __post_init__(self) -> None:
        if type(self.start_date) is not date or type(self.working_days) is not int:
            raise CalendarError("INVALID_CALENDAR_RANGE")
        if abs(self.working_days) > MAX_SHIFT_WORKING_DAYS:
            raise CalendarError("CALENDAR_RANGE_LIMIT", max_working_days=MAX_SHIFT_WORKING_DAYS)


type CalendarWindow = DateRange | InstantRange | DateShift


@dataclass(frozen=True)
class CalendarContext:
    observed_at: datetime
    configuration_revision: int
    timezone: str
    holiday_calendar: HolidayCatalogEntry | None


@dataclass(frozen=True)
class CalendarSnapshot:
    context: CalendarContext
    calendar: WorkingCalendar
    exceptions: Mapping[date, CalendarException]
    holidays: Mapping[date, str]


@dataclass(frozen=True)
class WorkingInterval:
    start_at: datetime
    end_at: datetime


@dataclass(frozen=True)
class WorkingCalendarDay:
    local_date: date
    working_intervals: tuple[WorkingInterval, ...]
    working_minutes: int
    source: DaySource
    label: str | None


@dataclass(frozen=True)
class WorkingCalendarResult:
    context: CalendarContext
    evaluated_range: DateRange
    days: tuple[WorkingCalendarDay, ...]
    working_day_count: int
    working_minutes: int


@dataclass(frozen=True)
class WorkingDurationResult:
    context: CalendarContext
    evaluated_range: DateRange | None
    working_day_count: int
    working_minutes: int
    standard_daily_minutes: int
    working_day_equivalent: str


@dataclass(frozen=True)
class WorkingDateResult:
    context: CalendarContext
    evaluated_range: DateRange
    result_date: date
    result_is_working_day: bool
    working_days: int


def _utc_minute(value: object) -> datetime:
    if not isinstance(value, datetime) or value.second or value.microsecond:
        raise CalendarError("INVALID_CALENDAR_RANGE")
    offset = value.utcoffset()
    if offset is None or offset % _MINUTE:
        raise CalendarError("INVALID_CALENDAR_RANGE")
    try:
        return value.astimezone(UTC)
    except OverflowError as exc:
        raise CalendarError("CALENDAR_RANGE_LIMIT") from exc


def _shift_bounds(shift: DateShift) -> DateRange:
    start = shift.start_date
    origin = start.toordinal()
    scan = MAX_SHIFT_SCAN_DAYS - 1
    if shift.working_days > 0 and start < date.max:
        return DateRange(
            date.fromordinal(origin + 1), date.fromordinal(min(origin + scan, date.max.toordinal()))
        )
    if shift.working_days < 0 and start > date.min:
        return DateRange(
            date.fromordinal(max(origin - scan, date.min.toordinal())), date.fromordinal(origin - 1)
        )
    if shift.working_days == 0:
        return DateRange(start, start)
    raise CalendarError("CALENDAR_RANGE_LIMIT", max_days=MAX_SHIFT_SCAN_DAYS)


def _project_wall_time(wall: datetime, zone: ZoneInfo) -> tuple[datetime, datetime]:
    try:
        first = wall.replace(tzinfo=zone, fold=0).astimezone(UTC)
        second = wall.replace(tzinfo=zone, fold=1).astimezone(UTC)
    except OverflowError as exc:
        raise CalendarError("CALENDAR_RANGE_LIMIT") from exc
    return min(first, second), max(first, second)


def _transition_between(first: datetime, last: datetime, zone: ZoneInfo) -> datetime:
    """Find the transition bracketed by the two projections of a fold or gap."""

    earlier_offset = first.astimezone(zone).utcoffset()
    while last - first > _SECOND:
        middle = first + ((last - first) // (_SECOND * 2)) * _SECOND
        if middle.astimezone(zone).utcoffset() == earlier_offset:
            first = middle
        else:
            last = middle
    return last


def _resolve_wall_time(local_date: date, local_time: time, zone: ZoneInfo) -> datetime:
    wall = datetime.combine(local_date, local_time)
    first, last = _project_wall_time(wall, zone)
    if first.astimezone(zone).replace(tzinfo=None) == wall:
        return first
    return _transition_between(first, last, zone)


def _midnight(ordinal: int, zone: ZoneInfo) -> _Midnight:
    """Return the first entry, possible rollback, and final entry into a civil date."""

    if ordinal == date.max.toordinal() + 1:
        edge = datetime.max.replace(tzinfo=UTC)
        return edge, edge, edge

    wall = datetime.combine(date.fromordinal(ordinal), time.min)
    try:
        first, last = _project_wall_time(wall, zone)
    except CalendarError:
        if ordinal != date.min.toordinal():
            raise
        edge = datetime.min.replace(tzinfo=UTC)
        return edge, edge, edge

    if first == last:
        return first, first, first
    transition = _transition_between(first, last, zone)
    if first.astimezone(zone).replace(tzinfo=None) == wall:
        return first, transition, last
    return transition, transition, transition


def _civil_date_spans(
    midnight: _Midnight, following_midnight: _Midnight
) -> tuple[tuple[datetime, datetime], ...]:
    first, rollback, resumed = midnight
    next_first, next_rollback, next_resumed = following_midnight
    # A rollback across midnight can split one date into disjoint UTC spans.
    spans = ((first, rollback), (resumed, next_first), (next_rollback, next_resumed))
    return tuple((start, end) for start, end in spans if start < end)


def _instant_dates(interval: InstantRange, zone: ZoneInfo) -> tuple[date, ...]:
    start, end = interval.start_at, interval.end_at
    if start == end:
        return ()

    first_utc_day = start.date().toordinal()
    last_utc_day = (end - datetime.resolution).date().toordinal()
    # A local date can differ from its corresponding UTC date by at most a day.
    if last_utc_day - first_utc_day > MAX_DURATION_DAYS + 2:
        raise CalendarError("CALENDAR_RANGE_LIMIT", max_days=MAX_DURATION_DAYS)
    first_day = max(first_utc_day - 1, date.min.toordinal())
    last_day = min(last_utc_day + 1, date.max.toordinal())

    dates: list[date] = []
    midnight = _midnight(first_day, zone)
    for ordinal in range(first_day, last_day + 1):
        following_midnight = _midnight(ordinal + 1, zone)
        spans = _civil_date_spans(midnight, following_midnight)
        if any(max(span_start, start) < min(span_end, end) for span_start, span_end in spans):
            dates.append(date.fromordinal(ordinal))
        midnight = following_midnight
    if len(dates) > MAX_DURATION_DAYS:
        raise CalendarError("CALENDAR_RANGE_LIMIT", max_days=MAX_DURATION_DAYS)
    return tuple(dates)


def calendar_read_range(window: CalendarWindow, zone: ZoneInfo) -> DateRange | None:
    """Bound the reads before querying holiday and exception dates."""

    if isinstance(window, DateShift):
        return _shift_bounds(window)
    if isinstance(window, InstantRange):
        local_dates = _instant_dates(window, zone)
        return DateRange(local_dates[0], local_dates[-1]) if local_dates else None
    window.require_limit(MAX_DURATION_DAYS)
    return window


def _working_intervals(
    day: date, hours: WorkingCalendar | CalendarException, zone: ZoneInfo
) -> tuple[WorkingInterval, ...]:
    start, end = hours.working_hours_start, hours.working_hours_end
    assert start is not None and end is not None
    if hours.break_start is not None and hours.break_end is not None:
        spans = ((start, hours.break_start), (hours.break_end, end))
    else:
        spans = ((start, end),)

    ordinal = day.toordinal()
    civil_spans = _civil_date_spans(_midnight(ordinal, zone), _midnight(ordinal + 1, zone))
    intervals: list[WorkingInterval] = []
    for local_start, local_end in spans:
        start_at = _resolve_wall_time(day, local_start, zone)
        end_at = _resolve_wall_time(day, local_end, zone)
        for civil_start, civil_end in civil_spans:
            clipped_start, clipped_end = max(start_at, civil_start), min(end_at, civil_end)
            if clipped_start < clipped_end:
                intervals.append(WorkingInterval(start_at=clipped_start, end_at=clipped_end))
    return tuple(intervals)


def _calendar_day(snapshot: CalendarSnapshot, day: date, zone: ZoneInfo) -> WorkingCalendarDay:
    catalog = snapshot.context.holiday_calendar
    if catalog is not None and not catalog.coverage_start <= day <= catalog.coverage_end:
        raise CalendarError(
            "HOLIDAY_COVERAGE_UNAVAILABLE",
            local_date=day,
            coverage_start=catalog.coverage_start,
            coverage_end=catalog.coverage_end,
        )

    intervals: tuple[WorkingInterval, ...] = ()
    label: str | None = None
    source: DaySource = "WEEKLY"
    if (override := snapshot.exceptions.get(day)) is not None:
        source = "OVERRIDE"
        label = override.label
        if override.kind == "WORKING":
            intervals = _working_intervals(day, override, zone)
    elif (holiday := snapshot.holidays.get(day)) is not None:
        source = "HOLIDAY"
        label = holiday
    elif day.isoweekday() in snapshot.calendar.working_days:
        intervals = _working_intervals(day, snapshot.calendar, zone)

    elapsed = sum((item.end_at - item.start_at for item in intervals), timedelta())
    return WorkingCalendarDay(day, intervals, elapsed // _MINUTE, source, label)


def _totals(minutes: Iterable[int]) -> tuple[int, int]:
    working_day_count = working_minutes = 0
    for value in minutes:
        working_day_count += int(value > 0)
        working_minutes += value
    return working_day_count, working_minutes


def get_working_calendar(snapshot: CalendarSnapshot, dates: DateRange) -> WorkingCalendarResult:
    dates.require_limit(MAX_CALENDAR_DAYS)
    zone = ZoneInfo(snapshot.context.timezone)
    days = tuple(_calendar_day(snapshot, day, zone) for day in dates)
    count, minutes = _totals(day.working_minutes for day in days)
    return WorkingCalendarResult(snapshot.context, dates, days, count, minutes)


def _overlap_minutes(day: WorkingCalendarDay, interval: InstantRange) -> int:
    elapsed = timedelta()
    for span in day.working_intervals:
        start_at = max(span.start_at, interval.start_at)
        end_at = min(span.end_at, interval.end_at)
        if start_at < end_at:
            elapsed += end_at - start_at
    return elapsed // _MINUTE


def calculate_working_duration(
    snapshot: CalendarSnapshot, interval: DateRange | InstantRange
) -> WorkingDurationResult:
    zone = ZoneInfo(snapshot.context.timezone)
    if isinstance(interval, InstantRange):
        local_dates = _instant_dates(interval, zone)
        dates = DateRange(local_dates[0], local_dates[-1]) if local_dates else None
        count, minutes = _totals(
            _overlap_minutes(_calendar_day(snapshot, day, zone), interval) for day in local_dates
        )
    else:
        interval.require_limit(MAX_DURATION_DAYS)
        dates = interval
        count, minutes = _totals(
            _calendar_day(snapshot, day, zone).working_minutes for day in dates
        )
    standard = snapshot.calendar.standard_daily_minutes
    equivalent = (Decimal(minutes) / standard).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
    return WorkingDurationResult(
        snapshot.context,
        dates,
        count,
        minutes,
        standard,
        format(equivalent, "f").rstrip("0").rstrip("."),
    )


def calculate_working_date(snapshot: CalendarSnapshot, shift: DateShift) -> WorkingDateResult:
    zone = ZoneInfo(snapshot.context.timezone)
    bounds = _shift_bounds(shift)
    if shift.working_days == 0:
        day = _calendar_day(snapshot, shift.start_date, zone)
        return WorkingDateResult(
            snapshot.context, bounds, shift.start_date, day.working_minutes > 0, 0
        )

    forward = shift.working_days > 0
    first = bounds.start_date if forward else bounds.end_date
    last = bounds.end_date if forward else bounds.start_date
    step = 1 if forward else -1
    remaining = abs(shift.working_days)
    for ordinal in range(first.toordinal(), last.toordinal() + step, step):
        candidate = date.fromordinal(ordinal)
        if _calendar_day(snapshot, candidate, zone).working_minutes > 0:
            remaining -= 1
            if remaining == 0:
                evaluated = DateRange(min(first, candidate), max(first, candidate))
                return WorkingDateResult(
                    snapshot.context, evaluated, candidate, True, shift.working_days
                )
    raise CalendarError("CALENDAR_RANGE_LIMIT", max_days=MAX_SHIFT_SCAN_DAYS)
