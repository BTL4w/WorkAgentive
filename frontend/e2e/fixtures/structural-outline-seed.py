"""Create an approved-outline fixture for a Playwright manager in a synthetic database."""

import asyncio
from uuid import uuid4

from sqlalchemy import text

from app.core.config import Settings
from app.core.database import create_database_engine
from app.modules.identity.domain.auth import AuthenticatedActor
from app.modules.organization.domain.roles import MembershipRole
from tests.test_live_plan_repair_integration import LiveProject, seed_structural_outline


async def main() -> None:
    settings = Settings()
    engine = create_database_engine(settings)
    try:
        if engine.url.host not in {"localhost", "127.0.0.1"} or engine.url.database not in {
            "work_management_progressive_e2e",
            "workagentive_t8_test",
        }:
            raise RuntimeError("Use a local synthetic Progressive Planning test database.")
        project_id, week, existing, unrelated = (uuid4() for _ in range(4))
        project_name = f"Structural Planning {project_id.hex[:8]}"
        async with engine.begin() as connection:
            row = (
                await connection.execute(
                    text(
                        "SELECT u.id, m.id AS membership_id, m.organization_id, o.name "
                        "FROM users u JOIN memberships m ON m.user_id=u.id "
                        "JOIN organizations o ON o.id=m.organization_id "
                        "WHERE u.email_normalized='manager@example.test' AND m.role='MANAGER'"
                    )
                )
            ).one()
            actor = AuthenticatedActor(
                user_id=row.id,
                email="manager@example.test",
                display_name="Manager",
                membership_id=row.membership_id,
                organization_id=row.organization_id,
                organization_name=row.name,
                role=MembershipRole.MANAGER,
            )
            params = {
                "project": project_id,
                "week": week,
                "existing": existing,
                "unrelated": unrelated,
                "organization": actor.organization_id,
                "actor": actor.membership_id,
                "name": project_name,
            }
            await connection.execute(
                text(
                    "INSERT INTO projects (id,organization_id,name,created_by_membership_id,"
                    "updated_by_membership_id) VALUES (:project,:organization,:name,:actor,:actor)"
                ),
                params,
            )
            await connection.execute(
                text(
                    "INSERT INTO project_weeks (id,organization_id,project_id,week_number,"
                    "start_date,end_date,objective,status,created_by_membership_id,"
                    "updated_by_membership_id) VALUES "
                    "(:week,:organization,:project,1,'2026-12-07','2026-12-13','Release',"
                    "'ACTIVE',:actor,:actor)"
                ),
                params,
            )
            await connection.execute(
                text(
                    "INSERT INTO tasks (id,organization_id,project_id,project_week_id,title,status,"
                    "estimated_effort_hours,created_by_membership_id,updated_by_membership_id)"
                    " VALUES "
                    "(:existing,:organization,:project,:week,'T2','TO_DO',4,:actor,:actor),"
                    "(:unrelated,:organization,:project,:week,'T9','TO_DO',4,:actor,:actor)"
                ),
                params,
            )
        await seed_structural_outline(
            LiveProject(engine, actor, project_id, week, existing, unrelated)
        )
        print(project_name)
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
