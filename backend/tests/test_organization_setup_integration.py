"""Exercise the organization setup API and live tenant authority on PostgreSQL."""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncGenerator
from contextlib import AsyncExitStack
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pwdlib import PasswordHash
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.config import Settings
from app.core.database import create_database_engine, create_session_factory
from app.main import create_app
from app.modules.identity.adapters.active_scope import active_actor_scope
from app.modules.identity.adapters.auth_repository import SqlAlchemyAuthTransactionFactory
from app.modules.identity.application.current_actor_service import CurrentActorService
from app.modules.organization.adapters.configuration_repository import set_organization_status
from app.modules.progress.adapters.daily_update_repository import SqlAlchemyDailyUpdateRepository
from app.modules.progress.domain.daily_updates import DailyUpdateError

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        os.getenv("RUN_POSTGRES_INTEGRATION") != "1", reason="requires dedicated PostgreSQL"
    ),
]
_CURRENT = "/api/v1/organization/current"
_SETUP = f"{_CURRENT}/setup"
_PASSWORD = "OrgSetupIntegration123!"


@dataclass(frozen=True)
class Account:
    user: UUID
    membership: UUID

    @property
    def email(self) -> str:
        return f"{self.user.hex}@example.test"


@dataclass(frozen=True)
class SetupFixture:
    engine: AsyncEngine
    app: FastAPI
    org: UUID
    accounts: dict[str, Account]
    clients: dict[str, AsyncClient]


@pytest_asyncio.fixture
async def setup_org() -> AsyncGenerator[SetupFixture]:
    org = uuid4()
    slug = f"setup-{org.hex}"
    settings = Settings(
        environment="test", local_auth_organization_slug=slug, ai_provider="disabled"
    )
    engine = create_database_engine(settings)
    accounts = {
        role: Account(uuid4(), uuid4()) for role in ("admin", "other", "manager", "employee")
    }
    password_hash = PasswordHash.recommended().hash(_PASSWORD)
    app = create_app(settings)
    try:
        async with engine.begin() as conn:
            await conn.execute(
                text("INSERT INTO organizations (id, slug, name) VALUES (:org, :slug, 'Innotech')"),
                {"org": org, "slug": slug},
            )
            for role, account in accounts.items():
                await conn.execute(
                    text("""
                        INSERT INTO users
                            (id, email_normalized, email_display, display_name, password_hash)
                        VALUES (:id, :email, :email, :name, :password_hash)
                    """),
                    {
                        "id": account.user,
                        "email": account.email,
                        "name": role,
                        "password_hash": password_hash,
                    },
                )
                await conn.execute(
                    text("""
                        INSERT INTO memberships (id, organization_id, user_id, role)
                        VALUES (:id, :org, :user, CAST(:role AS membership_role))
                    """),
                    {
                        "id": account.membership,
                        "org": org,
                        "user": account.user,
                        "role": "ADMIN" if role == "other" else role.upper(),
                    },
                )
        async with app.router.lifespan_context(app), AsyncExitStack() as stack:
            clients: dict[str, AsyncClient] = {}
            for role, account in accounts.items():
                client = await stack.enter_async_context(
                    AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver")
                )
                response = await client.post(
                    "/api/v1/auth/login", json={"email": account.email, "password": _PASSWORD}
                )
                assert response.status_code == 200, response.text
                clients[role] = client
            yield SetupFixture(engine, app, org, accounts, clients)
    finally:
        async with engine.begin() as conn:
            for table in ("audit_events", "auth_sessions", "memberships"):
                await conn.execute(
                    text(f"DELETE FROM {table} WHERE organization_id = :org"), {"org": org}
                )
            for account in accounts.values():
                await conn.execute(text("DELETE FROM users WHERE id = :id"), {"id": account.user})
            await conn.execute(text("DELETE FROM organizations WHERE id = :org"), {"org": org})
        await engine.dispose()


def _setup_payload(revision: int = 1, *, workspace: str = "Delivery") -> dict[str, Any]:
    return {
        "expected_revision": revision,
        "profile": {
            "industry": "Công nghệ thông tin",
            "description": "Private description for profile",
            "size_range": "51_200",
            "website": "https://example.test",
            "logo_url": None,
        },
        "workspace_name": workspace,
        "localization": {
            "timezone": "Asia/Ho_Chi_Minh",
            "default_locale": "vi-VN",
            "default_language": "vi",
            "date_format": "DD/MM/YYYY",
            "time_format": "24h",
            "currency": "VND",
            "week_starts_on": 1,
        },
        "calendar": {
            "working_days": [5, 1, 2, 3, 4],
            "working_hours_start": "08:00",
            "working_hours_end": "17:00",
            "break_start": "12:00",
            "break_end": "13:00",
            "holiday_calendar_version_id": None,
        },
        "calendar_exceptions": [
            {"local_date": "2026-12-09", "kind": "NON_WORKING", "label": "Company break"},
            {
                "local_date": "2026-12-12",
                "kind": "WORKING",
                "working_hours_start": "08:00",
                "working_hours_end": "12:00",
            },
        ],
    }


@pytest.mark.asyncio
async def test_pending_setup_is_readable_by_members_and_writable_only_by_admin(
    setup_org: SetupFixture,
) -> None:
    clients = setup_org.clients
    for role in ("admin", "manager", "employee"):
        pending = await clients[role].get(_CURRENT)
        assert pending.status_code == 200, pending.text
        assert pending.json()["timezone"] is None
        assert pending.json()["setup_status"] == "PENDING"
    pending_form = await clients["admin"].get(_SETUP)
    assert pending_form.status_code == 200
    assert pending_form.json()["localization"] is None
    assert pending_form.json()["calendar"] is None

    for role in ("manager", "employee"):
        assert (await clients[role].get(_SETUP)).status_code == 403
        assert (await clients[role].put(_SETUP, json=_setup_payload())).status_code == 403
    for field in ("organization_id", "workspace_id", "membership_id", "role", "status"):
        bad_payload = {**_setup_payload(), field: "forged"}
        invalid = await clients["admin"].put(_SETUP, json=bad_payload)
        assert invalid.status_code == 422
        assert invalid.json()["error"]["field_errors"][0]["field"] == field

    response = await clients["admin"].put(_SETUP, json=_setup_payload())
    assert response.status_code == 200, response.text
    form = response.json()
    assert form["revision"] == 2
    assert form["calendar"]["working_days"] == [1, 2, 3, 4, 5]
    assert form["calendar"]["working_hours_start"] == "08:00"
    assert form["calendar"]["standard_daily_minutes"] == 480
    assert form["organization"]["website"] == "https://example.test/"
    assert len(form["calendar_exceptions"]) == 2
    for role in ("admin", "manager", "employee"):
        current = await clients[role].get(_CURRENT)
        assert current.status_code == 200
        assert current.json()["timezone"] == "Asia/Ho_Chi_Minh"
        assert current.json()["workspace"]["name"] == "Delivery"
        assert current.json()["setup_status"] == "COMPLETED"
        assert current.json()["revision"] == 2
        assert "description" not in current.json()["organization"]


@pytest.mark.asyncio
async def test_concurrent_setup_and_identical_retry(setup_org: SetupFixture) -> None:
    left = _setup_payload(workspace="Engineering")
    right = _setup_payload(workspace="Delivery")
    results = await asyncio.gather(
        setup_org.clients["admin"].put(_SETUP, json=left),
        setup_org.clients["other"].put(_SETUP, json=right),
    )
    assert sorted(response.status_code for response in results) == [200, 409]
    winning_index = 0 if results[0].status_code == 200 else 1
    winner = results[winning_index].json()
    loser = results[1 - winning_index].json()["error"]
    assert loser["code"] == "ORGANIZATION_REVISION_CONFLICT"
    assert loser["details"] == {"current_revision": 2}
    payload = (left, right)[winning_index]
    payload["workspace_name"] = f" {payload['workspace_name']} "
    payload["calendar_exceptions"].reverse()
    replay = await setup_org.clients["other"].put(_SETUP, json=payload)
    assert replay.status_code == 200, replay.text
    assert replay.json() == winner
    async with setup_org.engine.connect() as conn:
        audit = (
            await conn.execute(
                text("""
                    SELECT before_data, after_data
                    FROM audit_events
                    WHERE organization_id = :org AND action = 'organization.setup.save'
                """),
                {"org": setup_org.org},
            )
        ).one()
        assert audit.before_data == {"revision": 1}
        assert audit.after_data["revision"] == 2
        assert "profile" in audit.after_data["changed_groups"]
        assert "Private description" not in str(audit.after_data)


@pytest.mark.asyncio
async def test_calendar_changes_replace_exceptions_without_changing_workspace(
    setup_org: SetupFixture,
) -> None:
    client = setup_org.clients["admin"]
    saved = await client.put(_SETUP, json=_setup_payload())
    assert saved.status_code == 200, saved.text
    updated = _setup_payload(revision=2)
    updated["calendar"].update(working_hours_end="16:30", break_end="13:30")
    updated["calendar_exceptions"] = [
        {"local_date": "2026-12-12", "kind": "NON_WORKING", "label": "Changed"},
        {"local_date": "2026-12-13", "kind": "NON_WORKING"},
    ]
    response = await client.put(_SETUP, json=updated)
    assert response.status_code == 200, response.text
    form = response.json()
    assert form["revision"] == 3
    assert form["workspace"] == saved.json()["workspace"]
    assert form["calendar"]["standard_daily_minutes"] == 420
    assert [item["local_date"] for item in form["calendar_exceptions"]] == [
        "2026-12-12",
        "2026-12-13",
    ]
    assert form["calendar_exceptions"][0]["label"] == "Changed"
    assert form["calendar_exceptions"][0]["working_hours_start"] is None


@pytest.mark.asyncio
async def test_setup_rejects_invalid_values_before_writing(setup_org: SetupFixture) -> None:
    client = setup_org.clients["admin"]
    for group, field, value in (
        ("profile", "industry", "  "),
        ("profile", "website", "http://example.test"),
        ("localization", "timezone", "Invalid/Zone"),
        ("localization", "currency", "ZZZ"),
        ("calendar", "working_days", [1, 1, 3]),
        ("calendar", "working_hours_end", "17:00:30"),
    ):
        command = _setup_payload()
        command[group][field] = value
        response = await client.put(_SETUP, json=command)
        assert response.status_code == 422, response.text
        assert response.json()["error"]["field_errors"][0]["field"] == f"{group}.{field}"
    current = (await client.get(_CURRENT)).json()
    assert current["revision"] == 1
    assert current["setup_status"] == "PENDING"


@pytest.mark.asyncio
async def test_demoted_admin_waiting_on_membership_lock_cannot_write(
    setup_org: SetupFixture,
) -> None:
    member = setup_org.accounts["admin"].membership
    async with setup_org.engine.connect() as blocker, setup_org.engine.connect() as observer:
        # A new statistics snapshot per probe lets us see the actual lock waiter.
        await observer.execution_options(isolation_level="AUTOCOMMIT")
        async with blocker.begin():
            pid = await blocker.scalar(text("SELECT pg_backend_pid()"))
            await blocker.execute(
                text("UPDATE memberships SET role = 'MANAGER' WHERE id = :member"),
                {"member": member},
            )
            write = asyncio.create_task(
                setup_org.clients["admin"].put(_SETUP, json=_setup_payload())
            )
            try:
                async with asyncio.timeout(5):
                    while not await observer.scalar(
                        text("""
                            SELECT EXISTS (
                                SELECT FROM pg_stat_activity
                                WHERE :pid = ANY(pg_blocking_pids(pid))
                                AND query LIKE '%lock_active_membership%'
                            )
                        """),
                        {"pid": pid},
                    ):
                        assert not write.done(), (await write).text if write.done() else ""
                        await asyncio.sleep(0.02)
            except BaseException:
                write.cancel()
                await asyncio.gather(write, return_exceptions=True)
                raise
        response = await write
    assert response.status_code == 403, response.text
    assert (await setup_org.clients["admin"].get(_CURRENT)).json()["revision"] == 1


@pytest.mark.asyncio
async def test_invalid_catalog_and_unchanged_expired_catalog(
    setup_org: SetupFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    active, expired = uuid4(), uuid4()
    now = datetime(2026, 12, 6, tzinfo=UTC)
    service = setup_org.app.state.organization_configuration_service
    monkeypatch.setattr(service, "_clock", lambda: now)
    try:
        async with setup_org.engine.begin() as conn:
            for calendar_id, end in ((active, "2026-12-31"), (expired, "2026-12-05")):
                await conn.execute(
                    text("""
                        INSERT INTO holiday_calendar_versions
                            (id, calendar_key, version, name, coverage_start,
                             coverage_end, source_reference)
                        VALUES (:id, :key, 1, 'Test calendar', DATE '2026-12-01',
                                CAST(:end AS date), 'Test source')
                    """),
                    {"id": calendar_id, "key": f"T{calendar_id.hex[:24]}", "end": end},
                )
        client = setup_org.clients["admin"]
        body = _setup_payload()
        for calendar_id in (uuid4(), expired):
            body["calendar"]["holiday_calendar_version_id"] = str(calendar_id)
            rejected = await client.put(_SETUP, json=body)
            assert rejected.status_code == 422, rejected.text
            assert rejected.json()["error"]["field_errors"][0]["field"] == (
                "calendar.holiday_calendar_version_id"
            )
        body["calendar"]["holiday_calendar_version_id"] = str(active)
        saved = await client.put(_SETUP, json=body)
        assert saved.status_code == 200, saved.text
        assert any(entry["id"] == str(active) for entry in saved.json()["holiday_catalog"])

        monkeypatch.setattr(service, "_clock", lambda: now + timedelta(days=40))
        body.update(expected_revision=2, workspace_name="Updated after coverage")
        updated = await client.put(_SETUP, json=body)
        assert updated.status_code == 200, updated.text
        assert updated.json()["revision"] == 3
        assert updated.json()["calendar"]["holiday_calendar_version_id"] == str(active)
        assert updated.json()["setup_completed_at"] == saved.json()["setup_completed_at"]
    finally:
        async with setup_org.engine.begin() as conn:
            await conn.execute(
                text("DELETE FROM organization_working_calendars WHERE organization_id = :org"),
                {"org": setup_org.org},
            )
            await conn.execute(
                text("DELETE FROM holiday_calendar_versions WHERE id IN (:active, :expired)"),
                {"active": active, "expired": expired},
            )


@pytest.mark.asyncio
async def test_inactive_org_denies_login_live_session_and_worker_actor(
    setup_org: SetupFixture,
) -> None:
    sessions = create_session_factory(setup_org.engine)
    actors = CurrentActorService(SqlAlchemyAuthTransactionFactory(sessions))
    account = setup_org.accounts["admin"]
    actor = await actors.resolve(organization_id=setup_org.org, membership_id=account.membership)
    assert actor is not None
    async with sessions.begin() as session:
        assert (
            await set_organization_status(
                session,
                organization_id=setup_org.org,
                status="INACTIVE",
                request_id="test-organization-inactive",
            )
            == 2
        )
        assert (
            await set_organization_status(
                session,
                organization_id=setup_org.org,
                status="INACTIVE",
                request_id="test-organization-inactive-retry",
            )
            == 2
        )

    client = setup_org.clients["admin"]
    cookie_name = Settings(environment="test").session_cookie_name
    prior_cookie = client.cookies.get(cookie_name)
    assert prior_cookie is not None
    assert (await client.get("/api/v1/me")).status_code == 401
    assert (await client.get(_CURRENT)).status_code == 401
    assert (
        await client.post(
            "/api/v1/auth/login", json={"email": account.email, "password": _PASSWORD}
        )
    ).status_code == 401
    assert (
        await actors.resolve(organization_id=setup_org.org, membership_id=account.membership)
        is None
    )
    async with setup_org.engine.begin() as conn:
        await conn.execute(text("SET LOCAL ROLE app_runtime"))
        await conn.execute(
            text("SELECT set_config('app.organization_id', :org, true)"),
            {"org": str(setup_org.org)},
        )
        assert await conn.scalar(select(active_actor_scope(actor))) is False

    async with sessions.begin() as session:
        await session.execute(text("SET LOCAL ROLE app_runtime"))
        await session.execute(
            text("SELECT set_config('app.organization_id', :org, true)"),
            {"org": str(setup_org.org)},
        )
        active = await session.scalar(
            text("SELECT public.lock_active_membership(:org, :member)"),
            {"org": setup_org.org, "member": account.membership},
        )
        assert active is False
        with pytest.raises(DailyUpdateError, match="FORBIDDEN"):
            await SqlAlchemyDailyUpdateRepository(session, actor).authenticate(lock=False)

    assert (await client.post("/api/v1/auth/logout")).status_code == 204
    async with sessions.begin() as session:
        assert (
            await set_organization_status(
                session,
                organization_id=setup_org.org,
                status="ACTIVE",
                request_id="test-organization-reactivated",
            )
            == 3
        )
    assert (
        await client.get("/api/v1/me", headers={"Cookie": f"{cookie_name}={prior_cookie}"})
    ).status_code == 401
    assert (await setup_org.clients["employee"].get(_CURRENT)).json()["revision"] == 3
