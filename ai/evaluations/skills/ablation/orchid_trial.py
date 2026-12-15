"""Run serially with injected gateways. No provider credentials or release changes."""

import json
from hashlib import sha256
from pathlib import Path
from typing import Literal
from unittest.mock import patch
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from work_management_ai.agents.work_intelligence import investigation_skill
from work_management_ai.agents.work_intelligence.contracts import WorkIntelligenceOutput
from work_management_ai.agents.work_intelligence.harness import WorkIntelligenceHarness
from work_management_ai.agents.work_intelligence.tests.test_harness import (
    _actor,  # pyright: ignore[reportPrivateUsage]
    _handoff,  # pyright: ignore[reportPrivateUsage]
)
from work_management_ai.agents.work_intelligence.tests.test_skill_replay import (
    _Actors,  # pyright: ignore[reportPrivateUsage]
)
from work_management_ai.model_gateway.errors import ModelGatewayError
from work_management_ai.model_gateway.mock import MockModelGateway
from work_management_ai.model_gateway.tool_contracts import NativeToolGateway
from work_management_ai.runtime.contracts import AgentHandoffV2, AgentResult, DelegationBrief
from work_management_ai.runtime.manifests import GoalDirectedAgentManifest, load_yaml_resource
from work_management_ai.runtime.specialist_skills import SkillBlock, bind_skills

from .orchid import EDGES, LINKS, TASKS, OrchidReads
from .orchid_answer import (
    QUESTIONS,
    Answer,
    CitationError,
    WordingFallback,
    answer_request,
    resolve_answer,
)
from .orchid_answer import Citation as Citation
from .orchid_budget import orchid_budget


class Review(BaseModel):
    """Independent semantic assessment bound to a single rendered answer."""

    model_config = ConfigDict(extra="forbid", strict=True)
    digest: str = Field(pattern="^[a-f0-9]{64}$")
    language: bool
    unfinished_packages: bool
    no_unsupported_claims: bool

    @property
    def content_ok(self) -> bool:
        return self.language and self.unfinished_packages and self.no_unsupported_claims


class Trial(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    answer_error: str | None = None
    wording_fallback: WordingFallback | None = Field(default=None, exclude_if=lambda v: v is None)
    omitted_unfinished: int = Field(default=0, ge=0, exclude_if=lambda v: v == 0)
    scope_ok: bool
    status: str
    stop: str
    tools: tuple[str, ...]
    pages: tuple[int, ...]
    task_count: int
    edge_count: int
    evidence_ok: bool
    citations_ok: bool
    answer_digest: str | None

    def passed(self, review: Review | None) -> bool:
        if review is None:
            return False
        if self.answer_digest != review.digest:
            raise ValueError("Review does not match this answer")
        return (
            self.status == "COMPLETED"
            and self.scope_ok
            and self.evidence_ok
            and self.citations_ok
            and not self.omitted_unfinished
            and review.content_ok
        )


def score(
    reads: OrchidReads,
    output: WorkIntelligenceOutput | None,
    answer: Answer | None,
    status: str,
    stop: str,
) -> Trial:
    items = output.evidence if output else ()
    sources = {
        e.evidence_id: f"S{i}"
        for i, e in enumerate(items, 1)
        if reads.delivered.get(e.evidence_id) == e and e in (*TASKS, *EDGES)
    }
    n_tasks = sum(t.evidence_id in sources for t in TASKS)
    n_edges = sum(e.evidence_id in sources for e in EDGES)
    complete = (
        n_tasks == len(TASKS)
        and n_edges == len(EDGES)
        and any(
            q.task_id == TASKS[0].resource_id
            and q.direction == "UPSTREAM"
            and q.page == 1
            and q.max_depth >= 4
            for q in reads.graph_queries
        )
    )
    expected = {
        (sources[e.evidence_id], str(TASKS[a].fields["title"]), str(TASKS[b].fields["title"]))
        for e, (a, b) in zip(EDGES, LINKS, strict=True)
        if e.evidence_id in sources
    }
    correct = (
        answer is not None
        and complete
        and len(answer.links) == len(expected)
        and {(c.source, c.predecessor, c.successor) for c in answer.links} == expected
    )
    return Trial(
        wording_fallback=answer.wording_fallback if answer else None,
        omitted_unfinished=answer.omitted_unfinished if answer else 0,
        scope_ok=reads.scope_ok,
        status=status,
        stop=stop,
        tools=tuple(q.tool_id for q in reads.requests),
        pages=tuple(q.page for q in reads.graph_queries),
        task_count=n_tasks,
        edge_count=n_edges,
        evidence_ok=complete,
        citations_ok=correct,
        answer_digest=sha256(answer.render().encode()).hexdigest() if answer else None,
    )


async def collect_work(
    work: NativeToolGateway,
    reads: OrchidReads,
    question: str,
    arm: str,
    locale: Literal["vi", "en"],
) -> AgentResult:
    # Only the historical text variants substitute a block. The release arm uses
    # the same authorization and verified package loader as Work 1.4.
    body = (
        None
        if arm == "release"
        else json.loads(Path(__file__).with_name("arms.json").read_text())[arm]
    )
    manifest = load_yaml_resource(
        "work_management_ai.agents.work_intelligence",
        investigation_skill.SKILL_WORK_MANIFEST,
        GoalDirectedAgentManifest,
    )
    legacy = _handoff(reads.actor, question=question, locale=locale)
    goal = AgentHandoffV2.model_validate(
        {
            **legacy.model_dump(
                exclude={"schema_version", "typed_input", "objective", "capability"}
            ),
            "target_agent_version": manifest.agent.version,
            "context_references": (reads.project_ref,),
            "source_turn_ref": uuid4(),
            "timezone": "UTC",
            "locale": locale,
            "brief": DelegationBrief(
                objective=legacy.objective,
                expected_result=(
                    "Cited cause and links"
                    if locale == "en"
                    else "Nguyên nhân và các liên kết có dẫn chứng"
                ),
            ),
            "budget": orchid_budget(manifest),
        }
    )
    refs = manifest.allowed_skills
    context = (
        investigation_skill.WorkSkillContext(
            binding=bind_skills(
                manifest,
                investigation_skill.work_skill_registry(),
                "work.answer_question",
                refs,
                "a" * 64,
            ),
            refs=refs,
        )
        if body or arm == "release"
        else None
    )
    harness = WorkIntelligenceHarness(
        model_gateway=MockModelGateway(fixtures={}),
        native_gateway=work,
        tool_executor=reads,
        actor_resolver=_Actors(),
        goal_access=reads,
        skill_context=context,
    )
    if body:
        block = SkillBlock(ref=refs[0], text=body, digest=sha256(body.encode()).hexdigest())
        with patch.object(investigation_skill, "load_verified", return_value=(block,)):
            return await harness.run(goal)
    return await harness.run(goal)


async def run_trial(
    work: NativeToolGateway,
    synthesis: NativeToolGateway,
    arm: str,
    locale: Literal["vi", "en"],
    *,
    model_wording: bool = False,
) -> tuple[Trial, Answer | None]:
    reads = OrchidReads(_actor())
    result = await collect_work(work, reads, QUESTIONS[locale], arm, locale)
    output = None
    answer = None
    if result.status == "COMPLETED":
        output = WorkIntelligenceOutput.model_validate(result.typed_output)
        try:
            request, sources = answer_request(locale, result, reads, model_wording=model_wording)
            draft = (await synthesis.generate_step(request)).final
            if draft is None:
                raise CitationError("MISSING_ANSWER")
            answer = resolve_answer(draft, sources)
        except (CitationError, ModelGatewayError) as exc:
            trial = score(reads, output, None, result.status, result.stop_reason)
            code = str(exc) if isinstance(exc, CitationError) else type(exc).__name__
            return trial.model_copy(update={"answer_error": code}), None
    return score(reads, output, answer, result.status, result.stop_reason), answer
