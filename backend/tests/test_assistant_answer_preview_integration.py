"""Verify the draft path against PostgreSQL authority and a dedicated Redis instance."""

import asyncio
import os
from collections.abc import AsyncGenerator
from contextlib import aclosing
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from pydantic import SecretStr

from app.core.config import Settings
from app.core.database import create_session_factory
from app.modules.assistant.adapters.transaction import PostgreSQLAssistantTransactionFactory
from app.modules.assistant.application.answer_preview import AnswerPreviewFrame
from app.modules.assistant.application.event_service import AssistantEventService
from app.modules.identity.adapters.auth_repository import SqlAlchemyAuthTransactionFactory
from app.modules.identity.application.current_actor_service import CurrentActorService
from app.modules.optimization.adapters.redis_runtime import create_redis_runtime
from tests.retrieval_fixtures import RetrievalHarness, pytestmark, retrieval_harness

__all__ = ["pytestmark", "retrieval_harness"]


async def read_sse_event(stream: AsyncGenerator[str], event_type: str) -> str:
    async with asyncio.timeout(10):
        async for frame in stream:
            if f"event: {event_type}\n" in frame:
                return frame
    raise AssertionError("event stream ended")


@pytest.mark.asyncio
@pytest.mark.skipif(os.getenv("RUN_REDIS_INTEGRATION") != "1", reason="requires owned Redis")
async def test_preview_is_live_only_and_retracted_when_the_job_lease_changes(
    retrieval_harness: RetrievalHarness,
) -> None:
    h = retrieval_harness
    job = h.job
    await h.sql(
        """
        INSERT INTO orchestration_runtime_states
          (organization_id, orchestration_run_id, conversation_id, turn_id, membership_id,
           driver, schema_version, driver_version, prompt_version, catalog_fingerprint,
           agent_version, fence, lease_id, lease_job_id, lease_job_attempt,
           lease_owner, lease_until)
        VALUES
          (:org, :run, :conversation, :turn, :member, 'tool_loop', '2.0', 'test', 'test', 'test',
           '2.0.0', 1, :lease, :job, 1, 'retrieve-test', clock_timestamp() + interval '2 minutes')
        """,
        {
            "org": job.organization_id,
            "run": job.orchestration_run_id,
            "conversation": job.conversation_id,
            "turn": job.turn_id,
            "member": job.requester_membership_id,
            "lease": uuid4(),
            "job": job.id,
        },
    )
    runtime = create_redis_runtime(
        Settings(
            environment="test",
            assistant_answer_preview_enabled=True,
            redis_wakeup_enabled=True,
            redis_url=SecretStr(os.environ["REDIS_TEST_URL"]),
            redis_namespace="draft-" + uuid4().hex[:20],
        )
    )
    preview = runtime.answer_preview
    assert preview is not None
    sessions = create_session_factory(h.engine)
    transactions = PostgreSQLAssistantTransactionFactory(sessions, wakeup=runtime.wakeup)
    service = AssistantEventService(
        transaction_factory=transactions,
        actors=CurrentActorService(SqlAlchemyAuthTransactionFactory(sessions)),
        wakeup=runtime.wakeup,
        preview=preview,
        heartbeat_seconds=0.1,
    )
    frame = AnswerPreviewFrame(
        organization_id=job.organization_id,
        membership_id=job.requester_membership_id,
        conversation_id=job.conversation_id,
        turn_id=job.turn_id,
        orchestration_run_id=job.orchestration_run_id,
        job_id=job.id,
        job_attempt=1,
        fence=1,
        attempt_id=uuid4(),
        offset=0,
        expires_at=datetime.now(UTC) + timedelta(seconds=30),
        kind="append",
        block_index=0,
        text="temporary-only-123",
    )
    delta = "assistant.turn.delta.v1"
    try:
        async with aclosing(
            service.stream(actor=h.actor, conversation_id=job.conversation_id, after_sequence=0)
        ) as owner:
            assert (await anext(owner)).startswith(": heartbeat")
            receiver = asyncio.create_task(read_sse_event(owner, delta))
            for _ in range(30):
                await preview.publish(frame)
                await asyncio.sleep(0.02)
                if receiver.done():
                    break
            live = await receiver
            assert "temporary-only-123" in live and not live.startswith("id:")
            for actor in (h.peer, h.foreign):
                async with aclosing(
                    service.stream(
                        actor=actor, conversation_id=job.conversation_id, after_sequence=0
                    )
                ) as other:
                    assert await anext(other, None) is None

            await h.sql(
                "UPDATE orchestration_runtime_states SET fence=2 WHERE orchestration_run_id=:run",
                {"run": job.orchestration_run_id},
            )
            assert await preview.publish(frame.model_copy(update={"offset": 1, "text": "stale"}))
            aborted = await read_sse_event(owner, delta)
            assert '"kind":"abort"' in aborted and "stale" not in aborted

            await preview.aclose()
            async with transactions(h.actor) as transaction:
                await transaction.repository.append_assistant_blocks(
                    job=job,
                    blocks=({"kind": "text", "text": "Verified canonical"},),
                    dedupe_key="canonical",
                )
                await transaction.commit()
            durable = await read_sse_event(owner, "assistant.turn.response.v1")
            assert durable.startswith("id: 1\n")
            assert await service.replay(
                actor=h.actor, conversation_id=job.conversation_id, after_sequence=0
            ) == [durable]
            assert (
                await service.replay(
                    actor=h.actor, conversation_id=job.conversation_id, after_sequence=1
                )
                == []
            )
            async with transactions(h.actor) as transaction:
                snapshot = await transaction.repository.get_conversation_snapshot(
                    actor=h.actor, conversation_id=job.conversation_id
                )
            assert snapshot is not None
            assert snapshot.messages[-1].content_blocks == (
                {"kind": "text", "text": "Verified canonical"},
            )
            assert "temporary-only-123" not in str(snapshot.messages)
    finally:
        await runtime.aclose()
