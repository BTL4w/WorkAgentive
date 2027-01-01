"""Real serializable TaskService writes from immutable, chat-bound simulation results."""

import asyncio
import json
import os
from datetime import UTC, date, datetime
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
from app.modules.people_capacity.application.reassignment import ReassignmentService
from app.modules.people_capacity.application.simulation_service import SimulationService
from tests.test_orchestrator_tool_loop_worker_integration import seed_manager
from tests.test_task_api_integration import seed_approved_project_team
from work_management_ai.agents.assignment.reassignment import ReassignmentScope, TeamBalance
from work_management_ai.runtime.contracts import ContextReference
from work_management_ai.tools.planning.simulation import SimulationInput, SimulationMove

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(os.getenv("RUN_POSTGRES_INTEGRATION") != "1", reason="requires PostgreSQL"),
]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("case", "transfer"),
    [
        (case, transfer)
        for case in ("approve", "reject", "revise", "expired", "stale", "revoked", "race")
        for transfer in (True, False)
    ]
    + [
        ("split_" + case, True)
        for case in (
            "approve",
            "reject",
            "revise",
            "race",
            "stale",
            "rollback",
            "revoked",
            "expired",
            "lost_skill",
            "simulate",
        )
    ]
    + [("left_team", True), ("lost_skill", True)]
    + [
        ("team_" + case, True)
        for case in (
            "approve",
            "race",
            "stale",
            "lost_skill",
            "reject",
            "rollback",
            "both_transfers",
            "swap",
            "simulate",
            "expired",
            "revise",
            "revoked",
        )
    ],
)
async def test_chat_task_decision(
    case: str, transfer: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    split = case.startswith("split_")
    case = case.removeprefix("split_")
    team = case.startswith("team_")
    case = case.removeprefix("team_")
    second = uuid4()
    app = create_app(Settings(environment="test", ai_provider="mock"))
    engine: AsyncEngine = app.state.database_engine
    org, member, project, src, dst, task, chat, turn, run, msg, agent = (uuid4() for _ in range(11))
    try:
        actor = await seed_manager(engine, org, member)
        foreign = await seed_manager(engine, uuid4(), uuid4())
        recipient = uuid4()
        params = dict(
            second=second,
            recipient=recipient,
            user=uuid4(),
            email=f"{recipient}@example.test",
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
                (:a,:org,:p,1,'2030-01-07','2030-01-13','First',:m,:m),
                (:b,:org,:p,2,'2030-01-14','2030-01-20','Second',:m,:m)""",
                """INSERT INTO tasks(id,organization_id,project_id,project_week_id,title,
                assignee_membership_id,estimated_effort_hours,status,
                created_by_membership_id,updated_by_membership_id)
                VALUES (:t,:org,:p,:a,'Review',:m,6,'TO_DO',:m,:m)""",
                """INSERT INTO capacity_entries(id,organization_id,
                membership_id,kind,hours,effective_from,effective_to)
                VALUES (gen_random_uuid(),:org,:m,'DEFAULT',32,'2030-01-01','2030-12-31')""",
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
        if transfer:
            async with engine.begin() as db:
                for sql in (
                    """INSERT INTO users(id,email_normalized,email_display,
                    display_name,password_hash)
                    VALUES (:user,:email,:email,'Lan','hash')""",
                    """INSERT INTO memberships(id,organization_id,user_id,role)
                    VALUES (:recipient,:org,:user,'EMPLOYEE')""",
                    """UPDATE tasks SET due_date='2030-01-13',
                    required_skill_labels='["fixture-skill"]' WHERE id=:t""",
                    """UPDATE capacity_entries SET hours=4 WHERE organization_id=:org""",
                    """INSERT INTO capacity_entries(id,organization_id,membership_id,kind,
                    hours,effective_from,effective_to) VALUES
                    (gen_random_uuid(),:org,:recipient,'DEFAULT',32,'2030-01-01','2030-12-31')""",
                ):
                    await db.execute(text(sql), params)
            await seed_approved_project_team(
                engine,
                organization_id=org,
                project_id=project,
                project_week_id=src,
                manager_member=member,
                member_ids=(member, recipient),
            )
            async with engine.begin() as db:
                await db.execute(
                    text("""INSERT INTO person_skills(id,organization_id,membership_id,
                skill_id,level,verified_by_membership_id,verified_at)
                SELECT gen_random_uuid(),:org,:recipient,id,3,:m,now() FROM skills
                WHERE organization_id=:org"""),
                    params,
                )
        if team:
            async with engine.begin() as db:
                await db.execute(
                    text("""INSERT INTO tasks(id,organization_id,project_id,
                project_week_id,title,assignee_membership_id,estimated_effort_hours,status,
                created_by_membership_id,updated_by_membership_id)
                VALUES (:second,:org,:p,:a,'Later',:m,3,'TO_DO',:m,:m)"""),
                    params,
                )
                if case == "swap":
                    for sql in (
                        "UPDATE tasks SET assignee_membership_id=:recipient WHERE id=:second",
                        "UPDATE capacity_entries SET hours=6 WHERE membership_id=:recipient",
                        """INSERT INTO person_skills(id,organization_id,membership_id,
                        skill_id,level,verified_by_membership_id,verified_at)
                        SELECT gen_random_uuid(),:org,:m,id,3,:m,now() FROM skills
                        WHERE organization_id=:org""",
                    ):
                        await db.execute(text(sql), params)
                if case in ("both_transfers", "swap"):
                    await db.execute(
                        text("""UPDATE tasks SET due_date='2030-01-13',
                    required_skill_labels='["fixture-skill"]' WHERE id=:second"""),
                        params,
                    )
        service = SimulationService(SimulationRepository(create_session_factory(engine)))
        ref = ContextReference(
            reference_id=uuid4(),
            organization_id=org,
            resource_id=project,
            resource_type="project",
            version=1,
            observed_at=datetime.now(UTC),
        )
        if split:
            from work_management_ai.agents.planning.decomposition import (
                Breakdown,
                Part,
                PreparedSplit,
                SplitAttempt,
                SplitChoice,
                SplitComparison,
                SplitRequest,
            )

            svc = ReassignmentService(actor, SimulationRepository(create_session_factory(engine)))
            split_scope = ReassignmentScope(
                week=1,
                task_title="Review",
                split=SplitRequest(mode="EXPLICIT", count=2, redistribute=True),
                request_review=case != "simulate",
            )
            missing = await svc.split(ref, split_scope)
            assert (
                isinstance(missing, SplitComparison)
                and missing.blocker == "NEED_DESCRIPTION_OR_CRITERIA"
            )
            async with engine.begin() as db:
                await db.execute(
                    text("UPDATE tasks SET description='Extract and validate' WHERE id=:t"), params
                )
            prepared = await svc.split(ref, split_scope)
            assert isinstance(prepared, PreparedSplit)
            parts = tuple(
                Part(
                    title=t,
                    deliverable=t,
                    hours=3,
                    skills=("fixture-skill",),
                    depends_on=(1,) if i else (),
                )
                for i, t in enumerate(("Extract", "Validate"))
            )
            attempt = SplitAttempt(
                fingerprint=prepared.fingerprint,
                choice=SplitChoice(breakdown=Breakdown(parts=parts), clarification=None),
            )
            plan = await svc.split(ref, split_scope, attempt)
            assert isinstance(plan, SplitComparison) and plan.option
            output = {"transfer": plan.model_dump(mode="json")}
        elif transfer:
            comparison = await ReassignmentService(
                actor, SimulationRepository(create_session_factory(engine))
            ).compare(
                ref,
                ReassignmentScope(
                    week=1,
                    request_review=case != "simulate",
                    team_balance=TeamBalance(
                        target_week=None if case in ("both_transfers", "swap") else 2,
                        min_changes=2,
                        max_changes=2,
                    )
                    if team
                    else None,
                ),
            )
            assert comparison and bool(comparison.review) == (case != "simulate")
            output = {"transfer": comparison.model_dump(mode="json")}
        else:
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
            output = {"week_move_review": result.review.model_dump(mode="json")}
        async with engine.begin() as db:
            await db.execute(
                text("""INSERT INTO agent_runs(id,organization_id,
                orchestration_run_id,agent_id,agent_version,
                manifest_fingerprint,capability,typed_input,typed_output,budget,status,created_at)
                VALUES (:agent,:org,:run,:specialist,'2.8.0','test',
                :capability,'{}',cast(:body AS jsonb),
                '{}','COMPLETED',now()-:age*interval '1 minute')"""),
                {
                    **params,
                    "specialist": "assignment" if transfer else "planning",
                    "capability": "assignment.analyze_workload" if transfer else "planning.explain",
                    "body": json.dumps({"typed_output": output}),
                    "age": 31 if case == "expired" else 0,
                },
            )
        app.dependency_overrides[get_authenticated_actor] = lambda: actor
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            url = f"/api/v1/ai/conversations/{chat}"

            field = "reassignment" if transfer else "week_move"
            route = "reassignments" if transfer else "week-moves"

            async def read_card() -> dict[str, Any]:
                response = await client.get(url + f"?include_{field}s=true")
                assert response.status_code == 200, response.text
                return response.json()["messages"][-1][field]

            if case == "simulate":
                assert "team_comparison" not in (await client.get(url)).json()["messages"][-1]
                reply = (await client.get(url + "?include_reassignments=true")).json()["messages"][
                    -1
                ]
                if split:
                    assert "reassignment" not in reply and len(reply["split_preview"]["parts"]) == 2
                    assert str(task) not in json.dumps(reply["split_preview"])
                    return
                table = reply["team_comparison"]
                assert "reassignment" not in reply and len(table["options"][0]["changes"]) == 2
                assert str(task) not in json.dumps(table) and "review" not in table
                app.dependency_overrides[get_authenticated_actor] = lambda: foreign
                assert (await client.get(url + "?include_reassignments=true")).status_code == 404
                return
            card = await read_card()
            assert card["status"] == ("EXPIRED" if case == "expired" else "PENDING")
            if split:
                assert (
                    len(card["parts"]) == 2 and "owner_ids" not in card and card["remaining"] == 6
                )
            if team:
                assert len(card["changes"]) == 2 and "edits" not in card
                assert card["overload_before"] == (2 if case == "swap" else 5)
                assert card["overload_after"] == 0
            endpoint = url + f"/{route}/{card['id']}/decision"
            body = {"decision": {"reject": "REJECT", "revise": "REVISE"}.get(case, "APPROVE")}
            app.dependency_overrides[get_authenticated_actor] = lambda: foreign
            assert (await client.post(endpoint, json=body)).status_code == 404
            app.dependency_overrides[get_authenticated_actor] = lambda: actor
            assert (
                await client.post(endpoint, json={**body, "task_id": str(uuid4())})
            ).status_code in (400, 422)
            changes = {
                "stale": "UPDATE capacity_entries SET hours=31 WHERE organization_id=:org",
                "revoked": "UPDATE memberships SET role='EMPLOYEE' WHERE id=:m",
                "left_team": "UPDATE project_team_memberships SET active=false "
                "WHERE project_id=:p AND membership_id=:recipient",
                "lost_skill": "UPDATE person_skills SET active=false "
                "WHERE organization_id=:org AND membership_id=:recipient",
            }
            if case in changes:
                async with engine.begin() as db:
                    changed_rows = await db.execute(text(changes[case]), params)
                    assert changed_rows.rowcount > 0
            if case == "race":
                responses = await asyncio.gather(
                    client.post(endpoint, json=body), client.post(endpoint, json=body)
                )
                assert 200 in [r.status_code for r in responses]
                assert all(r.status_code in (200, 409) for r in responses)
            calls = 0
            if case == "rollback":
                from app.modules.work.adapters.task_repository import SqlAlchemyTaskRepository
                from app.modules.work.application.task_service import TaskService
                from app.modules.work.domain.tasks import TaskError

                update = SqlAlchemyTaskRepository.create_task if split else TaskService.update_task

                async def fail_second(service: Any, **kwargs: Any) -> Any:
                    nonlocal calls
                    calls += 1
                    if calls == 2:
                        raise TaskError()
                    return await update(service, **kwargs)

                if split:
                    monkeypatch.setattr(SqlAlchemyTaskRepository, "create_task", fail_second)
                else:
                    monkeypatch.setattr(TaskService, "update_task", fail_second)
            response = await client.post(endpoint, json=body)
            if case == "rollback":
                assert response.status_code == 409 and calls == 2
                assert (await read_card())["status"] == "PENDING"
            elif case == "revoked":
                assert response.status_code == 404
            else:
                assert response.status_code == 200, response.text
                expected = {
                    "reject": "REJECTED",
                    "revise": "REVISE",
                    "stale": "STALE",
                    "left_team": "STALE",
                    "lost_skill": "STALE",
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
            changed = case in ("approve", "race", "both_transfers", "swap")
            if split:
                created = case in ("approve", "race")
                children = (
                    await db.execute(
                        text(
                            "SELECT id, estimated_effort_hours,assignee_membership_id "
                            "FROM tasks WHERE parent_task_id=:t"
                        ),
                        params,
                    )
                ).all()
                assert len(children) == (2 if created else 0)
                assert row[3] == (None if created else member)
                if created:
                    assert sum(c[1] for c in children) == 6 and all(
                        c[2] == recipient for c in children
                    )
                    assert (
                        await db.scalar(
                            text(
                                "SELECT count(*) FROM task_dependencies WHERE organization_id=:org"
                            ),
                            params,
                        )
                        == 1
                    )
                    assert (
                        await db.scalar(
                            text(
                                "SELECT count(*) FROM acceptance_criteria "
                                "WHERE organization_id=:org"
                            ),
                            params,
                        )
                        == 2
                    )
                    assert (
                        await db.scalar(
                            text(
                                "SELECT split_total_hours FROM tasks WHERE id=:t "
                                "AND estimated_effort_hours IS NULL"
                            ),
                            params,
                        )
                        == 6
                    )
                return
            if transfer:
                assert tuple(row) == (
                    src,
                    2 if changed else 1,
                    date(2030, 1, 13),
                    recipient if changed else member,
                )
                receipts = await db.scalar(
                    text("SELECT count(*) FROM reassignment_receipts WHERE organization_id=:org"),
                    params,
                )
                if case == "swap":
                    assert receipts == 2
                    assert response.json()["applied_versions"] == [2, 2]
                    assert (
                        await db.scalar(
                            text(
                                "SELECT assignee_membership_id FROM tasks "
                                "WHERE id=:second AND version=2"
                            ),
                            params,
                        )
                        == member
                    )
                    return
                if case == "both_transfers":
                    assert receipts == 2
                    assert (
                        await db.scalar(
                            text(
                                "SELECT count(*) FROM tasks WHERE project_id=:p "
                                "AND project_week_id=:a AND assignee_membership_id=:recipient "
                                "AND version=2"
                            ),
                            params,
                        )
                        == 2
                    )
                    assert response.json()["applied_versions"] == [2, 2]
                    return
                assert receipts == int(case not in ("revoked", "expired", "rollback"))
                if team:
                    assert (
                        await db.scalar(
                            text(
                                "SELECT count(*) FROM week_move_receipts WHERE organization_id=:org"
                            ),
                            params,
                        )
                        == receipts
                    )
                    other = (
                        await db.execute(
                            text(
                                "SELECT project_week_id,version,assignee_membership_id "
                                "FROM tasks WHERE id=:second"
                            ),
                            params,
                        )
                    ).one()
                    assert tuple(other) == (dst if changed else src, 2 if changed else 1, member)
                    if changed:
                        assert response.json()["applied_versions"] == [2, 2]
            else:
                assert tuple(row) == (dst if changed else src, 2 if changed else 1, None, member)
    finally:
        await engine.dispose()
