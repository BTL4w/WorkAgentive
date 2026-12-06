"""Change a tenant's lifecycle status using an operator database role."""

import argparse
import asyncio
import json
from uuid import UUID, uuid4

from sqlalchemy.exc import SQLAlchemyError

from app.core.config import get_settings
from app.core.database import create_database_engine, create_session_factory
from app.modules.organization.adapters.configuration_repository import set_organization_status
from app.modules.organization.application.configuration_service import ConfigurationNotFound
from app.modules.organization.domain.configuration import OrganizationStatus


async def run_change(organization_id: UUID, status: OrganizationStatus) -> int:
    engine = create_database_engine(get_settings().model_copy(update={"debug": False}))
    try:
        sessions = create_session_factory(engine)
        async with sessions.begin() as session:
            return await set_organization_status(
                session,
                organization_id=organization_id,
                status=status,
                request_id=uuid4().hex,
            )
    finally:
        await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--organization-id", required=True, type=UUID)
    parser.add_argument("--status", required=True, choices=("ACTIVE", "INACTIVE"))
    args = parser.parse_args()
    organization_id: UUID = args.organization_id
    status: OrganizationStatus = args.status
    try:
        revision = asyncio.run(run_change(organization_id, status))
    except ConfigurationNotFound:
        parser.exit(1, "Organization configuration was not found.\n")
    except SQLAlchemyError:
        parser.exit(1, "Status change failed. Check database connectivity and operator access.\n")
    print(
        json.dumps(
            {"organization_id": str(organization_id), "status": status, "revision": revision}
        )
    )


if __name__ == "__main__":
    main()
