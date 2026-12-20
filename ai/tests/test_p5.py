"""P5 regression cases use the same scoped records and scoring rules as P4."""

import json
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

import pytest
from pydantic import ValidationError

from evaluations.skills.ablation.orchid import OrchidReads
from evaluations.skills.ablation.orchid_trial import collect_work
from evaluations.skills.ablation.p4 import grade, synthesis_request
from evaluations.skills.ablation.p4_cases import Assignment, make_case
from evaluations.skills.ablation.p4_scorecard import (
    Run,
    followed_graph_page,
    replay_reads,
    replay_result,
)
from evaluations.skills.ablation.p5 import review_request
from work_management_ai.agents.work_intelligence.contracts import (
    EvidenceItem,
    WorkIntelligenceOutput,
)
from work_management_ai.agents.work_intelligence.evidence import related_tasks
from work_management_ai.agents.work_intelligence.tool_loop import select_fallback_records
from work_management_ai.model_gateway.contracts import ModelUsage
from work_management_ai.model_gateway.mock import MockModelGateway


def test_related_tasks_require_unambiguous_observed_rows_in_scope() -> None:
    case = make_case(Assignment("warehouse_done", "C", 3, "A"))
    project = str(case.records.project.resource_id)
    edge = case.records.edges[0]
    task = next(
        t for t in case.records.tasks if str(t.resource_id) == edge.fields["successor_task_id"]
    )
    records = (case.cause, edge, case.root, task)
    assert related_tasks(records, {project}) == {
        case.cause.evidence_id: (case.root,),
        edge.evidence_id: (case.root, task),
    }
    assert not related_tasks(records, {str(uuid4())})
    assert not related_tasks((case.cause, edge, task), {project})
    duplicate = case.root.model_copy(update={"resource_version": 2, "evidence_id": "v2"})
    assert not related_tasks((*records, duplicate), {project})
    other = task.model_copy(update={"fields": {**task.fields, "project_id": str(uuid4())}})
    assert not related_tasks((case.root, other, edge), set())
    invalid = edge.model_copy(
        update={"fields": {**edge.fields, "successor_task_id": [str(task.resource_id)]}}
    )
    assert not related_tasks((case.root, task, invalid), {project})


def scripted(*steps: dict[str, object]) -> MockModelGateway:
    fixtures = {f"work_intelligence.vi.step:{i}": step for i, step in enumerate(steps, 1)}
    return MockModelGateway(
        fixtures=fixtures, usage_fixtures={k: ModelUsage(500, 60) for k in fixtures}
    )


def read(name: str, **args: object) -> dict[str, object]:
    return {
        "tool_call": {
            "call_id": name + str(args.get("direction", "")) + str(args.get("page")),
            "name": "work__" + name,
            "arguments": args,
        }
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("arm", ["A", "release"])
async def test_done_predecessor_and_cited_links_survive_final(arm: str) -> None:
    job = Assignment("warehouse_done", "C", 3, "A")
    case = make_case(job)
    reads = OrchidReads(job.actor(), case.records)
    root = str(case.root.resource_id)
    ids = [case.cause.evidence_id, *(edge.evidence_id for edge in case.records.edges)]
    gateway = scripted(
        read(
            "read_project_tasks",
            project_id=str(case.records.project.resource_id),
            assigned_to_me=False,
            page=1,
            limit=20,
        ),
        read(
            "read_dependency_graph",
            task_id=root,
            direction="DOWNSTREAM",
            page=1,
            limit=5,
            max_depth=6,
        ),
        read("read_blockers", task_id=root, page=1, status="ALL"),
        {
            "final": {
                "question_kind": "RISK",
                "claims": [
                    {
                        "text": "OPEN",
                        "evidence_ids": ids,
                        "assertions": [
                            {"evidence_id": ids[0], "field": "status", "value_json": "OPEN"}
                        ],
                    }
                ],
                "clarification_question": None,
                "requested_handoff": None,
            }
        },
    )
    result = await collect_work(gateway, reads, case.question, arm, "vi")
    assert result.stop_reason == "COMPLETED"
    output = WorkIntelligenceOutput.model_validate(result.typed_output)
    assert output.claims[0].evidence_ids == tuple(ids)
    _, sources = synthesis_request(case.question, result, reads)
    assert len(sources.links) == 5 and len(sources.tasks) == 5
    assert case.cause in sources.blockers.values() and case.root in sources.tasks.values()
    assert case.unrelated[0] not in sources.tasks.values()
    assert output.read_coverage[0].omitted == 1
    hint = str(gateway.step_requests[2].items[-1].content)
    assert json.loads(hint.split("unchecked_predecessors=")[1]) == [root]
    assert "unchecked_predecessors=" not in str(gateway.step_requests[3].items[-1].content)
    assert result.tool_calls_used == len(reads.requests) == 3


@pytest.mark.asyncio
@pytest.mark.parametrize("arm", ["A", "release"])
async def test_follow_upstream_pages_and_keep_both_incoming_sources(arm: str) -> None:
    job = Assignment("checkout", "C", 3, "A")
    case = make_case(job)
    reads = OrchidReads(job.actor(), case.records)
    target = case.records.edges[-1].fields["successor_task_id"]
    graph = dict(task_id=target, direction="UPSTREAM", limit=5, max_depth=6)
    gateway = scripted(
        read(
            "read_project_tasks",
            project_id=str(case.records.project.resource_id),
            assigned_to_me=False,
            page=1,
            limit=20,
        ),
        read("read_dependency_graph", **graph, page=1),
        read("read_dependency_graph", **graph, page=2),
        read("read_blockers", task_id=str(case.root.resource_id), page=1, status="ALL"),
    )
    result = await collect_work(gateway, reads, case.question, arm, "vi")
    assert result.stop_reason == "WORK_VERIFIED_EVIDENCE_ONLY"
    assert result.tool_calls_used == len(reads.requests) == 4
    hint = str(gateway.step_requests[2].items[-1].content)
    continuations, _ = json.JSONDecoder().raw_decode(hint.split("graph_continuations=")[1])
    assert continuations == [{**graph, "page": 2}]
    next_hint = str(gateway.step_requests[3].items[-1].content)
    assert "graph_continuations=" not in next_hint
    assert json.loads(next_hint.split("unchecked_predecessors=")[1]) == [str(case.root.resource_id)]
    flat, original = synthesis_request(case.question, result, reads)
    grouped, sources = synthesis_request(case.question, result, reads, group_links=True)
    assert sources == original and len(sources.links) == 7
    assert flat.response_schema == grouped.response_schema
    assert flat.max_output_tokens == grouped.max_output_tokens
    observations = json.loads(str(grouped.items[-1].content))["observations"]
    groups = [item for item in observations if "incoming" in item]
    assert sorted(len(g["incoming"]) for g in groups) == [1, 1, 1, 1, 1, 2]
    for group in groups:
        for link in group["incoming"]:
            fields = sources.links[link["id"]].fields
            assert str(sources.tasks[group["successor"]].resource_id) == fields["successor_task_id"]
            assert (
                str(sources.tasks[link["predecessor"]].resource_id) == fields["predecessor_task_id"]
            )


@pytest.mark.parametrize("newest_first", [True, False])
def test_full_graph_and_its_blocker_fit_before_unrelated_pair(newest_first: bool) -> None:
    case = make_case(Assignment("checkout", "A", 2, "release"))
    records = case.records
    other = records.blockers[1]
    rows = (other, *records.edges, *records.tasks, case.cause, records.project)
    selected = select_fallback_records(rows if newest_first else rows[::-1], limit=16)
    assert len(selected) == 16
    assert case.cause in selected and other not in selected
    assert all(edge in selected for edge in records.edges)
    joined = related_tasks(selected, {str(records.project.resource_id)})
    assert len(joined) == 8


@pytest.mark.parametrize("newest_first", [True, False])
def test_blocked_paths_survive_extra_prerequisites(newest_first: bool) -> None:
    case = make_case(Assignment("checkout", "A", 2, "release"))
    records = case.records
    outside = records.blockers[1].fields["task_id"]
    # A prerequisite feeds both the blocked task and a task on one branch.
    extras = tuple(
        records.edges[i].model_copy(
            update={
                "resource_id": uuid4(),
                "evidence_id": f"other:{i}",
                "fields": {"predecessor_task_id": outside, "successor_task_id": target},
            }
        )
        for i, target in enumerate(
            (str(case.root.resource_id), records.edges[1].fields["successor_task_id"])
        )
    )
    rows = (*extras, *records.edges, *records.tasks, case.cause, records.project)
    selected = select_fallback_records(rows if newest_first else rows[::-1], limit=16)
    assert len(selected) == 16 and case.cause in selected
    assert all(edge in selected for edge in records.edges)
    assert all(edge not in selected for edge in extras)
    assert len(related_tasks(selected, {str(records.project.resource_id)})) == 8


def test_cycle_and_overflow_keep_nearest_links_with_both_endpoints() -> None:
    case = make_case(Assignment("checkout", "A", 2, "release"))
    records = case.records
    tasks = [case.root]
    edges: list[EvidenceItem] = []
    for i in range(9):
        uid = uuid4()
        target = (
            case.root
            if i == 8
            else case.root.model_copy(update={"resource_id": uid, "evidence_id": f"task:{i}"})
        )
        edge = records.edges[0].model_copy(
            update={
                "resource_id": uuid4(),
                "evidence_id": f"link:{i}",
                "fields": {
                    "predecessor_task_id": str(tasks[-1].resource_id),
                    "successor_task_id": str(target.resource_id),
                },
            }
        )
        edges.append(edge)
        if target != case.root:
            tasks.append(target)
    rows = (*reversed(edges), *tasks, case.cause)
    selected = select_fallback_records(rows, limit=16)
    assert len(selected) == 16
    assert selected == (*reversed(edges[:7]), *tasks[:8], case.cause)
    assert len(related_tasks(selected, {str(records.project.resource_id)})) == 8


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("paged", "direction"), [(True, "DOWNSTREAM"), (False, "DOWNSTREAM"), (False, "BOTH")]
)
async def test_join_suggested_only_after_paging_and_before_forward_read(
    paged: bool, direction: str
) -> None:
    job = Assignment("checkout" if paged else "warehouse", "C", 3, "A")
    case = make_case(job)
    # With no successor, the completed forward read alone must clear the hint.
    records = case.records if paged else replace(case.records, edges=case.records.edges[:-1])
    reads = OrchidReads(job.actor(), records)
    join = case.records.edges[-1].fields["predecessor_task_id"]
    graph = dict(task_id=join, limit=5, max_depth=6)
    pages = [
        read("read_dependency_graph", **graph, direction="UPSTREAM", page=page)
        for page in range(1, 3 if paged else 2)
    ]
    gateway = scripted(
        read(
            "read_project_tasks",
            project_id=str(case.records.project.resource_id),
            assigned_to_me=False,
            page=1,
            limit=20,
        ),
        *pages,
        read("read_dependency_graph", **graph, direction=direction, page=1),
        read("read_blockers", task_id=str(case.root.resource_id), page=1, status="ALL"),
    )
    await collect_work(gateway, reads, case.question, "release", "vi")
    hints = [str(request.items[-1].content) for request in gateway.step_requests]
    if paged:
        assert "graph_continuations=" in hints[2] and "unchecked_joins=" not in hints[2]
    else:
        assert "unchecked_joins=" not in hints[3]
    hint = hints[1 + len(pages)]
    joins, _ = json.JSONDecoder().raw_decode(hint.split("unchecked_joins=")[1])
    assert joins == [join]
    assert [q.direction for q in reads.graph_queries] == ["UPSTREAM"] * len(pages) + [direction]


@pytest.mark.asyncio
async def test_last_attempt_can_finish_known_graph_without_extending_budget() -> None:
    job = Assignment("checkout", "A", 1, "A")
    case = make_case(job)
    reads = OrchidReads(job.actor(), case.records)
    project_id = str(case.records.project.resource_id)
    root = str(case.root.resource_id)
    graph = dict(task_id=root, direction="DOWNSTREAM", limit=5, max_depth=6)
    gateway = scripted(
        read("read_resource", resource_type="PROJECT", reference=project_id),
        read("read_project_tasks", project_id=project_id, page=1, limit=20, assigned_to_me=False),
        read("read_blockers", task_id=root, status="ALL", page=1),
        read("read_dependency_graph", **graph, page=1),
        read("read_dependency_graph", **graph, page=2),
    )
    result = await collect_work(gateway, reads, case.question, "A", "vi")
    assert result.model_attempts_used == result.tool_calls_used == 5
    assert result.stop_reason == "WORK_VERIFIED_EVIDENCE_ONLY"
    assert [q.page for q in reads.graph_queries] == [1, 2]
    assert {t.reference for t in gateway.step_requests[-1].tools} == {
        "work.read_dependency_graph@1",
        "work.read_blockers@1",
    }
    _, sources = synthesis_request(case.question, result, reads, group_links=True)
    assert len(sources.links) == 7 and case.cause in sources.blockers.values()
    assert len(result.evidence) == 17
    assert all(
        page.omitted == 0
        for page in WorkIntelligenceOutput.model_validate(result.typed_output).read_coverage
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("arm", ["A", "release"])
async def test_p4_shared_successor_omission_requires_an_explicit_choice(arm: str) -> None:
    path = Path(__file__).parents[1] / "evaluations/skills/ablation/p4.jsonl"
    runs = (Run.model_validate_json(line) for line in path.read_text().splitlines())
    row = next(
        r
        for r in runs
        if r.job.scenario == "checkout"
        and r.job.arm == arm
        and r.job.prompt == "C"
        and r.job.repetition == 3
    )
    assert followed_graph_page(row)
    assert not followed_graph_page(row.model_copy(update={"tools": row.tools[::-1]}))
    mismatched = tuple(
        call.model_copy(update={"args": {**call.args, "limit": 3}})
        if call.tool == "work.read_dependency_graph" and call.args.get("page") == 2
        else call
        for call in row.tools
    )
    assert not followed_graph_page(row.model_copy(update={"tools": mismatched}))
    case = make_case(row.job)
    reads = OrchidReads(row.job.actor(), case.records)
    available = await replay_reads(reads, row.tools)
    result = replay_result(reads, tuple(available[key] for key in row.retained))
    request, sources = review_request(case.question, result, reads)
    assert row.answer and len(row.answer.links) == 6 and len(sources.links) == 7
    choices = {label: True for label in row.answer.links}
    (missing,) = set(sources.links) - choices.keys()
    data = row.answer.model_dump(exclude={"links"})
    for invalid in (
        choices,
        {**choices, missing: "true"},
        {**choices, missing: True, "S999": False},
    ):
        with pytest.raises(ValidationError):
            request.response_schema.model_validate({**data, "links": invalid})
    for selected in (False, True):
        review = request.response_schema.model_validate(
            {**data, "links": {**choices, missing: selected}}
        )
        answer = review.selection()
        assert (missing in answer.links) is selected
        score = grade(case, sources, answer, scope_ok=reads.scope_ok, delivered=reads.delivered)
        assert score.passed is selected
