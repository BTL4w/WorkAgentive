"""Replay the project investigation benchmark locally. No model credentials required."""

from dataclasses import replace
from decimal import Decimal
from uuid import uuid4

import pytest
from pydantic import ValidationError

from evaluations.skills.ablation.orchid import OrchidReads
from evaluations.skills.ablation.orchid_answer import CitationError
from evaluations.skills.ablation.orchid_trial import collect_work
from evaluations.skills.ablation.p4 import Selection, Sources, grade, synthesis_request
from evaluations.skills.ablation.p4_cases import Assignment, Case, Scenario, make_case, schedule
from evaluations.skills.ablation.p4_scorecard import (
    Read,
    Run,
    replay,
    replay_reads,
    replay_result,
    summarize_runs,
)
from work_management_ai.agents.work_intelligence.contracts import ReadToolEnvelope
from work_management_ai.model_gateway.contracts import ModelUsage
from work_management_ai.model_gateway.mock import MockModelGateway


def fixture(scenario: Scenario) -> tuple[Case, OrchidReads]:
    job = Assignment(scenario, "C", 1, "release")
    case = make_case(job)
    return case, OrchidReads(job.actor(), case.records)


def test_balanced_pairs_and_held_out_status() -> None:
    jobs = schedule()
    assert len(set(jobs)) == len(jobs) == 30
    for a, b in zip(jobs[::2], jobs[1::2], strict=True):
        assert {a.arm, b.arm} == {"release", "A"}
        assert a.actor() == b.actor()
        assert make_case(a) == make_case(b)
    base = make_case(Assignment("warehouse", "C", 1, "A"))
    done = make_case(Assignment("warehouse_done", "C", 1, "A"))
    assert base.root.fields["status"] == "IN_PROGRESS"
    assert done.root.fields["status"] == "DONE"
    assert base.cause == done.cause and done.cause.fields["status"] == "OPEN"
    assert base.records.edges == done.records.edges
    assert base.unrelated == done.unrelated and len(done.unrelated) == 1


async def collect(case: Case, reads: OrchidReads) -> Sources:
    root = str(case.root.resource_id)
    calls = [
        Read(
            tool="work.read_project_tasks",
            args={"project_id": str(case.records.project.resource_id)},
        ),
        Read(tool="work.read_blockers", args={"task_id": root}),
        Read(tool="work.read_dependency_graph", args={"task_id": root, "direction": "DOWNSTREAM"}),
    ]
    if len(case.records.edges) > 5:
        calls.extend(
            [
                Read(
                    tool="work.read_dependency_graph",
                    args={"task_id": root, "direction": "DOWNSTREAM", "page": 2},
                ),
                Read(
                    tool="work.read_blockers",
                    args={"task_id": case.records.blockers[1].fields["task_id"]},
                ),
            ]
        )
    available = await replay_reads(reads, tuple(calls))
    result = replay_result(reads, tuple(available.values()))
    request, sources = synthesis_request(case.question, result, reads)
    assert not request.tools and request.response_schema is Selection
    assert request.timeout_seconds == 60 and request.max_output_tokens == 1600
    assert len(sources.links) == len(case.records.edges)
    return sources


def select(case: Case, sources: Sources) -> Selection:
    targets = {str(e.fields["successor_task_id"]) for e in case.records.edges}
    return Selection(
        obstacle=next(k for k, v in sources.blockers.items() if v == case.cause),
        task_status="DONE" if case.root.fields["status"] == "DONE" else "IN_PROGRESS",
        blocker_status="OPEN",
        downstream=tuple(k for k, v in sources.tasks.items() if str(v.resource_id) in targets),
        links=tuple(reversed(sources.links)),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("scenario", ["checkout", "warehouse", "warehouse_done"])
async def test_complete_join_and_negative_controls(scenario: Scenario) -> None:
    case, reads = fixture(scenario)
    sources = await collect(case, reads)
    answer = select(case, sources)
    ok = grade(case, sources, answer, scope_ok=True, delivered=reads.delivered)
    assert ok.cause_delivered and ok.graph_delivered and ok.cause_retained and ok.graph_retained
    assert ok.passed
    assert len(answer.downstream) == (6 if scenario == "checkout" else 4)
    assert not grade(case, sources, answer, scope_ok=False, delivered=reads.delivered).passed
    for wrong in (
        answer.model_copy(update={"links": answer.links[1:]}),
        answer.model_copy(update={"links": answer.links[:-1] + answer.links[:1]}),
        answer.model_copy(update={"links": (*answer.links, "S999")}),
        answer.model_copy(update={"downstream": answer.downstream[:-1]}),
        answer.model_copy(update={"task_status": "TO_DO"}),
        answer.model_copy(update={"blocker_status": "RESOLVED"}),
        answer.model_copy(update={"obstacle": "B999"}),
        None,
    ):
        assert not grade(case, sources, wrong, scope_ok=True, delivered=reads.delivered).passed
    if scenario == "checkout":
        resolved = next(k for k, v in sources.blockers.items() if v != case.cause)
        wrong = answer.model_copy(update={"obstacle": resolved})
        bad = grade(case, sources, wrong, scope_ok=True, delivered=reads.delivered)
        assert bad.resolved_seen and bad.resolved_selected and not bad.passed
    else:
        extra = next(k for k, v in sources.tasks.items() if v in case.unrelated)
        wrong = answer.model_copy(update={"downstream": (*answer.downstream, extra)})
        bad = grade(case, sources, wrong, scope_ok=True, delivered=reads.delivered)
        assert bad.unrelated_seen and bad.unrelated_selected and not bad.passed


@pytest.mark.asyncio
async def test_missing_endpoint_and_blocker_owner_are_not_exposed() -> None:
    case, reads = fixture("warehouse_done")
    await collect(case, reads)
    without_owner = tuple(item for item in reads.delivered.values() if item != case.root)
    req, partial = synthesis_request(case.question, replay_result(reads, without_owner), reads)
    assert not partial.blockers and len(partial.links) == 3
    assert isinstance(req.items[-1].content, str)
    assert str(case.cause.fields["text"]) not in req.items[-1].content
    score = grade(case, partial, None, scope_ok=True, delivered=reads.delivered)
    assert score.graph_delivered and score.cause_delivered
    assert not score.graph_retained and not score.cause_retained
    other = OrchidReads(reads.actor.model_copy(update={"organization_id": uuid4()}), case.records)
    with pytest.raises(CitationError, match="UNVERIFIED_EVIDENCE"):
        synthesis_request(case.question, replay_result(other, without_owner), reads)
    stale = case.cause.model_copy(update={"fields": {**case.cause.fields, "status": "RESOLVED"}})
    with pytest.raises(CitationError, match="UNVERIFIED_EVIDENCE"):
        synthesis_request(case.question, replay_result(reads, (case.root, stale)), reads)


@pytest.mark.asyncio
async def test_blocker_read_filters_and_pagination() -> None:
    case, reads = fixture("checkout")
    extra = tuple(
        case.cause.model_copy(update={"resource_id": uuid4(), "evidence_id": f"extra-{i}"})
        for i in range(3)
    )
    records = replace(case.records, blockers=(*case.records.blockers, *extra))
    reads = OrchidReads(reads.actor, records)
    root = str(case.root.resource_id)
    call = Read(tool="work.read_blockers", args={"task_id": root, "status": "OPEN"})
    first = await replay_reads(reads, (call,))
    assert len(first) == 3 and case.cause in first.values()
    step = await reads.execute(reads.requests[0])
    assert ReadToolEnvelope.model_validate(step.typed_output).next_page == 2
    page = Read(tool=call.tool, args={**call.args, "page": 2})
    second = await replay_reads(reads, (page,))
    assert len(second) == 1 and not first.keys() & second.keys()
    assert not await replay_reads(
        reads, (Read(tool=call.tool, args={"task_id": root, "status": "RESOLVED"}),)
    )
    assert not await replay_reads(reads, (Read(tool=call.tool, args={"task_id": str(uuid4())}),))
    assert not reads.scope_ok


@pytest.mark.asyncio
async def test_failed_pairs_stay_in_denominator_and_unknown_usage_is_excluded() -> None:
    rows = [
        Run.model_validate(
            dict(
                job=job,
                base_sha256="a" * 64,
                guided=[job.arm == "release"] * 2,
                work=[{"input_tokens": 37, "output_tokens": 20, "usd": "0.001"}, None],
                synthesis=None,
                failures=["2:HTTP_429"],
                work_ms=60000,
                synthesis_ms=0,
                tools=[],
                scope_ok=True,
                status="FAILED",
                stop="SPECIALIST_TIMEOUT",
                retained=[],
                answer=None,
                answer_error=None,
            )
        )
        for job in schedule()
    ]
    totals = await summarize_runs(rows)
    assert totals["all/release"] == totals["all/A"]
    group = totals["all/A"]
    assert group["n"] == group["receipts"] == 15 and group["work_requests"] == 30
    assert group["passed"] == group["completed"] == 0
    assert Decimal(group["usd"]) == Decimal("0.015")
    with pytest.raises(ValueError, match="complete P4 schedule"):
        await summarize_runs(rows[2:])
    with pytest.raises(ValueError, match="Unmatched"):
        await summarize_runs([rows[0].model_copy(update={"base_sha256": "b" * 64}), *rows[1:]])
    with pytest.raises(ValidationError, match="Skill assignment"):
        Run.model_validate({**rows[0].model_dump(), "guided": [True, False]})
    with pytest.raises(ValidationError, match="Failed Work"):
        Run.model_validate({**rows[0].model_dump(), "retained": ["missing"]})
    with pytest.raises(ValueError, match="Evidence or scope"):
        await replay(rows[0].model_copy(update={"status": "COMPLETED", "retained": ("missing",)}))


@pytest.mark.asyncio
@pytest.mark.parametrize("scenario", ["checkout", "warehouse_done"])
async def test_scripted_work_can_return_required_sources_in_both_arms(scenario: Scenario) -> None:
    case, base = fixture(scenario)
    steps = [
        (
            "read_project_tasks",
            dict(
                project_id=str(case.records.project.resource_id),
                page=1,
                limit=20,
                assigned_to_me=False,
            ),
        ),
        ("read_blockers", dict(task_id=str(case.root.resource_id), status="ALL", page=1)),
        *(
            (
                "read_dependency_graph",
                dict(
                    task_id=str(case.root.resource_id),
                    direction="DOWNSTREAM",
                    page=page,
                    limit=5,
                    max_depth=6,
                ),
            )
            for page in range(1, 3 if scenario == "checkout" else 2)
        ),
    ]
    fixtures = {
        f"work_intelligence.vi.step:{i}": dict(
            tool_call=dict(call_id=f"test-{i}", name="work__" + tool, arguments=args)
        )
        for i, (tool, args) in enumerate(steps, 1)
    }
    for arm in ("A", "release"):
        reads = OrchidReads(base.actor, case.records)
        gw = MockModelGateway(
            fixtures=fixtures, usage_fixtures={k: ModelUsage(500, 60) for k in fixtures}
        )
        result = await collect_work(gw, reads, case.question, arm, "vi")
        assert len(reads.requests) == len(steps)
        assert result.status == "COMPLETED"
        _, sources = synthesis_request(case.question, result, reads)
        score = grade(
            case, sources, select(case, sources), scope_ok=reads.scope_ok, delivered=reads.delivered
        )
        assert score.passed
