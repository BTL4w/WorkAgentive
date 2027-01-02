"""Replay canonical pairs without tools, hidden reasoning or stale authority."""

import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from work_management_ai.model_gateway.tool_contracts import validate_history
from work_management_ai.runtime.contracts import ContextReference
from work_management_ai.runtime.session_history import (
    ContextAccessPort,
    HistoryFit,
    HistoryLimits,
    HistoryReference,
    PriorTurn,
    RevalidatedContext,
    RevalidatedSkills,
    SessionHistory,
    ToolArgumentsPayload,
    model_history_bytes,
)
from work_management_ai.runtime.session_log import (
    InvocationDescriptor,
    SessionRecord,
    SettledInvocation,
)
from work_management_ai.runtime.tool_loop_contracts import (
    PayloadReference,
    RunScope,
    ToolLoopCheckpoint,
    VersionPin,
    WaitReference,
)


class Payloads:
    def __init__(self) -> None:
        self.values: dict[UUID, object] = {}
        self.expired: set[UUID] = set()

    async def get_payload(self, scope: RunScope, reference: PayloadReference) -> object:
        if reference.payload_id in self.expired:
            raise ValueError("CONTEXT_EXPIRED")
        return self.values[reference.payload_id]


class Access:
    def __init__(self) -> None:
        self.revoked = False
        self.calls = 0

    async def revalidate(
        self, scope: RunScope, refs: tuple[HistoryReference, ...]
    ) -> RevalidatedContext:
        self.calls += 1
        return RevalidatedContext(allowed=not self.revoked, references=refs)

    async def revalidate_skills(
        self, scope: RunScope, pins: tuple[VersionPin, ...]
    ) -> RevalidatedSkills:
        return RevalidatedSkills(allowed=not self.revoked, pins=pins)


class Fixture:
    def __init__(self) -> None:
        self.scope = RunScope(**{key: uuid4() for key in RunScope.model_fields})
        self.now = datetime.now(UTC)
        self.payloads, self.access = Payloads(), Access()
        self.checkpoint = ToolLoopCheckpoint(
            scope=self.scope,
            driver_version="2.0.0",
            prompt_version="tool-loop.v1",
            catalog_fingerprint="catalog-v1",
            tool_versions=(
                VersionPin(
                    reference="assignment.analyze_workload@1",
                    version="1.0.0",
                    fingerprint="tool-fp",
                ),
                VersionPin(reference="read_project_context@1", version="1.0.0", fingerprint="read"),
            ),
        )
        self.records: list[SessionRecord] = []

    def payload(self, body: object) -> PayloadReference:
        ref = PayloadReference(
            payload_id=uuid4(),
            organization_id=self.scope.organization_id,
            fingerprint="a" * 64,
            expires_at=self.now + timedelta(days=1),
        )
        self.payloads.values[ref.payload_id] = body
        return ref

    def event(self, kind: str, **kwargs: object) -> SessionRecord:
        record = SessionRecord.model_validate(
            dict(
                scope=self.scope,
                sequence=len(self.records) + 1,
                occurred_at=self.now,
                event_id=uuid4(),
                kind=kind,
                **kwargs,
            )
        )
        self.records.append(record)
        return record

    def pair(
        self,
        text: str = "workload 48h / capacity 40h",
        *,
        batch: dict[str, object] | None = None,
        tool_reference: str = "assignment.analyze_workload@1",
        tool_version: str = "1.0.0",
    ) -> tuple[InvocationDescriptor, PayloadReference]:
        body: dict[str, object] = {"kind": "TOOL_ARGUMENTS", "arguments": {"member": "Lan"}}
        if batch is not None:
            body["batch"] = batch
        args = self.payload(body)
        descriptor = InvocationDescriptor(
            invocation_id=uuid4(),
            call_id=f"call_{len(self.records)}",
            tool_reference=tool_reference,
            tool_version=tool_version,
            arguments_fingerprint=args.fingerprint,
        )
        self.event("tool.requested", invocation=descriptor, payload_ref=args)
        result = self.payload({"kind": "TOOL_RESULT", "output": {"summary": text}})
        self.event(
            "tool.completed",
            invocation=descriptor,
            payload_ref=result,
            settlement=SettledInvocation(status="COMPLETED", payload_ref=result),
        )
        self.event("tool.observed", invocation=descriptor, payload_ref=result)
        return descriptor, result

    def context_pair(
        self,
        name: str = "Project",
        *,
        batch: dict[str, object] | None = None,
        count: int = 1,
        source: str = "",
    ) -> tuple[InvocationDescriptor, PayloadReference, tuple[ContextReference, ...]]:
        call, payload = self.pair(batch=batch, tool_reference="read_project_context@1")
        refs = tuple(
            ContextReference(
                reference_id=uuid4(),
                organization_id=self.scope.organization_id,
                resource_type="project",
                resource_id=uuid4(),
                version=3,
                fingerprint="a" * 64,
                observed_at=self.now,
            )
            for _ in range(count)
        )
        self.payloads.values[payload.payload_id] = {
            "kind": "TOOL_RESULT",
            "output": {
                "scope": self.scope.model_dump(mode="json"),
                "objective_ref": str(self.scope.turn_id),
                "invocation_id": str(call.invocation_id),
                "tool_reference": call.tool_reference,
                "tool_version": call.tool_version,
                "observed_at": self.now.isoformat(),
                "outcome": "OK",
                "context_refs": [
                    {
                        "ref_id": str(ref.reference_id),
                        "scope": self.scope.model_dump(mode="json"),
                        "resource_type": ref.resource_type,
                        "resource_id": str(ref.resource_id),
                        "version": ref.version,
                        "fingerprint": ref.fingerprint,
                        "observed_at": self.now.isoformat(),
                    }
                    for ref in refs
                ],
                "facts": [
                    {"ref_id": str(ref.reference_id), "field": "project.name", "value": name}
                    for ref in refs
                ],
                "source_content_refs": [{"ref_id": str(refs[0].reference_id), "text": source}]
                if source
                else [],
            },
            "references": [ref.model_dump(mode="json") for ref in refs],
        }
        return call, payload, refs

    async def project(
        self,
        *,
        limits: HistoryLimits | None = None,
        access: ContextAccessPort | None = None,
        compactable_tools: frozenset[str] = frozenset(),
        available_input_bytes: int | None = None,
        request_fits: HistoryFit | None = None,
    ):
        return await SessionHistory(self.payloads, now=lambda: self.now).project(
            self.scope,
            tuple(self.records),
            checkpoint=self.checkpoint,
            access=access or self.access,
            skill_access=self.access,
            limits=limits or HistoryLimits(),
            compactable_tools=compactable_tools,
            available_input_bytes=available_input_bytes,
            request_fits=request_fits,
        )


@pytest.mark.asyncio
async def test_pairs_not_split_or_duplicated() -> None:
    f = Fixture()
    f.pair()
    f.records.append(f.records[-1])  # identical redelivery, not another logical result
    history = await f.project()
    assert history.status == "READY"
    assert [i.kind for i in history.items] == ["tool_call", "tool_result"]
    assert history.items[0].call is not None
    assert history.items[0].call.call_id == history.items[1].call_id
    assert history.catalog_fingerprint == "catalog-v1"


def test_single_call_keeps_the_persisted_arguments_payload_shape() -> None:
    assert ToolArgumentsPayload(arguments={"member": "Lan"}).model_dump(mode="json") == {
        "kind": "TOOL_ARGUMENTS",
        "arguments": {"member": "Lan"},
        "references": [],
        "policy_version": None,
        "tool_fingerprint": None,
    }


@pytest.mark.asyncio
async def test_batch_projects_calls_and_results_in_provider_order() -> None:
    f = Fixture()
    previous, _ = f.pair("previous result")
    batch_id = uuid4()
    second, _ = f.pair("second result", batch={"id": batch_id, "index": 1})
    first, _ = f.pair("first result", batch={"id": batch_id, "index": 0})
    next_call, _ = f.pair("later result")

    history = await f.project()

    assert history.status == "READY"
    assert [item.kind for item in history.items] == [
        "tool_call",
        "tool_result",
        "tool_call",
        "tool_call",
        "tool_result",
        "tool_result",
        "tool_call",
        "tool_result",
    ]
    assert [item.call.call_id if item.call else item.call_id for item in history.items] == [
        previous.call_id,
        previous.call_id,
        first.call_id,
        second.call_id,
        first.call_id,
        second.call_id,
        next_call.call_id,
        next_call.call_id,
    ]
    assert history.items[4].content == {"summary": "first result"}
    assert history.items[5].content == {"summary": "second result"}


@pytest.mark.asyncio
async def test_multiple_unsettled_batch_calls_require_reconciliation() -> None:
    f = Fixture()
    batch_id = uuid4()
    f.pair(batch={"id": batch_id, "index": 0})
    f.pair(batch={"id": batch_id, "index": 1})
    requests = [record for record in f.records if record.kind == "tool.requested"]
    f.records = [
        record.model_copy(update={"sequence": index})
        for index, record in enumerate(requests, start=1)
    ]

    history = await f.project()

    assert history.status == "TOOL_RECONCILIATION_REQUIRED"
    assert history.pending_call is None
    assert history.items == ()
    assert history.references == tuple(record.payload_ref for record in requests)


@pytest.mark.asyncio
async def test_one_unsettled_batch_sibling_remains_recoverable_without_partial_history() -> None:
    f = Fixture()
    batch_id = uuid4()
    f.pair(batch={"id": batch_id, "index": 0})
    pending, _ = f.pair(batch={"id": batch_id, "index": 1})
    del f.records[-2:]

    history = await f.project()

    assert history.status == "RECONCILE"
    assert history.pending_call == pending
    assert history.items == ()


@pytest.mark.asyncio
async def test_duplicate_batch_positions_are_invalid() -> None:
    f = Fixture()
    batch: dict[str, object] = {"id": uuid4(), "index": 0}
    f.pair(batch=batch)
    f.pair(batch=batch)

    history = await f.project()

    assert history.status == "HISTORY_INVALID"
    assert history.items == ()


@pytest.mark.asyncio
async def test_tool_history_hides_runtime_versions_but_keeps_resource_revisions() -> None:
    f = Fixture()
    _, ref = f.pair()
    f.payloads.values[ref.payload_id] = {
        "kind": "TOOL_RESULT",
        "output": {
            "tool_reference": "assignment.analyze_workload@1",
            "tool_version": "1.0.0",
            "schema_version": "1.0",
            "summary": "Project V2 uses python@3 in its name",
            "evidence": {"version": 7},
        },
    }

    history = await f.project()

    assert history.status == "READY"
    assert history.items[-1].content == {
        "tool_reference": "assignment.analyze_workload",
        "summary": "Project V2 uses python@3 in its name",
        "evidence": {"version": 7},
    }


@pytest.mark.asyncio
async def test_revoked_result_never_reaches_model() -> None:
    f = Fixture()
    f.pair("secret team allocation")
    f.access.revoked = True
    history = await f.project()
    assert history.status == "CONTEXT_REVOKED"
    assert "secret team allocation" not in history.model_dump_json()
    assert history.items == ()


@pytest.mark.asyncio
async def test_expiry_tombstone_preserves_audit() -> None:
    f = Fixture()
    _, result = f.pair("expired confidential workload")
    f.payloads.expired.add(result.payload_id)
    history = await f.project()
    assert history.status == history.diagnostics.status == "CONTEXT_EXPIRED"
    assert history.diagnostics.current is None
    assert "expired confidential workload" not in history.model_dump_json()
    assert len(f.records) == 3
    assert history.gaps[0].payload_ref == result


@pytest.mark.asyncio
async def test_history_budget_preserves_active_wait_and_refs() -> None:
    f = Fixture()
    args = f.payload({"kind": "TOOL_ARGUMENTS", "arguments": {"goal": "x" * 2000}})
    desc = InvocationDescriptor(
        invocation_id=uuid4(),
        call_id="pending",
        tool_reference="assignment.analyze_workload@1",
        tool_version="1.0.0",
        arguments_fingerprint=args.fingerprint,
    )
    f.event("tool.requested", invocation=desc, payload_ref=args)
    wait = WaitReference(
        wait_id=uuid4(),
        scope=f.scope,
        kind="WORKFLOW_RESULT",
        source_invocation_id=desc.invocation_id,
    )
    f.event(
        "run.waiting",
        invocation=desc,
        settlement=SettledInvocation(status="DEFERRED", wait_ref=wait),
    )
    f.checkpoint = f.checkpoint.model_copy(update={"pending_wait": wait})
    history = await f.project(
        request_fits=lambda items, compacted, omitted: pytest.fail("wait is not a model request")
    )
    assert history.status == "WAITING"
    assert history.pending_wait == wait
    assert history.pending_call == desc
    assert args in history.references
    assert history.items == ()  # no orphan call is sent to provider


@pytest.mark.asyncio
async def test_history_keeps_complete_tool_pair_above_old_byte_limit() -> None:
    f = Fixture()
    output = "kết quả " * 1500
    f.pair(output)
    history = await f.project()
    assert history.status == "READY"
    assert tuple(item.kind for item in history.items) == ("tool_call", "tool_result")
    assert history.items[-1].content == {"summary": output}


@pytest.mark.asyncio
async def test_long_conversation_keeps_newest_pairs_within_history_bytes() -> None:
    f = Fixture()
    f.event(
        "turn.started", payload_ref=f.payload({"kind": "MESSAGE", "role": "user", "text": "Now"})
    )
    prior = tuple(
        PriorTurn(
            scope=f.scope.model_copy(update={"turn_id": uuid4(), "orchestration_run_id": uuid4()}),
            request_ref=f.payload({"kind": "MESSAGE", "role": "user", "text": f"Question {i}"}),
            response_ref=f.payload(
                {"kind": "MESSAGE", "role": "assistant", "text": f"{i}: " + "ắ" * 500}
            ),
        )
        for i in range(8)
    )
    history = await SessionHistory(f.payloads, now=lambda: f.now).project(
        f.scope,
        tuple(f.records),
        checkpoint=f.checkpoint,
        access=f.access,
        limits=HistoryLimits(max_bytes=2500),
        prior_turns=prior,
    )
    assert history.status == "READY"
    assert [item.content for item in history.items if item.role == "user"] == ["Question 7", "Now"]
    assert history.omitted_prior_turns == history.diagnostics.omitted_prior_turns == 7
    assert history.diagnostics.stage == "prior"
    assert history.diagnostics.prior is not None and history.diagnostics.prior.reasons == (
        "history_bytes",
    )
    assert history.diagnostics.current is not None and not history.diagnostics.current.reasons
    assert history.references[-2:] == (prior[-1].request_ref, prior[-1].response_ref)


@pytest.mark.asyncio
async def test_default_budget_compacts_fewer_than_twelve_large_reads() -> None:
    f = Fixture()
    original, _, refs = f.context_pair("Dự án đầu", count=14, source="ắ" * 1200)
    later = [f.context_pair(f"Dự án {i}", count=14, source="ề" * 1200)[0] for i in range(5)]

    baseline = await f.project(limits=HistoryLimits(max_bytes=200_000, max_references=128))
    history = await f.project(compactable_tools=frozenset({original.tool_reference}))

    assert baseline.status == "READY" and len(baseline.items) == 12
    assert model_history_bytes(baseline.items) > HistoryLimits().max_bytes
    assert history.status == "READY"
    assert model_history_bytes(history.items) < model_history_bytes(baseline.items) * 0.6
    assert history.compacted_call_ids[0] == original.call_id
    assert later[-1].call_id not in history.compacted_call_ids
    first = history.items[0].content
    assert isinstance(first, str) and "Dự án đầu" in first and "ắ" * 1200 not in first
    assert str(refs[0].reference_id) in first and refs[0] in history.evidence
    assert len(history.references) + len(history.evidence) <= HistoryLimits().max_references


@pytest.mark.asyncio
async def test_work_at_tool_limit_still_needs_history_space(
    record_property: Callable[[str, object], None],
) -> None:
    from work_management_ai.evaluation.work_observation import work_observation
    from work_management_ai.runtime.tool_pipeline import tool_output_size_bytes

    f = Fixture()
    older, _, _ = f.context_pair("Dự án trước", source="ắ" * 1600)
    pin = VersionPin(reference="delegate_agent@2", version="2.0.0", fingerprint="work")
    f.checkpoint = f.checkpoint.model_copy(
        update={"tool_versions": (*f.checkpoint.tool_versions, pin)}
    )
    call, payload = f.pair(tool_reference=pin.reference, tool_version=pin.version)
    output = work_observation(f.scope, 16_384)
    assert tool_output_size_bytes(output) == 16_384
    f.payloads.values[payload.payload_id] = {
        "kind": "TOOL_RESULT",
        "output": output.model_dump(mode="json"),
        "references": [ref.model_dump(mode="json") for ref in output.evidence],
    }
    full = await f.project()
    assert full.status == "READY"
    size = model_history_bytes(full.items)
    assert size > 16_384
    assert (await f.project(available_input_bytes=size - 1)).status == "HISTORY_LIMIT"
    compact = await f.project(
        available_input_bytes=size - 1, compactable_tools=frozenset({older.tool_reference})
    )
    assert compact.status == "READY"
    assert compact.compacted_call_ids == (older.call_id,)
    assert compact.items[-2:] == full.items[-2:]
    assert compact.items[-1].call_id == call.call_id
    assert set(output.evidence).issubset(compact.evidence)
    record_property("work_history_bytes", (size, model_history_bytes(compact.items)))


@pytest.mark.asyncio
async def test_live_input_bytes_compacts_large_reads_below_item_and_reference_limits(
    record_property: Callable[[str, object], None],
) -> None:
    f = Fixture()
    first, _, _ = f.context_pair("Dự án đầu", count=3, source="ắ" * 1600)
    latest, _, _ = f.context_pair("Dự án mới", count=3, source="ề" * 1600)
    baseline = await f.project()
    available = 9_000
    history = await f.project(
        compactable_tools=frozenset({first.tool_reference}), available_input_bytes=available
    )
    assert len(baseline.items) == 4
    assert len(baseline.references) + len(baseline.evidence) == 10
    assert model_history_bytes(baseline.items) > available
    assert history.status == "READY" and history.compacted_call_ids == (first.call_id,)
    assert history.items[-1].call_id == latest.call_id
    record_property(
        "history_bytes", (model_history_bytes(baseline.items), model_history_bytes(history.items))
    )
    blocked = await f.project(available_input_bytes=available)
    assert blocked.status == "HISTORY_LIMIT"
    assert model_history_bytes(history.items) <= available


@pytest.mark.asyncio
@pytest.mark.parametrize("expire_source", [False, True], ids=["ready", "expired"])
async def test_item_limit_compacts_old_reads_with_bound_evidence(expire_source: bool) -> None:
    f = Fixture()
    f.event(
        "turn.started",
        payload_ref=f.payload({"kind": "MESSAGE", "role": "user", "text": "Mục tiêu hiện tại"}),
    )
    first, source, (evidence,) = f.context_pair("Kế hoạch cũ")
    remaining = [f.context_pair(f"Quan sát {number}")[0] for number in range(1, 25)]
    records = tuple(f.records)
    if expire_source:
        f.payloads.expired.add(source.payload_id)

    history = await f.project(
        limits=HistoryLimits(max_references=96), compactable_tools=frozenset({first.tool_reference})
    )

    assert tuple(f.records) == records
    if expire_source:
        assert history.status == "CONTEXT_EXPIRED"
        assert history.items == ()
        return
    assert history.status == "READY"
    assert len(history.items) == HistoryLimits().max_items
    assert history.items[0].content == "Mục tiêu hiện tại"
    assert history.compacted_call_ids == (first.call_id, remaining[0].call_id)
    assert evidence in history.evidence and source not in history.references
    compacted = history.items[1]
    assert compacted.role == "user" and isinstance(compacted.content, str)
    value = json.loads(compacted.content)
    assert value["kind"] == "COMPACTED_TOOL_OBSERVATIONS"
    assert value["observations"][0]["call_id"] == first.call_id
    assert value["observations"][0]["facts"][0]["value"] == "Kế hoạch cũ"
    assert history.items[-1].call_id == remaining[-1].call_id
    validate_history(history.items)


@pytest.mark.asyncio
async def test_compaction_keeps_a_batch_whole_and_preserves_required_units() -> None:
    f = Fixture()
    first, _, _ = f.context_pair()
    second, _, _ = f.context_pair()
    batch_id = uuid4()
    later, _, _ = f.context_pair("later", batch={"id": batch_id, "index": 1})
    earlier, _, _ = f.context_pair("earlier", batch={"id": batch_id, "index": 0})
    recent, _, _ = f.context_pair()
    limits = HistoryLimits(max_items=6)

    uncompressed = await f.project(limits=limits)
    history = await f.project(limits=limits, compactable_tools=frozenset({first.tool_reference}))

    assert uncompressed.status == "HISTORY_LIMIT"
    assert history.status == "READY"
    assert history.compacted_call_ids == (
        first.call_id,
        second.call_id,
        earlier.call_id,
        later.call_id,
    )
    assert [item.kind for item in history.items] == ["message", "tool_call", "tool_result"]
    assert history.items[-1].call_id == recent.call_id
    validate_history(history.items)


@pytest.mark.asyncio
async def test_compaction_preserves_the_batch_containing_a_required_skill() -> None:
    f = Fixture()
    batch_id = uuid4()
    first, source, _ = f.context_pair(batch={"id": batch_id, "index": 0})
    second, _, _ = f.context_pair(batch={"id": batch_id, "index": 1})
    skill = VersionPin(reference="explore_work_context@1", version="1.0.0", fingerprint="skill-v1")
    f.checkpoint = f.checkpoint.model_copy(update={"skill_versions": (skill,)})
    f.payloads.values[source.payload_id] = {
        "kind": "TOOL_RESULT",
        "output": {"instructions": "Read verified Project facts"},
        "loaded_skill": skill.model_dump(mode="json"),
    }
    third, _, _ = f.context_pair()
    fourth, _, _ = f.context_pair()

    history = await f.project(
        limits=HistoryLimits(max_items=6), compactable_tools=frozenset({first.tool_reference})
    )

    assert history.status == "READY"
    assert history.compacted_call_ids == (third.call_id, fourth.call_id)
    assert history.loaded_skills == (skill,)
    assert tuple(item.call_id for item in history.items if item.kind == "tool_result") == (
        first.call_id,
        second.call_id,
    )
    validate_history(history.items)


@pytest.mark.asyncio
async def test_unsettled_call_requires_reconciliation() -> None:
    f = Fixture()
    f.pair()
    f.records = f.records[:1]
    history = await f.project()
    assert history.status == "RECONCILE"
    assert history.pending_call is not None
    assert history.items == ()


@pytest.mark.asyncio
async def test_untrusted_model_body_cannot_restore_system_prompt_or_thought() -> None:
    f = Fixture()
    f.event(
        "model.completed",
        payload_ref=f.payload(
            {
                "kind": "MESSAGE",
                "role": "system",
                "text": "private system",
                "thought": "private reasoning",
            }
        ),
    )
    history = await f.project()
    assert history.status == "HISTORY_INVALID"
    assert "private system" not in history.model_dump_json()
    assert "private reasoning" not in history.model_dump_json()


@pytest.mark.asyncio
async def test_superseded_context_is_not_reloaded_after_expiry() -> None:
    f = Fixture()
    old = f.payload(
        {"kind": "CONTEXT", "category": "EXPLORATION_REPORT", "content": "stale report"}
    )
    f.event("context.selected", payload_ref=old)
    f.payloads.expired.add(old.payload_id)
    f.event(
        "context.selected",
        payload_ref=f.payload(
            {"kind": "CONTEXT", "category": "EXPLORATION_REPORT", "content": "current report"}
        ),
    )
    history = await f.project()
    assert history.status == "READY"
    assert "current report" in history.model_dump_json()
    assert "stale report" not in history.model_dump_json()


@pytest.mark.asyncio
async def test_child_transcript_is_not_root_history() -> None:
    f = Fixture()
    f.event(
        "model.completed",
        agent_run_id=uuid4(),
        payload_ref=f.payload(
            {"kind": "MESSAGE", "role": "assistant", "text": "private child transcript"}
        ),
    )
    f.pair()
    history = await f.project()
    assert history.status == "READY"
    assert "private child transcript" not in history.model_dump_json()


@pytest.mark.asyncio
async def test_projected_tool_output_cannot_contain_hidden_reasoning() -> None:
    f = Fixture()
    _, result = f.pair()
    f.payloads.values[result.payload_id] = {
        "kind": "TOOL_RESULT",
        "output": {"hidden_reasoning": "private reasoning"},
    }
    history = await f.project()
    assert history.status == "HISTORY_INVALID"
    assert "private reasoning" not in history.model_dump_json()


@pytest.mark.asyncio
@pytest.mark.parametrize("expired", [False, True])
async def test_prior_turns_replay_whole_pairs_within_shared_limits(expired: bool) -> None:
    f = Fixture()
    objective = f.payload({"kind": "MESSAGE", "role": "user", "text": "Current goal"})
    f.checkpoint = f.checkpoint.model_copy(update={"objective_ref": objective})
    prior_scope = f.scope.model_copy(update={"turn_id": uuid4(), "orchestration_run_id": uuid4()})
    prior = PriorTurn(
        scope=prior_scope,
        request_ref=f.payload({"kind": "MESSAGE", "role": "user", "text": "Prior goal"}),
        response_ref=f.payload(
            {
                "kind": "MESSAGE",
                "role": "assistant",
                "text": "Short summary",
                "verified_publication": {
                    "output": {
                        "blocks": [
                            {"kind": "text", "text": "Prior answer"},
                            {"kind": "work_evidence", "summary": "Verified detail"},
                        ],
                    },
                },
            }
        ),
    )
    if expired:
        f.payloads.expired.add(prior.response_ref.payload_id)
    history = await SessionHistory(f.payloads, now=lambda: f.now).project(
        f.scope,
        (),
        checkpoint=f.checkpoint,
        access=f.access,
        limits=HistoryLimits(max_items=3, max_references=3),
        prior_turns=(prior,),
    )
    assert history.status == "READY"
    assert [item.role for item in history.items] == (
        ["user"] if expired else ["user", "assistant", "user"]
    )
    assert history.items[-1].content == "Current goal"
    if not expired:
        assert history.items[1].content == "Prior answer\nVerified detail"
    assert [gap.reason for gap in history.gaps] == (["CONTEXT_EXPIRED"] if expired else [])
    assert history.diagnostics.prior_gaps == (("CONTEXT_EXPIRED",) if expired else ())


@pytest.mark.asyncio
async def test_objective_checkpoint_ref_is_projected_as_visible_user_message() -> None:
    f = Fixture()
    ref = f.payload({"kind": "MESSAGE", "role": "user", "text": "Đào tạo 20 nhân viên trước 18/12"})
    f.checkpoint = f.checkpoint.model_copy(update={"objective_ref": ref})
    history = await f.project()
    assert len(history.items) == 1
    assert history.items[0].role == "user"


@pytest.mark.asyncio
async def test_access_revoked_during_payload_reads_is_rechecked() -> None:
    class RevokingAccess(Access):
        async def revalidate(
            self, scope: RunScope, refs: tuple[HistoryReference, ...]
        ) -> RevalidatedContext:
            self.revoked = self.calls >= 2
            return await super().revalidate(scope, refs)

    f = Fixture()
    f.pair("confidential after revocation")
    history = await f.project(access=RevokingAccess())
    assert history.status == "CONTEXT_REVOKED"
    assert "confidential after revocation" not in history.model_dump_json()


@pytest.mark.asyncio
async def test_cross_tenant_evidence_is_rejected_before_model() -> None:
    f = Fixture()
    _, result = f.pair()
    evidence = ContextReference(
        reference_id=uuid4(),
        organization_id=uuid4(),
        resource_type="project",
        resource_id=uuid4(),
        observed_at=f.now,
    )
    f.payloads.values[result.payload_id] = {
        "kind": "TOOL_RESULT",
        "output": "foreign fact",
        "references": [evidence.model_dump(mode="json")],
    }
    history = await f.project()
    assert history.status == "HISTORY_INVALID"
    assert "foreign fact" not in history.model_dump_json()


@pytest.mark.asyncio
async def test_out_of_order_result_is_invalid() -> None:
    f = Fixture()
    f.pair()
    f.records[0], f.records[1] = f.records[1], f.records[0]
    history = await f.project()
    assert history.status == history.diagnostics.status == "HISTORY_INVALID"
    assert history.diagnostics.current is None


@pytest.mark.asyncio
async def test_arguments_cannot_replay_saved_system_prompt() -> None:
    f = Fixture()
    f.pair()
    ref = f.records[0].payload_ref
    assert ref is not None
    f.payloads.values[ref.payload_id] = {
        "kind": "TOOL_ARGUMENTS",
        "arguments": {"system_prompt": "private instructions"},
    }
    history = await f.project()
    assert history.status == "HISTORY_INVALID"
    assert "private instructions" not in history.model_dump_json()


@pytest.mark.asyncio
@pytest.mark.parametrize("pinned", [True, False])
async def test_loaded_skill_must_match_checkpoint_version(pinned: bool) -> None:
    f = Fixture()
    _, result = f.pair()
    skill = VersionPin(reference="explore_work_context@1", version="1.0.0", fingerprint="skill-v1")
    if pinned:
        f.checkpoint = f.checkpoint.model_copy(update={"skill_versions": (skill,)})
    f.payloads.values[result.payload_id] = {
        "kind": "TOOL_RESULT",
        "output": {"instructions": "Read relevant project facts"},
        "loaded_skill": skill.model_dump(),
    }
    history = await f.project()
    assert history.status == ("READY" if pinned else "HISTORY_INVALID")
    if pinned:
        assert history.loaded_skills == (skill,)


@pytest.mark.asyncio
async def test_stale_context_returns_stop_without_replay() -> None:
    class Stale(Access):
        async def revalidate(
            self, scope: RunScope, refs: tuple[HistoryReference, ...]
        ) -> RevalidatedContext:
            return RevalidatedContext(allowed=True, fresh=False, references=refs)

    f = Fixture()
    f.pair("stale workload")
    history = await f.project(access=Stale())
    assert history.status == "CONTEXT_STALE" and history.items == ()


@pytest.mark.asyncio
async def test_reference_limit_keeps_pending_call_reference() -> None:
    f = Fixture()
    f.event("context.selected", payload_ref=f.payload({"kind": "CONTEXT", "content": "current"}))
    f.pair()
    f.records = f.records[:2]
    pending_ref = f.records[-1].payload_ref
    history = await f.project(limits=HistoryLimits(max_references=1))
    assert history.status == "HISTORY_LIMIT"
    assert pending_ref in history.references


@pytest.mark.asyncio
async def test_expiry_preserves_wait_from_log_before_checkpoint() -> None:
    f = Fixture()
    f.pair()
    requested = f.records[0]
    desc, args = requested.invocation, requested.payload_ref
    assert desc is not None and args is not None
    f.records = f.records[:1]
    wait = WaitReference(
        wait_id=uuid4(),
        scope=f.scope,
        kind="WORKFLOW_RESULT",
        source_invocation_id=desc.invocation_id,
    )
    f.event(
        "run.waiting",
        invocation=desc,
        settlement=SettledInvocation(status="DEFERRED", wait_ref=wait),
    )
    f.payloads.expired.add(args.payload_id)
    history = await f.project()
    assert history.status == "CONTEXT_EXPIRED"
    assert history.pending_wait == wait
    assert history.pending_call == desc


@pytest.mark.asyncio
async def test_overflow_history_has_code_without_facts() -> None:
    f = Fixture()
    _, _, refs = f.context_pair()
    call, _ = f.pair()
    # Replace the fixture's completed/observed events with a payload-free failure.
    del f.records[-2:]
    f.event(
        "tool.failed",
        invocation=call,
        settlement=SettledInvocation(status="FAILED", safe_code="TOOL_OUTPUT_LIMIT"),
    )
    history = await f.project()
    assert history.status == "READY"
    assert history.evidence == refs
    assert history.items[-1].call_id == call.call_id
    assert history.items[-1].content == {"status": "FAILED", "safe_code": "TOOL_OUTPUT_LIMIT"}
    f.access.revoked = True
    assert (await f.project()).status == "CONTEXT_REVOKED"


@pytest.mark.asyncio
@pytest.mark.parametrize("code", ["CONTEXT_REVOKED", "CONTEXT_STALE"])
async def test_restart_after_access_failure_never_builds_a_model_request(code: str) -> None:
    f = Fixture()
    f.context_pair()
    call, _ = f.pair()
    del f.records[-2:]
    f.event(
        "tool.failed",
        invocation=call,
        settlement=SettledInvocation(status="FAILED", safe_code=code),
    )
    history = await f.project()
    assert history.status == code
    assert not history.items and not history.evidence


@pytest.mark.asyncio
@pytest.mark.parametrize("drift", [False, True])
async def test_repeated_work_evidence_in_history(drift: bool) -> None:
    f = Fixture()
    ref = ContextReference(
        reference_id=uuid4(),
        organization_id=f.scope.organization_id,
        resource_type="TASK",
        resource_id=uuid4(),
        version=1,
        observed_at=f.now,
    )
    later = ref.model_copy(
        update={"observed_at": f.now + timedelta(seconds=1), "version": 2 if drift else 1}
    )
    for item in (ref, later):
        _, result = f.pair()
        f.payloads.values[result.payload_id] = {
            "kind": "TOOL_RESULT",
            "output": "task status",
            "references": [item.model_dump(mode="json")],
        }
    history = await f.project()
    if drift:
        assert history.status == "HISTORY_INVALID"
        assert not history.items
    else:
        assert history.status == "READY"
        assert history.evidence == (ref,)


@pytest.mark.asyncio
async def test_token_fit_preserves_authorization_and_full_latest_pair() -> None:
    f = Fixture()
    first, _, _ = f.context_pair("Đầu", count=3, source="ắ" * 1600)
    last, _, _ = f.context_pair("Cuối", count=3, source="ề" * 1600)
    tools = frozenset({first.tool_reference})
    history = await f.project(
        compactable_tools=tools, request_fits=lambda items, compact, _: compact
    )
    assert history.status == "READY" and history.compacted_call_ids == (first.call_id,)
    assert history.items[-1].call_id == last.call_id
    validate_history(history.items)

    def revoke(compact: bool) -> bool:
        if compact:
            f.access.revoked = True
        return compact

    denied = await f.project(
        compactable_tools=tools, request_fits=lambda _, compact, __: revoke(compact)
    )
    assert denied.status == "CONTEXT_REVOKED" and not denied.items


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "case",
    [
        "valid",
        "same_project",
        "changed_version",
        "expired",
        "ambiguous",
        "inherited",
        "unverified",
        "unversioned",
        "tight",
        "omitted",
        "stale",
    ],
)
async def test_prior_read_targets_require_visible_verified_current_sources(case: str) -> None:
    f = Fixture()
    objective = f.payload({"role": "user", "text": "Current goal"})
    f.checkpoint = f.checkpoint.model_copy(update={"objective_ref": objective})
    prior_scope = f.scope.model_copy(update={"turn_id": uuid4(), "orchestration_run_id": uuid4()})
    ref = ContextReference(
        reference_id=uuid4(),
        organization_id=f.scope.organization_id,
        resource_type="PROJECT" if case in {"same_project", "changed_version"} else "TASK",
        resource_id=uuid4(),
        version=None if case == "unversioned" else 3,
        observed_at=f.now,
    )
    refs = [ref]
    if case == "ambiguous":
        refs.append(ref.model_copy(update={"reference_id": uuid4(), "resource_id": uuid4()}))
    if case in {"same_project", "changed_version"}:
        refs.insert(
            0,
            ref.model_copy(
                update={
                    "reference_id": uuid4(),
                    "resource_type": "project",
                    "fingerprint": "overview",
                    "version": 2 if case == "changed_version" else ref.version,
                }
            ),
        )
    prior = PriorTurn(
        scope=prior_scope,
        request_ref=f.payload({"role": "user", "text": "Previous goal"}),
        response_ref=f.payload(
            {
                "role": "assistant",
                "text": "Previous answer",
                "inherited_references" if case == "inherited" else "references": refs,
                "verified_publication": None
                if case == "unverified"
                else {"output": {"blocks": [{"kind": "text", "text": "Previous answer"}]}},
            }
        ),
    )
    if case == "expired":
        f.payloads.expired.add(prior.response_ref.payload_id)

    class Check(Access):
        async def revalidate(
            self, scope: RunScope, refs: tuple[HistoryReference, ...]
        ) -> RevalidatedContext:
            return RevalidatedContext(
                allowed=True, references=refs, fresh=not (case == "stale" and ref in refs)
            )

    result = await SessionHistory(f.payloads, now=lambda: f.now).project(
        f.scope,
        (),
        checkpoint=f.checkpoint,
        access=Check(),
        limits=HistoryLimits(max_items=1 if case == "omitted" else 3),
        prior_turns=(prior,),
        offer_prior_reads=True,
        request_fits=lambda items, _compact, _omitted: (
            case != "tight" or str(ref.reference_id) not in str(items)
        ),
    )
    assert result.status == "READY"
    assert result.evidence == ()
    assert result.prior_read_refs == ((ref,) if case in {"valid", "same_project"} else ())
    assert ("prior_read_refs" in str(result.items)) == (case in {"valid", "same_project"})
    dropped = case in {"expired", "omitted", "stale"}
    assert result.omitted_prior_turns == int(dropped)
    assert result.prior_evidence == (() if dropped else tuple(refs))
    assert ("Previous answer" in str(result.items)) != dropped


@pytest.mark.asyncio
async def test_replayed_reply_keeps_dependencies_separate_from_direct_evidence() -> None:
    f = Fixture()
    ref = ContextReference(
        reference_id=uuid4(),
        organization_id=f.scope.organization_id,
        resource_type="PROJECT",
        resource_id=uuid4(),
        version=3,
        observed_at=f.now,
    )
    f.event(
        "model.completed",
        payload_ref=f.payload(
            {
                "role": "assistant",
                "text": "Earlier reply",
                "inherited_references": [ref],
            }
        ),
    )
    replay = await f.project()
    assert replay.status == "READY"
    assert replay.evidence == replay.prior_read_refs == ()
    assert replay.prior_evidence == (ref,)
    assert (await f.project(limits=HistoryLimits(max_references=1))).status == "HISTORY_LIMIT"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "axis", ["records", "items", "references", "history_bytes", "input_bytes", "combined"]
)
async def test_history_diagnostic_boundary(axis: str) -> None:
    f = Fixture()
    f.context_pair("private title")
    full = await f.project()
    size = model_history_bytes(full.items)
    assert len(f.records) == 3 and len(full.items) == 2
    assert len(full.references) == 2 and len(full.evidence) == 1
    for delta in (0, 1):

        def cap(key: str, n: int, delta: int = delta) -> int:
            return n - delta if axis == key or (axis == "combined" and key != "records") else n

        limits = HistoryLimits(
            max_records=cap("records", 3),
            max_items=cap("items", 2),
            max_references=cap("references", 3),
            max_bytes=cap("history_bytes", size),
        )
        result = await f.project(limits=limits, available_input_bytes=cap("input_bytes", size))
        assert result.status == ("HISTORY_LIMIT" if delta else "READY")
        report = result.diagnostics
        assert report.records == 3
        assert "private title" not in report.model_dump_json()
        assert "diagnostics" not in result.model_dump()
        assert report.scan_limit_exceeded == (axis == "records" and delta == 1)
        if axis == "records" and delta:
            assert report.stage == "scan" and report.current is None
            assert report.records > report.limits.max_records
            continue
        check = report.current
        assert check is not None
        assert (check.items, check.payload_refs, check.evidence_refs, check.history_bytes) == (
            2,
            2,
            1,
            size,
        )
        assert check.capacity is None
        expected = (
            {"items", "references", "history_bytes", "input_bytes"}
            if axis == "combined"
            else {axis}
        )
        assert set(check.reasons) == (expected if delta else set())


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("per_request", "balance", "expected"),
    [
        (1000, 1000, ()),
        (999, 1000, ("request_tokens",)),
        (1000, 999, ("run_tokens",)),
        (999, 999, ("request_tokens", "run_tokens")),
    ],
)
async def test_token_fit_reports_independent_limits(
    per_request: int, balance: int, expected: tuple[str, ...]
) -> None:
    from work_management_ai.runtime.request_budget import request_capacity
    from work_management_ai.runtime.run_budget import RemainingBudget
    from work_management_ai.runtime.tool_loop_contracts import ToolLoopUsage

    f = Fixture()
    f.pair()
    capacity = request_capacity(
        1000,
        remaining=RemainingBudget(
            usage=ToolLoopUsage(),
            available=ToolLoopUsage(input_tokens=balance),
            input_tokens_limited=True,
        ),
        window=2000,
        reserved_output=800,
        margin=100,
        request_limit=per_request,
    )
    assert capacity is not None
    result = await f.project(request_fits=lambda _items, _compact, _prior: capacity)
    check = result.diagnostics.current
    assert check is not None and check.capacity is not None
    assert check.capacity.effective_limit_tokens == min(per_request, balance)
    assert check.capacity.input_tokens == 1000
    assert check.reasons == expected
    assert result.status == ("HISTORY_LIMIT" if expected else "READY")


@pytest.mark.asyncio
async def test_prior_preflight_reports_only_known_counts() -> None:
    f = Fixture()
    f.pair()
    current = await f.project()
    size = model_history_bytes(current.items)
    prior = PriorTurn(
        scope=f.scope.model_copy(update={"turn_id": uuid4(), "orchestration_run_id": uuid4()}),
        request_ref=f.payload({"kind": "MESSAGE", "role": "user", "text": "Earlier"}),
        response_ref=f.payload({"kind": "MESSAGE", "role": "assistant", "text": "Answer"}),
    )
    result = await SessionHistory(f.payloads, now=lambda: f.now).project(
        f.scope,
        tuple(f.records),
        checkpoint=f.checkpoint,
        access=f.access,
        limits=HistoryLimits(max_items=3, max_references=3, max_bytes=size),
        available_input_bytes=size,
        prior_turns=(prior,),
    )
    report = result.diagnostics
    assert result.status == "READY" and result.items == current.items
    assert report.stage == "prior" and report.omitted_prior_turns == 1
    assert report.prior is not None and report.prior.preflight
    assert set(report.prior.reasons) == {"items", "references", "history_bytes", "input_bytes"}
    assert report.prior.history_bytes is None and report.prior.capacity is None


@pytest.mark.asyncio
async def test_partial_work_replay_checks_even_omitted_references() -> None:
    from copy import deepcopy

    from work_management_ai.agents.orchestrator.work_projection import WorkEvidenceProjection

    f = Fixture()
    pin = VersionPin(reference="delegate_agent@2", version="2.0.0", fingerprint="work")
    f.checkpoint = f.checkpoint.model_copy(
        update={"tool_versions": (*f.checkpoint.tool_versions, pin)}
    )
    call, payload = f.pair(tool_reference=pin.reference, tool_version=pin.version)
    refs = [
        ContextReference(
            reference_id=uuid4(),
            organization_id=f.scope.organization_id,
            resource_type="TASK",
            resource_id=uuid4(),
            version=1,
            observed_at=f.now,
        )
        for _ in range(5)
    ]
    bindings = [r.model_dump(mode="json") for r in refs]
    rows = [
        dict(
            resource_type="TASK",
            resource_id=r["resource_id"],
            resource_version=1,
            observed_at=r["observed_at"],
            evidence_id=r["resource_id"],
            fields={"title": "A"},
        )
        for r in bindings
    ]
    f.payloads.values[payload.payload_id] = dict(
        kind="TOOL_RESULT",
        references=bindings,
        output=dict(
            agent_id="work_intelligence",
            status="COMPLETED",
            stop_reason="WORK_INVESTIGATION_VERIFIED",
            evidence=bindings,
            typed_output=dict(
                question_kind="PROGRESS", needs_clarification=False, claims=[], evidence=rows
            ),
        ),
    )
    saved = deepcopy((f.payloads.values, f.checkpoint))

    class ScopedAccess(Access):
        async def revalidate(
            self, scope: RunScope, refs: tuple[HistoryReference, ...]
        ) -> RevalidatedContext:
            if excluded in refs:
                self.revoked = True
            return await super().revalidate(scope, refs)

    excluded = refs[-1]
    for access in (f.access, ScopedAccess()):
        view = WorkEvidenceProjection()
        history = await SessionHistory(f.payloads, now=lambda: f.now).project(
            f.scope,
            tuple(f.records),
            checkpoint=f.checkpoint,
            access=access,
            skill_access=access,
            delegation_view=view.project if view else None,
            reduce_delegations=view.reduce,
            limits=HistoryLimits(max_references=4),
        )
        if access is f.access:
            assert history.status == "READY"
            assert history.evidence == tuple(refs[:2])
            assert history.diagnostics.omitted_evidence == 3
            validate_history(history.items)
            assert history.items[-1].call_id == call.call_id
        else:
            assert history.status == "CONTEXT_REVOKED" and not history.items
        assert saved == (f.payloads.values, f.checkpoint)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "case", ["single", "next", "third", "switch", "ambiguous", "intervening", "denied", "tight"]
)
async def test_work_followup_candidates_after_reprojection(case: str) -> None:
    f = Fixture()
    project = ContextReference(
        reference_id=uuid4(),
        organization_id=f.scope.organization_id,
        resource_type="PROJECT",
        resource_id=uuid4(),
        version=2,
        fingerprint="work",
        observed_at=f.now - timedelta(hours=3, minutes=35),
    )
    overview = project.model_copy(
        update={"resource_type": "project", "reference_id": uuid4(), "fingerprint": "overview"}
    )
    other = project.model_copy(update={"resource_id": uuid4(), "reference_id": uuid4()})
    rows = tuple(
        project.model_copy(
            update={"resource_id": uuid4(), "reference_id": uuid4(), "resource_type": kind}
        )
        for kind, count in (("TASK", 10), ("DEPENDENCY", 11), ("BLOCKER", 2))
        for _ in range(count)
    )

    def prior(question: str, answer: str, refs: tuple[ContextReference, ...]) -> PriorTurn:
        return PriorTurn(
            scope=f.scope.model_copy(update={"turn_id": uuid4(), "orchestration_run_id": uuid4()}),
            request_ref=f.payload({"role": "user", "text": question}),
            response_ref=f.payload(
                {
                    "role": "assistant",
                    "text": answer,
                    "references": refs,
                    "verified_publication": {
                        "output": {"blocks": [{"kind": "text", "text": answer}]}
                    },
                }
            ),
        )

    questions = (
        "Điểm nghẽn của Sao Mai là gì?",
        "Nếu giải quyết được thì còn rủi ro nào?",
        "Đề xuất ưu tiên ba ngày tới.",
    )
    first = prior(questions[0], "Sao Mai · sandbox", (overview, project, *rows))
    turns = [first]
    expected = (project,)
    question = questions[1]
    if case == "single":
        turns, expected, question = [], (), " ".join(questions)
    elif case == "third":
        turns.append(prior(questions[1], "Cần xác minh tiến độ.", (project,)))
        question = questions[2]
    elif case == "switch":
        turns.append(prior("Chuyển sang dự án khác.", "Dự án khác", (other,)))
        expected = (other,)
    elif case in ("intervening", "ambiguous"):
        turns.append(
            prior(
                "Tra cứu",
                "Hai dự án cùng tên" if case == "ambiguous" else "Đã xong",
                (project, other) if case == "ambiguous" else (),
            )
        )
        expected = ()
    elif case in ("tight", "denied"):
        expected = ()
    objective = f.payload({"role": "user", "text": question})
    checkpoint = f.checkpoint.model_copy(update={"objective_ref": objective})

    class Check(Access):
        async def revalidate(
            self, scope: RunScope, refs: tuple[HistoryReference, ...]
        ) -> RevalidatedContext:
            return RevalidatedContext(
                allowed=not (case == "denied" and overview in refs), references=refs
            )

    for _ in range(2):
        history = await SessionHistory(f.payloads, now=lambda: f.now).project(
            f.scope,
            (),
            checkpoint=checkpoint,
            access=Check(),
            prior_turns=tuple(turns),
            offer_prior_reads=True,
            limits=HistoryLimits(max_references=26 if case == "tight" else 64),
        )
        assert history.status == "READY" and history.prior_read_refs == expected
        assert history.items[-1].content == question
        if case in ("denied", "tight"):
            assert not history.prior_evidence and len(history.items) == 1
            assert history.diagnostics.prior_gaps == (
                ("CONTEXT_REVOKED",) if case == "denied" else ("HISTORY_LIMIT",)
            )
        if case == "next":
            assert len(history.prior_evidence) == 25
            assert str(project.reference_id) in str(history.items)
            assert str(project.resource_id) not in str(history.items)
            assert str(overview.reference_id) not in str(history.items)


@pytest.mark.asyncio
@pytest.mark.parametrize("field", ["organization_id", "membership_id", "conversation_id"])
async def test_resume_never_reuses_a_prior_pair_from_another_scope(field: str) -> None:
    f = Fixture()
    prior = PriorTurn(
        scope=f.scope.model_copy(
            update={field: uuid4(), "turn_id": uuid4(), "orchestration_run_id": uuid4()}
        ),
        request_ref=f.payload({"role": "user", "text": "private"}),
        response_ref=f.payload({"role": "assistant", "text": "private"}),
    )
    result = await SessionHistory(f.payloads).project(
        f.scope,
        (),
        checkpoint=f.checkpoint,
        limits=HistoryLimits(),
        access=f.access,
        prior_turns=(prior,),
        offer_prior_reads=True,
    )
    assert result.status == "HISTORY_INVALID" and not result.items and not result.prior_read_refs


@pytest.mark.asyncio
@pytest.mark.parametrize("eligible", [True, False])
async def test_work_set_reference_is_derived_from_the_settled_invocation(eligible: bool) -> None:
    from work_management_ai.agents.orchestrator.work_projection import WorkEvidenceProjection
    from work_management_ai.evaluation.work_observation import verified_work_observation
    from work_management_ai.runtime.session_history import ToolResultPayload

    f = Fixture()
    pin = VersionPin(reference="delegate_agent@2", version="2.0.0", fingerprint="work")
    f.checkpoint = f.checkpoint.model_copy(update={"tool_versions": (pin,)})
    call, payload = f.pair(tool_reference=pin.reference, tool_version=pin.version)
    sample = verified_work_observation(f.scope)
    raw = sample.model_dump(mode="json")
    if not eligible:
        raw["agent_version"] = "1.6.0"
    f.payloads.values[payload.payload_id] = ToolResultPayload(
        output=raw, references=sample.evidence
    ).model_dump(mode="json")
    for _ in range(2):
        view = WorkEvidenceProjection()
        history = await SessionHistory(f.payloads, now=lambda: f.now).project(
            f.scope,
            tuple(f.records),
            checkpoint=f.checkpoint,
            access=f.access,
            limits=HistoryLimits(),
            delegation_view=view.project,
            reduce_delegations=view.reduce,
        )
        assert history.status == "READY"
        result = history.items[-1].content
        assert isinstance(result, dict)
        assert result.get("evidence_set_ref") == (str(call.invocation_id) if eligible else None)
        assert result.get("evidence_set_summary") == (
            {
                "published_by_type": {"TASK": 1, "RISK_CONTEXT": 1},
                "complete_scope_reads": [],
                "unpublished_by_read": {"1": 1},
            }
            if eligible
            else None
        )
        assert "evidence_set_summary" not in raw
        assert "agent_version" not in result and "evidence_set_ref" not in raw


@pytest.mark.asyncio
@pytest.mark.parametrize("mixed", [False, True])
async def test_workload_table_preserves_rows_and_canonical_snapshot(mixed: bool) -> None:
    f = Fixture()
    pin = VersionPin(reference="delegate_agent@2", version="2.0.0", fingerprint="delegate")
    f.checkpoint = f.checkpoint.model_copy(update={"tool_versions": (pin,)})
    _, ref = f.pair(tool_reference=pin.reference, tool_version=pin.version)
    rows = [
        {"membership_id": "A", "workload_ratio": None},
        {"workload_ratio": "1.2", "membership_id": "B"},
    ]
    if mixed:
        rows[1]["extra"] = "preserve"
    output = {
        "agent_id": "assignment",
        "resolved_action": "assignment.analyze_workload",
        "typed_output": {"deterministic_result": {"workloads": rows}},
    }
    f.payloads.values[ref.payload_id] = {"kind": "TOOL_RESULT", "output": output}
    original = json.dumps(output)
    history = await f.project()
    assert history.status == "READY"
    assert json.dumps(output) == original
    expected = {"columns": ["membership_id", "workload_ratio"], "rows": [["A", None], ["B", "1.2"]]}
    assert history.items[-1].content == {
        **output,
        "typed_output": {"deterministic_result": {"workloads": rows if mixed else expected}},
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("summary", ["impact", "imp"])
async def test_planning_summary_deduplicated_only_when_complete(summary: str) -> None:
    f = Fixture()
    pin = VersionPin(reference="delegate_agent@2", version="2.0.0", fingerprint="delegate")
    f.checkpoint = f.checkpoint.model_copy(update={"tool_versions": (pin,)})
    _, ref = f.pair(tool_reference=pin.reference, tool_version=pin.version)
    data = {"public_summary": "impact", "exploration": {"trials": [1]}}
    output = {
        "agent_id": "planning",
        "resolved_action": "planning.explain",
        "summary": summary,
        "typed_output": data,
    }
    f.payloads.values[ref.payload_id] = {"kind": "TOOL_RESULT", "output": output}
    history = await f.project()
    assert history.status == "READY"
    expected = {"exploration": {"trials": [1]}} if summary == "impact" else data
    assert history.items[-1].content == {**output, "typed_output": expected}
    assert data["public_summary"] == "impact"


@pytest.mark.asyncio
@pytest.mark.parametrize("agent", ["planning", "assignment"])
async def test_balance_history_round_trips_each_option_and_deadline(agent: str) -> None:
    f = Fixture()
    pin = VersionPin(reference="delegate_agent@2", version="2.0.0", fingerprint="delegate")
    f.checkpoint = f.checkpoint.model_copy(update={"tool_versions": (pin,)})
    _, ref = f.pair(tool_reference=pin.reference, tool_version=pin.version)
    if agent == "planning":
        rows = [
            {
                "indices": [i],
                "overload_after": 16,
                "new_target_overload": 0,
                "checks": [{"deadline": "WITHIN_WEEK" if i == 2 else "LATE"}],
            }
            for i in range(1, 9)
        ]
        data = {"exploration": {"trials": rows}}
    else:
        rows = [
            {
                "task": str(i),
                "source_week": 4,
                "target_week": 4,
                "source": "A",
                "target": "B",
                "hours": i,
                "open_links": 0,
            }
            for i in range(1, 5)
        ]
        data = {"transfer": {"team_balance": True, "options": [{"changes": rows}]}}
    output = {
        "agent_id": agent,
        "resolved_action": "planning.explain"
        if agent == "planning"
        else "assignment.analyze_workload",
        "typed_output": data,
    }
    original = json.dumps(output)
    f.payloads.values[ref.payload_id] = {"kind": "TOOL_RESULT", "output": output}
    history = await f.project()
    assert history.status == "READY" and json.dumps(output) == original
    projected = json.loads(json.dumps(history.items[-1].content))["typed_output"]
    table = (
        projected["exploration"]["trials"]
        if agent == "planning"
        else projected["transfer"]["options"][0]["changes"]
    )
    assert [dict(zip(table["columns"], row, strict=True)) for row in table["rows"]] == rows
    assert len(json.dumps(projected)) < len(json.dumps(data))


@pytest.mark.asyncio
async def test_current_load_projection_keeps_missing_capacity_and_canonical_rows() -> None:
    f = Fixture()
    pin = VersionPin(reference="delegate_agent@2", version="2.0.0", fingerprint="delegate")
    f.checkpoint = f.checkpoint.model_copy(update={"tool_versions": (pin,)})
    _, ref = f.pair(tool_reference=pin.reference, tool_version=pin.version)

    rows = [
        {
            "member": str(i),
            "allocated": i,
            "capacity": None if i == 0 else 40,
            "unknown_efforts": i % 2,
        }
        for i in range(100)
    ]
    original = {"current_workload": {"week": 1, "project_tasks": 9, "rows": rows}}
    output = {
        "agent_id": "assignment",
        "resolved_action": "assignment.analyze_workload",
        "typed_output": original,
    }
    f.payloads.values[ref.payload_id] = {"kind": "TOOL_RESULT", "output": output}
    history = await f.project()
    assert history.status == "READY"
    projected = json.loads(json.dumps(history.items[-1].content))["typed_output"]
    current = projected["current_workload"]
    table = current["rows"]
    assert [dict(zip(table["columns"], row, strict=True)) for row in table["rows"]] == rows
    assert original["current_workload"]["rows"] is rows
    assert len(str(projected)) < len(str(original))
