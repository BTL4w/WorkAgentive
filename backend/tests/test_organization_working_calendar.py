"""Deterministic organization calendar behavior in local time and UTC."""

from datetime import UTC, date, datetime, time, timedelta
from uuid import UUID

import pytest

from app.modules.organization.domain.configuration import (
    CalendarException,
    HolidayCatalogEntry,
    WorkingCalendar,
)
from app.modules.organization.domain.working_calendar import (
    CalendarContext,
    CalendarError,
    CalendarSnapshot,
    DateRange,
    DateShift,
    InstantRange,
    calculate_working_date,
    calculate_working_duration,
    get_working_calendar,
)

_DECEMBER = date(2026, 12, 1)
_OBSERVED = datetime(2026, 12, 1, tzinfo=UTC)
_CATALOG = HolidayCatalogEntry(
    id=UUID("00000000-0000-4000-8000-000000000001"),
    calendar_key="TEST",
    version=1,
    name="Fixture holidays",
    coverage_start=_DECEMBER,
    coverage_end=date(2026, 12, 31),
    source_reference="test fixture",
)


def _date(day: int) -> date:
    return _DECEMBER.replace(day=day)


def _snapshot(
    *,
    timezone: str = "Asia/Ho_Chi_Minh",
    catalog: HolidayCatalogEntry | None = None,
    calendar: WorkingCalendar | None = None,
    overrides: tuple[CalendarException, ...] = (),
    holidays: dict[date, str] | None = None,
) -> CalendarSnapshot:
    return CalendarSnapshot(
        context=CalendarContext(
            observed_at=_OBSERVED,
            configuration_revision=2,
            timezone=timezone,
            holiday_calendar=catalog,
        ),
        calendar=calendar
        or WorkingCalendar(
            working_days=(1, 2, 3, 4, 5),
            working_hours_start=time(8),
            working_hours_end=time(17),
            break_start=time(12),
            break_end=time(13),
            holiday_calendar_version_id=catalog.id if catalog else None,
        ),
        exceptions={entry.local_date: entry for entry in overrides},
        holidays=holidays or {},
    )


def test_duration_counts_disjoint_working_intervals() -> None:
    snapshot = _snapshot(
        overrides=(
            CalendarException(
                local_date=_date(10),
                kind="WORKING",
                working_hours_start=time(8),
                working_hours_end=time(12),
            ),
        )
    )
    result = get_working_calendar(snapshot, DateRange(_date(8), _date(10)))
    assert result.context == snapshot.context
    assert (result.working_day_count, result.working_minutes) == (3, 1200)
    assert [
        (item.start_at.hour, item.end_at.hour) for item in result.days[0].working_intervals
    ] == [
        (1, 5),
        (6, 10),
    ]
    assert all(item.start_at.tzinfo is UTC for item in result.days[0].working_intervals)
    assert result.days[0].working_minutes == 480

    midday = calculate_working_duration(
        snapshot,
        InstantRange(
            datetime(2026, 12, 8, 4, 30, tzinfo=UTC),
            datetime(2026, 12, 8, 6, 30, tzinfo=UTC),
        ),
    )
    assert (midday.working_day_count, midday.working_minutes, midday.working_day_equivalent) == (
        1,
        60,
        "0.125",
    )
    lunch = calculate_working_duration(
        snapshot,
        InstantRange(
            datetime(2026, 12, 8, 5, tzinfo=UTC),
            datetime(2026, 12, 8, 6, tzinfo=UTC),
        ),
    )
    assert (lunch.working_day_count, lunch.working_minutes, lunch.working_day_equivalent) == (
        0,
        0,
        "0",
    )
    half_day = calculate_working_duration(snapshot, DateRange(_date(10), _date(10)))
    assert (
        half_day.working_day_count,
        half_day.working_minutes,
        half_day.working_day_equivalent,
    ) == (
        1,
        240,
        "0.5",
    )
    one_minute = calculate_working_duration(
        snapshot,
        InstantRange(
            datetime(2026, 12, 8, 1, tzinfo=UTC),
            datetime(2026, 12, 8, 1, 1, tzinfo=UTC),
        ),
    )
    assert one_minute.working_day_equivalent == "0.0021"


def test_shift_counts_holiday_and_makeup_days() -> None:
    snapshot = _snapshot(
        catalog=_CATALOG,
        holidays={_date(9): "Holiday", _date(12): "Weekend holiday"},
        overrides=(
            CalendarException(
                local_date=_date(12),
                kind="WORKING",
                label="Make-up",
                working_hours_start=time(8),
                working_hours_end=time(12),
            ),
        ),
    )
    assert calculate_working_date(snapshot, DateShift(_date(8), 1)).result_date == _date(10)
    saturday = calculate_working_date(snapshot, DateShift(_date(11), 1))
    assert saturday.result_date == _date(12)
    assert saturday.evaluated_range == DateRange(_date(12), _date(12))
    assert saturday.working_days == 1
    assert calculate_working_date(snapshot, DateShift(_date(14), -1)).result_date == _date(12)
    same = calculate_working_date(snapshot, DateShift(_date(9), 0))
    assert same.result_date == _date(9)
    assert not same.result_is_working_day
    result = get_working_calendar(snapshot, DateRange(_date(9), _date(12)))
    assert [(day.source, day.label, day.working_minutes) for day in result.days] == [
        ("HOLIDAY", "Holiday", 0),
        ("WEEKLY", None, 480),
        ("WEEKLY", None, 480),
        ("OVERRIDE", "Make-up", 240),
    ]


def test_dst_fold_and_gap_resolve_to_utc() -> None:
    spring, fall = date(2026, 3, 8), date(2026, 11, 1)
    snapshot = _snapshot(
        timezone="America/New_York",
        calendar=WorkingCalendar(
            working_days=(7,),
            working_hours_start=time(1),
            working_hours_end=time(4),
            holiday_calendar_version_id=None,
        ),
        overrides=(
            CalendarException(
                local_date=fall,
                kind="WORKING",
                working_hours_start=time(1, 30),
                working_hours_end=time(2, 30),
            ),
        ),
    )
    spring_result = get_working_calendar(snapshot, DateRange(spring, spring))
    assert spring_result.working_minutes == 120
    fall_result = get_working_calendar(snapshot, DateRange(fall, fall))
    assert fall_result.working_minutes == 120
    assert fall_result.days[0].working_intervals[0].start_at.hour == 5

    gap_snapshot = _snapshot(
        timezone="America/New_York",
        calendar=WorkingCalendar(
            working_days=(7,),
            working_hours_start=time(2, 30),
            working_hours_end=time(4),
            holiday_calendar_version_id=None,
        ),
    )
    gap = get_working_calendar(gap_snapshot, DateRange(spring, spring))
    assert gap.working_minutes == 60
    assert gap.days[0].working_intervals[0].start_at == datetime(2026, 3, 8, 7, tzinfo=UTC)


def test_calendar_limits_and_unavailable_data() -> None:
    snapshot = _snapshot(catalog=_CATALOG)
    with pytest.raises(CalendarError, match="CALENDAR_RANGE_LIMIT"):
        get_working_calendar(snapshot, DateRange(_date(1), date(2027, 1, 1)))
    with pytest.raises(CalendarError, match="CALENDAR_RANGE_LIMIT"):
        calculate_working_duration(snapshot, DateRange(_date(1), _date(1) + timedelta(days=366)))
    with pytest.raises(CalendarError, match="CALENDAR_RANGE_LIMIT"):
        DateShift(_date(1), 367)
    with pytest.raises(CalendarError, match="INVALID_CALENDAR_RANGE"):
        DateRange(_date(2), _date(1))
    with pytest.raises(CalendarError, match="INVALID_CALENDAR_RANGE"):
        InstantRange(datetime(2026, 12, 8), datetime(2026, 12, 9, tzinfo=UTC))
    with pytest.raises(CalendarError, match="INVALID_CALENDAR_RANGE"):
        InstantRange(datetime(2026, 12, 9, tzinfo=UTC), datetime(2026, 12, 8, tzinfo=UTC))

    with pytest.raises(CalendarError, match="HOLIDAY_COVERAGE_UNAVAILABLE") as error:
        calculate_working_date(snapshot, DateShift(_date(1), -1))
    assert error.value.details == {
        "local_date": date(2026, 11, 30),
        "coverage_start": _date(1),
        "coverage_end": _date(31),
    }

    outside = datetime(2027, 1, 1, tzinfo=UTC)
    empty = calculate_working_duration(snapshot, InstantRange(outside, outside))
    assert (empty.working_day_count, empty.working_minutes, empty.evaluated_range) == (0, 0, None)
    end_of_coverage = datetime(2026, 12, 31, 17, tzinfo=UTC)
    end_excluded = calculate_working_duration(
        snapshot,
        InstantRange(
            end_of_coverage - timedelta(days=1),
            end_of_coverage,
        ),
    )
    assert end_excluded.evaluated_range == DateRange(_date(31), _date(31))
    assert end_excluded.working_minutes == 480


def test_shift_does_not_check_coverage_for_days_it_did_not_evaluate() -> None:
    snapshot = _snapshot(catalog=_CATALOG)
    future = calculate_working_date(snapshot, DateShift(date(2026, 11, 30), 1))
    assert future.evaluated_range == DateRange(_date(1), _date(1))
    past = calculate_working_date(snapshot, DateShift(date(2027, 1, 1), -1))
    assert past.evaluated_range == DateRange(_date(31), _date(31))


def test_shift_stops_at_calendar_scan_limit() -> None:
    snapshot = _snapshot(
        calendar=WorkingCalendar(
            working_days=(1,),
            working_hours_start=time(8),
            working_hours_end=time(17),
            holiday_calendar_version_id=None,
        )
    )
    with pytest.raises(CalendarError, match="CALENDAR_RANGE_LIMIT") as error:
        calculate_working_date(snapshot, DateShift(_date(1), 366))
    assert error.value.details["max_days"] == 1095


def test_instant_range_checks_dates_revisited_by_a_midnight_rollback() -> None:
    current_day = date(2008, 11, 2)
    catalog = _CATALOG.model_copy(
        update={"coverage_start": current_day, "coverage_end": current_day}
    )
    snapshot = _snapshot(timezone="America/Goose_Bay", catalog=catalog)
    # The two endpoints have the same local date. In between, the clock returns
    # to 23:01 on the preceding date before reaching midnight for the second time.
    interval = InstantRange(
        datetime(2008, 11, 2, 3, tzinfo=UTC), datetime(2008, 11, 2, 4, 2, tzinfo=UTC)
    )
    with pytest.raises(CalendarError, match="HOLIDAY_COVERAGE_UNAVAILABLE") as error:
        calculate_working_duration(snapshot, interval)
    assert error.value.details["local_date"] == date(2008, 11, 1)


def test_shift_intervals_exclude_time_reassigned_to_the_previous_civil_date() -> None:
    sunday = date(2008, 11, 2)
    snapshot = _snapshot(
        timezone="America/Goose_Bay",
        calendar=WorkingCalendar(
            working_days=(7,),
            working_hours_start=time(0),
            working_hours_end=time(2),
            holiday_calendar_version_id=None,
        ),
    )
    result = get_working_calendar(snapshot, DateRange(sunday, sunday))
    assert [
        (span.start_at.hour, span.start_at.minute, span.end_at.hour, span.end_at.minute)
        for span in result.days[0].working_intervals
    ] == [(3, 0, 3, 1), (4, 0, 6, 0)]
    assert result.working_minutes == 121
    duration = calculate_working_duration(
        snapshot,
        InstantRange(
            datetime(2008, 11, 2, 3, 1, tzinfo=UTC),
            datetime(2008, 11, 2, 4, 1, tzinfo=UTC),
        ),
    )
    assert duration.working_minutes == 1
