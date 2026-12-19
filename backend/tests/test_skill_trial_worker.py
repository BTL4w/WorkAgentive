"""Exercise the paid boundary with local fixtures and an in-memory HTTP transport."""

from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
import pytest
from pydantic import SecretStr

from app.core.config import Settings
from app.modules.assistant.adapters.skill_release import WORK_AGENT_RESOURCE
from tests import skill_trial_worker as runner
from work_management_ai.agents.work_intelligence.investigation_skill import (
    WorkSkillContext,
    WorkSkillTrial,
)
from work_management_ai.runtime.manifests import GoalDirectedAgentManifest, load_yaml_resource


@pytest.fixture
def demo(monkeypatch: pytest.MonkeyPatch) -> Settings:
    for key, value in {
        "RUN_T17_DEMO": "1",
        "P0_APPROVED_USD": "21",
        "P0_BALANCE_USD": "25",
        "P0_HELD_USD": "4",
        "P0_MAX_REQUEST_USD": ".01",
        "P0_BALANCE_AT": datetime.now(UTC).isoformat(),
    }.items():
        monkeypatch.setenv(key, value)
    return Settings.model_construct(
        environment="test",
        database_url="postgresql+psycopg://127.0.0.1/wa_p0_demo",
        worker_organization_ids=[runner.ORG],
        orchestrator_driver="tool_loop",
        orchestrator_tool_loop_organizations=(runner.ORG,),
        orchestrator_investigation_organizations=(runner.ORG,),
        orchestrator_skill_demo_release="work-forced-v1",
        ai_provider="openrouter",
        ai_model="fixture",
        openrouter_endpoint="mock",
        openrouter_api_key=SecretStr("fake"),
    )


@pytest.mark.parametrize(
    "key,value",
    [
        ("RUN_T17_DEMO", "0"),
        ("P0_BALANCE_USD", "24"),
        ("P0_HELD_USD", "5"),
        ("P0_BALANCE_AT", "2020-01-01T00:00:00+00:00"),
        ("P0_APPROVED_USD", "20"),
        ("P0_APPROVED_USD", "NaN"),
        ("P0_MAX_REQUEST_USD", "0"),
        ("P0_MAX_REQUEST_USD", None),
    ],
)
def test_no_dispatch_without_allowance(
    demo: Settings, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, key: str, value: str | None
) -> None:
    assert runner.preflight(demo, 87) == Decimal(".01")
    if value is None:
        monkeypatch.delenv(key)
    else:
        monkeypatch.setenv(key, value)
    with (
        patch.object(runner, "get_settings", return_value=demo),
        patch.object(runner, "_send") as send,
        patch.object(runner.worker, "_run_worker") as worker,
        pytest.raises((KeyError, RuntimeError)),
    ):
        runner.main(tmp_path / "batch")
    worker.assert_not_called()
    send.assert_not_called()


@pytest.mark.parametrize(
    "url",
    ["other/db", "localhost/wa_p0_demo", "127.0.0.1/other", "127.0.0.1/wa_p0_demo?host=other"],
)
def test_isolation(demo: Settings, url: str) -> None:
    with pytest.raises(RuntimeError):
        runner.preflight(
            demo.model_copy(update={"database_url": "postgresql+psycopg://" + url}), 87
        )


@pytest.mark.asyncio
async def test_fixture_matches_package_without_receipt() -> None:
    port = AsyncMock()
    trial = WorkSkillTrial(runner.BINDING, True, port)
    context = WorkSkillContext(binding=runner.BINDING, refs=(runner.PIN.ref,))
    manifest = load_yaml_resource(*WORK_AGENT_RESOURCE, GoalDirectedAgentManifest)
    direct = await runner.direct_load(trial, context, manifest)
    port.require_current.assert_awaited_once_with(context.refs)
    port.begin_load.assert_not_awaited()
    packaged = await trial.load(context, manifest)
    assert direct.blocks == packaged.blocks
    port.finish_load.assert_awaited_once_with(
        port.begin_load.return_value, "SUCCEEDED", runner.BODY_HASH
    )


@pytest.mark.asyncio
async def test_physical_cap_and_unknown_cost(demo: Settings) -> None:
    job = uuid4()
    budget = SimpleNamespace(
        lease=SimpleNamespace(job_id=job), scope=SimpleNamespace(organization_id=runner.ORG)
    )
    calls = 0

    def provider(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        usage = {"prompt_tokens": 4, "completion_tokens": 2}
        if calls == 1:
            return httpx.Response(200, json={"usage": {**usage, "cost": 0.001}})
        return httpx.Response(200, json={"usage": usage})

    body = (runner.DIRECTORY.parents[1] / "tests/fixtures/investigation-v1.md").read_text()
    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as client:
        req = client.build_request(
            "POST",
            "https://openrouter.ai/api/v1/chat/completions",
            json={
                "model": "fixture",
                "provider": {"only": ["mock"]},
                "messages": [{"role": "system", "content": "instructions\n\n" + body}],
            },
        )
        meter = runner.Meter(demo, job, runner.preflight(demo, 87))
        with pytest.raises(RuntimeError):
            await meter.send(client, req)
        with patch.object(runner, "current_candidate_budget", return_value=budget):
            await meter.send(client, req)
            assert meter.guided == 1 and meter.cost == Decimal(".001")
            with patch.object(runner, "MAX_CALLS", 1), pytest.raises(RuntimeError):
                await meter.send(client, req)
            with pytest.raises(KeyError):
                await meter.send(client, req)
            with pytest.raises(RuntimeError):
                await meter.send(client, req)
        assert calls == 2 and meter.unsettled == 1
