"""Replay the three independent T34 review decisions and check history reduction."""

import json
from hashlib import sha256
from pathlib import Path
from typing import Any, cast
from uuid import UUID

import pytest

from evaluations.skills.ablation import parallel_t34 as t34
from evaluations.skills.ablation.work_live import checkout
from work_management_ai.agents.orchestrator.work_projection import WorkEvidenceProjection
from work_management_ai.agents.orchestrator.work_review import WorkReview
from work_management_ai.model_gateway.tool_contracts import ToolItem
from work_management_ai.runtime.delegation import work_delegation_output

RECORDS = Path(__file__).resolve().parents[1] / "evaluations/skills/parallel-agent-t34-agy.jsonl"


@pytest.mark.asyncio
async def test_recorded_review_decisions() -> None:
    remaining = set(t34.CASES)
    for raw in RECORDS.read_text(encoding="utf-8").splitlines():
        record = json.loads(raw)
        case = record["case"]
        remaining.remove(case)
        review = await t34.prepare(case)
        args = t34.helium.structured_command(
            review.items(t34.CASES[case][0], focused=True, inline_dates=True), review.schema
        )
        assert record["model"] == t34.helium.MODEL
        assert (
            record["command_sha256"]
            == sha256(json.dumps(args, ensure_ascii=False).encode()).hexdigest()
        )
        decision = review.schema.model_validate(record["decision"])
        answer = review.apply(decision).blocks[0].text
        assert answer and answer == record["answer"]
        if case != "cause":
            observation = cast(dict[str, Any], review.observations["work"])
            impact = observation["work_coverage"]["downstream_by_task"]
            for title in impact["direct"] + impact["indirect_only"]:
                assert answer.count(title) == 1
        unbound = decision.corrections[0].model_copy(update={"call_id": "foreign"})
        with pytest.raises(ValueError, match="WORK_REVIEW_UNBOUND_EDIT"):
            review.apply(decision.model_copy(update={"corrections": [unbound]}))
    assert not remaining


@pytest.mark.asyncio
@pytest.mark.parametrize("limit", [1, 5])
async def test_full_downstream_survives_partial_history_without_restoring_references(
    limit: int,
) -> None:
    question, draft = t34.CASES["coverage"]
    loop, reads = checkout(question, "agent.v1_7.yaml")
    root = next(t for t in reads.records.tasks if t.fields["title"] == t34.ROOT)
    result = await loop.run(
        t34.graph_gateway(reads.project_ref.resource_id, root.resource_id, t34.ROOT)
    )
    output = work_delegation_output(UUID(int=34), result)
    projection = WorkEvidenceProjection.for_prompt("orchestrator-tool-loop.v24")
    view = projection("work", output.model_dump(mode="json"), output.evidence)
    expected = cast(dict[str, Any], view)["work_coverage"]["downstream_by_task"]
    items = (ToolItem(kind="tool_result", call_id="work", content=view),)
    compact, omitted = projection.reduce(items, limit)
    data = cast(dict[str, Any], compact[0].content)
    coverage = data["work_coverage"]
    assert coverage["scope"] == "PARTIAL"
    if limit == 5:
        assert coverage["omitted_by_type"] == {"TASK": 4, "DEPENDENCY": 5}
    else:
        assert coverage["returned_by_type"] == {"TASK": 1}
    assert coverage["downstream_by_task"] == expected
    assert coverage["downstream_before_reduction"] is True
    assert "visible_project_paths" not in coverage
    assert all(str(ref.reference_id) not in str(data) for ref in omitted)
    review = WorkReview.prepare(t34.ModelFinalResponse.from_markdown(draft), compact, locale="vi")
    assert review is not None
    payload = json.loads(str(review.items(question, focused=True, inline_dates=True)[-1].content))
    assert payload["observations"]["work"]["work_coverage"]["downstream_by_task"] == expected
