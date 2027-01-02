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
from work_management_ai.agents.assignment.contracts import AssignmentGoalChoice
from work_management_ai.agents.assignment.reassignment import ReassignmentScope, TeamBalance
from work_management_ai.runtime.contracts import ContextReference
from work_management_ai.tools.planning.simulation import SimulationInput, SimulationMove

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(os.getenv("RUN_POSTGRES_INTEGRATION") != "1", reason="requires PostgreSQL"),
]


def team_scope(policy: str, **params: object) -> ReassignmentScope:
    choice = AssignmentGoalChoice.model_validate(
        {
            "operation": "ANALYZE_WORKLOAD",
            "reassignment": {
                "week": 1,
                "goal": "COMPARE_METHODS",
                "split_policy": policy,
                **params,
            },
        }
    )
    assert choice.reassignment
    return choice.reassignment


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
            "combined",
            "combined_apply",
            "combined_rollback",
            "combined_stale",
            "combined_race",
            "batch",
            "started",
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
    + [("left_team", True), ("lost_skill", True), ("chain_changed", True)]
    + [
        ("team_" + case, True)
        for case in (
            "approve",
            "race",
            "stale",
            "lost_skill",
            "reject",
            "rollback",
            "second",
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
        if case == "chain_changed":
            third = uuid4()
            async with engine.begin() as db:
                for sql in (
                    """INSERT INTO tasks(id,organization_id,project_id,project_week_id,title,
                    assignee_membership_id,estimated_effort_hours,status,due_date,
                    created_by_membership_id,updated_by_membership_id) VALUES
                    (:second,:org,:p,:b,'Build',:m,1,'TO_DO','2030-01-18',:m,:m),
                    (:third,:org,:p,:b,'Ship',:m,1,'TO_DO','2030-01-19',:m,:m)""",
                    """INSERT INTO task_dependencies(id,organization_id,predecessor_task_id,
                    successor_task_id,created_by_membership_id,updated_by_membership_id) VALUES
                    (gen_random_uuid(),:org,:t,:second,:m,:m),
                    (gen_random_uuid(),:org,:second,:third,:m,:m)""",
                ):
                    await db.execute(text(sql), {**params, "third": third})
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

        async def save_result(output: object) -> None:
            async with engine.begin() as db:
                await db.execute(
                    text("""INSERT INTO agent_runs(id,organization_id,
                    orchestration_run_id,agent_id,agent_version,
                    manifest_fingerprint,capability,typed_input,typed_output,version_metadata,
                    budget,status,created_at)
                    VALUES (:agent,:org,:run,:specialist,'2.8.0','test',
                    :capability,'{}',cast(:body AS jsonb),cast(:metadata AS jsonb),
                    '{}','COMPLETED',now()-:age*interval '1 minute')"""),
                    {
                        **params,
                        "metadata": json.dumps(
                            {"workload_layout": {"blocks": ["bars"]}} if case == "simulate" else {}
                        ),
                        "specialist": "assignment" if transfer else "planning",
                        "capability": "assignment.analyze_workload"
                        if transfer
                        else "planning.explain",
                        "body": json.dumps(
                            {
                                "typed_output": output,
                                "resolved_action": "assignment.analyze_workload",
                                "evidence": [ref.model_dump(mode="json")],
                            }
                        ),
                        "age": 31 if case == "expired" else 0,
                    },
                )

        if case == "second":
            second_scope = ReassignmentScope(week=1, team_balance=TeamBalance(target_week=2))
            svc2 = ReassignmentService(actor, SimulationRepository(create_session_factory(engine)))
            options = await svc2.compare(ref, second_scope)
            assert options and len(options.options) > 1
            await save_result(
                {
                    "transfer": options.model_dump(mode="json"),
                    "transfer_scope": second_scope.model_dump(mode="json"),
                }
            )
            url = f"/api/v1/ai/conversations/{chat}"
            app.dependency_overrides[get_authenticated_actor] = lambda: actor
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                message = (await client.get(url + "?include_reassignments=true")).json()[
                    "messages"
                ][-1]
                prepare = f"{url}/messages/{message['id']}/workload-review"
                assert (await client.post(prepare, json={"option": 10})).status_code == 409
                assert (
                    await client.post(prepare, json={"option": 2, "task": str(task)})
                ).status_code in (400, 422)
                from app.modules.assistant.adapters.workload_reviews import WorkloadReviews

                followup, followup_run = uuid4(), uuid4()
                async with engine.begin() as db:
                    follow = {**params, "newmsg": uuid4(), "follow": followup, "next": followup_run}
                    for sql in (
                        """INSERT INTO assistant_messages(id,organization_id,conversation_id,
                        sequence,role,content_blocks,created_by_membership_id)
                        VALUES (:newmsg,:org,:chat,3,'USER',
                        '[{"kind":"text","text":"Option 2"}]',:m)""",
                        """INSERT INTO assistant_turns(id,organization_id,conversation_id,
                        user_message_id, actor_membership_id,objective,locale,status)
                        VALUES (:follow,:org,:chat,:newmsg,:m,'Option 2','en','RUNNING')""",
                        """INSERT INTO orchestration_runs(id,organization_id,turn_id,
                        actor_membership_id,orchestrator_version,orchestrator_fingerprint,
                        execution_plan,budget,usage,status)
                        VALUES (:next,:org,:follow,:m,'1.0.0','test','{}','{}','{}','RUNNING')""",
                    ):
                        await db.execute(text(sql), follow)
                reviews = WorkloadReviews(create_session_factory(engine))
                assert not await reviews.previous(foreign, followup, followup_run, ref, 2)
                other = ref.model_copy(update={"resource_id": uuid4()})
                assert not await reviews.previous(actor, followup, followup_run, other, 2)
                selected = await reviews.previous(actor, followup, followup_run, ref, 2)
                assert selected
                assert not await reviews.previous(
                    actor, followup, followup_run, ref, 1, verify_id=selected
                )
                assert (
                    await reviews.previous(
                        actor, followup, followup_run, ref, 2, verify_id=selected
                    )
                    == selected
                )
                prepared = await client.post(prepare, json={"option": 2})
                assert prepared.json()["id"] == str(selected)
                assert prepared.status_code == 200, prepared.text
                proposed = prepared.json()
                assert (
                    proposed["plan"]["changes"]
                    == message["team_comparison"]["options"][1]["changes"]
                )
                assert (await client.post(prepare, json={"option": 1})).status_code == 409
                endpoint = f"{url}/workload-reviews/{proposed['id']}/decision"
                app.dependency_overrides[get_authenticated_actor] = lambda: foreign
                assert (
                    await client.post(endpoint, json={"decision": "APPROVE"})
                ).status_code == 404
                app.dependency_overrides[get_authenticated_actor] = lambda: actor
                assert (await client.post(endpoint, json={"decision": "APPROVE"})).json()[
                    "status"
                ] == "APPLIED"
                changed_titles = {c["task"] for c in proposed["plan"]["changes"]}
                async with engine.connect() as db:
                    assert (
                        set(
                            (
                                await db.scalars(
                                    text(
                                        "SELECT title FROM tasks WHERE project_id=:p AND version=2"
                                    ),
                                    params,
                                )
                            ).all()
                        )
                        == changed_titles
                    )
            return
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
            if case == "approve":
                from work_management_ai.agents.assignment.reassignment import TeamComparison

                fallback = await svc.split(ref, team_scope("ONLY_IF_NEEDED"))
                assert (
                    isinstance(fallback, TeamComparison)
                    and fallback.options
                    and fallback.options[0].overload_after == 0
                    and not fallback.review
                )
                assert (
                    await ReassignmentService(
                        foreign, SimulationRepository(create_session_factory(engine))
                    ).split(ref, split_scope)
                    is None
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
            if case.startswith("combined"):
                from work_management_ai.agents.assignment.reassignment import (
                    CombinedBlock,
                    CombinedPlan,
                    parse_comparison,
                )

                async with engine.begin() as db:
                    for sql in (
                        "UPDATE capacity_entries SET hours=6 WHERE membership_id=:recipient",
                        """INSERT INTO person_skills(id,organization_id,membership_id,
                        skill_id,level,verified_by_membership_id,verified_at)
                        SELECT gen_random_uuid(),:org,:m,id,3,:m,now() FROM skills
                        WHERE organization_id=:org""",
                        """INSERT INTO tasks(id,organization_id,project_id,project_week_id,
                        title,assignee_membership_id,estimated_effort_hours,status,
                        created_by_membership_id,updated_by_membership_id,due_date,
                        required_skill_labels) VALUES
                        (:second,:org,:p,:a,'Audit',:m,4,'TO_DO',:m,:m,'2030-01-13',
                        '["fixture-skill"]'),
                        (gen_random_uuid(),:org,:p,:a,'Later',:m,3,'TO_DO',:m,:m,
                        '2030-01-18','[]')""",
                    ):
                        await db.execute(text(sql), params)
                scope = ReassignmentScope(
                    week=1,
                    split=SplitRequest(mode="COMBINE", target_week=2, count=2, redistribute=True),
                )
                prepared_mixed = await svc.split(ref, scope)
                assert isinstance(prepared_mixed, PreparedSplit) and prepared_mixed.facts
                assert prepared_mixed.facts.task == "Review"
                assert prepared_mixed.facts.free_hours == (4, 2)
                draft = SplitAttempt(
                    fingerprint=prepared_mixed.fingerprint,
                    choice=SplitChoice(
                        clarification=None,
                        breakdown=Breakdown(
                            parts=tuple(
                                Part(
                                    title=f"Part {h}",
                                    deliverable="Report",
                                    hours=h,
                                    skills=prepared_mixed.facts.skills,
                                    depends_on=(),
                                )
                                for h in (4, 2)
                            )
                        ),
                    ),
                )
                mixed = await svc.split(ref, scope, draft)
                assert isinstance(mixed, CombinedPlan) and mixed.review is None
                assert {c.task for c in mixed.changes} == {"Audit", "Later"}
                assert mixed.split.owners[1] == "Lan"
                assert sorted((r.week, r.before, r.after) for r in mixed.loads) == [
                    (1, 0, 6),
                    (1, 13, 4),
                    (2, 0, 3),
                ]
                assert (mixed.overload_before, mixed.overload_after) == (9, 0)
                assert parse_comparison(mixed.model_dump(mode="json"), scope) == mixed
                assert await svc.split(ref, scope, draft) == mixed
                await save_result(
                    {
                        "transfer": mixed.model_dump(mode="json"),
                        "transfer_scope": scope.model_dump(mode="json"),
                        "split_attempt": draft.model_dump(mode="json"),
                    }
                )
                app.dependency_overrides[get_authenticated_actor] = lambda: actor
                async with AsyncClient(
                    transport=ASGITransport(app=app), base_url="http://test"
                ) as client:
                    url = f"/api/v1/ai/conversations/{chat}"
                    assert "workload_view" not in (await client.get(url)).json()["messages"][-1]
                    response = await client.get(url + "?include_reassignments=true")
                    assert response.status_code == 200
                    message = response.json()["messages"][-1]
                    panel = message["workload_view"]
                    assert panel["kind"] == "combined" and "reassignment" not in message
                    option = panel["options"][0]
                    assert len(option["changes"]) == 2 and len(option["loads"]) == 3
                    assert option["splits"][0]["owners"][1] == "Lan"
                    assert str(task) not in json.dumps(panel) and "review" not in json.dumps(panel)
                    if case != "combined":
                        prepare = f"{url}/messages/{message['id']}/workload-review"
                        prepared = await client.post(prepare, json={"option": 1})
                        assert prepared.status_code == 200, prepared.text
                        proposed = prepared.json()
                        assert proposed["status"] == "PENDING" and proposed["plan"] == option
                        assert (await client.post(prepare, json={"option": 1})).json() == proposed
                        endpoint = f"{url}/workload-reviews/{proposed['id']}/decision"
                        body = {"decision": "APPROVE"}
                        if case == "combined_stale":
                            async with engine.begin() as db:
                                await db.execute(
                                    text("UPDATE tasks SET version=version+1 WHERE id=:second"),
                                    params,
                                )
                        if case == "combined_rollback":
                            from app.modules.work.adapters.task_repository import (
                                SqlAlchemyTaskRepository,
                            )
                            from app.modules.work.domain.tasks import TaskError

                            async def fail_parts(*args: Any, **kwargs: Any) -> None:
                                raise TaskError()

                            monkeypatch.setattr(
                                SqlAlchemyTaskRepository, "create_parts", fail_parts
                            )
                        if case == "combined_race":
                            results = await asyncio.gather(
                                client.post(endpoint, json=body), client.post(endpoint, json=body)
                            )
                            assert 200 in [r.status_code for r in results]
                            assert all(r.status_code in (200, 409) for r in results)
                        reply = await client.post(endpoint, json=body)
                        status = {"combined_stale": "STALE", "combined_rollback": "PENDING"}.get(
                            case, "APPLIED"
                        )
                        if case == "combined_rollback":
                            assert reply.status_code == 409
                        else:
                            assert reply.status_code == 200, reply.text
                            assert reply.json()["status"] == status
                            assert (await client.post(endpoint, json=body)).json() == reply.json()
                        saved = (await client.get(url + "?include_reassignments=true")).json()[
                            "messages"
                        ][-1]
                        assert saved["workload_review"]["status"] == status
                        async with engine.connect() as db:
                            assert await db.scalar(
                                text("SELECT count(*) FROM tasks WHERE parent_task_id=:t"), params
                            ) == (2 if status == "APPLIED" else 0)
                            assert await db.scalar(
                                text(
                                    "SELECT project_week_id FROM tasks "
                                    "WHERE project_id=:p AND title='Later'"
                                ),
                                params,
                            ) == (dst if status == "APPLIED" else src)
                            assert await db.scalar(
                                text("SELECT assignee_membership_id FROM tasks WHERE id=:second"),
                                params,
                            ) == (recipient if status == "APPLIED" else member)
                        return
                    app.dependency_overrides[get_authenticated_actor] = lambda: foreign
                    assert (
                        await client.get(url + "?include_reassignments=true")
                    ).status_code == 404
                assert (
                    await ReassignmentService(
                        foreign, SimulationRepository(create_session_factory(engine))
                    ).split(ref, scope, draft)
                    is None
                )
                async with engine.begin() as db:
                    assert (
                        await db.scalar(
                            text("""SELECT count(*) FROM tasks
                        WHERE project_id=:p AND project_week_id=:a
                        AND assignee_membership_id=:m"""),
                            params,
                        )
                        == 3
                    )
                    await db.execute(
                        text("""INSERT INTO tasks(
                        id,organization_id,project_id,project_week_id,title,assignee_membership_id,
                        estimated_effort_hours,status,created_by_membership_id,updated_by_membership_id)
                        VALUES (gen_random_uuid(),:org,:p,:b,'Busy',:m,2,'TO_DO',:m,:m)"""),
                        params,
                    )
                stale_mixed = await svc.split(ref, scope, draft)
                assert isinstance(stale_mixed, SplitComparison)
                assert stale_mixed.blocker == "STALE_TASK_CONTEXT"
                async with engine.begin() as db:
                    await db.execute(
                        text("""UPDATE tasks SET due_date='2030-01-13'
                                WHERE project_id=:p AND project_week_id=:a"""),
                        params,
                    )
                conflict = await svc.split(ref, scope)
                assert isinstance(conflict, CombinedBlock)
                assert conflict.blocker == "ALL_TASKS_DUE_BEFORE_TARGET_WEEK"
                assert conflict.task_count == 3 and conflict.latest_due == date(2030, 1, 13)
                assert conflict.target_start == date(2030, 1, 14)
                assert parse_comparison(conflict.model_dump(mode="json"), scope) == conflict
                from app.modules.assistant.domain.workload_view import (
                    DeadlineView,
                    workload_preview,
                )

                notice = workload_preview(conflict.model_dump(mode="json"))
                assert isinstance(notice, DeadlineView) and notice.task_count == 3
                return
            if case == "batch":
                from work_management_ai.agents.planning.decomposition import BatchChoice, TaskChoice

                async with engine.begin() as db:
                    for sql in (
                        "UPDATE capacity_entries SET hours=8 WHERE membership_id=:recipient",
                        """INSERT INTO person_skills(id,organization_id,membership_id,
                        skill_id,level,verified_by_membership_id,verified_at)
                        SELECT gen_random_uuid(),:org,:m,id,3,:m,now() FROM skills
                        WHERE organization_id=:org""",
                        """INSERT INTO tasks(id,organization_id,project_id,project_week_id,
                        title,assignee_membership_id,estimated_effort_hours,status,
                        created_by_membership_id,updated_by_membership_id,due_date,
                        description,required_skill_labels)
                        SELECT :second,:org,:p,:a,'Audit',:m,6,'TO_DO',:m,:m,due_date,
                        description,required_skill_labels FROM tasks WHERE id=:t""",
                    ):
                        await db.execute(text(sql), params)
                scope = team_scope("ONLY_IF_NEEDED", max_tasks=2, count=2)
                batch = await svc.split(ref, scope)
                assert isinstance(batch, PreparedSplit) and len(batch.candidates) == 2
                proposal = SplitAttempt(
                    fingerprint=batch.fingerprint,
                    choice=BatchChoice(
                        choices=tuple(
                            TaskChoice(
                                task=f.task,
                                clarification=None,
                                breakdown=Breakdown(
                                    parts=tuple(
                                        Part(
                                            title=f"{f.task} {h}",
                                            deliverable="Report",
                                            hours=h,
                                            skills=f.skills,
                                            depends_on=(),
                                        )
                                        for h in (2, 4)
                                    )
                                ),
                            )
                            for f in batch.candidates
                        )
                    ),
                )
                result = await svc.split(ref, scope, proposal)
                assert isinstance(result, SplitComparison) and result.bundle and not result.review
                assert sorted((r.before, r.after) for r in result.bundle.loads) == [(0, 8), (12, 4)]
                assert (
                    await svc.split(
                        ref, scope, SplitAttempt.model_validate_json(proposal.model_dump_json())
                    )
                    == result
                )
                assert (
                    await ReassignmentService(
                        foreign, SimulationRepository(create_session_factory(engine))
                    ).split(ref, scope, proposal)
                    is None
                )
                async with engine.begin() as db:
                    assert (
                        await db.scalar(
                            text("SELECT count(*) FROM tasks WHERE project_id=:p"), params
                        )
                        == 2
                    )
                    await db.execute(
                        text("UPDATE tasks SET description='Changed' WHERE id=:second"), params
                    )
                stale_batch = await svc.split(ref, scope, proposal)
                assert (
                    isinstance(stale_batch, SplitComparison)
                    and stale_batch.blocker == "STALE_TASK_CONTEXT"
                )
                return
            if case == "started":
                progress = {**params, "draft": uuid4(), "update": uuid4(), "obs": uuid4()}
                async with engine.begin() as db:
                    await db.execute(
                        text(
                            "UPDATE tasks SET status='IN_PROGRESS',"
                            "estimated_effort_hours=8 WHERE id=:t"
                        ),
                        params,
                    )
                waiting = await svc.split(ref, split_scope)
                assert isinstance(waiting, SplitComparison)
                assert waiting.blocker == "NEED_CONFIRMED_REMAINING_HOURS"
                async with engine.begin() as db:
                    for sql in (
                        """INSERT INTO daily_update_drafts(id,organization_id,
                        owner_membership_id,version) VALUES (:draft,:org,:m,1)""",
                        """INSERT INTO daily_updates(id,organization_id,draft_id,
                        owner_membership_id,draft_version,confirmed_at)
                        VALUES (:update,:org,:draft,:m,1,now())""",
                        """INSERT INTO task_progress_observations(id,organization_id,
                        update_id,task_id,owner_membership_id,progress_version,reporting_date,
                        reporting_at,confirmed_at,reported_percent,remaining_hours,payload)
                        VALUES (:obs,:org,:update,:t,:m,1,current_date,now(),now(),25,6,
                        jsonb_build_object('item',jsonb_build_object('done_text','Setup',
                        'expected_task_version',1)))""",
                        """INSERT INTO task_actual_projections(id,organization_id,task_id,
                        progress_version,observation_id)
                        VALUES (gen_random_uuid(),:org,:t,1,:obs)""",
                    ):
                        await db.execute(text(sql), progress)
            prepared = await svc.split(ref, split_scope)
            assert isinstance(prepared, PreparedSplit)
            if case == "started":
                assert prepared.facts and prepared.facts.done_text == "Setup"
                assert prepared.facts.remaining == 6 and prepared.facts.total == 8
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
            if case == "approve":
                from work_management_ai.agents.assignment.reassignment import StrategyComparison

                compare_scope = team_scope("INCLUDE_AS_OPTION", task_title="Review", target_week=2)
                candidate = await svc.split(ref, compare_scope)
                assert isinstance(candidate, PreparedSplit)
                stale = await svc.split(
                    ref, compare_scope, attempt.model_copy(update={"fingerprint": "0" * 64})
                )
                assert (
                    isinstance(stale, StrategyComparison) and stale.blocker == "STALE_TASK_CONTEXT"
                )
                assert not stale.option and not stale.review
                advice = await svc.split(
                    ref,
                    compare_scope,
                    attempt.model_copy(update={"fingerprint": candidate.fingerprint}),
                )
                assert isinstance(advice, StrategyComparison) and not advice.review
                assert advice.option and advice.schedule and not advice.schedule.options
                assert {item.strategy for item in advice.ranked()} == {"transfers", "split"}
                assert advice.ranked()[0].strategy == "transfers"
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
        await save_result(output)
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
                basic = (await client.get(url)).json()["messages"][-1]
                assert "team_comparison" not in basic and "workload_layout" not in basic
                reply = (await client.get(url + "?include_reassignments=true")).json()["messages"][
                    -1
                ]
                assert reply["workload_layout"]["blocks"] == ["bars"]
                assert "schedule_layout" not in reply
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
                "chain_changed": "UPDATE tasks SET due_date='2030-01-20' "
                "WHERE project_id=:p AND title='Ship'",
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
                    "chain_changed": "STALE",
                    "left_team": "STALE",
                    "lost_skill": "STALE",
                    "expired": "EXPIRED",
                }.get(case, "APPLIED")
                assert response.json()["status"] == expected
                assert (
                    await client.post(endpoint, json={"decision": "APPROVE"})
                ).json() == response.json()
                assert await read_card() == response.json()
                if split and case == "approve":
                    async with engine.connect() as db:
                        first, successor = (
                            await db.execute(
                                text(
                                    "SELECT predecessor_task_id,"
                                    "successor_task_id FROM task_dependencies "
                                    "WHERE organization_id=:org"
                                ),
                                params,
                            )
                        ).one()
                    parent_url = f"/api/v1/tasks/{task}"
                    parent = (await client.get(parent_url)).json()
                    assert parent["split_total_hours"] == 6 and parent["split_completed_hours"] == 0
                    child = (await client.get(f"/api/v1/tasks/{successor}")).json()
                    assert child["parent_task_id"] == str(task)
                    blocked = await client.post(
                        f"/api/v1/tasks/{successor}/status",
                        json={"to_status": "IN_PROGRESS"},
                        headers={"Idempotency-Key": str(uuid4()), "If-Match": '"1"'},
                    )
                    assert blocked.status_code == 409
                    async with engine.begin() as db:
                        await db.execute(
                            text("UPDATE tasks SET status='DONE' WHERE id=:first"), {"first": first}
                        )
                    assert (await client.get(parent_url)).json()["split_completed_hours"] == 3
                    assert (
                        await client.post(
                            f"/api/v1/tasks/{successor}/status",
                            json={"to_status": "IN_PROGRESS"},
                            headers={"Idempotency-Key": str(uuid4()), "If-Match": '"1"'},
                        )
                    ).status_code == 200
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
                created = case in ("approve", "race", "started")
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
                    assert await db.scalar(
                        text(
                            "SELECT split_total_hours FROM tasks WHERE id=:t "
                            "AND estimated_effort_hours IS NULL"
                        ),
                        params,
                    ) == (8 if case == "started" else 6)
                    assert await db.scalar(
                        text("SELECT split_completed_hours FROM tasks WHERE id=:t"), params
                    ) == (2 if case == "started" else 0)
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
