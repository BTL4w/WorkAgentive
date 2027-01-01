"""T10: audit ordered pairs at the group preflight boundary, without dispatch."""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.worker import build_worker_registry
from tests.test_orchestrator_tool_pipeline_integration import Policy
from tests.test_parallel_t2_integration import Catalog
from work_management_ai.evaluation.tool_loop_harness import InMemorySessionLog
from work_management_ai.model_gateway.tool_contracts import ToolCall
from work_management_ai.runtime.activation import ActivationContext
from work_management_ai.runtime.agent_registry import AgentRegistry, AgentRegistryError
from work_management_ai.runtime.contracts import AgentId, ContextReference
from work_management_ai.runtime.delegation import (
    DelegationAdapterV2,
    VerifiedDelegationReferences,
    supports_inline_goal_recovery,
)
from work_management_ai.runtime.delegation_budget import DelegationPair, pair_kind
from work_management_ai.runtime.run_budget import CandidateBudget, candidate_budget
from work_management_ai.runtime.tool_loop_contracts import RunLease, RunScope
from work_management_ai.runtime.tool_pipeline import ToolPipeline, ToolPolicyError
from work_management_ai.tools.delegation.contracts import DelegateAgentInputV2

WEB = ActivationContext(
    core_exit_verified=True, active_tracks=frozenset({"I3"}), provider_ready=True
)
WORK, RISK = AgentId.WORK_INTELLIGENCE, AgentId.RISK
VERSIONS = {
    WORK: "1.7.0",
    RISK: "1.2.0",
    AgentId.RETRIEVE: "1.3.0",
    AgentId.PLANNING: "2.6.0",
    AgentId.ASSIGNMENT: "1.1.0",
    AgentId.REPORTING: "1.1.0",
    AgentId.DAILY_UPDATE: "1.1.0",
}
PAIRS = {
    (WORK, WORK): DelegationPair.WORK,
    (RISK, RISK): DelegationPair.RISK,
    (WORK, RISK): DelegationPair.MIXED,
    (RISK, WORK): DelegationPair.MIXED,
}


@pytest.fixture(scope="module")
def registry() -> AgentRegistry:
    assert set(VERSIONS) == set(AgentId) - {AgentId.ORCHESTRATOR}
    return build_worker_registry(WEB)[0]


def test_specialist_authority_snapshot(registry: AgentRegistry) -> None:
    # A new capability on a pinned version warrants a fresh review of the group boundary.
    by_authority: dict[tuple[str, str], set[str]] = {}
    employee_agents: set[AgentId] = set()
    for agent, version in VERSIONS.items():
        manifest = registry.resolve(agent, version, activation=WEB).manifest
        assert manifest.runtime.max_handoffs == 0
        assert {"ADMIN", "MANAGER"} <= set(manifest.permissions.roles)
        if "EMPLOYEE" in manifest.permissions.roles:
            employee_agents.add(agent)
        key = (manifest.permissions.risk_ceiling.value, manifest.approval.produced_writes)
        by_authority.setdefault(key, set()).update(manifest.capabilities)
    assert employee_agents == {WORK, RISK, AgentId.RETRIEVE, AgentId.DAILY_UPDATE}
    assert by_authority == {
        ("READ_ONLY", "NEVER"): {
            "work.answer_question",
            "work.read_project",
            "work.read_task",
            "work.read_my_tasks",
            "risk.explain",
            "retrieval.search_web",
            "retrieval.summarize_web",
        },
        ("EXPLICIT_WRITE", "POLICY"): {
            "assignment.analyze_workload",
            "assignment.recommend_team",
            "assignment.revise_team",
            "assignment.assign_task_explicitly",
        },
        ("PROPOSAL_ONLY", "ALWAYS"): {
            "planning.create",
            "planning.resume",
            "planning.revise",
            "planning.explain",
            "reporting.draft",
            "reporting.prepare_report",
            "reporting.explain_snapshot",
            "daily_update.prepare",
        },
    }
    with pytest.raises(AgentRegistryError, match=r"^AGENT_CAPABILITY_INACTIVE$"):
        registry.resolve(
            AgentId.RETRIEVE, VERSIONS[AgentId.RETRIEVE], activation=ActivationContext()
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("left", VERSIONS)
@pytest.mark.parametrize("right", VERSIONS)
async def test_specialist_pair_preflight(
    registry: AgentRegistry, left: AgentId, right: AgentId
) -> None:
    scope = RunScope(
        organization_id=uuid4(),
        membership_id=uuid4(),
        conversation_id=uuid4(),
        turn_id=uuid4(),
        orchestration_run_id=uuid4(),
    )
    now = datetime.now(UTC)
    lease = RunLease(
        scope=scope,
        lease_id=uuid4(),
        job_id=uuid4(),
        worker_id="audit",
        fencing_token=1,
        expires_at=now + timedelta(seconds=90),
    )
    agents = (left, right)
    refs = tuple(
        ContextReference(
            reference_id=uuid4(),
            organization_id=scope.organization_id,
            resource_type="TASK" if agent in (RISK, AgentId.DAILY_UPDATE) else "PROJECT",
            resource_id=uuid4(),
            version=1,
            observed_at=now,
        )
        for agent in agents
    )
    calls = tuple(
        ToolCall(
            name="delegate_agent",
            call_id=f"call-{i}",
            arguments=DelegateAgentInputV2(
                agent_id=agent,
                objective="Prepare a daily update draft"
                if agent is AgentId.DAILY_UPDATE
                else "Review the available evidence",
                expected_result="Verified findings",
                context_ref_ids=(refs[i].reference_id,),
            ).model_dump(mode="json"),
        )
        for i, agent in enumerate(agents)
    )
    runner, check, budget = AsyncMock(), AsyncMock(), AsyncMock()
    adapter = DelegationAdapterV2(
        scope=scope,
        parent_agent_run_id=uuid4(),
        actor_role="MANAGER",
        locale="vi",
        timezone="UTC",
        agent_registry=registry,
        activation=WEB,
        specialist_pins=registry.specialist_pins(goal_directed=True, versions=VERSIONS),
        runners={agent: runner for agent in VERSIONS},
        daily_update_goal_receipts=AsyncMock(),
        references=VerifiedDelegationReferences(
            scope=scope,
            exploration=refs,
            active_context=(),
            completed_specialists=(),
            recheck=check,
        ),
    )
    # A rejection must not be explained by a missing runner, pin, activation or role.
    assert {agent for agent, _ in adapter.available_specialists()} == set(VERSIONS)
    journal = InMemorySessionLog()
    pipeline = ToolPipeline(
        store=journal,
        policy=Policy(),
        backends={"delegate_agent@2": adapter},
        parallel_pairs=frozenset(DelegationPair),
    )
    with candidate_budget(
        CandidateBudget(scope=scope, lease=lease, store=budget, interval_id=uuid4())
    ):
        if agents in PAIRS:
            group = await pipeline.preflight_delegations(
                scope, calls, admitted=Catalog(), lease=lease
            )
            assert pair_kind(group) == PAIRS[agents]
            assert tuple(h.target_agent_id for h in group) == agents
            assert tuple(h.locked_project or h.locked_task for h in group) == refs
            assert all(supports_inline_goal_recovery(h) for h in group)
            check.assert_awaited_once_with(scope, refs)
        else:
            with pytest.raises(ToolPolicyError, match=r"^TOOL_BATCH_REQUIRES_READS$"):
                await pipeline.preflight_delegations(scope, calls, admitted=Catalog(), lease=lease)
            check.assert_not_awaited()
    assert not runner.mock_calls and not budget.mock_calls
    assert not journal.records and not journal.invocations and not journal.payloads
