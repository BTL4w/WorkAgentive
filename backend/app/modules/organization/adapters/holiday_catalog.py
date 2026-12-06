"""Publish immutable holiday versions in a caller-owned transaction."""

from uuid import UUID, uuid4

from sqlalchemy import insert, select
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.organization.adapters.database_models import (
    HolidayCalendarDateModel,
    HolidayCalendarVersionModel,
)
from app.modules.organization.domain.holiday_catalog import (
    HolidayCalendarImport,
    HolidayCalendarVersionConflict,
)


async def publish_holiday_calendar(session: AsyncSession, catalog: HolidayCalendarImport) -> UUID:
    """Insert a new version, or return the ID already published with the same content."""
    inserted_id = await session.scalar(
        postgresql_insert(HolidayCalendarVersionModel)
        .values(id=uuid4(), **catalog.model_dump(exclude={"dates"}))
        .on_conflict_do_nothing(index_elements=["calendar_key", "version"])
        .returning(HolidayCalendarVersionModel.id)
    )
    if inserted_id is not None:
        if catalog.dates:
            await session.execute(
                insert(HolidayCalendarDateModel),
                [
                    {
                        "holiday_calendar_version_id": inserted_id,
                        "local_date": day.local_date,
                        "label": day.label,
                    }
                    for day in catalog.dates
                ],
            )
        return inserted_id

    stored = (
        await session.scalars(
            select(HolidayCalendarVersionModel).where(
                HolidayCalendarVersionModel.calendar_key == catalog.calendar_key,
                HolidayCalendarVersionModel.version == catalog.version,
            )
        )
    ).one()
    if (
        stored.name != catalog.name
        or stored.coverage_start != catalog.coverage_start
        or stored.coverage_end != catalog.coverage_end
        or stored.source_reference != catalog.source_reference
    ):
        raise HolidayCalendarVersionConflict()

    stored_dates = await session.execute(
        select(HolidayCalendarDateModel.local_date, HolidayCalendarDateModel.label)
        .where(HolidayCalendarDateModel.holiday_calendar_version_id == stored.id)
        .order_by(HolidayCalendarDateModel.local_date)
    )
    if tuple(stored_dates.tuples()) != tuple((day.local_date, day.label) for day in catalog.dates):
        raise HolidayCalendarVersionConflict()
    return stored.id
