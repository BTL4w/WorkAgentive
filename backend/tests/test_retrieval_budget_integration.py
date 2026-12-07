"""Paid attempts reserve once, clamp to parent scope, and survive crash/reclaim."""

import asyncio
from uuid import uuid4

import pytest

from tests.retrieval_fixtures import RetrievalHarness, pytestmark, retrieval_harness

__all__ = ["pytestmark", "retrieval_harness"]


async def _enable_tool_loop(h: RetrievalHarness) -> None:
    import json

    from work_management_ai.runtime.manifests import (
        canonical_manifest_fingerprint,
        load_agent_manifest_resource,
    )

    manifest = load_agent_manifest_resource("work_management_ai.agents.retrieve", "agent.v2.yaml")
    budget = manifest.runtime.model_dump(mode="json")
    await h.sql(
        "UPDATE orchestration_runs SET budget=CAST(:budget AS jsonb) WHERE id=:id",
        {"id": h.orchestration_id, "budget": json.dumps({**budget, "timeout_seconds": 180})},
    )
    await h.sql(
        "UPDATE agent_runs SET agent_version='1.2.0',manifest_fingerprint=:fingerprint,"
        "capability='orchestration.goal',typed_input=jsonb_build_object('source_turn_ref',"
        "(SELECT turn_id FROM orchestration_runs WHERE id=:parent)),"
        "budget=CAST(:budget AS jsonb) WHERE id=:id",
        {
            "id": h.run_id,
            "parent": h.orchestration_id,
            "fingerprint": canonical_manifest_fingerprint(manifest),
            "budget": json.dumps(budget),
        },
    )


@pytest.mark.asyncio
async def test_tool_loop_queries_follow_model_steps_and_get_separate_provider_deadlines(
    retrieval_harness: RetrievalHarness,
) -> None:
    from datetime import timedelta

    from app.modules.retrieval.domain.models import PublicSearchRequest, RetrievalPolicyError

    h = retrieval_harness
    await _enable_tool_loop(h)
    await h.sql(
        "UPDATE agent_runs SET started_at=started_at-interval '9 seconds' WHERE id=:id",
        {"id": h.run_id},
    )
    service = h.service()
    state = await service.start_run(h.actor, h.run_id, h.lease())
    assert state.caps["model_attempts"] == 5
    assert state.caps["queries"] == 3
    assert state.deadline == state.started_at + timedelta(seconds=40)
    request = PublicSearchRequest("community planning publications")
    with pytest.raises(RetrievalPolicyError, match="PUBLIC_QUERY_PROVENANCE_REQUIRED"):
        await service.reserve_attempt(
            h.actor, h.run_id, "initial", 1, "SEARCH", lease=h.lease(), request=request
        )
    attempt = await service.reserve_attempt(
        h.actor, h.run_id, "step:1", 1, "MODEL", lease=h.lease(), token_bounds=(1500, 800)
    )
    await service.record_attempt_result(
        h.actor,
        attempt,
        lease=h.lease(),
        metadata={"safe_code": "MODEL_TIMEOUT", "retryable": True},
    )
    with pytest.raises(RetrievalPolicyError, match="PUBLIC_QUERY_PROVENANCE_REQUIRED"):
        await service.reserve_attempt(
            h.actor, h.run_id, "initial", 1, "SEARCH", lease=h.lease(), request=request
        )
    retry = await service.reserve_attempt(
        h.actor, h.run_id, "step:1", 2, "MODEL", lease=h.lease(), token_bounds=(1500, 800)
    )
    await service.record_attempt_result(h.actor, retry, lease=h.lease(), metadata={})
    first = await service.reserve_attempt(
        h.actor, h.run_id, "initial", 1, "SEARCH", lease=h.lease(), request=request
    )
    assert first.deadline > state.started_at + timedelta(seconds=16)
    await service.authorize(h.actor, first, request)
    await service.record_attempt_result(h.actor, first, lease=h.lease(), metadata={})

    refined = PublicSearchRequest("municipal planning guidelines")
    second = await service.reserve_attempt(
        h.actor, h.run_id, "refined", 1, "SEARCH", lease=h.lease(), request=refined
    )
    assert first.deadline < second.deadline <= state.deadline
    await service.authorize(h.actor, second, refined)
    await service.record_attempt_result(h.actor, second, lease=h.lease(), metadata={})

    await service.reserve_attempt(
        h.actor, h.run_id, "last", 1, "SEARCH", lease=h.lease(), request=refined
    )
    with pytest.raises(RetrievalPolicyError, match="RETRIEVAL_BUDGET_EXCEEDED"):
        await service.reserve_attempt(
            h.actor, h.run_id, "overflow", 1, "SEARCH", lease=h.lease(), request=refined
        )


@pytest.mark.asyncio
async def test_tool_loop_protects_dynamic_queries_and_rejects_unproven_urls(
    retrieval_harness: RetrievalHarness,
) -> None:
    import json

    from app.modules.retrieval.domain.models import (
        PublicPageRequest,
        PublicSearchRequest,
        RetrievalPolicyError,
    )
    from app.modules.retrieval.domain.public_urls import validate_public_url

    h = retrieval_harness
    await _enable_tool_loop(h)
    await h.sql(
        "UPDATE assistant_messages SET content_blocks=CAST(:body AS jsonb) WHERE id=:id",
        {
            "id": h.message_id,
            "body": json.dumps(
                [
                    {
                        "kind": "text",
                        "text": "Choose a source from https://example.org/one "
                        "https://example.org/two https://example.org/three "
                        "https://example.org/guide",
                    }
                ]
            ),
        },
    )
    await h.sql(
        "INSERT INTO projects(id,organization_id,name,created_by_membership_id,"
        "updated_by_membership_id) VALUES(:id,:org,'Project Alpha',:member,:member)",
        {"id": uuid4(), "org": h.actor.organization_id, "member": h.actor.membership_id},
    )
    service = h.service()
    await service.start_run(h.actor, h.run_id, h.lease())
    attempt = await service.reserve_attempt(
        h.actor, h.run_id, "step:1", 1, "MODEL", lease=h.lease(), token_bounds=(1000, 500)
    )
    await service.record_attempt_result(h.actor, attempt, lease=h.lease(), metadata={})
    with pytest.raises(RetrievalPolicyError, match="PUBLIC_QUERY_PROTECTED_VALUE"):
        await service.reserve_attempt(
            h.actor,
            h.run_id,
            "private",
            1,
            "SEARCH",
            lease=h.lease(),
            request=PublicSearchRequest("public guide to Project Alpha"),
        )
    with pytest.raises(RetrievalPolicyError, match="PUBLIC_URL_PROVENANCE_REQUIRED"):
        await service.reserve_attempt(
            h.actor,
            h.run_id,
            "injected",
            1,
            "PAGE_READ",
            lease=h.lease(),
            request=PublicPageRequest(validate_public_url("https://evil.example/injected")),
        )
    explicit = PublicPageRequest(validate_public_url("https://example.org/guide"))
    receipt = await service.reserve_attempt(
        h.actor, h.run_id, "explicit", 1, "PAGE_READ", lease=h.lease(), request=explicit
    )
    await service.authorize(h.actor, receipt, explicit)


@pytest.mark.asyncio
async def test_tool_loop_records_provider_timeout_without_refunding_or_reopening_receipt(
    retrieval_harness: RetrievalHarness,
) -> None:
    from datetime import UTC, datetime

    from app.modules.retrieval.domain.models import PublicSearchRequest, RetrievalPolicyError

    h = retrieval_harness
    await _enable_tool_loop(h)
    service = h.service()
    await service.start_run(h.actor, h.run_id, h.lease())
    decision = await service.reserve_attempt(
        h.actor, h.run_id, "step:1", 1, "MODEL", lease=h.lease(), token_bounds=(1000, 500)
    )
    await service.record_attempt_result(h.actor, decision, lease=h.lease(), metadata={})
    request = PublicSearchRequest("public planning")
    receipt = await service.reserve_attempt(
        h.actor, h.run_id, "timeout", 1, "SEARCH", lease=h.lease(), request=request
    )
    await service.authorize(h.actor, receipt, request)
    await asyncio.sleep(max(0, (receipt.deadline - datetime.now(UTC)).total_seconds()))
    with pytest.raises(RetrievalPolicyError, match="RETRIEVAL_DEADLINE_EXCEEDED"):
        await service.authorize(h.actor, receipt, request)
    with pytest.raises(RetrievalPolicyError, match="RETRIEVAL_DEADLINE_EXCEEDED"):
        await service.record_attempt_result(h.actor, receipt, lease=h.lease(), metadata={})
    assert not await service.record_attempt_result(
        h.actor,
        receipt,
        lease=h.lease(),
        metadata={"safe_code": "RETRIEVAL_TIMEOUT", "provider_requests": 1, "retryable": True},
    )
    state = await service.start_run(h.actor, h.run_id, h.lease())
    assert state.reserved["provider_requests"] == 1
    assert (
        await h.sql(
            "SELECT status FROM retrieval_attempt_reservations WHERE id=:id",
            {"id": receipt.id},
        )
    ).scalar_one() == "COMPLETED"


@pytest.mark.asyncio
@pytest.mark.parametrize("elapsed", [False, True], ids=["within-deadline", "elapsed-deadline"])
async def test_reclaimed_job_revalidates_completed_tool_loop_without_renewing_budget(
    retrieval_harness: RetrievalHarness, monkeypatch: pytest.MonkeyPatch, elapsed: bool
) -> None:
    from datetime import datetime

    from app.modules.retrieval.application import budget_service
    from app.modules.retrieval.domain.models import RetrievalPolicyError
    from tests.test_retrieval_replay_integration import executor_parts
    from work_management_ai.runtime.contracts import ActorReference, ToolExecutionRequest

    h = retrieval_harness
    await _enable_tool_loop(h)
    service = h.service()
    original = await service.start_run(h.actor, h.run_id, h.lease())
    decision = await service.reserve_attempt(
        h.actor, h.run_id, "step:1", 1, "MODEL", lease=h.lease(), token_bounds=(1000, 500)
    )
    await service.record_attempt_result(h.actor, decision, lease=h.lease(), metadata={})
    executor, _ = executor_parts(h)
    result = await executor.execute(
        ToolExecutionRequest(
            agent_run_id=h.run_id,
            tool_id="web.search",
            tool_version="1.0.0",
            call_id="reclaim-source",
            actor=ActorReference(
                organization_id=h.actor.organization_id, membership_id=h.actor.membership_id
            ),
            typed_input={"query": "public planning"},
            idempotency_key="retrieve:reclaim-source",
        )
    )
    assert result.status == "SUCCEEDED", result.safe_error_code
    source = result.evidence[0]
    assert source.fingerprint is not None

    await h.sql(
        "UPDATE assistant_jobs SET attempt_count=2,locked_by='new-worker' WHERE id=:id",
        {"id": h.job_id},
    )
    new_lease = h.lease("new-worker", 2)
    with pytest.raises(RetrievalPolicyError, match="RETRIEVAL_JOB_CLAIM_LOST"):
        await service.validate_run(h.actor, h.run_id, new_lease, allow_terminal=True)
    await h.sql(
        "UPDATE agent_runs SET status='COMPLETED',completed_at=clock_timestamp() WHERE id=:id",
        {"id": h.run_id},
    )
    if elapsed:

        def elapsed_deadline(_scope: object, _budget: object) -> datetime:
            return original.started_at

        monkeypatch.setattr(budget_service, "_run_deadline", elapsed_deadline)
    await service.validate_run(
        h.actor, h.run_id, new_lease, allow_terminal=True, expected_agent_version="1.2.0"
    )
    evidence = await service.load_evidence(
        h.actor,
        (source.resource_id,),
        expected_hashes=(source.fingerprint,),
        lease=new_lease,
        expected_run_id=h.run_id,
    )
    assert evidence[0].id == source.resource_id
    with pytest.raises(RetrievalPolicyError, match="RETRIEVAL_RUN_STOPPED"):
        await service.reserve_attempt(h.actor, h.run_id, "new-tool", 1, "TOOL", lease=new_lease)
    state = (
        await h.sql(
            "SELECT job_attempt, deadline, fencing_token FROM retrieval_run_budgets "
            "WHERE agent_run_id=:id",
            {"id": h.run_id},
        )
    ).one()
    assert tuple(state) == (1, original.deadline, original.fencing_token)


@pytest.mark.parametrize(
    ("kind", "maximum", "bounds"),
    [
        ("SEARCH", 2, (0, 0)),
        ("PAGE_READ", 3, (0, 0)),
        ("TOOL", 8, (0, 0)),
        ("NODE", 12, (0, 0)),
        ("MODEL", 2, (6000, 1600)),
    ],
)
@pytest.mark.asyncio
async def test_hard_caps_deny_next_attempt_before_io(
    retrieval_harness: RetrievalHarness,
    kind: str,
    maximum: int,
    bounds: tuple[int, int],
) -> None:
    from app.modules.retrieval.domain.models import (
        PublicPageRequest,
        PublicSearchRequest,
        RetrievalPolicyError,
    )
    from app.modules.retrieval.domain.public_urls import validate_public_url

    h = retrieval_harness
    service = h.service()
    await service.start_run(h.actor, h.run_id, h.lease())
    request = (
        PublicSearchRequest("public planning")
        if kind == "SEARCH"
        else (
            PublicPageRequest(validate_public_url("https://example.org/guide"))
            if kind == "PAGE_READ"
            else None
        )
    )
    for index in range(maximum):
        await service.reserve_attempt(
            h.actor,
            h.run_id,
            str(index),
            1,
            kind,
            lease=h.lease(),
            request=request,
            token_bounds=bounds,
        )
    with pytest.raises(RetrievalPolicyError, match="BUDGET"):
        await service.reserve_attempt(
            h.actor,
            h.run_id,
            "over",
            1,
            kind,
            lease=h.lease(),
            request=request,
            token_bounds=bounds,
        )


@pytest.mark.parametrize("bounds", [(12001, 1), (1, 1601)])
@pytest.mark.asyncio
async def test_token_reservations_cannot_exceed_manifest(
    retrieval_harness: RetrievalHarness,
    bounds: tuple[int, int],
) -> None:
    from app.modules.retrieval.domain.models import RetrievalPolicyError

    h = retrieval_harness
    service = h.service()
    await service.start_run(h.actor, h.run_id, h.lease())
    with pytest.raises(RetrievalPolicyError, match="BUDGET"):
        await service.reserve_attempt(
            h.actor, h.run_id, "model", 1, "MODEL", lease=h.lease(), token_bounds=bounds
        )


@pytest.mark.asyncio
async def test_lower_parent_remaining_budget_is_authoritative(
    retrieval_harness: RetrievalHarness,
) -> None:
    from app.modules.retrieval.domain.models import RetrievalPolicyError

    h = retrieval_harness
    await h.sql(
        ("UPDATE orchestration_runs SET usage=jsonb_set(usage,'{tool_calls}','15') WHERE id=:id"),
        {"id": h.orchestration_id},
    )
    service = h.service()
    state = await service.start_run(h.actor, h.run_id, h.lease())
    assert state.caps["tool_calls"] == 1
    await service.reserve_attempt(h.actor, h.run_id, "tool-1", 1, "TOOL", lease=h.lease())
    with pytest.raises(RetrievalPolicyError, match="BUDGET"):
        await service.reserve_attempt(h.actor, h.run_id, "tool-2", 1, "TOOL", lease=h.lease())


@pytest.mark.asyncio
async def test_concurrent_same_paid_operation_reserves_once(
    retrieval_harness: RetrievalHarness,
) -> None:
    from app.modules.retrieval.domain.models import PublicSearchRequest, RetrievalPolicyError

    h = retrieval_harness
    service = h.service()
    await service.start_run(h.actor, h.run_id, h.lease())
    outcomes = await asyncio.gather(
        *(
            service.reserve_attempt(
                h.actor,
                h.run_id,
                "same",
                1,
                "SEARCH",
                lease=h.lease(),
                request=PublicSearchRequest("public planning"),
            )
            for _ in range(2)
        ),
        return_exceptions=True,
    )
    assert sum(isinstance(item, RetrievalPolicyError) for item in outcomes) == 1
    state = await service.start_run(h.actor, h.run_id, h.lease())
    assert state.reserved["provider_requests"] == 1


@pytest.mark.asyncio
async def test_crash_reclaim_keeps_deadline_counters_and_unknown_charge(
    retrieval_harness: RetrievalHarness,
) -> None:
    from app.modules.retrieval.domain.models import PublicSearchRequest, RetrievalPolicyError

    h = retrieval_harness
    service = h.service()
    before = await service.start_run(h.actor, h.run_id, h.lease())
    receipt = await service.reserve_attempt(
        h.actor,
        h.run_id,
        "paid",
        1,
        "SEARCH",
        lease=h.lease(),
        request=PublicSearchRequest("public planning"),
    )
    await h.sql(
        "UPDATE assistant_jobs SET attempt_count=2,locked_by='new-worker' WHERE id=:id",
        {"id": h.job_id},
    )
    after = await service.start_run(h.actor, h.run_id, h.lease("new-worker", 2))
    assert after.deadline == before.deadline
    assert after.reserved["provider_requests"] == 1
    assert after.fencing_token != receipt.fencing_token
    states = await h.sql(
        "SELECT status FROM retrieval_attempt_reservations WHERE agent_run_id=:id", {"id": h.run_id}
    )
    assert states.scalar_one() == "UNKNOWN"
    with pytest.raises(RetrievalPolicyError, match="UNKNOWN"):
        await service.reserve_attempt(
            h.actor,
            h.run_id,
            "retry",
            1,
            "SEARCH",
            lease=h.lease("new-worker", 2),
            request=PublicSearchRequest("public planning"),
        )
    with pytest.raises(RetrievalPolicyError):
        await service.record_attempt_result(h.actor, receipt, lease=h.lease(), metadata={})


@pytest.mark.asyncio
async def test_expired_run_never_resets_its_wall_budget(
    retrieval_harness: RetrievalHarness,
) -> None:
    from app.modules.retrieval.domain.models import RetrievalPolicyError

    h = retrieval_harness
    service = h.service()
    await service.start_run(h.actor, h.run_id, h.lease())
    # Move the original run start backward before creating a second fresh child budget.
    await h.sql(
        ("UPDATE agent_runs SET started_at=clock_timestamp()-interval '26 seconds' WHERE id=:id"),
        {"id": h.run_id},
    )
    with pytest.raises(RetrievalPolicyError, match="DEADLINE"):
        await service.reserve_attempt(h.actor, h.run_id, "node", 1, "NODE", lease=h.lease())


@pytest.mark.asyncio
async def test_model_cannot_expand_public_query_scope(retrieval_harness: RetrievalHarness) -> None:
    from app.modules.retrieval.domain.models import PublicSearchRequest, RetrievalPolicyError

    h = retrieval_harness
    service = h.service()
    await service.start_run(h.actor, h.run_id, h.lease())
    with pytest.raises(RetrievalPolicyError, match="PROVENANCE"):
        await service.reserve_attempt(
            h.actor,
            h.run_id,
            str(uuid4()),
            1,
            "SEARCH",
            lease=h.lease(),
            request=PublicSearchRequest("private project strategy"),
        )


@pytest.mark.asyncio
async def test_provider_receipt_uses_shared_retrieval_deadline(
    retrieval_harness: RetrievalHarness,
) -> None:
    from datetime import timedelta

    from app.modules.retrieval.domain.models import PublicSearchRequest

    h = retrieval_harness
    service = h.service()
    state = await service.start_run(h.actor, h.run_id, h.lease())
    receipt = await service.reserve_attempt(
        h.actor,
        h.run_id,
        "search",
        1,
        "SEARCH",
        lease=h.lease(),
        request=PublicSearchRequest("public planning"),
    )
    assert receipt.deadline <= state.started_at + timedelta(seconds=8)


@pytest.mark.asyncio
async def test_lower_per_attempt_output_cap_is_not_ignored(
    retrieval_harness: RetrievalHarness,
) -> None:
    from app.modules.retrieval.domain.models import RetrievalPolicyError

    h = retrieval_harness
    await h.sql(
        "UPDATE agent_runs SET typed_input=jsonb_set(typed_input,'{limits}',CAST(:limits "
        "AS jsonb)) WHERE id=:id",
        {"id": h.run_id, "limits": '{"max_output_tokens_per_attempt": 100}'},
    )
    service = h.service()
    await service.start_run(h.actor, h.run_id, h.lease())
    with pytest.raises(RetrievalPolicyError, match="BUDGET"):
        await service.reserve_attempt(
            h.actor, h.run_id, "model", 1, "MODEL", lease=h.lease(), token_bounds=(1000, 101)
        )


@pytest.mark.asyncio
async def test_observed_overrun_is_retained_and_blocks_future_paid_io(
    retrieval_harness: RetrievalHarness,
) -> None:
    from app.modules.retrieval.domain.models import RetrievalPolicyError

    h = retrieval_harness
    service = h.service()
    await service.start_run(h.actor, h.run_id, h.lease())
    receipt = await service.reserve_attempt(
        h.actor, h.run_id, "model", 1, "MODEL", lease=h.lease(), token_bounds=(100, 100)
    )
    with pytest.raises(RetrievalPolicyError, match="USAGE_EXCEEDED"):
        await service.record_attempt_result(
            h.actor, receipt, lease=h.lease(), metadata={"input_tokens": 101, "output_tokens": 10}
        )
    row = (
        await h.sql(
            "SELECT status,result_metadata FROM retrieval_attempt_reservations WHERE id=:id",
            {"id": receipt.id},
        )
    ).one()
    assert row.status == "UNKNOWN" and row.result_metadata["input_tokens"] == 101
    with pytest.raises(RetrievalPolicyError, match="UNKNOWN"):
        await service.reserve_attempt(
            h.actor, h.run_id, "another", 1, "MODEL", lease=h.lease(), token_bounds=(100, 100)
        )


@pytest.mark.asyncio
async def test_ninth_provider_request_is_denied_even_with_retry_room(
    retrieval_harness: RetrievalHarness,
) -> None:
    from app.modules.retrieval.domain.models import (
        PublicPageRequest,
        PublicSearchRequest,
        RetrievalPolicyError,
    )
    from app.modules.retrieval.domain.public_urls import validate_public_url

    h = retrieval_harness
    service = h.service()
    await service.start_run(h.actor, h.run_id, h.lease())
    for index in range(4):
        kind = "SEARCH" if index < 2 else "PAGE_READ"
        request = (
            PublicSearchRequest("public planning")
            if index < 2
            else PublicPageRequest(validate_public_url("https://example.org/guide"))
        )
        first = await service.reserve_attempt(
            h.actor, h.run_id, str(index), 1, kind, lease=h.lease(), request=request
        )
        await service.authorize(h.actor, first, request)
        await service.record_attempt_result(
            h.actor,
            first,
            lease=h.lease(),
            metadata={"retryable": True, "safe_code": "PROVIDER_TIMEOUT"},
        )
        second = await service.reserve_attempt(
            h.actor, h.run_id, str(index), 2, kind, lease=h.lease(), request=request
        )
        await service.authorize(h.actor, second, request)
        await service.record_attempt_result(h.actor, second, lease=h.lease(), metadata={})
    with pytest.raises(RetrievalPolicyError, match="BUDGET"):
        await service.reserve_attempt(
            h.actor,
            h.run_id,
            "ninth",
            1,
            "PAGE_READ",
            lease=h.lease(),
            request=PublicPageRequest(validate_public_url("https://example.org/guide")),
        )


@pytest.mark.asyncio
async def test_receipt_cannot_authorize_changed_request_or_dispatch_twice(
    retrieval_harness: RetrievalHarness,
) -> None:
    from app.modules.retrieval.domain.models import PublicSearchRequest, RetrievalPolicyError

    h = retrieval_harness
    service = h.service()
    await service.start_run(h.actor, h.run_id, h.lease())
    query = PublicSearchRequest("public planning")
    receipt = await service.reserve_attempt(
        h.actor, h.run_id, "paid", 1, "SEARCH", lease=h.lease(), request=query
    )
    with pytest.raises(RetrievalPolicyError, match="RECEIPT"):
        await service.authorize(h.actor, receipt, PublicSearchRequest("public planning", limit=1))
    await service.authorize(h.actor, receipt, query)
    with pytest.raises(RetrievalPolicyError, match="IN_PROGRESS"):
        await service.authorize(h.actor, receipt, query)


@pytest.mark.parametrize("blocker", ["orchestration_runs", "assistant_jobs"])
@pytest.mark.asyncio
async def test_authorization_waits_for_execution_locks_before_budget_lock(
    retrieval_harness: RetrievalHarness,
    blocker: str,
) -> None:
    from sqlalchemy import text

    from app.modules.retrieval.domain.models import PublicSearchRequest

    h = retrieval_harness
    service = h.service()
    await service.start_run(h.actor, h.run_id, h.lease())
    request = PublicSearchRequest("public planning")
    receipt = await service.reserve_attempt(
        h.actor,
        h.run_id,
        "lock-order",
        1,
        "SEARCH",
        lease=h.lease(),
        request=request,
    )
    authorization = None
    try:
        async with h.engine.begin() as connection:
            holder = await connection.scalar(text("SELECT pg_backend_pid()"))
            await connection.execute(
                text(f"SELECT id FROM {blocker} WHERE id=:id FOR UPDATE"),
                {"id": h.orchestration_id if blocker == "orchestration_runs" else h.job_id},
            )
            authorization = asyncio.create_task(service.authorize(h.actor, receipt, request))
            waiting = 0
            for _ in range(100):
                waiting = (
                    await h.sql(
                        "SELECT count(*) FROM pg_stat_activity "
                        "WHERE :holder=ANY(pg_blocking_pids(pid))",
                        {"holder": holder},
                    )
                ).scalar_one()
                if waiting:
                    break
                await asyncio.sleep(0.01)
            assert waiting, "authorization should be waiting for the held execution row"
            # Execution/finalization already owns that row. It must still be able to
            # lock the budget; otherwise authorization introduces an inverted order.
            await connection.execute(
                text(
                    "SELECT * FROM retrieval_run_budgets WHERE agent_run_id=:run FOR UPDATE NOWAIT"
                ),
                {"run": h.run_id},
            )
        await authorization
    finally:
        if authorization is not None and not authorization.done():
            authorization.cancel()
            await asyncio.gather(authorization, return_exceptions=True)


@pytest.mark.asyncio
async def test_operational_accounting_keeps_hashes_without_public_query_copies(
    retrieval_harness: RetrievalHarness,
) -> None:
    from app.modules.retrieval.domain.models import PublicSearchRequest, RetrievalPolicyError

    h = retrieval_harness
    service = h.service()
    await service.start_run(h.actor, h.run_id, h.lease())
    receipt = await service.reserve_attempt(
        h.actor,
        h.run_id,
        "safe-query",
        1,
        "SEARCH",
        lease=h.lease(),
        request=PublicSearchRequest("public planning"),
    )
    with pytest.raises(RetrievalPolicyError):
        await service.record_attempt_result(
            h.actor, receipt, lease=h.lease(), metadata={"raw_error": "secret-provider-error"}
        )
    for table in ("retrieval_run_budgets", "retrieval_attempt_reservations"):
        rows = await h.sql(
            f"SELECT to_jsonb(row)::text FROM {table} row WHERE agent_run_id=:id", {"id": h.run_id}
        )
        serialized = " ".join(row[0] for row in rows)
        assert "public planning" not in serialized
        assert "https://example.org/guide" not in serialized
        assert "secret-provider-error" not in serialized
    audit = await h.sql(
        "SELECT reason_data::text FROM audit_events WHERE organization_id=:org",
        {"org": h.actor.organization_id},
    )
    assert "secret-provider-error" not in " ".join(row[0] for row in audit)


@pytest.mark.parametrize(
    ("limits", "first", "second"),
    [
        ({}, (8000, 100), (5000, 100)),
        ({"max_output_tokens": 2500}, (100, 1600), (100, 1000)),
    ],
)
@pytest.mark.asyncio
async def test_cumulative_tokens_are_enforced_before_second_model_attempt(
    retrieval_harness: RetrievalHarness,
    limits: dict[str, int],
    first: tuple[int, int],
    second: tuple[int, int],
) -> None:
    import json

    from app.modules.retrieval.domain.models import RetrievalPolicyError

    h = retrieval_harness
    await h.sql(
        "UPDATE agent_runs SET typed_input=typed_input||CAST(:input AS jsonb) WHERE id=:id",
        {"id": h.run_id, "input": json.dumps({"limits": limits})},
    )
    service = h.service()
    await service.start_run(h.actor, h.run_id, h.lease())
    await service.reserve_attempt(
        h.actor, h.run_id, "first-model", 1, "MODEL", lease=h.lease(), token_bounds=first
    )
    with pytest.raises(RetrievalPolicyError, match="BUDGET"):
        await service.reserve_attempt(
            h.actor, h.run_id, "second-model", 1, "MODEL", lease=h.lease(), token_bounds=second
        )


@pytest.mark.asyncio
async def test_unknown_parent_usage_is_not_assumed_zero(
    retrieval_harness: RetrievalHarness,
) -> None:
    from app.modules.retrieval.domain.models import RetrievalPolicyError

    h = retrieval_harness
    await h.sql("UPDATE orchestration_runs SET usage='{}' WHERE id=:id", {"id": h.orchestration_id})
    with pytest.raises(RetrievalPolicyError, match="PARENT_BUDGET_UNAVAILABLE"):
        await h.service().start_run(h.actor, h.run_id, h.lease())
    assert (
        await h.sql(
            "SELECT count(*) FROM retrieval_run_budgets WHERE agent_run_id=:id", {"id": h.run_id}
        )
    ).scalar_one() == 0


@pytest.mark.parametrize("private", [False, True])
@pytest.mark.asyncio
async def test_vietnamese_public_scope_and_private_query_refusal(
    retrieval_harness: RetrievalHarness,
    private: bool,
) -> None:
    import json

    from app.modules.retrieval.domain.models import PublicSearchRequest, RetrievalPolicyError

    h = retrieval_harness
    query = "lập kế hoạch nội bộ" if private else "lập kế hoạch"
    message = f"Nhờ bạn tìm giúp tài liệu nguồn mở về {query} nhé?"
    await h.sql(
        "UPDATE assistant_messages SET content_blocks=CAST(:body AS jsonb) WHERE id=:id",
        {"id": h.message_id, "body": json.dumps([{"kind": "text", "text": message}])},
    )
    await h.sql(
        "UPDATE agent_runs SET typed_input=jsonb_set(typed_input,'{query}',"
        "CAST(:query AS jsonb)) WHERE id=:id",
        {"id": h.run_id, "query": json.dumps(query)},
    )
    service = h.service()
    if private:
        await h.sql(
            "INSERT INTO projects(id,organization_id,name,created_by_membership_id,"
            "updated_by_membership_id) VALUES(:id,:org,:name,:member,:member)",
            {
                "id": uuid4(),
                "org": h.actor.organization_id,
                "member": h.actor.membership_id,
                "name": query,
            },
        )
        with pytest.raises(RetrievalPolicyError, match="PUBLIC_QUERY_PROTECTED_VALUE"):
            await service.start_run(h.actor, h.run_id, h.lease())
    else:
        await service.start_run(h.actor, h.run_id, h.lease())
        receipt = await service.reserve_attempt(
            h.actor,
            h.run_id,
            "vi-query",
            1,
            "SEARCH",
            lease=h.lease(),
            request=PublicSearchRequest(query),
        )
        await service.authorize(h.actor, receipt, PublicSearchRequest(query))


@pytest.mark.asyncio
async def test_claim_expiring_while_waiting_for_parent_cannot_dispatch(
    retrieval_harness: RetrievalHarness,
) -> None:
    from sqlalchemy import text

    from app.modules.retrieval.domain.models import PublicSearchRequest, RetrievalPolicyError

    h = retrieval_harness
    service = h.service()
    await service.start_run(h.actor, h.run_id, h.lease())
    request = PublicSearchRequest("public planning")
    receipt = await service.reserve_attempt(
        h.actor,
        h.run_id,
        "expiring-claim",
        1,
        "SEARCH",
        lease=h.lease(),
        request=request,
    )
    await h.sql(
        "UPDATE assistant_jobs SET lease_until=clock_timestamp()+interval '2 seconds' WHERE id=:id",
        {"id": h.job_id},
    )
    authorization = None
    try:
        async with h.engine.begin() as connection:
            holder = await connection.scalar(text("SELECT pg_backend_pid()"))
            await connection.execute(
                text("SELECT id FROM orchestration_runs WHERE id=:id FOR UPDATE"),
                {"id": h.orchestration_id},
            )
            authorization = asyncio.create_task(service.authorize(h.actor, receipt, request))
            waiting = 0
            for _ in range(100):
                waiting = (
                    await h.sql(
                        "SELECT count(*) FROM pg_stat_activity "
                        "WHERE :holder=ANY(pg_blocking_pids(pid))",
                        {"holder": holder},
                    )
                ).scalar_one()
                if waiting:
                    break
                await asyncio.sleep(0.01)
            assert waiting
            await asyncio.sleep(2.1)
        with pytest.raises(RetrievalPolicyError, match="JOB_CLAIM_LOST"):
            await authorization
        assert (
            await h.sql(
                "SELECT dispatched FROM retrieval_attempt_reservations WHERE id=:id",
                {"id": receipt.id},
            )
        ).scalar_one() is False
    finally:
        if authorization is not None and not authorization.done():
            authorization.cancel()
            await asyncio.gather(authorization, return_exceptions=True)


@pytest.mark.asyncio
async def test_tool_loop_preserves_page_snapshot_after_more_than_eight_search_results(
    retrieval_harness: RetrievalHarness,
) -> None:
    import hashlib
    from dataclasses import replace

    from app.modules.retrieval.adapters.mock import MockRetrievalAdapter
    from app.modules.retrieval.domain.models import PublicSearchRequest, SearchBatch
    from app.modules.retrieval.domain.public_urls import validate_public_url
    from tests.test_retrieval_replay_integration import executor_parts
    from work_management_ai.runtime.contracts import ActorReference, ToolExecutionRequest

    class ManyResults(MockRetrievalAdapter):
        async def search(
            self, request: PublicSearchRequest, *, timeout_seconds: float
        ) -> SearchBatch:
            batch = await super().search(request, timeout_seconds=timeout_seconds)
            prototype = batch.sources[0]
            candidates = [prototype]
            for index in range(4):
                text = f"Public result {index} for {request.query}"
                candidates.append(
                    replace(
                        prototype,
                        url=validate_public_url(f"https://example.org/{index}"),
                        text=text,
                        fingerprint=hashlib.sha256(text.encode()).hexdigest(),
                    )
                )
            return replace(batch, sources=tuple(candidates))

    h = retrieval_harness
    await _enable_tool_loop(h)
    budgets = h.service()
    await budgets.start_run(h.actor, h.run_id, h.lease())
    decision = await budgets.reserve_attempt(
        h.actor, h.run_id, "step:1", 1, "MODEL", lease=h.lease(), token_bounds=(1000, 500)
    )
    await budgets.record_attempt_result(h.actor, decision, lease=h.lease(), metadata={})
    executor, _ = executor_parts(h, ManyResults())
    actor = ActorReference(
        organization_id=h.actor.organization_id, membership_id=h.actor.membership_id
    )
    for index in range(2):
        search = await executor.execute(
            ToolExecutionRequest(
                agent_run_id=h.run_id,
                tool_id="web.search",
                tool_version="1.0.0",
                call_id=f"search:{index}",
                actor=actor,
                typed_input={"query": f"public planning topics {index}"},
                idempotency_key=f"retrieve:search:{index}",
            )
        )
        assert len(search.evidence) == 5

    page = await executor.execute(
        ToolExecutionRequest(
            agent_run_id=h.run_id,
            tool_id="web.read_pages",
            tool_version="1.0.0",
            call_id="page:1",
            actor=actor,
            typed_input={"urls": ["https://example.org/guide"]},
            idempotency_key="retrieve:page:1",
        )
    )
    assert len(page.evidence) == 1
    count = (
        await h.sql(
            "SELECT count(*) FROM retrieval_source_snapshots WHERE agent_run_id=:id",
            {"id": h.run_id},
        )
    ).scalar_one()
    assert count == 11
