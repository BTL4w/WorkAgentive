"""Exercise H25 on real Work handoffs, history reduction and recorded CLI decisions."""

import asyncio
import json
import subprocess
from pathlib import Path
from typing import Any, cast
from unittest.mock import patch
from uuid import UUID, uuid4

import pytest

from evaluations.skills.ablation import work_h25 as h25
from evaluations.skills.ablation.work_live import checkout
from work_management_ai.agents.orchestrator.prompts.conversation_v1 import SCORE_PROMPT_VERSION
from work_management_ai.agents.orchestrator.work_projection import WorkEvidenceProjection
from work_management_ai.agents.work_intelligence.contracts import WorkReadCoverage
from work_management_ai.agents.work_intelligence.evidence import context_reference
from work_management_ai.model_gateway.tool_contracts import ToolItem
from work_management_ai.runtime.delegation import work_delegation_output
from work_management_ai.runtime.evidence_sets import EvidenceSetError, verified_work
from work_management_ai.runtime.tool_loop_contracts import RunScope
from work_management_ai.runtime.tool_pipeline import tool_output_limit, tool_output_size_bytes
from work_management_ai.tools.delegation.contracts import DelegateAgentOutputV2


def scope_for(output: DelegateAgentOutputV2) -> RunScope:
    return RunScope(
        organization_id=output.evidence[0].organization_id,
        membership_id=uuid4(),
        conversation_id=uuid4(),
        turn_id=uuid4(),
        orchestration_run_id=uuid4(),
    )


@pytest.fixture
def large() -> DelegateAgentOutputV2:
    output, _ = asyncio.run(h25.handoff("large"))
    assert "task_fields_by_ref" in output.typed_output
    assert tool_output_size_bytes(output) <= tool_output_limit(output) == 32768
    return DelegateAgentOutputV2.model_validate_json(output.model_dump_json(), strict=True)


def reduce(output: DelegateAgentOutputV2) -> dict[str, Any]:
    project = WorkEvidenceProjection.for_prompt(SCORE_PROMPT_VERSION)
    content = project("call", output.model_dump(mode="json"), output.evidence)
    item = ToolItem(kind="tool_result", call_id="call", content=content)
    (reduced,), dropped = project.reduce((item,), 12)
    assert dropped
    return cast(dict[str, Any], reduced.content)


def test_recovered_inventory_and_reduced_assignment(large: DelegateAgentOutputV2) -> None:
    snapshot = verified_work(scope_for(large), large)
    assert snapshot and len(snapshot.evidence) == len(large.evidence) == 60
    for task, ref in zip(snapshot.evidence, large.evidence, strict=True):
        assert (task.resource_id, task.resource_version, task.observed_at) == (
            ref.resource_id,
            ref.version,
            ref.observed_at,
        )
    # Reverse both the page order and the references. The unassigned task now comes last.
    data = cast(dict[str, Any], large.typed_output)
    data["read_coverage"].reverse()
    fields = data["task_fields_by_ref"]
    del fields[str(large.evidence[1].reference_id)]["is_assigned"]
    fields[str(large.evidence[2].reference_id)]["is_assigned"] = 0
    view = reduce(large.model_copy(update={"evidence": large.evidence[::-1]}))
    coverage = view["work_coverage"]
    assert coverage["scope"] == "PARTIAL"
    assert coverage["visible_task_assignment"]["unassigned"] == 1
    assert coverage["complete_project_assignment"] == dict(
        project_id=snapshot.evidence[0].fields["project_id"], assigned=57, unassigned=1, unknown=2
    )
    rows = view["typed_output"]["evidence"]
    assert len(rows) == 12
    (task,) = [row for row in rows if row["fields"].get("is_assigned") is False]
    assert task["reference_id"] == str(large.evidence[0].reference_id)
    assert task["fields"]["title"] == "Dựng màn hình quét mã QR"


def test_many_unassigned_tasks_do_not_overflow_reduced_history(
    large: DelegateAgentOutputV2,
) -> None:
    data = cast(dict[str, Any], large.typed_output)
    for fields in data["task_fields_by_ref"].values():
        fields["is_assigned"] = False
    view = reduce(large)
    assert len(view["typed_output"]["evidence"]) == 12
    coverage = view["work_coverage"]
    assert coverage["complete_project_assignment"]["unassigned"] == 60
    assert coverage["visible_task_assignment"]["unassigned"] == 12


@pytest.mark.parametrize(
    "gap", ["unread", "omitted", "limited", "filtered", "mixed", "repeat", "other"]
)
def test_no_project_counts_on_uncertain_scope(large: DelegateAgentOutputV2, gap: str) -> None:
    data = cast(dict[str, Any], large.typed_output)
    pages = data["read_coverage"]
    if gap == "unread":
        pages[-1]["next_page"] = 4
    elif gap == "omitted":
        pages[0].update(shown=19, omitted=1)
    elif gap == "limited":
        pages[-1]["page_limited"] = True
    elif gap == "filtered":
        for page in pages:
            page["filters"]["assigned_to_me"] = True
    elif gap == "mixed":
        pages[1]["filters"]["limit"] = 10
    elif gap == "repeat":
        pages.append(pages[0])
    else:
        data["task_fields_by_ref"][str(large.evidence[-1].reference_id)]["project_id"] = str(
            uuid4()
        )
    assert "complete_project_assignment" not in reduce(large)["work_coverage"]


@pytest.mark.parametrize("bad", ["tenant", "version", "duplicate", "missing", "mixed"])
def test_reject_unbound_task_fields(large: DelegateAgentOutputV2, bad: str) -> None:
    scope = scope_for(large)
    first, *rest = large.evidence
    if bad == "tenant":
        first = first.model_copy(update={"organization_id": uuid4()})
    elif bad == "version":
        first = first.model_copy(update={"version": 1234})
    elif bad == "duplicate":
        first = rest[-1]
    elif bad == "missing":
        fields = large.typed_output["task_fields_by_ref"]
        assert isinstance(fields, dict)
        del fields[str(first.reference_id)]
    else:
        large.typed_output["evidence"] = []
    with pytest.raises(EvidenceSetError):
        verified_work(scope, large.model_copy(update={"evidence": (first, *rest)}))


@pytest.mark.parametrize("prefer", [True, False])
def test_long_descriptions_and_backend_fingerprints(prefer: bool) -> None:
    work, reads = checkout(resource="agent.v1_7.yaml")
    work.handoff = work.handoff.model_copy(update={"prefer_task_assignments": prefer})
    project = str(reads.records.project.resource_id)
    for page in range(1, 4):
        keys: list[str] = []
        for offset in range(20):
            index = (page - 1) * 20 + offset + 1
            uid = UUID(int=index)
            row = reads.records.tasks[0].model_copy(
                update={
                    "resource_id": uid,
                    "resource_version": 1,
                    "evidence_id": f"TASK:{uid}:1",
                    "fields": dict(
                        project_id=project,
                        title=f"Việc {index}",
                        is_assigned=index != 1,
                        description="Đ" * 300,
                        status="DONE",
                        due_date="2026-12-12",
                    ),
                }
            )
            work.observe(row, context_reference(row, reads.actor, fingerprint="a" * 64))
            keys.append(row.evidence_id)
        work.pages.append(
            (
                WorkReadCoverage(
                    tool="work.read_project_tasks",
                    filters=dict(project_id=project, page=page, limit=20, assigned_to_me=False),
                    resolution="UNIQUE",
                    read=20,
                    shown=20,
                    omitted=0,
                    next_page=page + 1 if page < 3 else None,
                ),
                tuple(keys),
            )
        )
    rows, omitted = work._compact_records("TOOL_OUTPUT_LIMIT")  # pyright: ignore[reportPrivateUsage]
    result = work._record_result(rows, omitted)  # pyright: ignore[reportPrivateUsage]
    output = work_delegation_output(work.run_id, result)
    assert tool_output_size_bytes(output) <= 32768
    snapshot = verified_work(scope_for(output), output)
    assert snapshot and snapshot.limitations
    assert all("description" in r.fields for r in work.evidence.values())
    assert all(ref.fingerprint == "a" * 64 for ref in output.evidence)
    if prefer:
        assert not omitted and len(snapshot.evidence) == 60
        assert rows[0].fields["title"] == "Việc 1" and rows[0].fields["is_assigned"] is False
        assert reduce(output)["work_coverage"]["complete_project_assignment"]["assigned"] == 59
    else:
        assert omitted and all("description" in row.fields for row in rows)
        assert "complete_project_assignment" not in reduce(output)["work_coverage"]


def test_replay_helium_decisions() -> None:
    path = Path(__file__).resolve().parents[1] / "evaluations/skills/work-h25-reviews.jsonl"
    records = [json.loads(line) for line in path.read_text().splitlines()]
    expected = {(case, trial) for case in h25.DRAFTS for trial in (1, 2, 3)}
    assert len(records) == len(expected)
    for row in records:
        key = row["case"]
        expected.remove((key, row["trial"]))
        payload = {"status": "SUCCESS", "structured_output": row["decision"]}
        response = subprocess.CompletedProcess([], 0, stdout=json.dumps(payload))
        with patch("subprocess.run", return_value=response) as run:
            result = h25.review_case(key)
            run.assert_called_once()
        for field in ("case", "command_sha256", "decision", "answer", "model"):
            assert result[field] == row[field]
        if key in ("wrong", "reduced-wrong"):
            assert row["decision"]["corrections"]
            assert "Dựng màn hình quét mã QR" in row["answer"]
        else:
            assert row["answer"] == h25.DRAFTS[key]
