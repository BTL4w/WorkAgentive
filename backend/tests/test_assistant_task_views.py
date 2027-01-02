"""Opt-in Task views must follow live access and the exact answer's citations."""

import json
import os
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.config import Settings
from app.main import create_app
from app.modules.identity.api.dependencies import get_authenticated_actor
from tests.test_orchestrator_tool_loop_worker_integration import seed_manager
from work_management_ai.runtime.contracts import ContextReference


@pytest.mark.integration
@pytest.mark.asyncio
@pytest.mark.skipif(os.getenv("RUN_POSTGRES_INTEGRATION") != "1", reason="requires PostgreSQL")
async def test_verified_task_view() -> None:
    org, member, project, task, chat, turn, run, msg, reply, agent = (uuid4() for _ in range(10))
    app = create_app(
        Settings(environment="test", ai_provider="mock", generative_ui_work_organizations=(org,))
    )
    engine: AsyncEngine = app.state.database_engine
    try:
        actor = await seed_manager(engine, org, member)
        foreign = await seed_manager(engine, uuid4(), uuid4())
        ref = ContextReference(
            reference_id=uuid4(),
            resource_id=task,
            resource_type="TASK",
            version=1,
            organization_id=org,
            observed_at=datetime.now(UTC),
        )
        citation = dict(
            evidence_id=str(ref.reference_id),
            resource_id=str(task),
            resource_type="TASK",
            version=1,
        )
        block = dict(kind="work_evidence", summary="One page", evidence=[citation])
        coverage = dict(
            tool="work.read_project_tasks",
            filters={"project_id": str(project)},
            resolution="UNIQUE",
            read=1,
            shown=1,
            omitted=0,
            next_page=2,
        )
        output = dict(
            evidence=[ref.model_dump(mode="json")], typed_output={"read_coverage": [coverage]}
        )
        params = dict(
            org=org,
            m=member,
            p=project,
            t=task,
            chat=chat,
            turn=turn,
            run=run,
            msg=msg,
            reply=reply,
            agent=agent,
            blocks=json.dumps([block]),
            body=json.dumps(output),
            specialist="work_intelligence",
            metadata=json.dumps(
                {
                    "task_layout": {
                        "version": "2",
                        "blocks": ["table"],
                        "columns": ["status"],
                        "root": {"type": "section", "children": ["table"]},
                    }
                }
            ),
            event=json.dumps({"message_id": str(reply)}),
        )
        insert = """INSERT INTO agent_runs(id,organization_id,orchestration_run_id,
            agent_id,agent_version,manifest_fingerprint,capability,typed_input,typed_output,
            version_metadata,budget,status)
            VALUES (:agent,:org,:run,:specialist,'1.5.0','test','orchestration.goal',
            '{}',cast(:body AS jsonb),cast(:metadata as jsonb),
            '{}','COMPLETED')"""
        async with engine.begin() as db:
            for sql in (
                """INSERT INTO projects(id,organization_id,name,created_by_membership_id,
                updated_by_membership_id) VALUES (:p,:org,'Project',:m,:m)""",
                """INSERT INTO tasks(id,organization_id,project_id,title,assignee_membership_id,
                status,created_by_membership_id,updated_by_membership_id)
                VALUES (:t,:org,:p,'Verified',:m,'TO_DO',:m,:m)""",
                """INSERT INTO assistant_conversations(id,organization_id,owner_membership_id,
                locale) VALUES (:chat,:org,:m,'en')""",
                """INSERT INTO assistant_messages(id,organization_id,conversation_id,sequence,
                role,content_blocks,created_by_membership_id) VALUES (:msg,:org,:chat,1,'USER',
                '[{"kind":"text","text":"Show tasks"}]',:m)""",
                """INSERT INTO assistant_turns(id,organization_id,conversation_id,user_message_id,
                actor_membership_id,objective,locale,status) VALUES (:turn,:org,:chat,:msg,:m,
                'Show tasks','en','COMPLETED')""",
                """INSERT INTO assistant_messages(id,organization_id,conversation_id,sequence,
                role,content_blocks,turn_id) VALUES (:reply,:org,:chat,2,'ASSISTANT',
                cast(:blocks as jsonb),:turn)""",
                """INSERT INTO orchestration_runs(id,organization_id,turn_id,actor_membership_id,
                orchestrator_version,orchestrator_fingerprint,execution_plan,budget,usage,status)
                VALUES (:run,:org,:turn,:m,'1.0.0','test','{}','{}','{}','COMPLETED')""",
                """INSERT INTO assistant_events(id,organization_id,conversation_id,sequence,
                event_type,public_payload,turn_id,orchestration_run_id) VALUES
                (gen_random_uuid(),:org,:chat,1,'assistant.turn.response.v1',
                cast(:event as jsonb),:turn,:run)""",
                insert,
            ):
                await db.execute(text(sql), params)

        app.dependency_overrides[get_authenticated_actor] = lambda: actor
        url = f"/api/v1/ai/conversations/{chat}"
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            assert "task_view" not in (await client.get(url)).json()["messages"][-1]
            url += "?include_task_view=true"
            result = await client.get(url)
            assert result.headers["cache-control"] == "private, no-store"
            view = result.json()["messages"][-1]["task_view"]
            assert view["rows"][0]["title"] == "Verified" and view["limited"]
            assert view["layout"]["root"]["type"] == "section"
            async with engine.begin() as db:
                await db.execute(
                    text(insert),
                    {
                        **params,
                        "agent": uuid4(),
                        "specialist": "assignment",
                        "body": json.dumps(
                            {
                                "typed_output": {
                                    "current_workload": {
                                        "week": 2,
                                        "project_tasks": 1,
                                        "rows": [
                                            {
                                                "member": "Lan",
                                                "allocated": 8,
                                                "capacity": 40,
                                                "unknown_efforts": 0,
                                            }
                                        ],
                                    }
                                }
                            }
                        ),
                        "metadata": json.dumps(
                            {
                                "workload_layout": {
                                    "version": "2",
                                    "blocks": ["bars"],
                                    "root": {"type": "column", "children": ["bars"]},
                                }
                            }
                        ),
                    },
                )
            combined = url + "&include_reassignments=true"
            for _ in range(2):
                restored = (await client.get(combined)).json()["messages"][-1]
                assert restored["task_view"] == view
                assert restored["current_workload"]["week"] == 2
                assert restored["workload_layout"]["root"]["children"] == ["bars"]
            update_message = text(
                "UPDATE assistant_messages SET content_blocks=cast(:blocks as jsonb) "
                "WHERE id=:reply"
            )
            for refs in (
                [],
                [citation, citation],
                [{**citation, "version": None}],
                [{**citation, "resource_type": "PROJECT"}],
                [{**citation, "evidence_id": str(uuid4())}],
            ):
                async with engine.begin() as db:
                    await db.execute(
                        update_message,
                        {**params, "blocks": json.dumps([{**block, "evidence": refs}])},
                    )
                degraded = (await client.get(combined)).json()["messages"][-1]
                assert "task_view" not in degraded
                assert degraded["current_workload"]["week"] == 2
            async with engine.begin() as db:
                await db.execute(
                    update_message,
                    params,
                )
                await db.execute(text(insert), {**params, "agent": uuid4()})
            assert "task_view" not in (await client.get(url)).json()["messages"][-1]
            async with engine.begin() as db:
                await db.execute(
                    text(
                        "UPDATE agent_runs SET status='FAILED' WHERE id!=:agent "
                        "AND orchestration_run_id=:run"
                    ),
                    params,
                )
            assert (await client.get(url)).json()["messages"][-1]["task_view"] == view
            # A change in role is significant even when the conversation still belongs
            # to this user and the cited version remains unchanged.
            async with engine.begin() as db:
                await db.execute(text("UPDATE memberships SET role='EMPLOYEE' WHERE id=:m"), params)
            assert "task_view" not in (await client.get(url)).json()["messages"][-1]
            async with engine.begin() as db:
                await db.execute(text("UPDATE memberships SET role='MANAGER' WHERE id=:m"), params)
            assert (await client.get(url)).json()["messages"][-1]["task_view"] == view
            async with engine.begin() as db:
                await db.execute(
                    text("UPDATE tasks SET version=version+1, title='Changed' WHERE id=:t"), params
                )
            assert "task_view" not in (await client.get(url)).json()["messages"][-1]
            app.dependency_overrides[get_authenticated_actor] = lambda: foreign
            assert (await client.get(url)).status_code == 404
    finally:
        await engine.dispose()
