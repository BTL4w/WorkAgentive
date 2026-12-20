"""Conversation and retention boundaries for durable Work evidence."""

import os
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

import pytest

from app.core.config import get_settings
from app.core.database import create_session_factory
from app.modules.assistant.adapters.agent_runtime import build_agent_registry
from app.modules.assistant.adapters.transaction import PostgreSQLAssistantTransactionFactory
from app.modules.assistant.adapters.work_tools import RecordingToolExecutor, WorkToolExecutor
from app.modules.identity.domain.auth import AuthenticatedActor
from app.modules.work.domain.tasks import TaskStatus
from tests.retrieval_fixtures import RetrievalHarness
from tests.retrieval_fixtures import retrieval_harness as retrieval_harness
from work_management_ai.runtime.contracts import ActorReference, ToolExecutionRequest

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(os.getenv("RUN_POSTGRES_INTEGRATION") != "1", reason="requires PostgreSQL"),
]


@pytest.mark.asyncio
@pytest.mark.parametrize("source", ["same_turn", "previous_turn", "other_conversation"])
async def test_work_read_store_scope_and_expiry(
    retrieval_harness: RetrievalHarness, source: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = retrieval_harness
    actor = h.actor
    current, previous = uuid4(), uuid4()
    observation = uuid5(NAMESPACE_URL, f"tool:{previous}:read")
    values = dict(
        org=actor.organization_id,
        actor=actor.membership_id,
        current=current,
        previous=previous,
        run=h.orchestration_id,
        old_run=h.orchestration_id,
        conversation=h.job.conversation_id,
    )
    if source != "same_turn":
        values.update(old_run=uuid4(), old_turn=uuid4(), message=uuid4())
        if source == "other_conversation":
            values["conversation"] = uuid4()
            await h.sql(
                "INSERT INTO assistant_conversations(id,organization_id,owner_membership_id,locale)"
                " VALUES (:conversation,:org,:actor,'en')",
                values,
            )
        await h.sql(
            "INSERT INTO assistant_messages(id,organization_id,conversation_id,sequence,role,"
            "content_blocks,created_by_membership_id) VALUES "
            "(:message,:org,:conversation,2,'USER','[]',:actor)",
            values,
        )
        await h.sql(
            "INSERT INTO assistant_turns(id,organization_id,conversation_id,user_message_id,"
            "actor_membership_id,objective,locale,status,created_at) VALUES "
            "(:old_turn,:org,:conversation,:message,:actor,'Read tasks','en','COMPLETED',"
            "clock_timestamp()-interval '1 minute')",
            values,
        )
        await h.sql(
            "INSERT INTO orchestration_runs(id,organization_id,turn_id,actor_membership_id,"
            "orchestrator_version,orchestrator_fingerprint,execution_plan,budget,usage,status)"
            " VALUES (:old_run,:org,:old_turn,:actor,'1.0.0','test','{}','{}','{}','COMPLETED')",
            values,
        )
    await h.sql(
        "INSERT INTO agent_runs(id,organization_id,orchestration_run_id,agent_id,agent_version,"
        "manifest_fingerprint,capability,typed_input,typed_output,budget,status) VALUES "
        "(:current,:org,:run,'work_intelligence','1.3.1','test','work.answer_question','{}',"
        "null,'{}','RUNNING'),"
        "(:previous,:org,:old_run,'work_intelligence','1.4.0','test','work.answer_question','{}',"
        """'{"typed_output":{"evidence":[{"evidence_id":"kept"}]}}','{}','COMPLETED')""",
        values,
    )
    factory = PostgreSQLAssistantTransactionFactory(create_session_factory(h.engine))
    resolver, tasks = AsyncMock(), AsyncMock()
    resolver.resolve.return_value = actor
    project = uuid4()
    task = SimpleNamespace(
        id=uuid4(),
        project_id=project,
        title="Checkout",
        description=None,
        assignee_membership_id=actor.membership_id,
        version=1,
        due_date=None,
        status=TaskStatus.TO_DO,
    )
    tasks.list_tasks.return_value = SimpleNamespace(items=[task], total=1)
    tasks.get_task.return_value = task
    registry = build_agent_registry()[1]
    executor = RecordingToolExecutor(
        transaction_factory=factory,
        tool_registry=registry,
        backend=WorkToolExecutor(
            actor_resolver=resolver,
            tool_registry=registry,
            task_service=tasks,
            project_service=AsyncMock(),
            planning_service=AsyncMock(),
            evidence_transactions=factory,
        ),
    )
    identity = ActorReference(
        organization_id=actor.organization_id, membership_id=actor.membership_id
    )
    saved = await executor.execute(
        ToolExecutionRequest(
            agent_run_id=previous,
            actor=identity,
            tool_id="work.read_project_tasks",
            tool_version="1.0.0",
            typed_input={"project_id": str(project)},
            call_id="read",
            idempotency_key="read",
        )
    )
    assert saved.status == "SUCCEEDED" and len(saved.evidence) == 1
    request = ToolExecutionRequest(
        agent_run_id=current,
        actor=identity,
        tool_id="work.recall_evidence",
        tool_version="1.0.0",
        typed_input={"scope_type": "PROJECT", "scope_id": str(project), "resource_type": "TASK"},
        call_id="recall",
        idempotency_key="recall",
    )
    recalled = await executor.execute(request)
    assert recalled.status == "SUCCEEDED"

    async def lookup(
        who: AuthenticatedActor, child: UUID = current
    ) -> list[tuple[UUID, frozenset[str]]]:
        async with factory(who) as tx:
            rows = await tx.repository.recent_work_reads(actor=who, agent_run_id=child)
            return [(row.id, retained) for row, retained in rows]

    assert not await lookup(h.peer)
    assert not await lookup(h.foreign)
    assert not await lookup(actor, previous)
    if source == "other_conversation":
        assert not await lookup(actor) and not recalled.evidence
        return
    assert await lookup(actor) == [(observation, frozenset({"kept"}))]
    assert recalled.evidence == saved.evidence
    assert tasks.list_tasks.await_count == 1
    task.version += 1
    replay = await executor.execute(request)
    assert replay.status == "SUCCEEDED" and not replay.evidence
    expired = get_settings().model_copy(update={"ai_raw_context_retention_days": 0})
    monkeypatch.setattr(
        "app.modules.feedback.adapters.payload_repository.get_settings", lambda: expired
    )
    assert not await lookup(actor)
