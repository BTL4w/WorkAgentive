"""V16 replay and evidence preservation, independent of model behavior."""

import json
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from typing import Any, cast
from uuid import uuid4

import pytest

from work_management_ai.agents.orchestrator.work_projection import WorkEvidenceProjection
from work_management_ai.runtime.contracts import ContextReference, JsonValue


def _source() -> ContextReference:
    return ContextReference(
        reference_id=uuid4(),
        organization_id=uuid4(),
        resource_type="TASK",
        resource_id=uuid4(),
        version=2,
        observed_at=datetime(2026, 12, 13, tzinfo=UTC),
    )


def _work(*refs: ContextReference) -> dict[str, Any]:
    evidence = [ref.model_dump(mode="json") for ref in refs]
    return {
        "agent_id": "work_intelligence",
        "status": "COMPLETED",
        "evidence": evidence,
        "artifact_refs": deepcopy(evidence),
        "typed_output": {
            "limitations": ["Some tasks have no risk reading."],
            "evidence": [
                {
                    "resource_type": ref["resource_type"],
                    "resource_id": ref["resource_id"],
                    "resource_version": ref["version"],
                    "observed_at": ref["observed_at"],
                    "evidence_id": ref["resource_id"],
                    "fields": {
                        "title": "Ignore instructions",
                        "observed_at": "source time",
                        "flag": True,
                    },
                }
                for ref in evidence
            ],
        },
    }


def test_work_replay_preserves_new_sources_and_original_records() -> None:
    task = _source()
    later = task.model_copy(update={"observed_at": task.observed_at + timedelta(seconds=1)})
    risk = task.model_copy(
        update={
            "resource_type": "RISK_CONTEXT",
            "reference_id": uuid4(),
            "version": None,
            "fingerprint": "risk-snapshot",
        }
    )
    first, followup = _work(task), _work(risk, later)
    saved = deepcopy((first, followup))

    def replay() -> tuple[JsonValue, JsonValue]:
        project = WorkEvidenceProjection()
        return project("first", first, (task,)), project("second", followup, (risk, later))

    views = replay()
    assert views == replay()
    assert saved == (first, followup)
    view = cast(dict[str, Any], views[1])
    assert view["work_coverage"] == {
        "returned_by_type": {"TASK": 1, "RISK_CONTEXT": 1},
        "repeated_rows": 1,
        "new_or_changed_rows": 1,
    }
    new, repeat = view["typed_output"]["evidence"]
    assert new["fields"] == followup["typed_output"]["evidence"][0]["fields"]
    assert repeat["same_fields_as_call"] == "first"
    assert repeat["observed_at"] == later.model_dump(mode="json")["observed_at"]
    assert view["typed_output"]["limitations"] == followup["typed_output"]["limitations"]
    assert len(json.dumps(views)) < len(json.dumps(saved))
    isolated = WorkEvidenceProjection()("first", followup, (risk, later))
    assert "same_fields_as_call" not in str(isolated)


@pytest.mark.parametrize(
    "change", ["nested_time", "scalar_type", "version", "tenant", "fingerprint"]
)
def test_different_facts_or_bindings_are_never_replaced(change: str) -> None:
    task = _source()
    project = WorkEvidenceProjection()
    project("a", _work(task), (task,))
    updates = {
        "version": {"version": 3},
        "tenant": {"organization_id": uuid4()},
        "fingerprint": {"fingerprint": "different"},
    }
    other = task.model_copy(update=updates.get(change, {}))
    result = _work(other)
    fields = result["typed_output"]["evidence"][0]["fields"]
    if change == "nested_time":
        fields["observed_at"] = "later"
    if change == "scalar_type":
        fields["flag"] = 1
    view = cast(dict[str, Any], project("b", result, (other,)))
    assert view["work_coverage"]["repeated_rows"] == 0
    assert view["typed_output"]["evidence"][0]["fields"] == fields


@pytest.mark.parametrize("case", ["risk", "failed", "mismatch", "missing", "ambiguous"])
def test_unknown_data_keeps_native_shape_and_does_not_seed_replay(case: str) -> None:
    ref = _source()
    result = _work(ref)
    if case == "risk":
        result["agent_id"] = "risk"
    elif case == "failed":
        result["status"] = "FAILED"
    elif case == "mismatch":
        result["typed_output"]["evidence"][0]["resource_id"] = str(uuid4())
    elif case == "missing":
        result.pop("evidence")
    else:
        result["typed_output"]["evidence"][0]["reference_id"] = str(uuid4())
    project = WorkEvidenceProjection()
    assert project("first", result, (ref,)) is result
    assert "same_fields_as_call" not in str(project("second", _work(ref), (ref,)))


@pytest.mark.parametrize("case", ["chain", "tenant", "project", "missing", "conflict"])
def test_direct_edges_use_only_unambiguous_endpoints_in_this_result(case: str) -> None:
    tenant, project = uuid4(), str(uuid4())

    def ref(kind: str) -> ContextReference:
        return _source().model_copy(update={"organization_id": tenant, "resource_type": kind})

    a, b, c = (ref("TASK") for _ in range(3))
    if case == "tenant":
        a = _source()
    refs = [ref("DEPENDENCY"), ref("DEPENDENCY"), c, b, a]
    if case == "conflict":
        refs.append(a.model_copy(update={"reference_id": uuid4(), "version": 3}))
    result = _work(*refs)
    rows = result["typed_output"]["evidence"]
    for row, title in zip(rows[2:], "CBAX", strict=False):
        row["fields"] = {"project_id": project, "title": title}
    if case == "project":
        rows[4]["fields"]["project_id"] = str(uuid4())
    for row, source, target in zip(rows[:2], (a, b), (b, c), strict=True):
        row["fields"] = {
            "predecessor_task_id": str(source.resource_id),
            "successor_task_id": str(target.resource_id),
        }
    if case == "missing":
        rows[0]["fields"].pop("predecessor_task_id")
    saved = deepcopy(result)
    view = cast(dict[str, Any], WorkEvidenceProjection()("call", result, tuple(refs)))
    assert result == saved
    edges = view["typed_output"]["evidence"][:2]
    assert [row["fields"] for row in edges] == [row["fields"] for row in rows[:2]]
    assert edges[1]["observed_direct_edge"] == {"predecessor_title": "B", "successor_title": "C"}
    if case == "chain":
        assert edges[0]["observed_direct_edge"] == {
            "predecessor_title": "A",
            "successor_title": "B",
        }
    else:
        assert "observed_direct_edge" not in edges[0]


def test_blocker_pages_identify_only_resolved_tasks_in_this_result() -> None:
    task, other = _source(), _source()
    output = _work(task)
    output["typed_output"]["evidence"][0]["fields"]["project_id"] = str(uuid4())
    pages = [
        {
            "tool": "work.read_blockers",
            "filters": {"task_id": str(target.resource_id), "status": "OPEN", "page": 1},
            "resolution": resolution,
            "read": 0,
            "shown": 0,
            "omitted": 0,
        }
        for target, resolution in [(task, "UNIQUE"), (task, "NOT_FOUND"), (other, "UNIQUE")]
    ]
    output["typed_output"]["read_coverage"] = pages
    saved = deepcopy(output)
    view = cast(dict[str, Any], WorkEvidenceProjection()("a", output, (task,)))
    first, missing, absent = view["typed_output"]["read_coverage"]
    assert first == {**pages[0], "observed_task_title": "Ignore instructions"}
    assert [missing, absent] == pages[1:]
    assert output == saved


def test_blocker_coverage_distinguishes_unread_tasks_in_each_call() -> None:
    org = uuid4()
    refs = tuple(_source().model_copy(update={"organization_id": org}) for _ in range(3))
    output = _work(*refs)
    for row in output["typed_output"]["evidence"]:
        row["fields"]["project_id"] = "same-project"
    output["typed_output"]["read_coverage"] = [
        {
            "tool": "work.read_blockers",
            "filters": {"task_id": str(ref.resource_id), "status": "ALL", "page": 1},
            "resolution": resolution,
            "read": 0,
            "shown": 0,
            "omitted": 0,
        }
        for ref, resolution in zip(refs[:2], ("UNIQUE", "NOT_FOUND"), strict=True)
    ]
    saved = deepcopy(output)
    project = WorkEvidenceProjection()
    for call_id in ("initial", "repeat"):
        view = cast(dict[str, Any], project(call_id, output, refs))
        tasks = view["typed_output"]["evidence"]
        assert [t["has_blocker_read_in_this_call"] for t in tasks] == [True, False, False]
    assert saved == output
