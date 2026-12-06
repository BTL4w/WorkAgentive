"""Validate holiday catalog publication through PostgreSQL and the operator CLI."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from collections.abc import AsyncGenerator
from pathlib import Path
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from psycopg import Error as PsycopgError
from pydantic import ValidationError
from sqlalchemy import delete, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.database import create_database_engine, create_session_factory
from app.modules.organization.adapters.database_models import (
    HolidayCalendarDateModel,
    HolidayCalendarVersionModel,
)
from app.modules.organization.adapters.holiday_catalog import publish_holiday_calendar
from app.modules.organization.domain.holiday_catalog import (
    HolidayCalendarImport,
    HolidayCalendarVersionConflict,
)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        os.getenv("RUN_POSTGRES_INTEGRATION") != "1",
        reason="set RUN_POSTGRES_INTEGRATION=1 with local PostgreSQL running",
    ),
]
_BACKEND_ROOT = Path(__file__).resolve().parents[1]


@pytest_asyncio.fixture
async def catalog_fixture() -> AsyncGenerator[tuple[async_sessionmaker[AsyncSession], int]]:
    engine = create_database_engine(Settings(environment="test"))
    sessions = create_session_factory(engine)
    version = (uuid4().int % 2_147_483_647) + 1
    try:
        yield sessions, version
    finally:
        try:
            async with sessions.begin() as session:
                await session.execute(
                    delete(HolidayCalendarVersionModel).where(
                        HolidayCalendarVersionModel.calendar_key == "VN",
                        HolidayCalendarVersionModel.version == version,
                    )
                )
        finally:
            await engine.dispose()


def _catalog_json(
    version: int,
    *,
    source_reference: str = "Synthetic test reference",
    dates: tuple[tuple[str, str], ...] = (("2026-12-09", "Synthetic holiday"),),
) -> str:
    return json.dumps(
        {
            "calendar_key": "VN",
            "version": version,
            "name": "Vietnam (test fixture)",
            "coverage_start": "2026-12-01",
            "coverage_end": "2026-12-31",
            "source_reference": source_reference,
            "dates": [{"local_date": day, "label": label} for day, label in dates],
        }
    )


@pytest.mark.asyncio
async def test_publish_is_atomic_and_idempotent(
    catalog_fixture: tuple[async_sessionmaker[AsyncSession], int],
) -> None:
    sessions, version = catalog_fixture
    catalog = HolidayCalendarImport.model_validate_json(_catalog_json(version))

    async with sessions.begin() as session:
        first_id = await publish_holiday_calendar(session, catalog)
    async with sessions.begin() as session:
        assert await publish_holiday_calendar(session, catalog) == first_id

    for altered in (
        _catalog_json(version, dates=(("2026-12-09", "Changed label"),)),
        _catalog_json(version, source_reference="Changed reference"),
    ):
        with pytest.raises(HolidayCalendarVersionConflict, match="new version"):
            async with sessions.begin() as session:
                await publish_holiday_calendar(
                    session, HolidayCalendarImport.model_validate_json(altered)
                )
    async with sessions() as session:
        versions = await session.scalars(
            select(HolidayCalendarVersionModel).where(
                HolidayCalendarVersionModel.calendar_key == "VN",
                HolidayCalendarVersionModel.version == version,
            )
        )
        stored = versions.one()
        assert stored.id == first_id
        assert stored.source_reference == catalog.source_reference
        dates = await session.scalars(
            select(HolidayCalendarDateModel).where(
                HolidayCalendarDateModel.holiday_calendar_version_id == first_id,
            )
        )
        day = dates.one()
        assert day.local_date.isoformat() == "2026-12-09"
        assert day.label == "Synthetic holiday"


@pytest.mark.asyncio
async def test_invalid_coverage_and_duplicate_dates_create_no_version(
    catalog_fixture: tuple[async_sessionmaker[AsyncSession], int],
) -> None:
    sessions, version = catalog_fixture
    for payload in (
        _catalog_json(version, dates=(("2027-01-01", "Outside coverage"),)),
        _catalog_json(version, dates=(("2026-12-09", "First"), ("2026-12-09", "Second"))),
        _catalog_json(version, source_reference="  "),
        _catalog_json(version, source_reference="Invalid\x00 reference"),
        _catalog_json(version).replace('"Synthetic test reference"', "null"),
        _catalog_json(version).replace('"2026-12-01"', '"2027-01-01"'),
        _catalog_json(version).replace(f'"version": {version}', f'"version": "{version}"'),
        _catalog_json(version).replace('"calendar_key"', '"unexpected": null, "calendar_key"'),
    ):
        with pytest.raises(ValidationError):
            HolidayCalendarImport.model_validate_json(payload)
    async with sessions() as session:
        assert (
            await session.scalar(
                select(HolidayCalendarVersionModel.id).where(
                    HolidayCalendarVersionModel.calendar_key == "VN",
                    HolidayCalendarVersionModel.version == version,
                )
            )
            is None
        )


@pytest.mark.asyncio
async def test_runtime_role_reads_but_cannot_publish(
    catalog_fixture: tuple[async_sessionmaker[AsyncSession], int],
) -> None:
    sessions, version = catalog_fixture
    catalog = HolidayCalendarImport.model_validate_json(_catalog_json(version))
    async with sessions.begin() as session:
        catalog_id = await publish_holiday_calendar(session, catalog)

    async with sessions.begin() as session:
        await session.execute(text("SET LOCAL ROLE app_runtime"))
        assert (
            await session.scalar(
                select(HolidayCalendarVersionModel.id).where(
                    HolidayCalendarVersionModel.id == catalog_id,
                )
            )
            == catalog_id
        )
        assert (
            await session.scalar(
                select(HolidayCalendarDateModel.label).where(
                    HolidayCalendarDateModel.holiday_calendar_version_id == catalog_id,
                )
            )
            == "Synthetic holiday"
        )
        with pytest.raises(DBAPIError) as error:
            async with session.begin_nested():
                await publish_holiday_calendar(session, catalog)
    assert isinstance(error.value.orig, PsycopgError)
    assert error.value.orig.sqlstate == "42501"


@pytest.mark.asyncio
async def test_concurrent_publication_returns_same_id_with_reordered_dates(
    catalog_fixture: tuple[async_sessionmaker[AsyncSession], int],
) -> None:
    sessions, version = catalog_fixture
    days = (("2026-12-31", "Last"), ("2026-12-01", "First"))

    async def publish(payload: str) -> UUID:
        catalog = HolidayCalendarImport.model_validate_json(payload)
        async with sessions.begin() as session:
            return await publish_holiday_calendar(session, catalog)

    first, second = await asyncio.gather(
        publish(_catalog_json(version, dates=days)),
        publish(_catalog_json(version, dates=days[::-1])),
    )
    assert first == second


@pytest.mark.asyncio
async def test_publication_follows_caller_transaction(
    catalog_fixture: tuple[async_sessionmaker[AsyncSession], int],
) -> None:
    sessions, version = catalog_fixture
    catalog = HolidayCalendarImport.model_validate_json(_catalog_json(version))
    async with sessions() as session, session.begin() as transaction:
        aborted_id = await publish_holiday_calendar(session, catalog)
        await transaction.rollback()
    async with sessions() as session:
        assert await session.get(HolidayCalendarVersionModel, aborted_id) is None
        assert (
            await session.scalar(
                select(HolidayCalendarDateModel.label).where(
                    HolidayCalendarDateModel.holiday_calendar_version_id == aborted_id,
                )
            )
            is None
        )


async def _run_catalog_cli(payload: str, tmp_path: Path) -> tuple[int | None, bytes, bytes]:
    source_file = tmp_path / "holiday-catalog.json"
    await asyncio.to_thread(source_file.write_text, payload, encoding="utf-8")
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "app.scripts.import_holiday_calendar",
        "--file",
        str(source_file),
        cwd=_BACKEND_ROOT,
        env={**os.environ, "APP_DEBUG": "true"},
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await process.communicate()
    return process.returncode, stdout, stderr


@pytest.mark.asyncio
async def test_cli_returns_publication_receipt(
    catalog_fixture: tuple[async_sessionmaker[AsyncSession], int],
    tmp_path: Path,
) -> None:
    sessions, version = catalog_fixture
    status, stdout, stderr = await _run_catalog_cli(_catalog_json(version), tmp_path)
    assert status == 0, stderr.decode()
    receipt = json.loads(stdout)
    catalog_id = UUID(receipt["id"])
    assert receipt == {"id": str(catalog_id), "calendar_key": "VN", "version": version, "count": 1}
    async with sessions() as session:
        assert await session.get(HolidayCalendarVersionModel, catalog_id) is not None


@pytest.mark.asyncio
@pytest.mark.parametrize("field", ["version", "label"])
async def test_cli_rejects_duplicate_json_keys(
    catalog_fixture: tuple[async_sessionmaker[AsyncSession], int],
    tmp_path: Path,
    field: str,
) -> None:
    sessions, version = catalog_fixture
    payload = _catalog_json(version)
    if field == "version":
        payload = payload.replace('"version":', '"version": 1, "version":')
    else:
        payload = payload.replace('"label":', '"label": "Conflicting label", "label":')
    status, stdout, stderr = await _run_catalog_cli(payload, tmp_path)
    assert status == 2 and not stdout
    assert b"duplicate" in stderr.lower()
    async with sessions() as session:
        assert (
            await session.scalar(
                select(HolidayCalendarVersionModel.id).where(
                    HolidayCalendarVersionModel.calendar_key == "VN",
                    HolidayCalendarVersionModel.version == version,
                )
            )
            is None
        )
