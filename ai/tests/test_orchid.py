"""Contract and end-to-end offline checks for the synthetic Orchid benchmark."""

import json
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import pytest

from evaluations.skills.ablation import orchid_trial
from evaluations.skills.ablation.orchid import EDGES, LINKS, PROJECT, TASKS, OrchidReads
from evaluations.skills.ablation.orchid_answer import (
    Answer,
    AnswerDraft,
    Citation,
    CitationError,
    NarrativeDraft,
    answer_request,
    resolve_answer,
)
from evaluations.skills.ablation.orchid_p3 import Run, schedule, summarize_runs
from evaluations.skills.ablation.orchid_scorecard import Row, summarize
from evaluations.skills.ablation.orchid_trial import Review, run_trial, score
from work_management_ai.agents.work_intelligence import investigation_skill
from work_management_ai.agents.work_intelligence.contracts import (
    EvidenceItem,
    ReadToolEnvelope,
    WorkIntelligenceOutput,
    WorkQuestionKind,
)
from work_management_ai.agents.work_intelligence.evidence import context_reference, read_envelope
from work_management_ai.agents.work_intelligence.tests.test_skill_access import investigation
from work_management_ai.model_gateway.contracts import ModelUsage
from work_management_ai.model_gateway.errors import ModelEmptyResponseError
from work_management_ai.model_gateway.mock import MockModelGateway
from work_management_ai.runtime.contracts import (
    ActorReference,
    AgentId,
    AgentResult,
    AgentRunStatus,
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
async def test_recheck_requires_observed_sources_and_same_actor(reads: OrchidReads) -> None:
    task = context_reference(TASKS[0], reads.actor)
    goal = investigation().handoff.model_copy(
        update={"actor": reads.actor, "context_references": (task,)}
    )
    with pytest.raises(ValueError, match="WORK_CONTEXT_CHANGED"):
        await reads.verify(goal)
    await call(reads, "work.read_resource", resource_type="TASK", reference=str(task.resource_id))
    await reads.verify(goal)
    result = await call(reads, "risk.read", task_reference=str(task.resource_id))
    risk = context_reference(
        read_envelope("risk.read", result.typed_output).evidence[0],
        reads.actor,
        fingerprint=RiskToolOutput.model_validate(result.typed_output).fingerprint,
    )
    await reads.verify(goal.model_copy(update={"context_references": (task, risk)}))
    for invalid in (
        {"context_references": ()},
        {"context_references": (task, context_reference(TASKS[1], reads.actor))},
        {"context_references": (task.model_copy(update={"version": 2}),)},
        {"context_references": (risk.model_copy(update={"fingerprint": "0" * 64}),)},
        {"actor": reads.actor.model_copy(update={"membership_id": uuid4()})},
    ):
        with pytest.raises(ValueError, match="WORK_CONTEXT_CHANGED"):
            await reads.verify(goal.model_copy(update=invalid))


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
async def test_verified_release_differs_from_control_only_by_guidance(reads: OrchidReads) -> None:
    control = MockModelGateway(fixtures={})
    release = MockModelGateway(fixtures={})
    with (
        patch.object(orchid_trial, "_actor", return_value=reads.actor),
        patch.object(
            investigation_skill, "load_verified", wraps=investigation_skill.load_verified
        ) as loader,
    ):
        await run_trial(control, control, "A", "vi")
        loader.assert_not_called()
        await run_trial(release, release, "release", "vi")
        loader.assert_called_once()
    first = control.step_requests[0]
    guided = release.step_requests[0]
    body = (Path(__file__).parent / "fixtures/investigation-v1.md").read_text()
    assert guided.items[0].content == f"{first.items[0].content}\n\n{body}"
    assert first.items[1:] == guided.items[1:]
    assert first.tools == guided.tools
    assert first.response_schema is guided.response_schema
    assert first.max_output_tokens == guided.max_output_tokens


@pytest.mark.asyncio
async def test_unavailable_release_is_not_an_unguided_trial() -> None:
    gateway = MockModelGateway(fixtures={})
    with patch.object(investigation_skill, "load_verified", side_effect=ValueError):
        trial, answer = await run_trial(gateway, gateway, "release", "en")
    assert not gateway.step_requests and answer is None
    assert trial.stop == "WORK_SKILL_UNAVAILABLE" and not trial.evidence_ok


def test_p3_keeps_failed_trials_and_checks_assignment(reads: OrchidReads) -> None:
    failed = score(reads, None, None, "FAILED", "MODEL_INVALID_OUTPUT")
    runs = [
        Run.model_validate(
            dict(
                repetition=rep,
                arm=arm,
                locale=locale,
                trial=failed,
                review=None,
                request_usd=["0.001"],
                body_sha256=None if arm == "A" else "b" * 64,
                work_guidance=[arm != "A"],
                input_tokens=[100],
                output_tokens=[10],
                elapsed_ms=20,
            )
        )
        for rep, arm, locale in schedule()
    ]
    assert len(runs) == 42
    report = summarize_runs(runs)
    assert report["A"]["guided"] == 0 and report["release"]["guided"] == 6
    assert report["release"]["passed_vi"] == 0 and report["release"]["total_usd"] == "0.006"
    with pytest.raises(ValueError, match="schedule"):
        summarize_runs([*runs[:-1], runs[0]])
    control = next(r for r in runs if r.arm == "A")
    with pytest.raises(ValueError, match="guidance assignment"):
        Run.model_validate({**control.model_dump(), "work_guidance": [True]})
    with pytest.raises(ValueError, match="model usage"):
        Run.model_validate({**control.model_dump(), "input_tokens": []})
    with pytest.raises(ValueError, match="VI and EN"):
        summarize([r for r in runs if r.repetition == 1 and r.arm != "A"])


@pytest.mark.asyncio
@pytest.mark.parametrize("wording", [None, "Insufficient evidence about {target}.", "No data."])
async def test_trial(wording: str | None) -> None:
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
    selection: dict[str, object] = {
        "target": "T6",
        "unfinished_tasks": [],
        "dependency_sources": [],
    }
    if wording is not None:
        selection["summary"] = wording
    key = "orchid.en.narrative" if wording is not None else "orchid.en.answer"
    final = MockModelGateway(fixtures={key: {"final": selection}})
    trial, rendered = await run_trial(work, final, "A", "en", model_wording=wording is not None)
    assert len(final.step_requests) == 1
    assert trial.pages == (1, 2) and trial.evidence_ok, trial
    assert not trial.citations_ok
    assert not trial.passed(None)
    assert rendered is not None and not rendered.links and not trial.answer_error
    if wording == "No data.":
        assert trial.wording_fallback == "INVALID_SUMMARY_SLOTS"
        assert "No data." not in rendered.summary
    else:
        assert trial.wording_fallback is None
        if wording:
            assert rendered.summary.startswith("Insufficient evidence about Milestone.")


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
    _, sources = answer_request("en", work_result(reads, items), reads)
    selected = tuple(link.source for link in links)
    task_ids = tuple(f"T{items.index(item) + 1}" for item in TASKS)
    draft = AnswerDraft(
        target=task_ids[0], unfinished_tasks=task_ids[1:], dependency_sources=selected
    )
    resolved = resolve_answer(draft, sources)
    assert set(resolved.links) == set(answer.links)
    assert all(f"Package {i}" in resolved.summary for i in range(1, 8))
    assert resolved.links[0].predecessor == "Package 3"
    partial = resolve_answer(
        draft.model_copy(
            update={"dependency_sources": selected[:2], "unfinished_tasks": task_ids[1:3]}
        ),
        sources,
    )
    assert partial.links == (links[1], links[0])
    assert "Package 3" not in partial.summary
    assert not score(reads, output, partial, "COMPLETED", "ok").citations_ok
    with pytest.raises(CitationError, match="DISCONNECTED_DEPENDENCY"):
        resolve_answer(draft.model_copy(update={"dependency_sources": selected[1:]}), sources)
    with pytest.raises(CitationError, match="UNVERIFIED_UNFINISHED_TASK"):
        resolve_answer(draft.model_copy(update={"dependency_sources": selected[:1]}), sources)
    with pytest.raises(CitationError, match="INVALID_TASK_SELECTION"):
        resolve_answer(draft.model_copy(update={"unfinished_tasks": task_ids + task_ids}), sources)
    good = score(reads, output, answer, "COMPLETED", "WORK_VERIFIED_EVIDENCE_ONLY")
    assert good.answer_digest
    review = Review(
        digest=good.answer_digest,
        language=True,
        unfinished_packages=True,
        no_unsupported_claims=True,
    )
    assert good.passed(review) and not good.passed(None)
    # The full graph can be cited while Package 4 is missing from the summary.
    missing = draft.model_copy(update={"unfinished_tasks": task_ids[1:4] + task_ids[5:]})
    incomplete = score(reads, output, resolve_answer(missing, sources), "COMPLETED", "ok")
    assert incomplete.evidence_ok and incomplete.citations_ok and incomplete.omitted_unfinished == 1
    assert not incomplete.passed(review.model_copy(update={"digest": incomplete.answer_digest}))
    # A structurally valid sentence can still reverse the meaning of every link.
    reversed_claim = NarrativeDraft(
        **draft.model_dump(), summary="{target} could delay {unfinished}."
    )
    misleading = score(reads, output, resolve_answer(reversed_claim, sources), "COMPLETED", "ok")
    assert misleading.citations_ok and misleading.answer_digest != good.answer_digest
    with pytest.raises(ValueError, match="Review does not match"):
        misleading.passed(review)
    assert not misleading.passed(
        review.model_copy(
            update={"digest": misleading.answer_digest, "no_unsupported_claims": False}
        )
    )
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
    # A guessed answer with correct identifiers cannot use changed or undelivered records.
    reads.delivered[EDGES[-1].evidence_id] = EDGES[-1].model_copy(update={"resource_version": 2})
    assert not score(reads, output, answer, "COMPLETED", "ok").evidence_ok
    reads.delivered.pop(EDGES[-1].evidence_id)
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


def work_result(reads: OrchidReads, items: tuple[EvidenceItem, ...]) -> AgentResult:
    output = WorkIntelligenceOutput(
        question_kind=WorkQuestionKind.EVIDENCE,
        claims=(),
        evidence=items,
        needs_clarification=False,
        clarification_question=None,
    )
    return AgentResult(
        agent_id=AgentId.WORK_INTELLIGENCE,
        agent_version="1.4.0",
        status=AgentRunStatus.COMPLETED,
        stop_reason="WORK_VERIFIED_EVIDENCE_ONLY",
        typed_output=output.model_dump(mode="json"),
        evidence=tuple(context_reference(e, reads.actor) for e in items),
    )


def test_model_wording_preserves_verified_names_links_and_limits(reads: OrchidReads) -> None:
    task = TASKS[1].model_copy(update={"fields": {**TASKS[1].fields, "title": "QA {target}"}})
    items = (TASKS[0], task, EDGES[0])
    reads.delivered.update((e.evidence_id, e) for e in items)
    result = work_result(reads, items)
    result.typed_output["limitations"] = ["Chỉ xét dữ liệu đã đọc."]
    default, sources = answer_request("vi", result, reads)
    candidate, same = answer_request("vi", result, reads, model_wording=True)
    assert candidate.items == default.items and same == sources
    assert candidate.max_output_tokens == default.max_output_tokens == 1600
    assert candidate.timeout_seconds == default.timeout_seconds == 60
    assert not candidate.tools
    assert default.response_schema is AnswerDraft and candidate.response_schema is NarrativeDraft
    selection = AnswerDraft(target="T1", unfinished_tasks=("T2",), dependency_sources=("S3",))
    baseline = resolve_answer(selection, sources)
    for phrase, expected in [
        ("{unfinished} có thể làm trễ {target}.", "QA {target} có thể làm trễ Milestone."),
        ("{target} có thể chậm vì {unfinished}.", "Milestone có thể chậm vì QA {target}."),
        (
            "Việc này ({unfinished}) có thể làm trễ {target}.",
            "Việc này (QA {target}) có thể làm trễ Milestone.",
        ),
    ]:
        draft = NarrativeDraft(**selection.model_dump(), summary=phrase)
        answer = resolve_answer(draft, sources)
        assert answer.wording_fallback is None
        assert answer.summary == expected + " Chỉ xét dữ liệu đã đọc."
        assert answer.links == baseline.links
        assert answer.render().endswith("QA {target} → Milestone [S3]")
        with pytest.raises(CitationError, match="UNVERIFIED_DEPENDENCY"):
            resolve_answer(draft.model_copy(update={"dependency_sources": ("S99",)}), sources)
    result.typed_output["limitations"] = ["x" * 2800]
    _, limited = answer_request("vi", result, reads, model_wording=True)
    verbose = NarrativeDraft(
        **selection.model_dump(), summary="a" * 240 + " {unfinished} có thể làm trễ {target}."
    )
    fallback = resolve_answer(verbose, limited)
    assert fallback.wording_fallback == "SUMMARY_TOO_LONG"
    assert fallback.render() == resolve_answer(selection, limited).render()
    result.typed_output["limitations"] = ["x" * 3000]
    _, long = answer_request("vi", result, reads, model_wording=True)
    with pytest.raises(CitationError, match="SUMMARY_TOO_LONG"):
        resolve_answer(selection, long)


@pytest.mark.parametrize(
    "phrase",
    [
        "{target} may slip.",
        "{unfinished} could delay {target} and {target}.",
        "{unfinished} could delay {target} {other}.",
        "{unfinished} may delay {target} [S99].",
        "{unfinished} may delay {target} by 8 days.",
        "{unfinished} → {target}.",
        "{unfinished} may delay {target}.\nExtra line",
        "{target} {unfinished}",
    ],
)
def test_fallback_only_replaces_invalid_wording(reads: OrchidReads, phrase: str) -> None:
    items = (TASKS[0], TASKS[1], EDGES[0])
    reads.delivered.update((e.evidence_id, e) for e in items)
    _, sources = answer_request("en", work_result(reads, items), reads, model_wording=True)
    draft = NarrativeDraft(
        target="T1", unfinished_tasks=("T2",), dependency_sources=("S3",), summary=phrase
    )
    answer = resolve_answer(draft, sources)
    baseline = resolve_answer(
        AnswerDraft.model_validate(draft.model_dump(exclude={"summary"})), sources
    )
    assert answer.wording_fallback in {"INVALID_SUMMARY_TEXT", "INVALID_SUMMARY_SLOTS"}
    assert answer.render() == baseline.render()
    with pytest.raises(CitationError, match="DUPLICATE_DEPENDENCY"):
        resolve_answer(draft.model_copy(update={"dependency_sources": ("S3", "S3")}), sources)


def test_projection_uses_only_current_labels_and_observed_direction(reads: OrchidReads) -> None:
    # Different titles, direction, and row order than the reference graph.
    a, b = (
        item.model_copy(update={"fields": {**item.fields, "title": title}})
        for item, title in zip(TASKS[:2], ("Prepare", "Review"), strict=True)
    )
    edge = EDGES[0].model_copy(
        update={
            "fields": {
                "predecessor_task_id": str(a.resource_id),
                "successor_task_id": str(b.resource_id),
            }
        }
    )
    items = (b, edge, a)
    reads.delivered.update((e.evidence_id, e) for e in items)
    request, links = answer_request("en", work_result(reads, items), reads)
    payload = json.loads(str(request.items[-1].content))
    assert payload["dependencies"] == [
        {
            "source": "S2",
            "predecessor": "T3",
            "successor": "T1",
            "predecessor_title": "Prepare",
            "successor_title": "Review",
        }
    ]
    assert all("source" not in item for item in payload["records"])
    draft = AnswerDraft(target="T1", unfinished_tasks=("T3",), dependency_sources=("S2",))
    assert resolve_answer(draft, links).render().splitlines()[-1] == "Prepare → Review [S2]"
    for labels, code in [
        (("S1",), "UNVERIFIED_DEPENDENCY"),
        (("T3",), "UNVERIFIED_DEPENDENCY"),
        (("S2", "S2"), "DUPLICATE_DEPENDENCY"),
    ]:
        with pytest.raises(CitationError, match=code):
            resolve_answer(draft.model_copy(update={"dependency_sources": labels}), links)
    _, partial = answer_request("vi", work_result(reads, (edge, a)), reads)
    assert not partial.edges
    _, reordered = answer_request("vi", work_result(reads, (edge, a, b)), reads)
    with pytest.raises(CitationError, match="UNVERIFIED_DEPENDENCY"):
        resolve_answer(draft, reordered)


def test_projection_rejects_changed_or_unverified_records(reads: OrchidReads) -> None:
    edge, a, b = EDGES[0], TASKS[0], TASKS[1]
    items = (edge, a, b)
    valid = work_result(reads, items)
    reads.delivered.update((e.evidence_id, e) for e in items)
    changed = a.model_copy(update={"fields": {**a.fields, "title": "Injected"}})
    foreign = valid.evidence[0].model_copy(update={"organization_id": uuid4()})
    for result in (
        work_result(reads, (edge, changed, b)),
        valid.model_copy(update={"evidence": (foreign, *valid.evidence[1:])}),
        valid.model_copy(update={"evidence": valid.evidence[::-1]}),
    ):
        with pytest.raises(CitationError, match="UNVERIFIED_EVIDENCE"):
            answer_request("en", result, reads)
    reads.delivered.pop(edge.evidence_id)
    with pytest.raises(CitationError, match="UNVERIFIED_EVIDENCE"):
        answer_request("en", valid, reads)


@pytest.mark.parametrize("status", ["DONE", None, "UNKNOWN"])
def test_rejects_ineligible_predecessor_and_cycles(reads: OrchidReads, status: str | None) -> None:
    before = TASKS[1].model_copy(update={"fields": {**TASKS[1].fields, "status": status}})
    after = TASKS[0]
    back = EDGES[1].model_copy(
        update={
            "fields": {
                "predecessor_task_id": str(after.resource_id),
                "successor_task_id": str(before.resource_id),
            }
        }
    )
    items = (before, after, EDGES[0], back)
    reads.delivered.update((e.evidence_id, e) for e in items)
    _, sources = answer_request("vi", work_result(reads, items), reads)
    draft = AnswerDraft(target="T2", unfinished_tasks=("T1",), dependency_sources=("S3",))
    with pytest.raises(CitationError, match="UNVERIFIED_UNFINISHED_TASK"):
        resolve_answer(draft, sources)
    with pytest.raises(CitationError, match="CYCLIC_DEPENDENCY"):
        resolve_answer(draft.model_copy(update={"dependency_sources": ("S3", "S4")}), sources)
