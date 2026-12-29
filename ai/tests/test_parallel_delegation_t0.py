"""T0 baseline for v21 while parallel delegation is disabled."""

import json
from pathlib import Path
from uuid import UUID

import pytest

from work_management_ai.agents.orchestrator.prompts.conversation_v1 import SCORE_PROMPT_VERSION
from work_management_ai.agents.orchestrator.tool_loop_contracts import PublishedResponse
from work_management_ai.evaluation.tool_loop_harness import make_harness
from work_management_ai.runtime.contracts import AgentId
from work_management_ai.runtime.tool_loop_contracts import ToolLoopLimits


@pytest.mark.asyncio
@pytest.mark.parametrize("second", [AgentId.WORK_INTELLIGENCE, AgentId.RISK])
async def test_delegation_batch_rejected_before_dispatch(second: AgentId) -> None:
    calls = [
        dict(
            name="delegate_agent",
            call_id=f"call-{i}",
            arguments=dict(
                agent_id=agent.value,
                objective="Check progress",
                context_ref_ids=[str(UUID(int=i))],
                expected_result="Verified evidence",
            ),
        )
        for i, agent in enumerate((AgentId.WORK_INTELLIGENCE, second), 1)
    ]
    orch, value, scope, lease, gateway, store, _, _ = make_harness(
        prompt_version=SCORE_PROMPT_VERSION,
        use_packaged_manifest=True,
        specialists=((AgentId.WORK_INTELLIGENCE, "Read tasks."), (AgentId.RISK, "Explain a risk.")),
        responses=({"tool_calls": calls}, {"final": "Chưa thể xác minh."}),
    )
    result = await orch.run_segment(value, scope=scope, lease=lease, checkpoint=None)
    gateway.assert_complete()
    assert isinstance(result, PublishedResponse)
    assert any(tool.reference == "delegate_agent@2" for tool in gateway.step_requests[0].tools)
    assert gateway.step_requests[1].single_decision_repair
    assert not any(event.kind == "tool.requested" for event in store.records)
    used = (await orch.budget.remaining(scope)).usage
    assert used.handoffs == used.total_tool_calls == 0


def test_t0_worker_receipts() -> None:
    path = Path(__file__).resolve().parents[1] / "evaluations/skills/parallel-agent-t0.jsonl"
    serial = {
        "work-work": ["WA", "WB"],
        "dependent": ["WA", "R1"],
        "risk-risk": ["WA", "R1", "R2"],
        "work-risk": ["WA", "WB", "R1"],
    }
    rejected = {
        "batch": [],
        "mixed": [],
        "duplicate": ["WA"],
        "denied": [],
        "planning-batch": [],
        "cross-batch": ["WA"],
        "risk-batch": ["WA"],
        "denied-batch": [],
    }
    expected = {(k, i) for k in serial for i in (1, 2, 3)} | {(k, 1) for k in rejected}
    seen: set[UUID] = set()
    limits = ToolLoopLimits(total_tool_calls=24)
    for line in path.read_text().splitlines():
        row = json.loads(line)
        case = row["case"]
        expected.remove((case, row["trial"]))
        branches = row["branches"]
        assert [b["step"] for b in branches] == {**serial, **rejected}[case]
        assert row["source_checks"] == len(branches)
        for uid in [row["run"], *(b[k] for b in branches for k in ("invocation", "child"))]:
            assert UUID(uid) not in seen
            seen.add(UUID(uid))
        assert sum(b["ms"] for b in branches) < row["worker_ms"]
        assert all(b["ms"] > 0 for b in branches)
        usage = row["usage"]
        assert usage["handoffs"] == len(branches) + int(case == "denied")
        assert usage["total_model_requests"] == len(row["models"])
        assert all(usage[k] <= limits.model_dump()[k] for k in usage)
        assert row["cost_usd"] == row["retries"] == 0
        if case in serial:
            assert row["models"][-2:] == ["ModelFinalResponse", "WorkAnswerReview"]
            assert row["repairs"] == 0 and row["stop"] == "ANSWERED"
        elif case != "denied":
            assert row["repairs"] == 1
    assert not expected
