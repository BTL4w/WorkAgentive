"""Run isolation and validation of settled Work evidence."""

from datetime import timedelta
from uuid import uuid4

import pytest

from work_management_ai.agents.work_intelligence.contracts import WorkIntelligenceOutput
from work_management_ai.evaluation.tool_loop_harness import (
    FIXTURE_TIME,
    AllowContextAccess,
    InMemorySessionLog,
)
from work_management_ai.evaluation.work_observation import verified_work_observation
from work_management_ai.runtime.evidence_sets import (
    EvidenceSetError,
    RunEvidenceStore,
    verified_work,
)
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
from work_management_ai.runtime.tool_loop_contracts import RunScope

from .test_delegate_agent import (
    _lease,  # pyright: ignore[reportPrivateUsage]
    _scope,  # pyright: ignore[reportPrivateUsage]
)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "case", ["revoked", "stale", "expired", "tampered", "unavailable", "replaced", "failed"]
)
async def test_snapshot_revalidates_each_load(case: str) -> None:
    scope = _scope()
    log = InMemorySessionLog()
    lease = _lease(scope)
    invocation = uuid4()
    sample = verified_work_observation(scope)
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
    if case == "failed":
        await log.settle_invocation(
            scope,
            receipt,
            SettledInvocation(status="FAILED", safe_code="TOOL_OUTPUT_LIMIT"),
            lease=lease,
        )
        store = RunEvidenceStore(scope, log, AllowContextAccess(), clock=lambda: FIXTURE_TIME)
        assert await store.load(invocation) is None
        return
    await log.settle_invocation(
        scope, receipt, SettledInvocation(status="COMPLETED", payload_ref=source), lease=lease
    )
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
        await store.load(invocation)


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
