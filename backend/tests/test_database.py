"""Unit tests for the PostgreSQL persistence foundation."""

from pathlib import Path

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.database import (
    NAMING_CONVENTION,
    Base,
    create_database_engine,
    create_session_factory,
)


def test_settings_require_selected_async_postgresql_driver() -> None:
    with pytest.raises(ValidationError, match="postgresql\\+psycopg"):
        Settings(database_url="sqlite+aiosqlite:///:memory:")


@pytest.mark.asyncio
async def test_engine_and_session_factory_do_not_connect_eagerly() -> None:
    settings = Settings(
        environment="test",
        database_url="postgresql+psycopg://user:password@localhost:5432/test_database",
    )
    engine = create_database_engine(settings)

    try:
        assert engine.dialect.name == "postgresql"
        assert engine.dialect.driver == "psycopg"

        session_factory = create_session_factory(engine)
        async with session_factory() as session:
            assert isinstance(session, AsyncSession)
            assert session.sync_session.autoflush is False
            assert session.sync_session.expire_on_commit is False
    finally:
        await engine.dispose()


def test_metadata_has_stable_constraint_naming_convention() -> None:
    assert Base.metadata.naming_convention == NAMING_CONVENTION
    assert NAMING_CONVENTION["pk"] == "pk_%(table_name)s"
    assert NAMING_CONVENTION["fk"].startswith("fk_%(table_name)s")


def test_alembic_environment_has_one_task_parts_head() -> None:
    backend_root = Path(__file__).resolve().parents[1]
    config = Config(backend_root / "alembic.ini")
    scripts = ScriptDirectory.from_config(config)

    assert scripts.get_heads() == ["0070_mcp_grants"]
    grants = scripts.get_revision("0070_mcp_grants")
    assert grants is not None and grants.down_revision == "0069_workload_reviews"
    reviews = scripts.get_revision("0069_workload_reviews")
    assert reviews is not None and reviews.down_revision == "0068_task_parts"
    parts = scripts.get_revision("0068_task_parts")
    assert parts is not None and parts.down_revision == "0067_reassignment_receipts"
    risk = scripts.get_revision("0065_risk_pair_recovery")
    assert risk is not None and risk.down_revision == "0064_work_goal_recovery"
    goal = scripts.get_revision("0064_work_goal_recovery")
    assert goal is not None and goal.down_revision == "0063_work_adaptive_recovery"
    recovery = scripts.get_revision("0063_work_adaptive_recovery")
    assert recovery is not None and recovery.down_revision == "0062_skill_decisions"
    decisions = scripts.get_revision("0062_skill_decisions")
    assert decisions is not None and decisions.down_revision == "0061_specialist_skill_policy"
    policy = scripts.get_revision("0061_specialist_skill_policy")
    assert policy is not None and policy.down_revision == "0060_retrieve_live_deadline"
    deadline = scripts.get_revision("0060_retrieve_live_deadline")
    assert deadline is not None and deadline.down_revision == "0059_retrieve_interval_recovery"
    profile = scripts.get_revision("0057c_organization_profile")
    assert profile is not None and profile.down_revision == "0057b_organization_rename"
    rename = scripts.get_revision("0057b_organization_rename")
    assert rename is not None and rename.down_revision == "0057_active_org_authority"
    authority = scripts.get_revision("0057_active_org_authority")
    assert authority is not None and authority.down_revision == "0056_organization_configuration"
    configuration = scripts.get_revision("0056_organization_configuration")
    assert (
        configuration is not None and configuration.down_revision == "0055_adaptive_planning_review"
    )
    review = scripts.get_revision("0055_adaptive_planning_review")
    assert review is not None and review.down_revision == "20261201_orch_token_usage"
    usage = scripts.get_revision("20261201_orch_token_usage")
    assert usage is not None and usage.down_revision == "20261124_orch_interval"
    interval = scripts.get_revision("20261124_orch_interval")
    assert interval is not None and interval.down_revision == "20261116_orch_waits"
    waits = scripts.get_revision("20261116_orch_waits")
    assert waits is not None and waits.down_revision == "20261122_orch_child_jobs"
    child_jobs = scripts.get_revision("20261122_orch_child_jobs")
    assert child_jobs is not None and child_jobs.down_revision == "20261116_orch_retention"
    revision = scripts.get_revision("20261116_orch_retention")
    assert revision is not None and revision.down_revision == "20261116_orch_usage"
    assert scripts.get_bases() == ["0001"]
