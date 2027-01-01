"""Pair availability must match the pinned prompt, evidence and remaining budget."""

import json
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

import pytest

from work_management_ai.agents.orchestrator.prompts.conversation_v1 import (
    MIXED_PAIR_VERSION,
    RISK_PAIR_VERSION,
    SCORE_PROMPT_VERSION,
    WORK_PAIR_VERSION,
    build_conversation_prompt,
)
from work_management_ai.runtime.contracts import AgentId, ContextReference
from work_management_ai.runtime.delegation_budget import DelegationPair, offer_pairs
from work_management_ai.runtime.tool_loop_contracts import ToolLoopUsage

WORK, RISK = AgentId.WORK_INTELLIGENCE, AgentId.RISK
ALL = frozenset(DelegationPair)
BUDGET = ToolLoopUsage(
    root_model_requests=2,
    total_model_requests=6,
    total_tool_calls=6,
    handoffs=2,
    segments=2,
    active_seconds=360,
)


def reference(kind: str) -> ContextReference:
    return ContextReference(
        resource_type=kind,
        resource_id=uuid4(),
        reference_id=uuid4(),
        version=1,
        organization_id=ORG,
        observed_at=datetime.now(UTC),
    )


ORG = uuid4()
PROJECTS = (reference("PROJECT"), reference("PROJECT"))
TASKS = (reference("TASK"), reference("TASK"))
REFS = (*PROJECTS, *TASKS)


@pytest.mark.parametrize(
    ("version", "count"),
    [
        (SCORE_PROMPT_VERSION, 0),
        (WORK_PAIR_VERSION, 1),
        (RISK_PAIR_VERSION, 2),
        (MIXED_PAIR_VERSION, 3),
    ],
)
def test_pinned_pair_instructions(version: str, count: int) -> None:
    def prompt(*, repair: str | None = None, tools: bool = True) -> str:
        return str(
            build_conversation_prompt(
                skills=(),
                prompt_version=version,
                delegation_pairs=ALL,
                tools_available=tools,
                repair_hint=repair,
            ).content
        )

    choices = ("two work_intelligence calls", "two risk calls", "work_intelligence and risk")
    for index, choice in enumerate(choices):
        assert (choice in prompt()) == (index < count)
        assert choice not in prompt(repair="One tool only.")
        assert choice not in prompt(tools=False)


@pytest.mark.parametrize("limit", ["root_model_requests", "handoffs", "segments", "active_seconds"])
def test_no_offer_below_shared_minimum(limit: str) -> None:
    short = BUDGET.model_copy(update={limit: getattr(BUDGET, limit) - 1})
    assert not offer_pairs(ALL, {WORK, RISK}, REFS, short, 180)


def test_offer_only_affordable_and_distinct_targets() -> None:
    assert offer_pairs(ALL, {WORK, RISK}, REFS, BUDGET, 180) == ALL
    assert offer_pairs(ALL, {WORK}, REFS, BUDGET, 180) == {DelegationPair.WORK}
    assert offer_pairs(ALL, {RISK}, REFS, BUDGET, 180) == {DelegationPair.RISK}
    assert not offer_pairs(frozenset(), {WORK, RISK}, REFS, BUDGET, 180)
    tasks = BUDGET.model_copy(update={"total_model_requests": 4})
    assert offer_pairs(ALL, {WORK, RISK}, REFS, tasks, 180) == {DelegationPair.RISK}
    work = BUDGET.model_copy(update={"total_tool_calls": 4})
    assert offer_pairs(ALL, {WORK, RISK}, REFS, work, 180) == {DelegationPair.WORK}
    risk = TASKS[1].model_copy(update={"resource_type": "RISK_CONTEXT"})
    alias = risk.model_copy(update={"resource_id": TASKS[0].resource_id, "fingerprint": "abc"})
    stale = TASKS[1].model_copy(update={"freshness_required": False})
    assert not offer_pairs(ALL, {RISK}, (TASKS[0], risk, alias, stale), BUDGET, 180)


def test_replay_standalone_decisions(monkeypatch: pytest.MonkeyPatch) -> None:
    from evaluations.skills.ablation.parallel_t4 import CASES, Decision, command, grade

    path = Path(__file__).resolve().parents[1] / "evaluations/skills/parallel-agent-t4-agy.jsonl"
    scope = json.loads(path.with_name("work-h28-scope.json").read_text())
    # The archived commands predate per-project counts.
    monkeypatch.setattr(
        "work_management_ai.agents.orchestrator.prompts.conversation_v1.PROJECT_COMPARISON_RULES",
        "",
    )
    monkeypatch.setattr(
        "work_management_ai.agents.orchestrator.prompts.conversation_v1.PROJECT_COMPLETION_RULES",
        scope["rules"],
    )
    grid = {
        (case, enabled, trial)
        for case in CASES
        for enabled in (False, True)
        for trial in range(1, 4)
    }
    for raw in path.read_text(encoding="utf-8").splitlines():
        row = json.loads(raw)
        key, enabled = row["case"], row["enabled"]
        grid.remove((key, enabled, row["trial"]))
        args = command(key, enabled)
        assert args[:3] == ["agy", "--model", row["model"]]
        assert (
            sha256(json.dumps(args, ensure_ascii=False).encode()).hexdigest()
            == row["command_sha256"]
        )
        assert grade(key, enabled, Decision.model_validate(row["decision"])) is row["passed"]
    assert not grid


@pytest.mark.parametrize("stage", ["t4", "t5", "t6", "t9", "t15", "t16"])
def test_worker_receipts(stage: str) -> None:
    path = Path(__file__).resolve().parents[1] / f"evaluations/skills/parallel-agent-{stage}.jsonl"
    expected = {
        "work-work": (WORK_PAIR_VERSION, ["WA", "WB"], 6, 6),
        "risk-risk": (RISK_PAIR_VERSION, ["WA", "R1", "R2"], 8, 9),
        "work-risk": (MIXED_PAIR_VERSION, ["WA", "WB", "R1"], 8, 9),
        "dependent": (MIXED_PAIR_VERSION, ["WA", "R1"], 6, 6),
    }
    cases = ("risk-risk", "work-risk") if stage == "t6" else tuple(expected)
    trials = 5 if stage == "t6" else 20
    grid = {
        (case, enabled, trial, delay)
        for case in cases
        for enabled in (False, True)
        for trial in range(1, trials + 1)
        for delay in ((0, 500, 1500) if stage == "t16" else (None,))
    }
    seen: set[str] = set()
    for raw in path.read_text(encoding="utf-8").splitlines():
        row = json.loads(raw)
        case, enabled = row["case"], row["enabled"]
        grid.remove((case, enabled, row["trial"], row.get("model_delay_ms")))
        version, steps, calls, tools = expected[case]
        assert row["prompt"] == (version if enabled else SCORE_PROMPT_VERSION)
        branches = row["branches"]
        assert [b["step"] for b in branches] == steps
        assert row["source_checks"] == row["usage"]["handoffs"] == len(steps)
        assert row["stop"] == "ANSWERED" and row["repairs"] == row["retries"] == 0
        assert row["models"][-2:] == ["ModelFinalResponse", "WorkAnswerReview"]
        assert len(row["models"]) == row["usage"]["total_model_requests"]
        assert len(row["models"]) == calls - int(enabled and case != "dependent")
        if stage == "t16":
            risks = sum(step.startswith("R") for step in steps)
            assert row["models"].count("RiskInvestigationSelection") == risks
            assert row["usage"]["root_model_requests"] == len(row["models"]) - risks
        assert row["usage"]["input_tokens"] == 500 * len(row["models"])
        assert row["usage"]["output_tokens"] == 80 * len(row["models"])
        assert row["usage"]["total_tool_calls"] == tools
        assert row["cost_usd"] == 0
        for uid in [row["run"], *(b[k] for b in branches for k in ("invocation", "child"))]:
            assert uid not in seen
            seen.add(uid)
    assert not grid
