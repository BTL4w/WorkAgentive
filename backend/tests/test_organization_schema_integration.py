"""Exercise organization provisioning, migration, constraints and PostgreSQL roles."""

from __future__ import annotations

import asyncio
import os
import sys
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from psycopg import Error as PsycopgError
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine

from app.core.config import Settings
from app.core.database import create_database_engine

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        os.getenv("RUN_POSTGRES_INTEGRATION") != "1",
        reason="set RUN_POSTGRES_INTEGRATION=1 with local PostgreSQL running",
    ),
]

_PARENT = "0055_adaptive_planning_review"
_REVISION = "0056_organization_configuration"
_BACKEND_ROOT = Path(__file__).resolve().parents[1]
_TENANT_TABLES = (
    "organization_profiles",
    "organization_settings",
    "workspaces",
    "organization_working_calendars",
    "organization_calendar_exceptions",
)
_CATALOG_TABLES = ("holiday_calendar_versions", "holiday_calendar_dates")
_COMPLETE_SETUP = """
    UPDATE organization_settings SET
        timezone = 'Asia/Ho_Chi_Minh', default_locale = 'vi-VN', default_language = 'vi',
        date_format = 'DD/MM/YYYY', time_format = '24h', currency = 'VND', week_starts_on = 1,
        setup_completed_at = now(), setup_completed_by_membership_id = :membership_id
    WHERE organization_id = :org
"""


@pytest_asyncio.fixture
async def connection() -> AsyncGenerator[AsyncConnection]:
    engine = create_database_engine(Settings(environment="test"))
    try:
        async with engine.connect() as conn, conn.begin() as transaction:
            yield conn
            await transaction.rollback()
    finally:
        await engine.dispose()


@asynccontextmanager
async def _rejects(conn: AsyncConnection, sqlstate: str) -> AsyncGenerator[None]:
    with pytest.raises(DBAPIError) as error:
        async with conn.begin_nested():
            yield
    assert isinstance(error.value.orig, PsycopgError)
    assert error.value.orig.sqlstate == sqlstate


async def _create_org(conn: AsyncConnection, name: str) -> UUID:
    org_id = uuid4()
    await conn.execute(
        text("INSERT INTO organizations (id, slug, name) VALUES (:id, :slug, :name)"),
        {"id": org_id, "slug": f"org-test-{org_id.hex}", "name": name},
    )
    return org_id


async def _create_admin(conn: AsyncConnection, org: UUID) -> UUID:
    member, user = uuid4(), uuid4()
    await conn.execute(
        text(
            "INSERT INTO users (id, email_normalized, email_display, display_name, password_hash) "
            "VALUES (:user, :email, :email, 'Admin', 'test-hash')"
        ),
        {"user": user, "email": f"{user.hex}@example.test"},
    )
    await conn.execute(
        text(
            "INSERT INTO memberships (id, organization_id, user_id, role) "
            "VALUES (:member, :org, :user, 'ADMIN')"
        ),
        {"member": member, "org": org, "user": user},
    )
    return member


async def _set_scope(conn: AsyncConnection, org: UUID) -> None:
    await conn.execute(
        text("SELECT set_config('app.organization_id', :org, true)"), {"org": str(org)}
    )


async def _assert_pending(conn: AsyncConnection, org: UUID, name: str) -> UUID:
    snapshot = (
        await conn.execute(
            text("""
                SELECT w.id, w.name, p.status, p.industry, s.revision, s.timezone,
                       s.setup_completed_at, s.setup_completed_by_membership_id
                FROM workspaces w
                JOIN organization_profiles p USING (organization_id)
                JOIN organization_settings s USING (organization_id)
                WHERE w.organization_id = :org
            """),
            {"org": org},
        )
    ).one()
    assert snapshot.name == name
    assert snapshot.status == "ACTIVE"
    assert snapshot.revision == 1
    assert snapshot.industry is None
    assert snapshot.timezone is None
    assert snapshot.setup_completed_at is None
    assert snapshot.setup_completed_by_membership_id is None
    assert (
        await conn.scalar(
            text(
                "SELECT count(*) FROM organization_working_calendars WHERE organization_id = :org"
            ),
            {"org": org},
        )
        == 0
    )
    return snapshot.id


async def _run_alembic(database_url: str, operation: str, revision: str) -> None:
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "alembic",
        operation,
        revision,
        cwd=_BACKEND_ROOT,
        env={**os.environ, "APP_DATABASE_URL": database_url},
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    output, _ = await process.communicate()
    assert process.returncode == 0, output.decode()


@pytest.mark.asyncio
async def test_upgrade_backfills_existing_organization() -> None:
    database_url = make_url(Settings(environment="test").database_url)
    temporary_database = f"test_organization_migration_{uuid4().hex}"
    temporary_url = database_url.set(database=temporary_database)
    temporary_dsn = temporary_url.render_as_string(hide_password=False)
    admin = create_async_engine(database_url, isolation_level="AUTOCOMMIT")
    isolated = create_async_engine(temporary_url)
    try:
        async with admin.connect() as conn:
            await conn.exec_driver_sql(f'CREATE DATABASE "{temporary_database}"')
        try:
            await _run_alembic(temporary_dsn, "upgrade", _PARENT)
            async with isolated.begin() as conn:
                existing = await _create_org(conn, "Existing tenant")
            await _run_alembic(temporary_dsn, "upgrade", _REVISION)
            async with isolated.begin() as conn:
                workspace = await _assert_pending(conn, existing, "Existing tenant")
            await _run_alembic(temporary_dsn, "upgrade", _REVISION)
            async with isolated.begin() as conn:
                assert await _assert_pending(conn, existing, "Existing tenant") == workspace

            await _run_alembic(temporary_dsn, "downgrade", _PARENT)
            async with isolated.begin() as conn:
                assert await conn.scalar(text("SELECT to_regclass('public.workspaces')")) is None
                post_downgrade = await _create_org(conn, "Tenant after downgrade")
            await _run_alembic(temporary_dsn, "upgrade", _REVISION)
            async with isolated.begin() as conn:
                await _assert_pending(conn, existing, "Existing tenant")
                await _assert_pending(conn, post_downgrade, "Tenant after downgrade")
        finally:
            await isolated.dispose()
            async with admin.connect() as conn:
                await conn.exec_driver_sql(f'DROP DATABASE "{temporary_database}"')
    finally:
        await admin.dispose()


@pytest.mark.asyncio
async def test_profile_upgrade_backfills_legacy_label_and_retains_it_on_downgrade() -> None:
    database_url = make_url(Settings(environment="test").database_url)
    temporary_database = f"test_organization_profile_{uuid4().hex}"
    temporary_url = database_url.set(database=temporary_database)
    dsn = temporary_url.render_as_string(hide_password=False)
    admin = create_async_engine(database_url, isolation_level="AUTOCOMMIT")
    isolated = create_async_engine(temporary_url)
    previous = "0057b_organization_rename"
    try:
        async with admin.connect() as conn:
            await conn.exec_driver_sql(f'CREATE DATABASE "{temporary_database}"')
        try:
            await _run_alembic(dsn, "upgrade", previous)
            async with isolated.begin() as conn:
                existing = await _create_org(conn, "Existing tenant")
                blank = await _create_org(conn, "Blank tenant")
                await conn.execute(
                    text(
                        "UPDATE organization_profiles SET industry = :label "
                        "WHERE organization_id = :org"
                    ),
                    {"label": "Công nghệ thông tin", "org": existing},
                )
            await _run_alembic(dsn, "upgrade", "0057c_organization_profile")
            async with isolated.begin() as conn:
                created = await _create_org(conn, "New tenant")
                rows = (
                    await conn.execute(
                        text("""
                            SELECT organization_id, organization_type, industry, industries,
                                   business_activities
                            FROM organization_profiles
                        """)
                    )
                ).all()
                values = {row.organization_id: tuple(row[1:]) for row in rows}
                assert values == {
                    existing: (None, "Công nghệ thông tin", ["Công nghệ thông tin"], []),
                    blank: (None, None, [], []),
                    created: (None, None, [], []),
                }
                await conn.execute(text("SET LOCAL ROLE app_runtime"))
                await _set_scope(conn, existing)
                await conn.execute(
                    text("""
                        UPDATE organization_profiles
                        SET industry = 'Công nghệ thông tin',
                            industries = ARRAY['Công nghệ thông tin', 'Giáo dục', 'Nghiên cứu']
                        WHERE organization_id = :org
                    """),
                    {"org": existing},
                )
                # An older API process still writes just the scalar column.
                await conn.execute(
                    text(
                        "UPDATE organization_profiles SET industry = 'Giáo dục' "
                        "WHERE organization_id = :org"
                    ),
                    {"org": existing},
                )
                industries = await conn.scalar(
                    text(
                        "SELECT industries FROM organization_profiles WHERE organization_id = :org"
                    ),
                    {"org": existing},
                )
                assert industries == ["Giáo dục", "Nghiên cứu"]
            await _run_alembic(dsn, "downgrade", previous)
            async with isolated.connect() as conn:
                assert (
                    await conn.scalar(
                        text(
                            "SELECT industry FROM organization_profiles "
                            "WHERE organization_id = :org"
                        ),
                        {"org": existing},
                    )
                    == "Giáo dục"
                )
        finally:
            await isolated.dispose()
            async with admin.connect() as conn:
                await conn.exec_driver_sql(f'DROP DATABASE "{temporary_database}"')
    finally:
        await admin.dispose()


@pytest.mark.asyncio
async def test_insert_bootstraps_workspace_and_preserves_tenant_scope(
    connection: AsyncConnection,
) -> None:
    org_a = await _create_org(connection, "Tenant A")
    assert (
        await connection.scalar(
            text("SELECT NULLIF(current_setting('app.organization_id', true), '')")
        )
        is None
    )
    await _set_scope(connection, org_a)
    name = "Ă" * 150
    await connection.execute(text("SET LOCAL ROLE migration_owner"))
    org_b = await _create_org(connection, name)
    await connection.execute(text("RESET ROLE"))
    workspace = await _assert_pending(connection, org_b, name[:120])
    assert await connection.scalar(
        text("SELECT current_setting('app.organization_id', true)")
    ) == str(org_a)

    await connection.execute(
        text("""
            INSERT INTO organizations (id, slug, name) VALUES (:id, :slug, 'Ignored')
            ON CONFLICT (slug) DO NOTHING
        """),
        {"id": uuid4(), "slug": f"org-test-{org_b.hex}"},
    )
    assert await _assert_pending(connection, org_b, name[:120]) == workspace
    async with _rejects(connection, "23505"):
        await connection.execute(
            text("INSERT INTO workspaces (organization_id, name) VALUES (:org, 'Duplicate')"),
            {"org": org_b},
        )


async def _create_calendar(conn: AsyncConnection, org: UUID) -> None:
    await conn.execute(
        text("""
            INSERT INTO organization_working_calendars
                (organization_id, working_days, working_hours_start, working_hours_end)
            VALUES (:org, ARRAY[1, 2, 3, 4, 5]::smallint[], '08:00', '17:00')
        """),
        {"org": org},
    )
    await conn.execute(
        text("""
            INSERT INTO organization_calendar_exceptions (organization_id, local_date, kind)
            VALUES (:org, DATE '2026-12-09', 'NON_WORKING')
        """),
        {"org": org},
    )


@pytest.mark.asyncio
async def test_forced_rls_and_cross_tenant_fk(connection: AsyncConnection) -> None:
    org_a = await _create_org(connection, "Tenant A")
    org_b = await _create_org(connection, "Tenant B")
    admin_a = await _create_admin(connection, org_a)
    admin_b = await _create_admin(connection, org_b)
    await _create_calendar(connection, org_a)
    await _create_calendar(connection, org_b)

    for role in ("migration_owner", "app_runtime"):
        await connection.exec_driver_sql(f"SET LOCAL ROLE {role}")
        await connection.execute(text("SELECT set_config('app.organization_id', '', true)"))
        for table in _TENANT_TABLES:
            assert await connection.scalar(text(f"SELECT count(*) FROM {table}")) == 0
        for org in (org_a, org_b):
            await _set_scope(connection, org)
            for table in _TENANT_TABLES:
                rows = await connection.scalars(text(f"SELECT organization_id FROM {table}"))
                assert list(rows) == [org]

    await _set_scope(connection, org_a)
    changed = await connection.execute(
        text(
            "UPDATE workspaces SET name = 'Other tenant' WHERE organization_id = :org RETURNING id"
        ),
        {"org": org_b},
    )
    assert changed.first() is None
    async with _rejects(connection, "42501"):
        await connection.execute(
            text("""
                INSERT INTO organization_calendar_exceptions (organization_id, local_date, kind)
                VALUES (:org, DATE '2026-12-10', 'NON_WORKING')
            """),
            {"org": org_b},
        )
    async with _rejects(connection, "23503"):
        await connection.execute(text(_COMPLETE_SETUP), {"org": org_a, "membership_id": admin_b})
        await connection.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    await connection.execute(text(_COMPLETE_SETUP), {"org": org_a, "membership_id": admin_a})
    assert (
        await connection.scalar(
            text("SELECT setup_completed_by_membership_id FROM organization_settings")
        )
        == admin_a
    )

    for table in _CATALOG_TABLES:
        await connection.execute(text(f"SELECT 1 FROM {table} LIMIT 1"))
        for operation in ("INSERT", "UPDATE", "DELETE"):
            assert not await connection.scalar(
                text("SELECT has_table_privilege(current_user, :table, :permission)"),
                {"table": table, "permission": operation},
            )
    async with _rejects(connection, "42501"):
        await connection.execute(text("UPDATE organization_profiles SET status = 'INACTIVE'"))
    async with _rejects(connection, "42501"):
        await _create_org(connection, "Runtime cannot provision tenants")


@pytest.mark.asyncio
async def test_settings_and_calendar_constraints(connection: AsyncConnection) -> None:
    org = await _create_org(connection, "Tenant")
    await _create_calendar(connection, org)
    for assignment in (
        "revision = 0",
        "timezone = 'UTC'",
        "setup_completed_at = now()",
    ):
        async with _rejects(connection, "23514"):
            await connection.execute(
                text(f"UPDATE organization_settings SET {assignment} WHERE organization_id = :org"),
                {"org": org},
            )
    for assignment in (
        "working_days = ARRAY[1, 1, 3]::smallint[]",
        "working_days = ARRAY[3, 1]::smallint[]",
        "working_days = ARRAY[]::smallint[]",
        "working_days = ARRAY[1, 8]::smallint[]",
        "working_days = ARRAY[1, NULL]::smallint[]",
        "working_hours_start = '18:00'",
        "working_hours_start = '08:00:01'",
        "working_hours_end = '24:00'",
        "break_start = '12:00'",
        "break_start = '08:00', break_end = '17:00'",
    ):
        async with _rejects(connection, "23514"):
            await connection.execute(
                text(f"""
                    UPDATE organization_working_calendars
                    SET {assignment} WHERE organization_id = :org
                """),
                {"org": org},
            )
    async with _rejects(connection, "23514"):
        await connection.execute(
            text("""
                UPDATE organization_calendar_exceptions SET working_hours_start = '08:00'
                WHERE organization_id = :org
            """),
            {"org": org},
        )
    async with _rejects(connection, "23514"):
        await connection.execute(
            text("""
                UPDATE organization_calendar_exceptions SET kind = 'WORKING'
                WHERE organization_id = :org
            """),
            {"org": org},
        )
    await connection.execute(
        text("""
            UPDATE organization_calendar_exceptions
            SET kind = 'WORKING', working_hours_start = '08:00', working_hours_end = '12:00'
            WHERE organization_id = :org
        """),
        {"org": org},
    )

    await connection.execute(text("DELETE FROM organizations WHERE id = :org"), {"org": org})
    for table in _TENANT_TABLES:
        assert (
            await connection.scalar(
                text(f"SELECT count(*) FROM {table} WHERE organization_id = :org"), {"org": org}
            )
            == 0
        )


@pytest.mark.asyncio
async def test_completed_organization_can_delete_membership_first_in_same_transaction(
    connection: AsyncConnection,
) -> None:
    org = await _create_org(connection, "Tenant")
    member = await _create_admin(connection, org)
    await connection.execute(text(_COMPLETE_SETUP), {"org": org, "membership_id": member})
    await connection.execute(text("DELETE FROM memberships WHERE id = :id"), {"id": member})
    async with _rejects(connection, "23503"):
        await connection.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))

    await connection.execute(text("DELETE FROM organizations WHERE id = :org"), {"org": org})
    await connection.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    assert (
        await connection.scalar(
            text("SELECT count(*) FROM organization_settings WHERE organization_id = :org"),
            {"org": org},
        )
        == 0
    )
