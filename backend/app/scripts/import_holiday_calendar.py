"""Publish a reviewed holiday calendar JSON file using an operator database role."""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
from uuid import UUID

from sqlalchemy.exc import SQLAlchemyError

from app.core.config import get_settings
from app.core.database import create_database_engine, create_session_factory
from app.modules.organization.adapters.holiday_catalog import publish_holiday_calendar
from app.modules.organization.domain.holiday_catalog import (
    HolidayCalendarImport,
    HolidayCalendarVersionConflict,
)


def _unique_json_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    fields: dict[str, object] = {}
    for key, value in pairs:
        if key in fields:
            raise ValueError("The calendar JSON contains a duplicate object field.")
        fields[key] = value
    return fields


async def run_import(catalog: HolidayCalendarImport) -> UUID:
    engine = create_database_engine(get_settings().model_copy(update={"debug": False}))
    try:
        sessions = create_session_factory(engine)
        async with sessions.begin() as session:
            return await publish_holiday_calendar(session, catalog)
    finally:
        await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog=(
            "The file contains calendar_key, version (positive integer), name, coverage_start, "
            "coverage_end, source_reference, and dates (a list of local_date and label objects). "
            "Use YYYY-MM-DD for dates. Reuse a version only for identical content."
        ),
    )
    parser.add_argument(
        "--file", required=True, type=Path, help="Reviewed holiday calendar JSON file"
    )
    file_path: Path = parser.parse_args().file

    try:
        payload = file_path.read_bytes()
        # Check duplicate keys before Pydantic applies its strict JSON date and type validation.
        json.loads(payload, object_pairs_hook=_unique_json_object)
        catalog = HolidayCalendarImport.model_validate_json(payload)
    except OSError as error:
        parser.exit(2, f"Could not read the calendar file. {error.strerror}\n")
    except ValueError as error:
        parser.exit(2, f"{error}\n")

    try:
        catalog_id = asyncio.run(run_import(catalog))
    except HolidayCalendarVersionConflict as error:
        parser.exit(1, f"{error}\n")
    except SQLAlchemyError:
        parser.exit(
            1, "Publication failed. Check database connectivity and catalog write access.\n"
        )

    print(
        json.dumps(
            {
                "id": str(catalog_id),
                "calendar_key": catalog.calendar_key,
                "version": catalog.version,
                "count": len(catalog.dates),
            }
        )
    )


if __name__ == "__main__":
    main()
