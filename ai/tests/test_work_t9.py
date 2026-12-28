"""Sao Mai release checks at the model boundary, independent of prose quality."""

import json
from typing import Any, cast

import pytest
from fixtures.checkout_history import PROJECT_REF
from fixtures.checkout_t9 import DESCRIPTIONS, QUESTIONS, run_checkout
from fixtures.work_review_replay import Scenario, compare

from work_management_ai.agents.orchestrator.prompts.conversation_v1 import (
    CONCISE_PROMPT_VERSION,
    FOCUSED_PROMPT_VERSION,
    GROUNDED_PROMPT_VERSION,
    INVESTIGATION_PROMPT_VERSION,
    REVIEW_PROMPT_VERSION,
    build_conversation_prompt,
)
from work_management_ai.agents.orchestrator.work_review import WorkAnswerReview


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "version", [INVESTIGATION_PROMPT_VERSION, GROUNDED_PROMPT_VERSION, CONCISE_PROMPT_VERSION]
)
@pytest.mark.parametrize(
    ("case", "all_ready"),
    [*((case, False) for case in QUESTIONS), pytest.param(5, True, id="5-all-ready")],
)
async def test_checkout_release_evidence(case: int, version: str, all_ready: bool) -> None:
    turn, gateway, offers, result, _ = await run_checkout(case, version, all_ready=all_ready)
    assert result.output.stop_reason == "ANSWER_READY"
    observations = {
        item.call_id.rstrip("0"): cast(dict[str, Any], item.content)
        for item in gateway.step_requests[-1].items
        if item.kind == "tool_result" and item.call_id
    }
    work = observations["work"]
    coverage = work["work_coverage"]
    evidence = work["typed_output"]["evidence"]
    tasks = {r["fields"]["title"]: r for r in evidence if r["resource_type"] == "TASK"}
    assert len(tasks) == 10 and coverage["returned_by_type"]["DEPENDENCY"] == 11
    assert not coverage["unread_next_pages"]
    paths = coverage["visible_project_paths"]
    assert ("direct_successors" in paths) == (version != INVESTIGATION_PROMPT_VERSION)
    if version != CONCISE_PROMPT_VERSION:
        assert "blocker_exposure" not in coverage
    elif case in (7, 8):
        exposure = coverage["blocker_exposure"]
        (group,) = exposure["groups"]
        assert group["task_with_unresolved_blocker"] == "Kích hoạt sandbox ngân hàng"
        assert group["task_status"] == "IN_PROGRESS" and group["blocker_statuses"] == ["OPEN"]
        risks = {
            row[0]: dict(zip(exposure["columns"], row, strict=True))
            for row in group["downstream_risk_only"]
        }
        assert len(risks) == 6
        callback = risks["Tích hợp callback thanh toán"]
        assert callback["status"] == "IN_PROGRESS" and callback["on_every_path"] is True
        for target in ("Nghiệm thu thanh toán QR", "Triển khai thử tại 5 cửa hàng"):
            assert risks[target] == {
                "task": target,
                "status": "TO_DO",
                "paths_via_required_input": 2,
                "total_root_paths": 3,
                "on_every_path": False,
            }
    if case == 1:
        assert coverage["visible_task_counts"]["overdue"] == 6
        assert sum(task["fields"]["status"] == "DONE" for task in tasks.values()) == 3
        assert coverage["returned_by_type"]["BLOCKER"] == 2
        blockers = [r for r in evidence if r["resource_type"] == "BLOCKER"]
        assert sum(row["fields"]["status"] == "OPEN" for row in blockers) == 1
    elif case == 2:
        reach = {r["task"]: r["successors"] for r in paths["unfinished_reachability"]}
        assert reach["Kích hoạt sandbox ngân hàng"] == {"direct": 1, "indirect_only": 5, "total": 6}
        assert reach["Tích hợp callback thanh toán"] == {
            "direct": 2,
            "indirect_only": 3,
            "total": 5,
        }
    elif case == 3:
        routes = {r["target"]: r for r in paths["root_paths"]}
        target = routes["Nghiệm thu thanh toán QR"]
        assert target["paths_via_ancestor"]["Tích hợp callback thanh toán"] == 2
        assert target["total"] == 3
    elif case == 4:
        assert tasks["Triển khai thử tại 5 cửa hàng"]["fields"]["due_date"] == "2026-12-22"
        assert all("completion_date" not in t["fields"] for t in tasks.values())
    elif case == 5:
        assert all(t["fields"]["is_assigned"] for t in tasks.values())
        assert coverage["visible_task_risk"] == {
            "tasks": 10,
            "ready_with_score": 10 if all_ready else 3,
            "checked_without_score": 0,
            "unchecked": 0 if all_ready else 7,
        }
        if all_ready:
            visible = {
                r["resource_id"]: r["fields"]["score"]
                for r in evidence
                if r["resource_type"] == "RISK_CONTEXT"
            }
            assert visible == {
                str(r.resource_id): r.fields["score"]
                for r in turn.work.evidence
                if r.resource_type == "RISK_CONTEXT"
            }
    elif case == 6:
        assert all(tasks[k]["fields"]["description"] == v for k, v in DESCRIPTIONS.items())
    elif case == 7:
        assert [r.reference_id for r in offers[0]] == [PROJECT_REF]
        assert str(PROJECT_REF) in str(gateway.step_requests[0].items)
        assert "project" not in observations
    else:
        assert observations["risk"]["stop_reason"] == "STORED_RATIONALE_FALLBACK"
        assert observations["risk"]["typed_output"]["score"] == "72"
        assert coverage["returned_by_type"]["PROJECT"] == 1


@pytest.mark.parametrize("tools", [True, False])
def test_concise_prompt_preserves_grounding_and_repair_priority(tools: bool) -> None:
    def system(version: str, hint: str | None = None) -> str:
        item = build_conversation_prompt(
            skills=(), tools_available=tools, prompt_version=version, repair_hint=hint
        )
        assert isinstance(item.content, str)
        return item.content

    grounded = system(GROUNDED_PROMPT_VERSION)
    brief = system(CONCISE_PROMPT_VERSION)
    assert brief.startswith(grounded)
    assert "350 words" in brief[len(grounded) :]
    assert system(CONCISE_PROMPT_VERSION, "Fix format").endswith("Fix format")
    focused = system(FOCUSED_PROMPT_VERSION, "Fix format")
    assert "350 words" not in focused
    assert "one short answer per question" in focused
    assert focused.endswith("Fix format")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("case", "all_ready"),
    [*((case, False) for case in QUESTIONS), pytest.param(5, True, id="5-all-ready")],
)
async def test_focused_answer_preserves_work_evidence_and_one_review(
    case: int, all_ready: bool
) -> None:
    finals: tuple[object, ...] = ({"final": "Bản nháp."}, {"final": {"corrections": []}})
    _, old, _, previous, before = await run_checkout(
        case, REVIEW_PROMPT_VERSION, all_ready=all_ready, finals=finals
    )
    _, new, _, current, after = await run_checkout(
        case, FOCUSED_PROMPT_VERSION, all_ready=all_ready, finals=finals
    )
    assert previous.output.blocks == current.output.blocks
    assert before.total_tool_calls == after.total_tool_calls
    assert before.total_model_requests == after.total_model_requests
    for baseline, trial in zip(old.step_requests, new.step_requests, strict=True):
        assert [t.model_dump() for t in baseline.tools] == [t.model_dump() for t in trial.tools]
        assert baseline.response_schema is trial.response_schema
    synth, review = new.step_requests[-2:]
    assert review.response_schema is WorkAnswerReview and not review.tools
    assert isinstance(review.items[-1].content, str)
    observations = json.loads(review.items[-1].content)["observations"]
    assert observations == {
        i.call_id: i.content
        for i in synth.items
        if i.kind == "tool_result"
        and isinstance(i.content, dict)
        and i.content.get("agent_id") in ("work_intelligence", "risk")
    }
    previous_review = old.step_requests[-1].items[-1].content
    assert isinstance(previous_review, str)
    prior = json.loads(previous_review)["observations"]
    coverage = observations["work".ljust(48, "0")]["work_coverage"]
    assert coverage.pop("visible_task_assignment") == {
        "assigned": 10,
        "unassigned": 0,
        "unknown": 0,
    }
    assert observations == prior
    assert len(str(synth.items[0].content).encode()) < len(
        str(old.step_requests[-2].items[0].content).encode()
    )
    assert "Scope of Work answers" in str(synth.items[0].content)
    assert "Scope of Work answers" not in str(old.step_requests[-2].items[0].content)
    assert "Audit claims already in the draft" in str(review.items[0].content)
    assert "Audit claims already in the draft" not in str(old.step_requests[-1].items[0].content)


@pytest.mark.asyncio
@pytest.mark.parametrize("case", [5, 7, 8])
@pytest.mark.parametrize("scenario", ["keep", "edit"])
async def test_paired_synthesis_inputs_and_review(case: int, scenario: Scenario) -> None:
    result = await compare(case, scenario)
    assert result.v18_stop == result.v19_stop == "ANSWERED"
    assert result.v19_requests == result.v18_requests + 1
    assert result.review_prompt_bytes and result.review_prompt_bytes > 0
    assert result.tool_calls_each == {5: 2, 7: 1, 8: 3}[case]
