"""T6.8: isolate Work publication and Evidence Set retrieval from provider variability."""

import json
from statistics import median
from time import perf_counter_ns
from uuid import UUID, uuid4

import pytest

from evaluations.skills.ablation.work_live import checkout
from work_management_ai.agents.work_intelligence.contracts import (
    WORK_EVIDENCE_LIMIT,
    WORK_READ_COVERAGE_LIMIT,
    EvidenceItem,
    WorkReadCoverage,
)
from work_management_ai.agents.work_intelligence.evidence import context_reference
from work_management_ai.evaluation.tool_loop_harness import FIXTURE_TIME, AllowContextAccess
from work_management_ai.runtime.delegation import DelegationAdapterV2, work_delegation_output
from work_management_ai.runtime.evidence_sets import EvidenceLevel, RunEvidenceStore
from work_management_ai.runtime.tool_pipeline import tool_output_limit, tool_output_size_bytes
from work_management_ai.tools.delegation.contracts import DelegateAgentInputV2
from work_management_ai.tools.work.read_project_tasks.contracts import ReadProjectTasksInput

from .test_delegate_agent import (
    _agent_registry,  # pyright: ignore[reportPrivateUsage]
    _context,  # pyright: ignore[reportPrivateUsage]
    _scope,  # pyright: ignore[reportPrivateUsage]
)
from .test_evidence_sets import _settle_work  # pyright: ignore[reportPrivateUsage]

LEVELS: tuple[EvidenceLevel, ...] = ("SUMMARY", "COMPACT", "DETAIL")


@pytest.mark.asyncio
@pytest.mark.parametrize("size", [10, 50, 100, 500])
@pytest.mark.parametrize("limit", [10, 20])
async def test_paged_publication(size: int, limit: int) -> None:
    """Feed ideal consecutive pages up to the manifest cap, without model calls."""
    loop, reads = checkout(resource="agent.v1_7.yaml")
    actor = reads.actor
    scope = _scope(actor.organization_id, actor.membership_id)
    project = reads.records.project.resource_id
    for page in range(1, min(loop.max_calls, WORK_READ_COVERAGE_LIMIT) + 1):
        request = ReadProjectTasksInput(project_id=project, page=page, limit=limit)
        keys: list[str] = []
        for i in range((page - 1) * limit + 1, min(page * limit, size) + 1):
            uid = UUID(int=1000 + i)
            row = EvidenceItem(
                evidence_id=f"TASK:{uid}:1",
                resource_id=uid,
                resource_type="TASK",
                resource_version=1,
                observed_at=FIXTURE_TIME,
                fields={
                    "project_id": str(project),
                    "title": f"Đối soát giao dịch {i:03d}",
                    "description": "Kiểm tra dữ liệu đối soát của cửa hàng thử nghiệm.",
                    "is_assigned": True,
                    "status": "TO_DO",
                    "due_date": "2026-12-16",
                },
            )
            loop.observe(row, context_reference(row, actor))
            keys.append(row.evidence_id)
        coverage = WorkReadCoverage(
            tool="work.read_project_tasks",
            filters=request.model_dump(mode="json"),
            resolution="UNIQUE",
            read=len(keys),
            shown=len(keys),
            omitted=0,
            next_page=page + 1 if page * limit < size else None,
        )
        loop.pages.append((coverage, tuple(keys)))
        loop.calls += 1
        if coverage.next_page is None:
            break

    recent = tuple(reversed(tuple(loop.evidence.values())))
    selected = loop._bounded_records(recent)  # pyright: ignore[reportPrivateUsage]
    result = loop._record_result(selected, len(recent) - len(selected))  # pyright: ignore[reportPrivateUsage]
    sample = work_delegation_output(loop.run_id, result)
    assert tool_output_size_bytes(sample) <= tool_output_limit(sample)
    if size == 50:
        # The actual adapter first validates the full row/reference mirror,
        # then uses the same compact wire encoding as Work's byte preflight.
        assert "task_fields_by_ref" in sample.typed_output and len(selected) == size
        adapter = DelegationAdapterV2(
            scope=scope,
            parent_agent_run_id=uuid4(),
            actor_role="MANAGER",
            locale="vi",
            timezone="UTC",
            agent_registry=_agent_registry(),
            specialist_pins=(),
            runners={},
        )
        args = DelegateAgentInputV2(
            agent_id=result.agent_id, objective="Inspect tasks", expected_result="Coverage"
        )
        context = _context(scope, args, version="2.0.0").model_copy(
            update={"tool_reference": "delegate_agent@2"}
        )
        settled = await adapter._normalize(  # pyright: ignore[reportPrivateUsage]
            context, loop.manifest, (loop.run_id, result)
        )
        assert settled.output == sample and settled.evidence == result.evidence
    assert 0 < len(selected) <= min(WORK_EVIDENCE_LIMIT, len(recent))
    assert len(selected) >= min(35, size)
    assert len(recent) == min(size, limit * min(loop.max_calls, WORK_READ_COVERAGE_LIMIT))
    log, invocation, _ = await _settle_work(scope, sample)
    store = RunEvidenceStore(scope, log, AllowContextAccess(), clock=lambda: FIXTURE_TIME)
    snapshot = await store.load(invocation)
    assert snapshot is not None
    published = {r.evidence_id for r in selected}
    for key, ref in loop.references.items():
        assert snapshot.risk_target(ref.reference_id) == (ref if key in published else None)
    metrics: dict[str, int | float] = {
        "tasks": size,
        "page_size": limit,
        "pages": loop.calls,
        "read": len(recent),
        "unread": size - len(recent),
        "published": len(selected),
        "omitted": len(recent) - len(selected),
        "output_bytes": tool_output_size_bytes(sample),
    }
    for level in LEVELS:
        times: list[int] = []
        view = await store.retrieve(invocation, level=level)
        assert view is not None
        for _ in range(10):
            start = perf_counter_ns()
            repeat = await store.retrieve(invocation, level=level)
            times.append(perf_counter_ns() - start)
            assert repeat == view
        assert view.summary.published_by_type == {"TASK": len(selected)}
        assert sum(view.summary.unpublished_by_read.values()) == len(recent) - len(selected)
        assert len(view.summary.complete_scope_reads) == (loop.calls if size == len(recent) else 0)
        assert sum(p.read for p in view.read_coverage) == len(recent)
        assert sum(p.shown for p in view.read_coverage) == len(selected)
        if level == "SUMMARY":
            assert not view.evidence
        else:
            assert [r.resource_id for r in view.evidence] == [r.resource_id for r in selected]
            assert all(("description" in r.fields) == (level == "DETAIL") for r in view.evidence)
        metrics[level.lower() + "_bytes"] = len(view.model_dump_json().encode())
        metrics[level.lower() + "_ms"] = round(median(times) / 1e6, 3)
    assert metrics["summary_bytes"] < metrics["compact_bytes"] < metrics["detail_bytes"]
    print("T6.8", json.dumps(metrics))
