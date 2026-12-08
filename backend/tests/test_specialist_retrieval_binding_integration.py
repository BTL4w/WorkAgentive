"""Planning's public evidence child uses its exact persisted ancestry and lease."""

from dataclasses import replace
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

import pytest

from app.core.config import Settings
from app.core.database import create_session_factory
from app.modules.assistant.adapters.agent_runtime import build_agent_registry
from app.modules.assistant.adapters.execution_recorder import PostgreSQLExecutionRecorder
from app.modules.assistant.adapters.transaction import PostgreSQLAssistantTransactionFactory
from app.modules.organization.domain.roles import MembershipRole
from app.modules.retrieval.adapters.transaction import RetrievalActivationPolicy
from app.modules.retrieval.domain.models import (
    PublicPageRequest,
    PublicSearchRequest,
    RetrievalPolicyError,
)
from app.modules.retrieval.domain.public_urls import validate_public_url
from tests.retrieval_fixtures import RetrievalHarness, pytestmark, retrieval_harness
from tests.test_retrieval_replay_integration import executor_parts
from work_management_ai.runtime.contracts import (
    ActorReference,
    AgentBudget,
    AgentHandoff,
    AgentHandoffV2,
    AgentId,
    DelegationBrief,
    ToolExecutionRequest,
)
from work_management_ai.runtime.specialist_retrieval import (
    PLANNING_RESEARCH_MANIFEST,
    specialist_evidence_budget,
    specialist_evidence_input,
)

__all__ = ["pytestmark", "retrieval_harness"]


async def _planning_retrieval(
    h: RetrievalHarness, *, query: str = "public planning"
) -> tuple[PostgreSQLExecutionRecorder, AgentHandoffV2, AgentHandoff]:
    activation = RetrievalActivationPolicy(
        lambda: Settings(
            retrieval_enabled=True, retrieval_provider="mock", retrieval_core_exit_verified=True
        )
    ).context()
    await h.sql("UPDATE memberships SET role='MANAGER' WHERE id=:id", {"id": h.actor.membership_id})
    h.actor = replace(h.actor, role=MembershipRole.MANAGER)
    registry, _ = build_agent_registry(activation=activation)
    registry.register_resource("work_management_ai.agents.planning", PLANNING_RESEARCH_MANIFEST)
    _, validator = executor_parts(h)
    recorder = PostgreSQLExecutionRecorder(
        transaction_factory=PostgreSQLAssistantTransactionFactory(create_session_factory(h.engine)),
        registry=registry,
        actor=h.actor,
        job=h.job,
        activation=activation,
        retrieval_replay_validator=validator,
    )
    root_id = await recorder.ensure_orchestrator_run()
    await h.sql(
        "UPDATE agent_runs SET typed_input=jsonb_build_object('kind', 'CHAT_TURN', 'turn_id', "
        "CAST(:turn AS text)) WHERE id=:id",
        {"id": root_id, "turn": h.job.turn_id},
    )
    scope = ActorReference(
        organization_id=h.actor.organization_id, membership_id=h.actor.membership_id
    )
    receipt = uuid4()
    caller = AgentHandoffV2(
        orchestration_run_id=h.orchestration_id,
        parent_agent_run_id=root_id,
        target_agent_id=AgentId.PLANNING,
        target_agent_version="2.3.0",
        brief=DelegationBrief(objective="Plan training", expected_result="Planning guidance"),
        context_references=(),
        actor=scope,
        source_turn_ref=h.job.turn_id,
        locale="en",
        timezone="UTC",
        budget=AgentBudget(max_iterations=8, max_tool_calls=14, timeout_seconds=120),
        step_id=f"delegate:{receipt}",
        idempotency_key=f"goal-delegate:{receipt}",
    )
    planning = await recorder.start_agent_run(caller)
    child = AgentHandoff(
        orchestration_run_id=h.orchestration_id,
        parent_agent_run_id=planning.id,
        target_agent_id=AgentId.RETRIEVE,
        target_agent_version="1.0.0",
        capability="retrieval.search_web",
        objective="Find public planning evidence",
        typed_input=specialist_evidence_input(query, "en").model_dump(mode="json"),
        context_references=(),
        actor=scope,
        budget=specialist_evidence_budget(),
        step_id="retrieve_evidence",
        idempotency_key=f"specialist-retrieve:{planning.id}",
    )
    return recorder, caller, child


def _search(run_id: UUID, actor: ActorReference) -> ToolExecutionRequest:
    return ToolExecutionRequest(
        agent_run_id=run_id,
        tool_id="web.search",
        tool_version="1.0.0",
        call_id="search-1",
        actor=actor,
        typed_input={"query": "public planning", "limit": 3},
        idempotency_key="retrieve:search-1",
    )


@pytest.mark.asyncio
async def test_nested_child_records_and_reserves_only_the_verbatim_search(
    retrieval_harness: RetrievalHarness,
) -> None:
    h = retrieval_harness
    recorder, caller, child = await _planning_retrieval(h)
    with pytest.raises(RuntimeError, match="AGENT_HANDOFF_SCOPE_MISMATCH"):
        await recorder.start_agent_run(child)
    receipt = await recorder.start_specialist_retrieval(caller, child)
    assert receipt.id == uuid5(NAMESPACE_URL, f"agent-run:{child.idempotency_key}")
    with pytest.raises(RuntimeError, match="AGENT_HANDOFF_SCOPE_MISMATCH"):
        await recorder.start_agent_run(
            child.model_copy(update={"parent_agent_run_id": caller.parent_agent_run_id})
        )
    assert (await recorder.start_specialist_retrieval(caller, child)).existing
    row = (
        await h.sql(
            "SELECT a.parent_agent_run_id, a.typed_input, h.step_id FROM agent_runs a "
            "JOIN agent_handoffs h ON h.id=a.inbound_handoff_id WHERE a.id=:id",
            {"id": receipt.id},
        )
    ).one()
    assert tuple(row) == (child.parent_agent_run_id, child.typed_input, "retrieve_evidence")
    budget = h.service()
    state = await budget.start_run(h.actor, receipt.id, h.lease())
    assert state.caps["queries"] == 1
    assert state.caps["page_reads"] == 0
    assert state.caps["model_attempts"] == 0
    with pytest.raises(RetrievalPolicyError, match="PUBLIC_QUERY_PROVENANCE_REQUIRED"):
        await budget.reserve_attempt(
            h.actor,
            receipt.id,
            "different-case",
            1,
            "SEARCH",
            lease=h.lease(),
            request=PublicSearchRequest("Public planning"),
        )
    with pytest.raises(RetrievalPolicyError, match="PUBLIC_URL_PROVENANCE_REQUIRED"):
        await budget.reserve_attempt(
            h.actor,
            receipt.id,
            "root-url",
            1,
            "PAGE_READ",
            lease=h.lease(),
            request=PublicPageRequest(validate_public_url("https://example.org/guide")),
        )
    executor, _ = executor_parts(h)
    result = await executor.execute(_search(receipt.id, caller.actor))
    assert result.status == "SUCCEEDED", result.safe_error_code
    assert len(result.evidence) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("revoked", ["cancelled", "role", "expired"])
async def test_nested_child_loads_completed_sources_after_deadline_under_new_lease(
    retrieval_harness: RetrievalHarness, revoked: str
) -> None:
    h = retrieval_harness
    recorder, caller, child = await _planning_retrieval(h)
    receipt = await recorder.start_specialist_retrieval(caller, child)
    executor, _ = executor_parts(h)
    result = await executor.execute(_search(receipt.id, caller.actor))
    assert result.status == "SUCCEEDED", result.safe_error_code
    await h.sql(
        "UPDATE agent_runs SET status='COMPLETED', "
        "started_at=clock_timestamp()-interval '30 seconds' WHERE id=:id",
        {"id": receipt.id},
    )
    await h.sql(
        "UPDATE assistant_jobs SET locked_by='new-worker',attempt_count=2 WHERE id=:id",
        {"id": h.job_id},
    )
    budget = h.service()
    ref = result.evidence[0]
    fingerprints = (ref.fingerprint or "",)
    with pytest.raises(RetrievalPolicyError, match="RETRIEVAL_JOB_CLAIM_LOST"):
        await budget.load_evidence(
            h.actor,
            (ref.resource_id,),
            lease=h.lease(),
            expected_hashes=fingerprints,
            expected_run_id=receipt.id,
        )
    sources = await budget.load_evidence(
        h.actor,
        (ref.resource_id,),
        lease=h.lease("new-worker", 2),
        expected_hashes=fingerprints,
        expected_run_id=receipt.id,
    )
    assert [source.id for source in sources] == [ref.resource_id]
    await h.sql(
        "UPDATE agent_runs SET status='AWAITING_INPUT' WHERE id=:id",
        {"id": child.parent_agent_run_id},
    )
    assert (
        await budget.load_evidence(
            h.actor,
            (ref.resource_id,),
            lease=h.lease("new-worker", 2),
            expected_hashes=fingerprints,
            expected_run_id=receipt.id,
        )
        == sources
    )
    with pytest.raises(RetrievalPolicyError, match="RETRIEVAL_RUN_STOPPED"):
        await budget.start_run(h.actor, receipt.id, h.lease("new-worker", 2))
    source_id = ref.resource_id
    if revoked == "cancelled":
        await h.sql(
            "UPDATE agent_runs SET status='CANCELLED' WHERE id=:id",
            {"id": child.parent_agent_run_id},
        )
        code = "RETRIEVAL_RUN_STOPPED"
    elif revoked == "role":
        await h.sql(
            "UPDATE memberships SET role='EMPLOYEE' WHERE id=:id", {"id": h.actor.membership_id}
        )
        code = "RETRIEVAL_ACTOR_UNAVAILABLE"
    else:
        source_id = uuid4()
        await h.sql(
            "INSERT INTO retrieval_source_snapshots (organization_id,id,owner_membership_id,"
            "agent_run_id,tool_invocation_id,canonical_url,fingerprint,payload,"
            "observed_at,expires_at) "
            "SELECT organization_id,:id,owner_membership_id,agent_run_id,tool_invocation_id,"
            "'https://example.org/expired',fingerprint,payload,"
            "clock_timestamp()-interval '2 hours',"
            "clock_timestamp()-interval '1 hour' FROM retrieval_source_snapshots WHERE id=:old_id",
            {"id": source_id, "old_id": ref.resource_id},
        )
        code = "RETRIEVAL_CONTEXT_EXPIRED"
    with pytest.raises(RetrievalPolicyError, match=code):
        await budget.load_evidence(
            h.actor,
            (source_id,),
            lease=h.lease("new-worker", 2),
            expected_hashes=fingerprints,
            expected_run_id=receipt.id,
        )


@pytest.mark.asyncio
async def test_nested_child_with_unfinished_attempt_cannot_replay_sources(
    retrieval_harness: RetrievalHarness,
) -> None:
    h = retrieval_harness
    recorder, caller, child = await _planning_retrieval(h)
    receipt = await recorder.start_specialist_retrieval(caller, child)
    executor, _ = executor_parts(h)
    result = await executor.execute(_search(receipt.id, caller.actor))
    assert result.status == "SUCCEEDED", result.safe_error_code
    budget = h.service()
    await budget.reserve_attempt(h.actor, receipt.id, "second-tool", 1, "TOOL", lease=h.lease())
    await h.sql("UPDATE agent_runs SET status='COMPLETED' WHERE id=:id", {"id": receipt.id})
    ref = result.evidence[0]
    with pytest.raises(RetrievalPolicyError, match="RETRIEVAL_RESULT_UNKNOWN"):
        await budget.load_evidence(
            h.actor,
            (ref.resource_id,),
            lease=h.lease(),
            expected_hashes=(ref.fingerprint or "",),
            expected_run_id=receipt.id,
        )


@pytest.mark.asyncio
async def test_nested_child_rechecks_quote_and_parent_pin_before_any_provider_reservation(
    retrieval_harness: RetrievalHarness,
) -> None:
    h = retrieval_harness
    recorder, caller, child = await _planning_retrieval(h, query="unmentioned topic")
    receipt = await recorder.start_specialist_retrieval(caller, child)
    with pytest.raises(RetrievalPolicyError, match="PUBLIC_QUERY_PROVENANCE_REQUIRED"):
        await h.service().start_run(h.actor, receipt.id, h.lease())
    await h.sql(
        "UPDATE agent_runs SET manifest_fingerprint='wrong' WHERE id=:id",
        {"id": child.parent_agent_run_id},
    )
    with pytest.raises(RetrievalPolicyError, match="RETRIEVAL_AGENT_BOUNDARY_INVALID"):
        await h.service().start_run(h.actor, receipt.id, h.lease())
    with pytest.raises(RuntimeError, match="AGENT_HANDOFF_SCOPE_MISMATCH"):
        await recorder.start_specialist_retrieval(caller, child)
