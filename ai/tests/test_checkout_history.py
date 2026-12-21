"""T3 synthesis regressions against the T0 cases at the v16 projection boundary."""

import pytest
from fixtures.checkout_history import CASES, CheckoutTurn, observe_projection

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
    assert result.output.stop_reason == "ANSWER_READY"


@pytest.mark.parametrize("changed", [False, True])
def test_risk_compaction_requires_exact_explanation_and_keeps_target(changed: bool) -> None:
    from copy import deepcopy
    from typing import Any, cast
    from uuid import uuid4

    from work_management_ai.agents.orchestrator.work_projection import WorkEvidenceProjection
    from work_management_ai.model_gateway.tool_contracts import ToolItem
    from work_management_ai.runtime.contracts import ContextReference

    turn = CheckoutTurn("board24")
    org = uuid4()
    project = WorkEvidenceProjection()
    items: list[ToolItem] = []
    for agent, rows, data, reason in (
        ("risk", (turn.risk_item,), turn.risk.model_dump(mode="json"), "STORED_RATIONALE_FALLBACK"),
        (
            "work_intelligence",
            turn.work.evidence,
            turn.work.model_dump(mode="json"),
            "WORK_INVESTIGATION_VERIFIED",
        ),
    ):
        refs = tuple(
            ContextReference(
                organization_id=org,
                reference_id=turn.ref_id(r.resource_id, r.resource_type),
                resource_type=r.resource_type,
                resource_id=r.resource_id,
                observed_at=r.observed_at,
                version=r.resource_version,
            )
            for r in rows
        )
        if agent == "risk" and changed:
            data["explanation"]["observation_explanations"][0]["text"] = "Distinct evidence"
        source: dict[str, Any] = dict(
            agent_id=agent,
            status="COMPLETED",
            stop_reason=reason,
            evidence=[r.model_dump(mode="json") for r in refs],
            typed_output=data,
        )
        items.append(
            ToolItem(kind="tool_result", call_id=agent, content=project(agent, source, refs))
        )
    saved = deepcopy(items)
    (risk, work), dropped = project.reduce(tuple(items), 1)
    assert dropped and items == saved
    card = cast(dict[str, Any], risk.content)["typed_output"]
    explanation = card["explanation"]
    if changed:
        assert explanation["observation_explanations"][0]["text"] == "Distinct evidence"
    else:
        assert explanation["same_as_stored_observations_and_notes"]
    assert card["score"] == "72" and card["state"] == "READY"
    assert card["permitted_sources"] and card["observations"]
    assert any(
        r["resource_type"] == "TASK"
        and r["resource_id"] == card["task_id"]
        and r["resource_version"] == card["task_version"]
        for r in cast(dict[str, Any], work.content)["typed_output"]["evidence"]
    )
