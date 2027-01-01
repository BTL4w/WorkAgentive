"""Run isolation and validation of settled Work evidence."""

from datetime import timedelta
from typing import cast
from unittest.mock import AsyncMock, Mock
from uuid import UUID, uuid4

import pytest

from work_management_ai.agents.work_intelligence.contracts import WorkIntelligenceOutput
from work_management_ai.agents.work_intelligence.evidence import context_reference
from work_management_ai.evaluation.tool_loop_harness import (
    FIXTURE_TIME,
    AllowContextAccess,
    InMemorySessionLog,
)
from work_management_ai.evaluation.work_observation import verified_work_observation
from work_management_ai.runtime.agent_registry import AgentRegistry, RegisteredAgent
from work_management_ai.runtime.contracts import (
    ActorReference,
    AgentHandoffV2,
    AgentId,
    AgentRunStatus,
    ContextReference,
    GoalDirectedAgentResult,
    InteractionOutcome,
)
from work_management_ai.runtime.delegation import (
    DelegationAdapterV2,
    DelegationError,
    VerifiedDelegationReferences,
)
from work_management_ai.runtime.evidence_sets import (
    EvidenceLevel,
    EvidenceSetError,
    RunEvidenceStore,
    verified_work,
)
from work_management_ai.runtime.manifests import load_agent_manifest_resource
from work_management_ai.runtime.run_budget import CandidateBudget, candidate_budget
from work_management_ai.runtime.session_history import (
    HistoryReference,
    RevalidatedContext,
    ToolResultPayload,
)
from work_management_ai.runtime.session_log import (
    EventDraft,
    InvocationDescriptor,
    SettledInvocation,
)
from work_management_ai.runtime.tool_loop_contracts import PayloadReference, RunScope, VersionPin
from work_management_ai.tools.delegation.contracts import (
    DelegateAgentInputV2,
    DelegateAgentOutputV2,
    WorkAnswerRequest,
)

from .test_delegate_agent import (
    _context,  # pyright: ignore[reportPrivateUsage]
    _FakeBudget,  # pyright: ignore[reportPrivateUsage]
    _lease,  # pyright: ignore[reportPrivateUsage]
    _scope,  # pyright: ignore[reportPrivateUsage]
)


async def _settle_work(
    scope: RunScope, sample: DelegateAgentOutputV2, *, failed: bool = False
) -> tuple[InMemorySessionLog, UUID, PayloadReference]:
    log = InMemorySessionLog()
    lease = _lease(scope)
    invocation = uuid4()
    args = await log.put_payload(
        scope, {}, classification="RAW_CONTEXT", kind="TOOL_ARGUMENTS", lease=lease
    )
    descriptor = InvocationDescriptor(
        invocation_id=invocation,
        call_id="work",
        tool_reference="delegate_agent@2",
        tool_version="2.0.0",
        arguments_fingerprint=args.fingerprint,
    )
    await log.append(
        scope,
        EventDraft(
            event_id=uuid4(), kind="tool.requested", invocation=descriptor, payload_ref=args
        ),
        expected_sequence=0,
        lease=lease,
    )
    receipt = await log.get_invocation(scope, invocation)
    assert receipt and await log.start_invocation(scope, receipt, lease=lease)
    payload = ToolResultPayload(output=sample.model_dump(mode="json"), references=sample.evidence)
    source = await log.put_payload(
        scope,
        payload.model_dump(mode="json"),
        classification="RAW_CONTEXT",
        kind="TOOL_RESULT",
        lease=lease,
    )
    if failed:
        await log.settle_invocation(
            scope,
            receipt,
            SettledInvocation(status="FAILED", safe_code="TOOL_OUTPUT_LIMIT"),
            lease=lease,
        )
        return log, invocation, source
    await log.settle_invocation(
        scope, receipt, SettledInvocation(status="COMPLETED", payload_ref=source), lease=lease
    )
    return log, invocation, source


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "case", ["revoked", "stale", "expired", "tampered", "unavailable", "replaced", "failed"]
)
@pytest.mark.parametrize("level", ["SUMMARY", "COMPACT", "DETAIL"])
async def test_snapshot_revalidates_each_load(case: str, level: EvidenceLevel) -> None:
    scope = _scope()
    sample = verified_work_observation(scope)
    log, invocation, source = await _settle_work(scope, sample, failed=case == "failed")
    if case == "failed":
        store = RunEvidenceStore(scope, log, AllowContextAccess(), clock=lambda: FIXTURE_TIME)
        assert await store.retrieve(invocation, level=level) is None
        return
    for field in RunScope.model_fields:
        other = scope.model_copy(update={field: uuid4()})
        assert await RunEvidenceStore(other, log, AllowContextAccess()).load(invocation) is None

    changed = False

    class Access:
        async def revalidate(
            self, scope: RunScope, refs: tuple[HistoryReference, ...]
        ) -> RevalidatedContext:
            if changed and refs == sample.evidence:
                if case == "unavailable":
                    raise RuntimeError("private details")
                return RevalidatedContext(
                    allowed=case != "revoked",
                    fresh=case != "stale",
                    references=refs[:-1] if case == "replaced" else refs,
                )
            return RevalidatedContext(allowed=True, references=refs)

    now = FIXTURE_TIME
    store = RunEvidenceStore(scope, log, Access(), clock=lambda: now)
    first = await store.load(invocation)
    assert first and first.work.read_coverage[0].next_page == 2
    assert first.work.evidence[1].fields["state"] == "STALE"
    first.work.evidence[0].fields.clear()
    again = await store.load(invocation)
    assert again and again.work.evidence[0].fields["title"] == "demo"
    changed = True
    if case == "expired":
        now += timedelta(hours=1)
    if case == "tampered":
        log.payloads[source.payload_id] = {}
    expected = {"tampered": "EVIDENCE_INVALID", "replaced": "CONTEXT_REVOKED"}.get(
        case, f"CONTEXT_{case.upper()}"
    )
    with pytest.raises(EvidenceSetError, match=f"^{expected}$"):
        await store.retrieve(invocation, level=level)


def test_only_bound_work_rows_are_eligible() -> None:
    scope = _scope()
    output = verified_work_observation(scope)
    for update in ({"agent_version": "1.6.0"}, {"stop_reason": "REQUESTED_HANDOFF"}):
        assert verified_work(scope, output.model_copy(update=update)) is None
    task, risk = output.evidence
    for refs in (
        (risk, task),
        (task, task),
        (task, risk.model_copy(update={"fingerprint": "changed"})),
        (task.model_copy(update={"organization_id": uuid4()}), risk),
    ):
        with pytest.raises(EvidenceSetError, match="EVIDENCE_INVALID"):
            verified_work(scope, output.model_copy(update={"evidence": refs}))


def test_risk_and_task_must_share_the_same_observed_task_version() -> None:
    scope = _scope()
    sample = verified_work_observation(scope)
    work = WorkIntelligenceOutput.model_validate(sample.typed_output)
    task, risk = work.evidence
    changed = work.model_copy(
        update={"evidence": (task, risk.model_copy(update={"resource_version": 3}))}
    )
    task_ref, risk_ref = sample.evidence
    inconsistent = sample.model_copy(
        update={
            "typed_output": changed.model_dump(mode="json"),
            "evidence": (task_ref, risk_ref.model_copy(update={"version": 3})),
        }
    )
    with pytest.raises(EvidenceSetError, match="EVIDENCE_INVALID"):
        verified_work(scope, inconsistent)


def test_empty_blockers_require_complete_all_status_read_for_witness_task() -> None:
    scope = _scope()
    sample = verified_work_observation(scope)
    task = sample.evidence[0]
    filters = {"task_id": str(task.resource_id), "status": "ALL", "page": 1}
    page = dict(
        tool="work.read_blockers", resolution="UNIQUE", filters=filters, read=0, shown=0, omitted=0
    )
    for valid, coverage in (
        (True, page),
        (False, {**page, "next_page": 2}),
        (False, {**page, "filters": {**filters, "status": "OPEN"}}),
        (False, {**page, "filters": {**filters, "task_id": str(uuid4())}}),
    ):
        data = {**sample.typed_output, "evidence": [], "read_coverage": [coverage]}
        output = sample.model_copy(update={"evidence": (task,), "typed_output": data})
        if valid:
            work = verified_work(scope, output)
            assert work is not None and not work.evidence
        else:
            with pytest.raises(EvidenceSetError, match="EVIDENCE_INVALID"):
                verified_work(scope, output)


@pytest.mark.asyncio
@pytest.mark.parametrize("completion", [False, True])
@pytest.mark.parametrize("multiple", [False, True])
async def test_work_handoff_resolves_set_again_on_recovery(
    completion: bool, multiple: bool
) -> None:
    titles = ("Review checkout", "Review cart") if multiple else None
    title = None if multiple else "Review checkout"
    scope = _scope()
    sample = verified_work_observation(scope)
    work = WorkIntelligenceOutput.model_validate(sample.typed_output)
    actor = ActorReference(organization_id=scope.organization_id, membership_id=scope.membership_id)
    rows = tuple(
        work.evidence[0].model_copy(update={"resource_id": uid, "evidence_id": f"TASK:{uid}:2"})
        for uid in (uuid4() for _ in range(17))
    )
    page = work.read_coverage[0].model_copy(update={"read": 18, "shown": 17})
    work = work.model_copy(update={"evidence": rows, "read_coverage": (page,)})
    sample = sample.model_copy(
        update={
            "typed_output": work.model_dump(mode="json"),
            "evidence": tuple(context_reference(row, actor) for row in rows),
        }
    )
    assert len(sample.model_dump_json().encode()) < 16_384
    log, invocation, source = await _settle_work(scope, sample)
    now = FIXTURE_TIME
    store = RunEvidenceStore(scope, log, AllowContextAccess(), clock=lambda: now)
    registry = Mock(spec=AgentRegistry)
    manifest = load_agent_manifest_resource(
        "work_management_ai.agents.work_intelligence", "agent.v1_7.yaml"
    )
    registry.resolve.return_value = RegisteredAgent(manifest=manifest, fingerprint="pinned")
    checked: list[tuple[ContextReference, ...]] = []

    async def check(current: RunScope, refs: tuple[ContextReference, ...]) -> None:
        assert current == scope
        checked.append(refs)

    refs = VerifiedDelegationReferences(
        scope=scope, exploration=(), active_context=(), completed_specialists=(), recheck=check
    )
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
                reference=AgentId.WORK_INTELLIGENCE.value, version="1.7.0", fingerprint="pinned"
            ),
        ),
        runners={AgentId.WORK_INTELLIGENCE: runner},
        references=refs,
        evidence_sets=store,
    )
    args = DelegateAgentInputV2(
        agent_id=AgentId.WORK_INTELLIGENCE,
        objective="Check gaps",
        expected_result="Coverage",
        evidence_set_ref=invocation,
        work_request=WorkAnswerRequest(
            assignment_status=not completion,
            project_completion_only=completion,
            completion_task_title=title,
            completion_task_titles=titles,
            risk_scores=False,
            delay_cause=False,
            finish_date=False,
            dependency_paths=not completion,
            user_assumptions=False,
            other_requested=False,
        ),
    )
    context = _context(scope, args, version="2.0.0").model_copy(
        update={"tool_reference": "delegate_agent@2"}
    )
    runner.run.return_value = (
        uuid4(),
        GoalDirectedAgentResult(
            agent_id=AgentId.WORK_INTELLIGENCE,
            agent_version="1.7.0",
            status=AgentRunStatus.COMPLETED,
            interaction_outcome=InteractionOutcome.RESULT_READY,
            typed_output={"summary": "Read complete"},
            resolved_action="work.answer_question",
            stop_reason="VERIFIED",
        ),
    )
    with candidate_budget(
        CandidateBudget(scope=scope, lease=context.lease, store=_FakeBudget(), interval_id=uuid4())
    ):
        await adapter.execute(context, args)
    sent = runner.run.call_args.args[0]
    assert isinstance(sent, AgentHandoffV2)
    assert sent.context_references == sample.evidence
    assert sent.evidence_set_ref == invocation
    assert sent.prefer_task_assignments is not completion
    assert sent.dependency_paths is not completion
    assert ("dependency_paths" in sent.model_dump()) is not completion
    assert sent.project_completion_only is completion
    assert sent.completion_task_title == (title if completion else None)
    assert sent.completion_task_titles == (titles if completion else None)
    assert "demo" not in sent.model_dump_json()
    with pytest.raises(ValueError, match="too many context references"):
        AgentHandoffV2.model_validate({**sent.model_dump(), "evidence_set_ref": None})
    recovered, _, _ = await adapter._prepare(context, args, receipt_read=True)  # pyright: ignore[reportPrivateUsage]
    assert recovered == sent
    assert checked == [sample.evidence, sample.evidence]
    forged = args.model_copy(update={"evidence_set_ref": uuid4()})
    with pytest.raises(DelegationError, match="DELEGATION_CONTEXT_DENIED"):
        await adapter.execute(context.model_copy(update={"canonical_arguments": forged}), forged)
    now = source.expires_at
    replay_budget = _FakeBudget()
    with (
        candidate_budget(
            CandidateBudget(
                scope=scope, lease=context.lease, store=replay_budget, interval_id=uuid4()
            )
        ),
        pytest.raises(DelegationError, match="CONTEXT_STALE"),
    ):
        await adapter.reconcile(context, args)
    assert len(replay_budget.closed_allocations) == 1
    runner.reconcile.assert_not_called()
    runner.run.assert_awaited_once()


def test_evidence_set_rejects_invalid_target_selection() -> None:
    args = DelegateAgentInputV2(
        agent_id=AgentId.WORK_INTELLIGENCE, objective="Read", expected_result="Tasks"
    )
    original = args.model_dump(mode="json")
    assert "evidence_set_ref" not in original
    for fields in (
        {"agent_id": "risk"},
        {"agent_id": "risk", "context_ref_ids": [str(uuid4()), str(uuid4())]},
        {"agent_id": "assignment", "context_ref_ids": [str(uuid4())]},
        {"context_ref_ids": [str(uuid4())]},
    ):
        with pytest.raises(ValueError, match="DELEGATION_EVIDENCE_SET_INVALID"):
            DelegateAgentInputV2.model_validate(
                {**original, **fields, "evidence_set_ref": str(uuid4())}
            )


@pytest.mark.asyncio
async def test_retrieve_evidence_levels_keep_coverage_separate_from_publication() -> None:
    scope = _scope()
    sample = verified_work_observation(scope)
    work = WorkIntelligenceOutput.model_validate(sample.typed_output)
    work.evidence[0].fields["description"] = "detail only"
    sample = sample.model_copy(update={"typed_output": work.model_dump(mode="json")})
    log, invocation, source = await _settle_work(scope, sample)
    store = RunEvidenceStore(scope, log, AllowContextAccess(), clock=lambda: FIXTURE_TIME)
    with pytest.raises(EvidenceSetError, match=r"^EVIDENCE_LEVEL_INVALID$"):
        await store.retrieve(invocation, level=cast(EvidenceLevel, "UNKNOWN"))
    summary = await store.retrieve(invocation, level="SUMMARY")
    compact = await store.retrieve(invocation, level="COMPACT")
    detail = await store.retrieve(invocation, level="DETAIL")
    assert summary and compact and detail
    for view in (summary, compact, detail):
        assert view.evidence_set_ref == invocation and view.expires_at == source.expires_at
        assert view.summary.published_by_type == {"TASK": 1, "RISK_CONTEXT": 1}
        assert view.summary.complete_scope_reads == ()
        assert view.summary.unpublished_by_read == {1: 1}
        assert view.read_coverage == work.read_coverage and view.read_coverage[0].next_page == 2
        assert view.limitations == work.limitations
        assert str(sample.evidence[0].reference_id) not in view.model_dump_json()
    assert not summary.evidence and "demo" not in summary.model_dump_json()
    assert compact.evidence[0].fields == {"title": "demo", "is_assigned": True}
    assert compact.evidence[1] == work.evidence[1]
    assert detail.evidence == work.evidence
    assert (
        len(summary.model_dump_json())
        < len(compact.model_dump_json())
        < len(detail.model_dump_json())
    )
    other = scope.model_copy(update={"membership_id": uuid4()})
    assert (
        await RunEvidenceStore(other, log, AllowContextAccess()).retrieve(
            invocation, level="DETAIL"
        )
        is None
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "select", ["task", "risk", "other_task", "unknown", "resource_id", "legacy"]
)
async def test_risk_reuses_only_the_selected_work_target(select: str) -> None:
    scope = _scope()
    sample = verified_work_observation(scope)
    work = WorkIntelligenceOutput.model_validate(sample.typed_output)
    actor = ActorReference(organization_id=scope.organization_id, membership_id=scope.membership_id)
    uid = uuid4()
    extra = work.evidence[0].model_copy(update={"resource_id": uid, "evidence_id": f"TASK:{uid}:2"})
    other = context_reference(extra, actor)
    work = work.model_copy(update={"evidence": (*work.evidence, extra)})
    task, risk = sample.evidence
    sample = sample.model_copy(
        update={"typed_output": work.model_dump(mode="json"), "evidence": (task, risk, other)}
    )
    log, invocation, source = await _settle_work(scope, sample)
    now = FIXTURE_TIME
    store = RunEvidenceStore(scope, log, AllowContextAccess(), clock=lambda: now)
    registry = Mock(spec=AgentRegistry)
    manifest = load_agent_manifest_resource(
        "work_management_ai.agents.risk",
        "agent.v2.yaml" if select == "legacy" else "agent.v1_2.yaml",
    )
    registry.resolve.return_value = RegisteredAgent(manifest=manifest, fingerprint="pinned")
    check = AsyncMock()
    refs = VerifiedDelegationReferences(
        scope=scope, exploration=(), active_context=(), completed_specialists=(), recheck=check
    )
    runner = AsyncMock()
    adapter = DelegationAdapterV2(
        scope=scope,
        parent_agent_run_id=uuid4(),
        actor_role="MANAGER",
        locale="vi",
        timezone="UTC",
        agent_registry=registry,
        specialist_pins=(
            VersionPin(reference="risk", version=manifest.agent.version, fingerprint="pinned"),
        ),
        runners={AgentId.RISK: runner},
        references=refs,
        evidence_sets=store,
    )
    selector = {
        "risk": risk.reference_id,
        "other_task": other.reference_id,
        "unknown": uuid4(),
        "resource_id": task.resource_id,
    }.get(select, task.reference_id)
    args = DelegateAgentInputV2(
        agent_id=AgentId.RISK,
        objective="Explain",
        expected_result="Assessment",
        evidence_set_ref=invocation,
        context_ref_ids=(selector,),
    )
    context = _context(scope, args, version="2.0.0").model_copy(
        update={"tool_reference": "delegate_agent@2"}
    )
    if select in {"unknown", "resource_id", "legacy"}:
        with pytest.raises(DelegationError, match="DELEGATION_CONTEXT_DENIED"):
            await adapter.execute(context, args)
        runner.run.assert_not_called()
        check.assert_not_called()
        return
    expected = other if select == "other_task" else risk
    for recovery in (False, True):
        sent, _, _ = await adapter._prepare(context, args, receipt_read=recovery)  # pyright: ignore[reportPrivateUsage]
        assert sent.context_references == (expected,)
        assert sent.evidence_set_ref is None
        assert "demo" not in sent.model_dump_json()
        check.assert_awaited_with(scope, (expected,))
    assert check.await_count == 2
    if select == "task":
        first = context.model_copy(update={"receipt_id": context.invocation_id})
        uid = uuid4()
        second = first.model_copy(
            update={
                "invocation_id": uid,
                "receipt_id": uid,
                "call_id": "second",
                "canonical_arguments": args.model_copy(
                    update={"context_ref_ids": (other.reference_id,)}
                ),
            }
        )
        binding = CandidateBudget(
            scope=scope,
            lease=first.lease,
            interval_id=first.budget_allocation_id,
            store=_FakeBudget(),
        )
        with candidate_budget(binding):
            left, right = await adapter.preflight_delegations((first, second))
            assert left.context_references == (task, risk) and left.locked_task == risk
            assert right.context_references == (other,) and right.locked_task == other
            replay = first.model_copy(update={"group_handoff": left})
            recovered, _, _ = await adapter._prepare(replay, args, receipt_read=True)  # pyright: ignore[reportPrivateUsage]
            assert recovered == left
            alias = second.model_copy(
                update={
                    "canonical_arguments": args.model_copy(
                        update={"context_ref_ids": (risk.reference_id,)}
                    ),
                }
            )
            with pytest.raises(DelegationError, match="DELEGATION_CONTEXT_DENIED"):
                await adapter.preflight_delegations((first, alias))
        with pytest.raises(ValueError, match="invalid Risk task scope"):
            AgentHandoffV2.model_validate(
                {**left.model_dump(), "context_references": (other, risk)}
            )
    now = source.expires_at
    with pytest.raises(DelegationError, match="CONTEXT_STALE"):
        await adapter._prepare(context, args, receipt_read=True)  # pyright: ignore[reportPrivateUsage]


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["witness", "conflicting_assessments"])
async def test_risk_target_requires_published_unambiguous_evidence(case: str) -> None:
    scope = _scope()
    sample = verified_work_observation(scope)
    task, risk = sample.evidence
    work = WorkIntelligenceOutput.model_validate(sample.typed_output)
    if case == "witness":
        data = {
            **sample.typed_output,
            "evidence": [],
            "read_coverage": [
                {
                    "tool": "work.read_blockers",
                    "resolution": "UNIQUE",
                    "filters": {"task_id": str(task.resource_id), "status": "ALL", "page": 1},
                    "read": 0,
                    "shown": 0,
                    "omitted": 0,
                }
            ],
        }
        sample = sample.model_copy(update={"typed_output": data, "evidence": (task,)})
    else:
        actor = ActorReference(
            organization_id=scope.organization_id, membership_id=scope.membership_id
        )
        changed = work.evidence[1].model_copy(
            update={"evidence_id": f"RISK_CONTEXT:{task.resource_id}:def"}
        )
        work = work.model_copy(update={"evidence": (*work.evidence, changed)})
        sample = sample.model_copy(
            update={
                "typed_output": work.model_dump(mode="json"),
                "evidence": (task, risk, context_reference(changed, actor, fingerprint="def")),
            }
        )
    log, invocation, _ = await _settle_work(scope, sample)
    store = RunEvidenceStore(scope, log, AllowContextAccess(), clock=lambda: FIXTURE_TIME)
    snapshot = await store.load(invocation)
    assert snapshot is not None
    for ref in snapshot.references:
        assert snapshot.risk_target(ref.reference_id) is None
