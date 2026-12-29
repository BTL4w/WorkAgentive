"""Group admission is read-only, including failures on the second target."""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest

from work_management_ai.agents.orchestrator.prompts.conversation_v1 import SCORE_PROMPT_VERSION
from work_management_ai.evaluation.tool_loop_harness import (
    AllowAllPolicy,
    InMemorySessionLog,
    make_harness,
)
from work_management_ai.model_gateway.tool_contracts import ToolCall, ToolSchema
from work_management_ai.runtime.agent_registry import AgentRegistry, RegisteredAgent
from work_management_ai.runtime.contracts import (
    AgentHandoffV2,
    AgentId,
    ContextReference,
    ParallelRead,
)
from work_management_ai.runtime.delegation import DelegationAdapterV2, VerifiedDelegationReferences
from work_management_ai.runtime.delegation_budget import DelegationPair, pair_kind, pinned_pairs
from work_management_ai.runtime.manifests import load_agent_manifest_resource
from work_management_ai.runtime.run_budget import CandidateBudget, candidate_budget
from work_management_ai.runtime.session_history import ToolBatchPosition
from work_management_ai.runtime.tool_loop_contracts import AdmittedTool, RunScope, VersionPin
from work_management_ai.runtime.tool_pipeline import ToolPipeline, ToolPolicyError
from work_management_ai.tools.delegation.contracts import (
    DelegateAgentInputV2,
    DelegateAgentOutputV2,
)

from .test_delegate_agent import _lease, _scope  # pyright: ignore[reportPrivateUsage]
from .test_tool_loop_budget import Budget
from .test_tool_pipeline import Catalog


def project(scope: RunScope) -> ContextReference:
    return ContextReference(
        reference_id=uuid4(),
        organization_id=scope.organization_id,
        resource_type="project",
        resource_id=uuid4(),
        version=1,
        observed_at=datetime.now(UTC),
    )


def call(key: str, ref: ContextReference) -> ToolCall:
    return ToolCall(
        name="delegate_agent",
        call_id=key,
        arguments=DelegateAgentInputV2(
            agent_id=AgentId.WORK_INTELLIGENCE,
            objective="Check progress",
            expected_result="Verified evidence",
            context_ref_ids=(ref.reference_id,),
        ).model_dump(mode="json"),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "case",
    [
        "eligible",
        "same",
        "alias",
        "risk_alias",
        "not_published",
        "old_version",
        "no_version",
        "not_fresh",
        "revoked",
        "stale",
        "tenant",
        "child",
        "expired",
        "mixed",
        "duplicate_call",
        "three",
        "old_tool",
        "unapproved_agent",
        "forged_lock",
        "multiple",
        "set",
        "revoked_catalog",
        "pending_receipt",
        "mismatched_lease",
    ],
)
async def test_preflight_all_or_none(case: str) -> None:
    scope = _scope()
    lease = _lease(scope).model_copy(
        update={
            "expires_at": datetime.now(UTC) + timedelta(seconds=-1 if case == "expired" else 90)
        }
    )
    budget = Budget(scope, lease)
    binding = CandidateBudget(
        scope=scope,
        lease=lease,
        interval_id=uuid4(),
        store=budget,
        allocation_id=uuid4() if case == "child" else None,
    )
    a, b = project(scope), project(scope)
    if case == "alias":
        b = b.model_copy(update={"resource_id": a.resource_id})
    elif case == "risk_alias":
        a = a.model_copy(update={"resource_type": "TASK"})
        b = b.model_copy(update={"resource_type": "RISK_CONTEXT", "resource_id": a.resource_id})
    elif case == "no_version":
        b = b.model_copy(update={"version": None})
    elif case == "not_fresh":
        b = b.model_copy(update={"freshness_required": False})

    catalog = Catalog()
    catalog.tool = AdmittedTool(
        schema=ToolSchema(
            reference="delegate_agent@2",
            description="Delegate",
            input_contract=DelegateAgentInputV2,
        ),
        input_contract=DelegateAgentInputV2,
        output_contract=DelegateAgentOutputV2,
        version="2.0.1" if case == "old_tool" else "2.0.0",
        fingerprint="tool-pin",
    )
    checked: list[tuple[ContextReference, ...]] = []

    async def check(current: RunScope, refs: tuple[ContextReference, ...]) -> None:
        assert current == scope
        checked.append(refs)
        if b in refs and case in {"revoked", "stale"}:
            raise ToolPolicyError("CONTEXT_DENIED" if case == "revoked" else "CONTEXT_STALE")
        if case == "revoked_catalog":
            catalog.close()

    references = VerifiedDelegationReferences(
        scope=scope,
        exploration=(a,),
        active_context=() if case == "not_published" else (b,),
        completed_specialists=(),
        recheck=check,
    )
    if case == "tenant":
        # Simulate a corrupt projection even though the ordinary index rejects this at insertion.
        references = Mock(wraps=references)
        references.recorded.side_effect = [
            (a,),
            (b.model_copy(update={"organization_id": uuid4()}),),
        ]
    registry = Mock(spec=AgentRegistry)
    manifest = load_agent_manifest_resource(
        "work_management_ai.agents.work_intelligence",
        "agent.v1_6.yaml" if case == "old_version" else "agent.v1_7.yaml",
    )
    registry.resolve.return_value = RegisteredAgent(manifest=manifest, fingerprint="pin")
    runner = AsyncMock()
    adapter = DelegationAdapterV2(
        scope=scope,
        parent_agent_run_id=uuid4(),
        actor_role="MANAGER",
        locale="vi",
        timezone="UTC",
        agent_registry=registry,
        specialist_pins=(
            VersionPin(
                reference=manifest.agent.id.value, version=manifest.agent.version, fingerprint="pin"
            ),
        ),
        runners={manifest.agent.id: runner},
        references=references,
    )
    store = InMemorySessionLog()
    if case == "pending_receipt":
        store.get_invocation = AsyncMock(side_effect=[None, Mock()])
    pipeline = ToolPipeline(
        store=store, policy=AllowAllPolicy(), backends={"delegate_agent@2": adapter}
    )
    first = call("a", a)
    second = call("a" if case == "duplicate_call" else "b", a if case == "same" else b)
    if case == "mixed":
        second = second.model_copy(update={"name": "read_project_context"})
    elif case == "unapproved_agent":
        second.arguments["agent_id"] = "risk"
    elif case == "forged_lock":
        second.arguments["locked_project"] = a.model_dump(mode="json")
    elif case == "multiple":
        second.arguments["context_ref_ids"] = [str(a.reference_id), str(b.reference_id)]
    elif case == "set":
        second.arguments.update(context_ref_ids=[], evidence_set_ref=str(uuid4()))

    async def preflight() -> tuple[AgentHandoffV2, ...]:
        return await pipeline.preflight_delegations(
            scope,
            (first, second, call("c", project(scope))) if case == "three" else (first, second),
            admitted=catalog,
            lease=lease,
        )

    if case == "mismatched_lease":
        lease = lease.model_copy(update={"fencing_token": lease.fencing_token + 1})
    with candidate_budget(binding):
        if case == "eligible":
            group = await preflight()
            assert checked == [(a, b)]
            assert all(h.parallel_read is ParallelRead.PROJECT for h in group)
            assert pair_kind(group) is DelegationPair.WORK
            assert "parallel_read" not in group[0].model_dump()
            for override in (
                {"target_agent_version": "1.6.0"},
                {"locked_task": b},
                {"budget": group[0].budget.model_copy(update={"max_handoffs": 1})},
                {"parallel_read": "risk.explain"},
            ):
                with pytest.raises(ValueError):
                    AgentHandoffV2.model_validate({**group[0].model_dump(), **override})
            assert [h.locked_project for h in group] == [a, b]
            assert all(h.context_references == (h.locked_project,) for h in group)
            assert AgentHandoffV2.model_validate_json(group[0].model_dump_json()) == group[0]
            with pytest.raises(ValueError, match="invalid Work project scope"):
                AgentHandoffV2.model_validate({**group[0].model_dump(), "locked_project": b})
            # An isolated batch member (also used for resume) cannot use a preflight as a permit.
            result = await pipeline.execute(
                scope,
                first,
                admitted=catalog,
                lease=lease,
                batch=ToolBatchPosition(id=uuid4(), index=0),
            )
            assert result.kind == "REJECTED" and result.safe_code == "TOOL_BATCH_REQUIRES_READS"
        else:
            with pytest.raises(ToolPolicyError, match=r"^TOOL_BATCH_REQUIRES_READS$"):
                await preflight()
            if case in {"revoked", "stale"}:
                assert checked == [(a, b)]
    runner.run.assert_not_awaited()
    runner.reconcile.assert_not_awaited()
    assert not budget.reservations and not store.records and not store.invocations


@pytest.mark.asyncio
async def test_runner_preflights_but_never_dispatches_or_discloses_a_denied_target() -> None:
    backend = AsyncMock()
    backend.preflight_delegations = AsyncMock(side_effect=ToolPolicyError("CONTEXT_DENIED"))
    current = _scope()
    refs = (project(current), project(current))
    calls = [call(str(i), ref).model_dump(mode="json") for i, ref in enumerate(refs)]
    orch, value, scope, lease, gateway, store, _, _ = make_harness(
        scope=current,
        prompt_version=SCORE_PROMPT_VERSION,
        use_packaged_manifest=True,
        specialists=((AgentId.WORK_INTELLIGENCE, "Read tasks."),),
        responses=({"tool_calls": calls}, {"final": "Chưa thể xác minh."}),
        backends={"delegate_agent@2": backend},
    )
    await orch.run_segment(value, scope=scope, lease=lease, checkpoint=None)
    gateway.assert_complete()
    backend.preflight_delegations.assert_awaited_once()
    backend.execute.assert_not_awaited()
    backend.reconcile.assert_not_awaited()
    assert gateway.step_requests[1].single_decision_repair
    repair = str(gateway.step_requests[1].items)
    assert "CONTEXT_DENIED" not in repair
    assert all(str(ref.reference_id) not in repair for ref in refs)
    assert not any(event.kind == "tool.requested" for event in store.records)


def test_only_offer_pairs_with_both_supported_versions() -> None:
    enabled = frozenset(DelegationPair)
    work = ("work_intelligence", "1.7.0")
    risk = ("risk", "1.2.0")
    assert pinned_pairs(enabled, {work, risk}) == enabled
    assert pinned_pairs(enabled, {work, ("risk", "1.1.0")}) == {DelegationPair.WORK}
    assert pinned_pairs(enabled, {risk, ("work_intelligence", "1.6.0")}) == {DelegationPair.RISK}
    assert not pinned_pairs(enabled, {("retrieve", "1.3.0")})
    assert not pinned_pairs(frozenset(), {work, risk})
