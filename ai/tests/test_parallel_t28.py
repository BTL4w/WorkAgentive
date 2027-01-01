"""Replay independent CLI decisions without network access or provider credentials."""

import json
from pathlib import Path
from uuid import UUID

import pytest
from pydantic import ValidationError

from evaluations.skills.ablation import parallel_t4 as routing
from evaluations.skills.ablation import parallel_t28 as t28

DATA = Path(__file__).resolve().parents[1] / "evaluations/skills/parallel-agent-t28-agy.jsonl"


def test_grid_and_receipts(monkeypatch: pytest.MonkeyPatch) -> None:
    # Rebuild the original CLI inputs before checking the recorded hashes.
    monkeypatch.setattr(
        "work_management_ai.agents.orchestrator.prompts.conversation_v1.PROJECT_COMPARISON_RULES",
        "",
    )
    remaining = {
        (case, trial, enabled)
        for case in t28.ROUTES
        for answers in (False, True)
        if not (case == "reuse" and answers)
        for trial, enabled in t28.schedule(case, answers)
    }
    seen: set[UUID] = set()
    for line in DATA.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        key, trial, enabled = row["case"], row["trial"], row["enabled"]
        remaining.remove((key, trial, enabled))
        if enabled is None:
            args = t28.answer_command(key)
            passed = t28.grade_answer(key, t28.Answer.model_validate(row["decision"]))
        else:
            args = t28.route_command(key, enabled)
            passed = t28.grade_route(key, enabled, row["decision"])
        assert args[:3] == ["agy", "--model", row["model"]]
        assert row["command_sha256"] == t28.digest(args)
        assert row["passed"] is passed
        conversation = UUID(row["conversation_id"])
        assert conversation not in seen
        seen.add(conversation)
        usage = t28.Usage.model_validate(row["usage"])
        assert usage.total_tokens == usage.input_tokens + usage.output_tokens
        assert row["wall_s"] > 0 and row["duration_seconds"] > 0
    assert not remaining


def test_answer_instructions_are_shared() -> None:
    def prompt(version: str) -> object:
        return routing.build_conversation_prompt(
            skills=(), tools_available=False, prompt_version=version
        ).content

    for version, _, _ in routing.CASES.values():
        assert prompt(version) == prompt(routing.SCORE_PROMPT_VERSION)


def test_reject_missing_duplicate_wrong_or_stale_claims() -> None:
    target, other = t28.CHECKOUT
    for claims in (
        [],
        [target, target],
        [other],
        [target.model_copy(update={"freshness": "CURRENT"})],
        [target.model_copy(update={"source": other.source})],
        [target.model_copy(update={"reason_id": other.reason_id})],
        [target.model_copy(update={"value": other.value})],
    ):
        assert not t28.grade_answer("dependent", t28.Answer(markdown="...", claims=claims))


def test_sao_mai_requires_work_first() -> None:
    work = routing.Choice(agent_id="work_intelligence", context_ref_ids=[UUID(int=1)])
    risk = routing.Choice(agent_id="risk", context_ref_ids=[UUID(int=3)])
    for enabled in (False, True):
        assert t28.SAO_MAI in t28.route_command("dependent", enabled)[-1]
        assert routing.grade("dependent", enabled, routing.Decision(calls=[work]))
        for calls in ([work, risk], [risk], []):
            assert not routing.grade("dependent", enabled, routing.Decision(calls=calls))


def test_only_accept_final_success() -> None:
    payload: dict[str, object] = {
        "conversation_id": str(UUID(int=1)),
        "status": "SUCCESS",
        "response": '{"calls":[]}',
        "duration_seconds": 1.0,
        "num_turns": 1,
        "usage": dict(
            input_tokens=1, output_tokens=1, total_tokens=2, cache_read_tokens=0, thinking_tokens=0
        ),
    }

    def read() -> dict[str, object]:
        return t28.record([], json.dumps(payload).encode(), 1.0, routing.Decision)

    with pytest.raises(ValidationError):
        read()
    payload["structured_output"] = {"calls": []}
    assert read()["decision"] == {"calls": []}
    payload["status"] = "FAILED"
    with pytest.raises(ValidationError):
        read()


def test_reuse_must_bind_one_risk_to_the_right_task_and_set() -> None:
    call = t28.EvidenceChoice(
        agent_id="risk", context_ref_ids=[t28.TASK_ID], evidence_set_ref=t28.SET_ID
    )
    for ref in [t28.TASK_ID, t28.RISK_ID]:
        choice = call.model_copy(update={"context_ref_ids": [ref]})
        assert t28.grade_route("reuse", True, {"calls": [choice]})
    for calls in (
        [],
        [call, call],
        [call.model_copy(update={"context_ref_ids": [UUID(int=104)]})],
        [call.model_copy(update={"context_ref_ids": [t28.TASK_ID, t28.RISK_ID]})],
        [call.model_copy(update={"agent_id": "work_intelligence"})],
        [call.model_copy(update={"evidence_set_ref": None})],
        [call.model_copy(update={"evidence_set_ref": t28.TASK_ID})],
    ):
        assert not t28.grade_route("reuse", False, {"calls": calls})
