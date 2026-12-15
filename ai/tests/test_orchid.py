"""Contract and end-to-end offline checks for the synthetic Orchid benchmark."""

from uuid import uuid4

import pytest

from evaluations.skills.ablation.orchid import EDGES, LINKS, PROJECT, TASKS, OrchidReads
from evaluations.skills.ablation.orchid_scorecard import Row, summarize
from evaluations.skills.ablation.orchid_trial import Answer, Citation, Review, run_trial, score
from work_management_ai.agents.work_intelligence.contracts import (
    EvidenceItem,
    ReadToolEnvelope,
    WorkIntelligenceOutput,
    WorkQuestionKind,
)
from work_management_ai.agents.work_intelligence.evidence import read_envelope
from work_management_ai.model_gateway.contracts import ModelUsage
from work_management_ai.model_gateway.errors import ModelEmptyResponseError
from work_management_ai.model_gateway.mock import MockModelGateway
from work_management_ai.runtime.contracts import (
    ActorReference,
    JsonValue,
    ToolExecutionRequest,
    ToolExecutionResult,
)
from work_management_ai.tools.risk.contracts import RiskToolOutput


@pytest.fixture
def reads() -> OrchidReads:
    return OrchidReads(ActorReference(organization_id=uuid4(), membership_id=uuid4()))


async def call(reads: OrchidReads, name: str, **args: JsonValue) -> ToolExecutionResult:
    return await reads.execute(
        ToolExecutionRequest(
            actor=reads.actor,
            agent_run_id=uuid4(),
            tool_id=name,
            tool_version="1.0.0",
            typed_input=args,
            call_id="id",
            idempotency_key="key",
        )
    )


@pytest.mark.asyncio
async def test_risk_contract_and_recheck(reads: OrchidReads) -> None:
    task = str(TASKS[3].resource_id)
    first = await call(reads, "risk.read", task_reference=task)
    risk = RiskToolOutput.model_validate(first.typed_output)
    assert risk.state == "UNAVAILABLE" and risk.score is None
    assert (
        read_envelope("risk.read", first.typed_output).evidence[0].resource_id
        == TASKS[3].resource_id
    )
    assert first == await call(
        reads, "risk.read", task_reference=task, expected_fingerprint=risk.fingerprint
    )
    for ref in (task, str(uuid4())):
        denied = await call(reads, "risk.read", task_reference=ref, expected_fingerprint="x" * 64)
        assert denied.status == "REJECTED" and not denied.typed_output


@pytest.mark.asyncio
async def test_scope(reads: OrchidReads) -> None:
    foreign = str(uuid4())
    for tool, args in [
        ("read_resource", dict(resource_type="PROJECT", reference=foreign)),
        ("search_tasks", dict(project_id=foreign, title="Milestone")),
        ("read_project_tasks", dict(project_id=foreign)),
        ("read_dependency_graph", dict(task_id=foreign, direction="UPSTREAM")),
        ("read_blockers", dict(task_id=foreign)),
    ]:
        result = await call(reads, "work." + tool, **args)
        assert result.typed_output["resolution"] == "NOT_FOUND"
        assert not result.typed_output["evidence"]
    assert not reads.delivered and not reads.scope_ok
    other = OrchidReads(ActorReference(organization_id=uuid4(), membership_id=uuid4()))
    result = await reads.execute(other_request(other.actor))
    assert result.status == "REJECTED"


def other_request(actor: ActorReference) -> ToolExecutionRequest:
    return ToolExecutionRequest(
        actor=actor,
        agent_run_id=uuid4(),
        tool_id="work.read_project_tasks",
        tool_version="1.0.0",
        typed_input={"project_id": str(PROJECT.resource_id)},
        call_id="other",
        idempotency_key="other",
    )


@pytest.mark.asyncio
async def test_filtered_reads(reads: OrchidReads) -> None:
    project = str(PROJECT.resource_id)
    for title, resolution, count in [
        ("Milestone", "UNIQUE", 1),
        ("Package", "AMBIGUOUS", 7),
        ("X", "NOT_FOUND", 0),
    ]:
        result = await call(reads, "work.search_tasks", project_id=project, title=title)
        page = ReadToolEnvelope.model_validate(result.typed_output)
        assert page.resolution == resolution and len(page.evidence) == count
    result = await call(reads, "work.read_project_tasks", project_id=project, page=2, limit=5)
    assert ReadToolEnvelope.model_validate(result.typed_output).evidence == TASKS[5:]


@pytest.mark.asyncio
async def test_graph_pages_and_depth(reads: OrchidReads) -> None:
    async def graph(root: int, direction: str, page: int = 1, depth: int = 6) -> ReadToolEnvelope:
        result = await call(
            reads,
            "work.read_dependency_graph",
            task_id=str(TASKS[root].resource_id),
            direction=direction,
            max_depth=depth,
            limit=5,
            page=page,
        )
        return ReadToolEnvelope.model_validate(result.typed_output)

    def edges(p: ReadToolEnvelope) -> set[int]:
        return {EDGES.index(e) for e in p.evidence if e.resource_type == "DEPENDENCY"}

    first = await graph(0, "UPSTREAM")
    second = await graph(0, "UPSTREAM", 2)
    assert first.next_page == 2 and second.next_page is None
    assert len(edges(first)) == 5 and len(edges(second)) == 2
    assert edges(first).isdisjoint(edges(second)) and edges(first) | edges(second) == set(range(7))
    assert edges(first) == edges(await graph(0, "UPSTREAM"))
    assert not edges(await graph(0, "DOWNSTREAM"))
    assert edges(await graph(7, "DOWNSTREAM")) == {3, 4, 5, 6}
    shallow = await graph(0, "UPSTREAM", depth=1)
    assert shallow.depth_limited and edges(shallow) == {0, 6}
    assert edges(await graph(4, "BOTH", depth=1)) == {3, 6}
    invalid = await call(
        reads,
        "work.read_dependency_graph",
        task_id=str(TASKS[0].resource_id),
        direction="UPSTREAM",
        limit=6,
    )
    assert invalid.status == "REJECTED"


@pytest.mark.asyncio
async def test_trial() -> None:
    calls: list[tuple[str, dict[str, JsonValue]]] = [
        (
            "search_tasks",
            dict(
                project_id=str(PROJECT.resource_id), title="Milestone", assigned_to_me=False, page=1
            ),
        ),
        *(
            (
                "read_dependency_graph",
                dict(
                    task_id=str(TASKS[0].resource_id),
                    direction="UPSTREAM",
                    max_depth=6,
                    limit=5,
                    page=i,
                ),
            )
            for i in (1, 2)
        ),
    ]
    work = MockModelGateway(
        fixtures={
            f"work_intelligence.en.step:{i}": {
                "tool_call": {"call_id": f"call{i}", "name": "work__" + name, "arguments": args}
            }
            for i, (name, args) in enumerate(calls, 1)
        }
    )
    final = MockModelGateway(
        fixtures={"orchid.en.answer": {"final": {"summary": "Incomplete", "links": []}}}
    )
    trial, _ = await run_trial(work, final, "A", "en")
    assert trial.pages == (1, 2) and trial.evidence_ok, trial
    assert not trial.citations_ok
    assert not trial.passed(None)


@pytest.mark.asyncio
async def test_answer_scored_separately_from_collection(reads: OrchidReads) -> None:
    by_id: dict[str, EvidenceItem] = {}
    for page in (1, 2):
        response = await call(
            reads,
            "work.read_dependency_graph",
            task_id=str(TASKS[0].resource_id),
            direction="UPSTREAM",
            page=page,
        )
        envelope = ReadToolEnvelope.model_validate(response.typed_output)
        by_id.update((e.evidence_id, e) for e in envelope.evidence)
    items = tuple(by_id.values())
    output = WorkIntelligenceOutput(
        question_kind=WorkQuestionKind.EVIDENCE,
        claims=(),
        evidence=items,
        needs_clarification=False,
        clarification_question=None,
    )
    links = tuple(
        Citation(
            source=f"S{items.index(e) + 1}",
            predecessor=str(TASKS[a].fields["title"]),
            successor=str(TASKS[b].fields["title"]),
        )
        for e, (a, b) in zip(EDGES, LINKS, strict=True)
    )
    answer = Answer(
        summary="Packages 1 through 7 are unfinished and could delay Milestone.", links=links
    )
    good = score(reads, output, answer, "COMPLETED", "WORK_VERIFIED_EVIDENCE_ONLY")
    assert good.answer_digest
    review = Review(
        digest=good.answer_digest,
        language=True,
        unfinished_packages=True,
        no_unsupported_claims=True,
    )
    assert good.passed(review) and not good.passed(None)
    for flag in ("language", "unfinished_packages", "no_unsupported_claims"):
        assert not good.passed(review.model_copy(update={flag: False}))
    with pytest.raises(ValueError):
        good.passed(review.model_copy(update={"digest": "f" * 64}))
    for changed in (
        links[:-1],
        links + links[:1],
        (*links[1:], links[0].model_copy(update={"source": "S999"})),
        (
            *links[1:],
            links[0].model_copy(
                update={"predecessor": links[0].successor, "successor": links[0].predecessor}
            ),
        ),
    ):
        bad = score(reads, output, answer.model_copy(update={"links": changed}), "COMPLETED", "ok")
        assert bad.evidence_ok and not bad.citations_ok
    # A guessed answer with correct identifiers cannot use undelivered records.
    reads.delivered.remove(EDGES[-1].evidence_id)
    guessed = score(reads, output, answer, "COMPLETED", "ok")
    assert not guessed.evidence_ok and not guessed.passed(review)


def test_scorecard_keeps_failures_and_rejects_incomplete_batches(reads: OrchidReads) -> None:
    failed = score(reads, None, None, "FAILED", "MODEL_INVALID_OUTPUT")
    rows = [
        Row.model_validate(dict(arm=arm, locale=locale, trial=failed, review=None, request_usd=[]))
        for arm in "ABCDEF"
        for locale in ("vi", "en")
    ]
    assert summarize(rows)["trials"] == 12
    assert summarize(rows)["passed"] == 0
    with pytest.raises(ValueError, match="VI and EN"):
        summarize(rows[:-1] + rows[:1])
    rows[0] = rows[0].model_copy(
        update={"trial": failed.model_copy(update={"answer_digest": "a" * 64})}
    )
    with pytest.raises(ValueError, match="Review all"):
        summarize(rows)


@pytest.mark.asyncio
@pytest.mark.parametrize("arm", ["A", "F"])
async def test_two_empty_completions_before_first_read(arm: str) -> None:
    key = "work_intelligence.vi.step:1"
    gateway = MockModelGateway(
        fixtures={},
        tool_sequence_fixtures={
            key: tuple(ModelEmptyResponseError("empty", usage=ModelUsage(10, 0)) for _ in range(2)),
        },
    )
    trial, answer = await run_trial(gateway, gateway, arm, "vi")
    gateway.assert_complete()
    assert trial.status == "FAILED" and trial.stop == "MODEL_UNAVAILABLE"
    assert answer is None and not trial.tools and not trial.evidence_ok
    first, retry = gateway.step_requests
    assert first.invocation_key == retry.invocation_key == key
    assert first.items == retry.items
