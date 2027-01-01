"""Real serializable TaskService writes from immutable, chat-bound simulation results."""

import asyncio
import json
import os
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.config import Settings
from app.core.database import create_session_factory
from app.main import create_app
from app.modules.identity.api.dependencies import get_authenticated_actor
from app.modules.people_capacity.adapters.simulation import SimulationRepository
from app.modules.people_capacity.application.simulation_service import SimulationService
from tests.test_orchestrator_tool_loop_worker_integration import seed_manager
from work_management_ai.runtime.contracts import ContextReference
from work_management_ai.tools.planning.simulation import SimulationInput, SimulationMove

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(os.getenv("RUN_POSTGRES_INTEGRATION") != "1", reason="requires PostgreSQL"),
]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "case", ["approve", "reject", "revise", "expired", "stale", "revoked", "race"]
)
async def test_chat_week_move_decision(case: str) -> None:
    app = create_app(Settings(environment="test", ai_provider="mock"))
    engine: AsyncEngine = app.state.database_engine
    org, member, project, src, dst, task, chat, turn, run, msg, agent = (uuid4() for _ in range(11))
    try:
        actor = await seed_manager(engine, org, member)
        foreign = await seed_manager(engine, uuid4(), uuid4())
        params = dict(
            org=org,
            m=member,
            p=project,
            a=src,
            b=dst,
            t=task,
            chat=chat,
            turn=turn,
            run=run,
            msg=msg,
            agent=agent,
        )
        async with engine.begin() as db:
            for sql in (
                """INSERT INTO projects(id,organization_id,name,
                created_by_membership_id,updated_by_membership_id)
                VALUES (:p,:org,'Launch',:m,:m)""",
                """INSERT INTO project_weeks(id,organization_id,project_id,
                week_number,start_date,end_date,
                objective,created_by_membership_id,updated_by_membership_id) VALUES
                (:a,:org,:p,1,'2027-01-04','2027-01-10','First',:m,:m),
                (:b,:org,:p,2,'2027-01-11','2027-01-17','Second',:m,:m)""",
                """INSERT INTO tasks(id,organization_id,project_id,project_week_id,title,
                assignee_membership_id,estimated_effort_hours,status,
                created_by_membership_id,updated_by_membership_id)
                VALUES (:t,:org,:p,:a,'Review',:m,6,'TO_DO',:m,:m)""",
                """INSERT INTO capacity_entries(id,organization_id,
                membership_id,kind,hours,effective_from,effective_to)
                VALUES (gen_random_uuid(),:org,:m,'DEFAULT',32,'2027-01-01','2027-12-31')""",
                """INSERT INTO assistant_conversations(id,organization_id,
                owner_membership_id,locale)
                VALUES (:chat,:org,:m,'en')""",
                """INSERT INTO assistant_messages(id,organization_id,
                conversation_id,sequence,role,content_blocks,
                created_by_membership_id) VALUES (:msg,:org,:chat,1,'USER',
                '[{"kind":"text","text":"Move Review"}]',:m)""",
                """INSERT INTO assistant_turns(id,organization_id,conversation_id,user_message_id,
                actor_membership_id,objective,locale,status) VALUES (:turn,
                :org,:chat,:msg,:m,'Move Review','en','COMPLETED')""",
                """INSERT INTO assistant_messages(id,organization_id,
                conversation_id,sequence,role,content_blocks,
                turn_id) VALUES (gen_random_uuid(),:org,:chat,2,'ASSISTANT',
                '[{"kind":"text","text":"Preview"}]',:turn)""",
                """INSERT INTO orchestration_runs(id,organization_id,turn_id,actor_membership_id,
                orchestrator_version,orchestrator_fingerprint,execution_plan,budget,usage,status)
                VALUES (:run,:org,:turn,:m,'1.0.0','test','{}','{}','{}','COMPLETED')""",
            ):
                await db.execute(text(sql), params)
        service = SimulationService(SimulationRepository(create_session_factory(engine)))
        ref = ContextReference(
            reference_id=uuid4(),
            organization_id=org,
            resource_id=project,
            resource_type="project",
            version=1,
            observed_at=datetime.now(UTC),
        )
        result = await service.compare(
            actor=actor,
            ref=ref,
            request=SimulationInput(
                project_ref=ref.reference_id,
                baseline_version=1,
                moves=(SimulationMove(task_title="Review", target_week=2),),
            ),
        )
        assert result and result.review
        async with engine.begin() as db:
            await db.execute(
                text("""INSERT INTO agent_runs(id,organization_id,
                orchestration_run_id,agent_id,agent_version,
                manifest_fingerprint,capability,typed_input,typed_output,budget,status,created_at)
                VALUES (:agent,:org,:run,'planning','2.8.0','test',
                'planning.explain','{}',cast(:body AS jsonb),
                '{}','COMPLETED',now()-:age*interval '1 minute')"""),
                {
                    **params,
                    "body": json.dumps(
                        {
                            "typed_output": {
                                "week_move_review": result.review.model_dump(mode="json")
                            }
                        }
                    ),
                    "age": 31 if case == "expired" else 0,
                },
            )
        app.dependency_overrides[get_authenticated_actor] = lambda: actor
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            url = f"/api/v1/ai/conversations/{chat}"

            async def read_card() -> dict[str, Any]:
                response = await client.get(url + "?include_week_moves=true")
                assert response.status_code == 200, response.text
                return response.json()["messages"][-1]["week_move"]

            card = await read_card()
            assert card["status"] == ("EXPIRED" if case == "expired" else "PENDING")
            endpoint = url + f"/week-moves/{card['id']}/decision"
            body = {"decision": {"reject": "REJECT", "revise": "REVISE"}.get(case, "APPROVE")}
            app.dependency_overrides[get_authenticated_actor] = lambda: foreign
            assert (await client.post(endpoint, json=body)).status_code == 404
            app.dependency_overrides[get_authenticated_actor] = lambda: actor
            assert (
                await client.post(endpoint, json={**body, "task_id": str(uuid4())})
            ).status_code in (400, 422)
            if case in ("stale", "revoked"):
                async with engine.begin() as db:
                    await db.execute(
                        text(
                            "UPDATE memberships SET role='EMPLOYEE' WHERE id=:m"
                            if case == "revoked"
                            else "UPDATE capacity_entries SET hours=31 WHERE organization_id=:org"
                        ),
                        params,
                    )
            if case == "race":
                responses = await asyncio.gather(
                    client.post(endpoint, json=body), client.post(endpoint, json=body)
                )
                assert 200 in [r.status_code for r in responses]
                assert all(r.status_code in (200, 409) for r in responses)
            response = await client.post(endpoint, json=body)
            if case == "revoked":
                assert response.status_code == 404
            else:
                assert response.status_code == 200, response.text
                expected = {
                    "reject": "REJECTED",
                    "revise": "REVISE",
                    "stale": "STALE",
                    "expired": "EXPIRED",
                }.get(case, "APPLIED")
                assert response.json()["status"] == expected
                assert (
                    await client.post(endpoint, json={"decision": "APPROVE"})
                ).json() == response.json()
                assert await read_card() == response.json()
        async with engine.connect() as db:
            row = (
                await db.execute(
                    text(
                        "SELECT project_week_id,version,due_date,assignee_membership_id "
                        "FROM tasks WHERE id=:t"
                    ),
                    params,
                )
            ).one()
            changed = case in ("approve", "race")
            assert tuple(row) == (dst if changed else src, 2 if changed else 1, None, member)
    finally:
        await engine.dispose()
