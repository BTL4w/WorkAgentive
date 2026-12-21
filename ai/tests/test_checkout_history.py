"""T0 characterization at the actual v16 projection boundary."""

import pytest

from tests.fixtures.checkout_history import CASES, CheckoutTurn, observe_projection
from work_management_ai.agents.orchestrator.prompts.conversation_v1 import (
    INVESTIGATION_PROMPT_VERSION,
)
from work_management_ai.agents.orchestrator.tool_loop_contracts import PublishedResponse
from work_management_ai.evaluation.tool_loop_harness import make_harness
from work_management_ai.runtime.contracts import AgentId


@pytest.mark.asyncio
@pytest.mark.parametrize("case", CASES)
async def test_checkout_history(case: str, monkeypatch: pytest.MonkeyPatch) -> None:
    turn = CheckoutTurn(case)
    orch, value, scope, lease, gateway, *_ = make_harness(
        responses=turn.responses(),
        message=turn.message,
        backends=turn.backends,
        prompt_version=INVESTIGATION_PROMPT_VERSION,
        use_packaged_manifest=True,
        specialists=(
            (AgentId.WORK_INTELLIGENCE, "Investigate work."),
            (AgentId.RISK, "Explain stored risk."),
        ),
    )
    check = observe_projection(monkeypatch, gateway, case)
    result = await orch.run_segment(value, scope=scope, checkpoint=None, lease=lease)
    assert isinstance(result, PublishedResponse)
    check()
    assert result.output.stop_reason == (
        "ANSWER_READY" if case in ("work", "utf8") else "HISTORY_LIMIT"
    )
