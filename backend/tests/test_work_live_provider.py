"""Opt-in model evaluation on synthetic project data only."""

import pytest

from app.core.config import get_settings
from app.modules.assistant.adapters.tool_loop_runtime import build_native_gateway
from work_management_ai.agents.work_intelligence.contracts import WorkIntelligenceOutput
from work_management_ai.runtime.contracts import AgentRunStatus


@pytest.mark.live_provider
@pytest.mark.parametrize("trial", range(3))
@pytest.mark.asyncio(loop_scope="module")
async def test_work_investigation_live(trial: int) -> None:
    from evaluations.skills.ablation.work_live import checkout

    settings = get_settings()
    if settings.ai_provider not in ("openrouter", "openai") or not settings.main_model_api_key:
        pytest.skip("Requires configured provider")
    loop, reads = checkout()
    result = await loop.run(build_native_gateway(settings))
    output = WorkIntelligenceOutput.model_validate(result.typed_output)
    assert (
        result.status == AgentRunStatus.COMPLETED
        and result.stop_reason == "WORK_INVESTIGATION_VERIFIED"
    )
    assert reads.scope_ok
    assert {
        item.evidence_id
        for item in (*reads.records.tasks, *reads.records.edges, *reads.records.blockers)
    } <= {item.evidence_id for item in output.evidence}
    assert loop.input_used + loop.output_used <= 512000
