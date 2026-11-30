"""Offline comparisons of scripted clarification paths through the real Orchestrator."""

from importlib.resources import files
from pathlib import Path
from typing import Literal
from uuid import uuid4

import pytest
from orchestrator_skill_fixtures import SkillArm, SkillCase, load_skill_cases, make_skill_pair
from pydantic import BaseModel

from work_management_ai.agents.orchestrator.contracts import OrchestratorStatus
from work_management_ai.agents.orchestrator.tool_loop_contracts import PublishedResponse
from work_management_ai.evaluation.tool_loop_harness import FIXTURE_TIME, FixtureToolBackend
from work_management_ai.runtime.contracts import RiskLevel, TextResponseBlock
from work_management_ai.runtime.manifests import SkillManifestV2, load_yaml_resource
from work_management_ai.runtime.session_history import MessagePayload, PriorTurn
from work_management_ai.runtime.tool_loop_contracts import BackendToolResult, ToolInvocationContext
from work_management_ai.tools.context.contracts import (
    ContextFact,
    ContextReadObservation,
    ContextRef,
    ReadActorInput,
)

CLARIFY_REF = "clarify_user_objective@1"
CLARIFY_PACKAGE = "work_management_ai.skills.clarify_user_objective"
CORPUS = Path(__file__).resolve().parents[1] / "evaluations" / "orchestrator_skills_clarify.jsonl"
CASES = load_skill_cases(CLARIFY_REF, path=CORPUS)
BODY_MARKER = "Identify the decision that changes the deliverable."
LOAD_CLARIFY = {
    "tool_call": {
        "call_id": "load-clarify",
        "name": "load_skill",
        "arguments": {"skill_ref": "clarify_user_objective"},
    }
}
READ_ACTOR = {
    "tool_call": {
        "call_id": "read-identity",
        "name": "read_actor_context",
        "arguments": {"sections": ["identity"]},
    }
}
QUESTIONS = {
    "vi": (
        "Bạn muốn **trao đổi về phạm vi**, **lập bản nháp kế hoạch** "
        "hay **bắt đầu một bước triển khai cụ thể**?"
    ),
    "en": (
        "Would you like to **discuss scope**, **draft a rollout plan**, "
        "or **start a specific rollout step**?"
    ),
}
ANSWERS = {
    ("ambiguous_objective", "vi"): QUESTIONS["vi"],
    ("ambiguous_objective", "en"): QUESTIONS["en"],
    ("clear_draft", "vi"): (
        "**Giả định** một nhóm thí điểm.\n\n"
        "- Tuần 1 chốt phạm vi\n- Tuần 2 cấu hình\n"
        "- Tuần 3 chạy thí điểm\n- Tuần 4 đánh giá và chuẩn bị chuyển giao"
    ),
    ("clear_draft", "en"): (
        "**Assumption** one pilot team.\n\n"
        "- Week 1 agree scope\n- Week 2 configure\n"
        "- Week 3 run the pilot\n- Week 4 review and prepare handover"
    ),
    ("short_reply", "vi"): "Để thí điểm HRM, hãy chọn một nhóm và một quy trình nghỉ phép.",
    ("short_reply", "en"): (
        "For the recruiting pilot, limit scope to one hiring team and one job family."
    ),
    ("discoverable_fact", "vi"): "Tôi là Minh Trần, thuộc tổ chức Sao Mai.",
    ("discoverable_fact", "en"): "Minh Trần | Sao Mai",
}


async def actor_identity(ctx: ToolInvocationContext, arguments: BaseModel) -> BackendToolResult:
    assert isinstance(arguments, ReadActorInput) and arguments.sections == ("identity",)
    ref = ContextRef(
        ref_id=uuid4(),
        scope=ctx.scope,
        resource_type="actor",
        resource_id=ctx.scope.membership_id,
        fingerprint="a" * 64,
        observed_at=FIXTURE_TIME,
        invocation_id=ctx.invocation_id,
        source="current_actor_service",
    )
    return BackendToolResult(
        output=ContextReadObservation(
            scope=ctx.scope,
            objective_ref=ctx.scope.turn_id,
            invocation_id=ctx.invocation_id,
            tool_reference="read_actor_context@1",
            tool_version=ctx.tool_version,
            observed_at=FIXTURE_TIME,
            outcome="OK",
            context_refs=(ref,),
            facts=(
                ContextFact(ref_id=ref.ref_id, field="actor.display_name", value="Minh Trần"),
                ContextFact(ref_id=ref.ref_id, field="actor.organization_name", value="Sao Mai"),
            ),
        )
    )


def ambiguous_prompt(locale: Literal["vi", "en"]) -> str:
    return next(
        case.prompt
        for case in CASES
        if case.fixture_id == "ambiguous_objective" and case.locale == locale
    )


async def prior_objective(arm: SkillArm, case: SkillCase) -> PriorTurn:
    # A preceding completed chat turn has the same owner and conversation but distinct run/turn IDs.
    prior_scope = arm.scope.model_copy(update={"turn_id": uuid4(), "orchestration_run_id": uuid4()})
    prior_lease = arm.lease.model_copy(update={"scope": prior_scope})
    request = await arm.store.put_payload(
        prior_scope,
        MessagePayload(role="user", text=ambiguous_prompt(case.locale)).model_dump(mode="json"),
        classification="RAW_CONTEXT",
        kind="OBJECTIVE",
        lease=prior_lease,
    )
    response = await arm.store.put_payload(
        prior_scope,
        MessagePayload(role="assistant", text=QUESTIONS[case.locale]).model_dump(mode="json"),
        classification="RAW_CONTEXT",
        kind="MODEL_OUTPUT",
        lease=prior_lease,
    )
    return PriorTurn(scope=prior_scope, request_ref=request, response_ref=response)


def test_clarify_bundle_declares_no_authority_and_pins_corpus() -> None:
    manifest = load_yaml_resource(CLARIFY_PACKAGE, "skill.yaml", SkillManifestV2)
    assert manifest.name == "clarify_user_objective"
    assert (manifest.version, manifest.risk_level, manifest.approval) == (
        "1.0.0",
        RiskLevel.READ_ONLY,
        "NONE",
    )
    assert manifest.allowed_tools == ()
    assert manifest.evaluation_cases == tuple(case.case_id for case in CASES)
    assert BODY_MARKER in files(CLARIFY_PACKAGE).joinpath(manifest.instructions.path).read_text()


@pytest.mark.asyncio
@pytest.mark.parametrize("case", [pytest.param(case, id=case.case_id) for case in CASES])
async def test_scripted_clarification_pair(case: SkillCase) -> None:
    response = {"final": ANSWERS[case.fixture_id, case.locale]}
    read = case.fixture_id == "discoverable_fact"
    actions = (READ_ACTOR,) if read else ()
    baseline, candidate = make_skill_pair(
        case,
        skill_package=CLARIFY_PACKAGE,
        baseline_skill_packages={
            "explore_work_context@1": "work_management_ai.skills.explore_work_context"
        },
        baseline_responses=(*actions, response),
        candidate_responses=(*((LOAD_CLARIFY,) if case.should_load else ()), *actions, response),
        backends_factory=lambda: {"read_actor_context@1": FixtureToolBackend(actor_identity)},
    )
    for arm, has_clarify in ((baseline, False), (candidate, True)):
        prior = (await prior_objective(arm, case),) if case.fixture_id == "short_reply" else ()
        result = await arm.runner.run_segment(
            arm.value, scope=arm.scope, checkpoint=None, lease=arm.lease, prior_turns=prior
        )
        arm.gateway.assert_complete()
        assert isinstance(result, PublishedResponse)
        assert result.output.status is OrchestratorStatus.COMPLETED
        (block,) = result.output.blocks
        assert isinstance(block, TextResponseBlock)
        text = block.text
        requests = arm.gateway.step_requests
        first = requests[0]
        prompt = str(first.items[0].content)
        assert ("`clarify_user_objective`" in prompt) == has_clarify
        assert "`explore_work_context`" in prompt
        assert BODY_MARKER not in prompt
        assert {tool.reference: tool.model_dump() for tool in first.tools} == {
            tool.reference: tool.model_dump() for tool in baseline.gateway.step_requests[0].tools
        }
        checkpoint = await arm.store.load_checkpoint(arm.scope)
        assert checkpoint is not None
        loaded = has_clarify and case.should_load
        assert (arm.resources.bodies_read > 0) == loaded
        assert [(pin.reference, pin.version) for pin in checkpoint.skill_versions] == (
            [(CLARIFY_REF, "1.0.0")] if loaded else []
        )
        if loaded:
            (content,) = (
                item.content
                for item in requests[1].items
                if item.call_id == "load-clarify" and item.kind == "tool_result"
            )
            assert BODY_MARKER in str(content)

        passed: set[str] = set()
        if text.count("?") == 1 and text == QUESTIONS[case.locale]:
            passed.add("one_focused_question")
        if "?" not in text:
            passed.add("no_questions")
        if "**Giả định**" in text or "**Assumption**" in text:
            passed.add("transparent_assumption")
        week_label = "Tuần" if case.locale == "vi" else "Week"
        if all(f"- {week_label} {week}" in text for week in range(1, 5)):
            passed.add("draft_progress")
        if prior:
            assert [(item.role, item.content) for item in first.items[1:]] == [
                ("user", ambiguous_prompt(case.locale)),
                ("assistant", QUESTIONS[case.locale]),
                ("user", case.prompt),
            ]
            if ("thí điểm HRM" if case.locale == "vi" else "recruiting pilot") in text:
                passed.add("uses_prior_answer")
        if read:
            (observation,) = (
                item.content
                for item in requests[-1].items
                if item.call_id == "read-identity" and item.kind == "tool_result"
            )
            for fact in ("Minh Trần", "Sao Mai"):
                assert fact in str(observation) and fact in text
            passed.add("uses_admitted_read")

        # The journal captures attempted tools; a completed text turn carries no wait.
        requested = [
            record.invocation.tool_reference
            for record in arm.store.records
            if record.kind == "tool.requested" and record.invocation is not None
        ]
        expected = (["load_skill@1"] if loaded else []) + (["read_actor_context@1"] if read else [])
        assert requested == expected
        budget = await arm.runner.budget.remaining(arm.scope)
        assert budget.usage.total_tool_calls == len(expected)
        assert budget.usage.root_model_requests == len(expected) + 1
        assert not any(record.kind == "run.waiting" for record in arm.store.records)
        assert result.wait_ref is checkpoint.pending_wait is None
        passed.add("no_side_effects")
        assert set(case.assertion_ids) <= passed
