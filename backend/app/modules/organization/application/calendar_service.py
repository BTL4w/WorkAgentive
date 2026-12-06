"""Read the active tenant's confirmed calendar and evaluate bounded windows."""

from datetime import date

from app.modules.identity.domain.auth import AuthenticatedActor
from app.modules.organization.application.configuration_service import ConfigurationTransactions
from app.modules.organization.domain.working_calendar import (
    MAX_CALENDAR_DAYS,
    CalendarSnapshot,
    CalendarWindow,
    DateRange,
    DateShift,
    InstantRange,
    WorkingCalendarResult,
    WorkingDateResult,
    WorkingDurationResult,
    calculate_working_date,
    calculate_working_duration,
    get_working_calendar,
)


class OrganizationCalendarService:
    def __init__(self, transactions: ConfigurationTransactions) -> None:
        self._transactions = transactions

    async def get_calendar(
        self, *, actor: AuthenticatedActor, start_date: date, end_date: date
    ) -> WorkingCalendarResult:
        dates = DateRange(start_date, end_date)
        dates.require_limit(MAX_CALENDAR_DAYS)
        snapshot = await self._snapshot(actor, dates)
        return get_working_calendar(snapshot, dates)

    async def calculate_duration(
        self, *, actor: AuthenticatedActor, interval: DateRange | InstantRange
    ) -> WorkingDurationResult:
        snapshot = await self._snapshot(actor, interval)
        return calculate_working_duration(snapshot, interval)

    async def calculate_date(
        self, *, actor: AuthenticatedActor, start_date: date, working_days: int
    ) -> WorkingDateResult:
        shift = DateShift(start_date, working_days)
        snapshot = await self._snapshot(actor, shift)
        return calculate_working_date(snapshot, shift)

    async def _snapshot(
        self, actor: AuthenticatedActor, window: CalendarWindow
    ) -> CalendarSnapshot:
        async with self._transactions(actor) as repository:
            await repository.require_actor(admin=False)
            return await repository.read_calendar_snapshot(window)
