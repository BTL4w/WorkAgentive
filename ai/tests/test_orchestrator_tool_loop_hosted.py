"""Opt-in hosted decisions over synthetic facts and packaged tool declarations."""

import asyncio
import json
import os
from dataclasses import replace
from pathlib import Path
from time import perf_counter
from typing import Literal
from uuid import uuid4

import pytest
from dotenv import dotenv_values
from pydantic import BaseModel, SecretStr

from work_management_ai.agents.orchestrator.contracts import OrchestratorStatus
from work_management_ai.agents.orchestrator.prompts.conversation_v1 import PROMPT_VERSION
from work_management_ai.agents.orchestrator.tool_loop_contracts import PublishedResponse
from work_management_ai.agents.retrieve.contracts import RetrieveFinalResponse
from work_management_ai.agents.retrieve.prompts.system_v1 import SYSTEM_V3
from work_management_ai.agents.work_intelligence.contracts import (
    EvidenceItem,
    ReadToolEnvelope,
    WorkLoopFinal,
)
from work_management_ai.evaluation.orchestrator_tool_loop import (
    REQUIRED_CASES,
    RecordingGateway,
    ToolLoopCase,
    Trial,
)
from work_management_ai.evaluation.tool_loop_harness import (
    FIXTURE_TIME,
    FixtureToolBackend,
    StaticAccessPort,
    make_harness,
)
from work_management_ai.model_gateway.chat_completions_tools import ChatCompletionsToolGateway
from work_management_ai.model_gateway.tool_contracts import (
    ToolCall,
    ToolItem,
    ToolModelRequest,
    ToolModelResponse,
)
from work_management_ai.runtime.contracts import AgentId
from work_management_ai.runtime.manifests import (
    GoalDirectedAgentManifest,
    canonical_manifest_fingerprint,
    load_yaml_resource,
)
from work_management_ai.runtime.skill_registry import SkillRegistry
from work_management_ai.runtime.tool_loop_contracts import (
    BackendToolResult,
    RunLease,
    RunScope,
    ToolInvocationContext,
    ToolLoopCheckpoint,
)
from work_management_ai.tools.context.contracts import (
    ContextFact,
    ContextReadObservation,
    ContextRef,
    EntityResolution,
    ExploreProjectsInputV103,
    ReadCoverage,
    SourceContent,
)

type Locale = Literal["vi", "en"]
type Probe = Literal["greeting", "ambiguous", "32h", "48h", "project-overview"]


class BoundedNativeGateway(RecordingGateway):
    """Keep provider output and request bounds explicit for ten synthetic trials."""

    async def generate_step[OutputT: BaseModel](
        self, request: ToolModelRequest[OutputT]
    ) -> ToolModelResponse[OutputT]:
        bounded = request.model_copy(
            update={"max_output_tokens": min(request.max_output_tokens or 1200, 1200)}
        )
        return await super().generate_step(bounded)


def _case(locale: Locale, probe: Probe) -> ToolLoopCase:
    scenario = (
        "greeting"
        if probe == "greeting"
        else "workload"
        if probe in {"32h", "48h"}
        else "ambiguity"
    )
    case = next(c for c in REQUIRED_CASES if c.locale == locale and c.scenario == scenario)
    if probe != "project-overview":
        return case
    text = (
        "Xác minh và tóm tắt tổng quan dự án Sao Mai."
        if locale == "vi"
        else "Verify and summarize the overview of Project Sao Mai."
    )
    return replace(case, prompt=text)


async def _project_overview(call: ToolInvocationContext, args: BaseModel) -> BackendToolResult:
    if not isinstance(args, ExploreProjectsInputV103) or not args.include_overview_if_unique:
        raise ValueError("COMBINED_OVERVIEW_NOT_REQUESTED")
    if "sao mai" not in args.query.casefold():
        raise ValueError("UNEXPECTED_SYNTHETIC_PROJECT")
    ref_id = uuid4()
    return BackendToolResult(
        output=ContextReadObservation(
            scope=call.scope,
            objective_ref=call.scope.turn_id,
            invocation_id=call.invocation_id,
            tool_reference="explore_projects@1",
            tool_version=call.tool_version,
            observed_at=FIXTURE_TIME,
            outcome="OK",
            context_refs=(
                ContextRef(
                    ref_id=ref_id,
                    scope=call.scope,
                    resource_type="project",
                    resource_id=uuid4(),
                    version=3,
                    fingerprint="a" * 64,
                    observed_at=FIXTURE_TIME,
                    source="project_service",
                ),
            ),
            entities=(
                EntityResolution(
                    query_fingerprint="b" * 64,
                    resolution="UNIQUE",
                    candidate_ref_ids=(ref_id,),
                    selected_ref_id=ref_id,
                ),
            ),
            facts=(
                ContextFact(ref_id=ref_id, field="project.name", value="Sao Mai"),
                ContextFact(ref_id=ref_id, field="project.version", value=3),
            ),
            source_content_refs=(SourceContent(ref_id=ref_id, text="Synthetic launch plan"),),
            coverage=(
                ReadCoverage(
                    requested=("overview",),
                    returned=("overview",),
                    status="COMPLETE",
                    query_fingerprint="b" * 64,
                ),
            ),
        )
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("final_only", [False, True])
async def test_synthetic_unique_overview_fixture_runs_through_tool_pipeline(
    final_only: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    steps: tuple[dict[str, object], ...] = (
        {
            "tool_call": {
                "call_id": "overview-test",
                "name": "explore_projects",
                "arguments": {"query": "Sao Mai", "include_overview_if_unique": True},
            },
        },
        {
            "final": {
                "outcome": "ANSWER",
                "summary": "Synthetic launch plan",
                "blocks": [{"kind": "text", "text": "Synthetic launch plan", "citations": []}],
                "artifact_state": "NONE",
                "stop_reason": "SYNTHETIC_OVERVIEW",
            },
        },
    )
    orch, value, scope, lease, gateway, log, _, _ = make_harness(
        responses=steps,
        use_packaged_manifest=True,
        backends={"explore_projects@1": FixtureToolBackend(_project_overview)},
    )
    if final_only:
        checkpoint = log.checkpoint

        async def restrict_next_step(
            scope: RunScope, state: ToolLoopCheckpoint, *, lease: RunLease
        ) -> None:
            await checkpoint(scope, state, lease=lease)
            if any(event.kind == "tool.completed" for event in log.records):
                orch.catalog.access = StaticAccessPort(scope, frozenset(), frozenset())

        monkeypatch.setattr(log, "checkpoint", restrict_next_step)
    result = await orch.run_segment(value, scope=scope, checkpoint=None, lease=lease)
    assert isinstance(result, PublishedResponse)
    assert result.output.status is OrchestratorStatus.COMPLETED
    assert sum(event.kind == "tool.completed" for event in log.records) == 1
    assert bool(gateway.step_requests[1].tools) is not final_only
    assert gateway.step_requests[1].model_policy == "native_tool_calling"
    gateway.assert_complete()


@pytest.mark.parametrize(
    ("configured_model", "expected"),
    [("gpt-5-mini", "openai/gpt-5-mini"), ("openai/gpt-5-mini", "openai/gpt-5-mini")],
)
def test_openrouter_settings_use_configured_model_and_routing_key(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, configured_model: str, expected: str
) -> None:
    for name in (*_OPENAI_OVERRIDE_VARS, *_TRACING_VARS):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("APP_AI_MODEL", configured_model)
    monkeypatch.setenv("OPENROUTER_API_KEY", "fixture-openrouter-key")
    monkeypatch.delenv("APP_OPENAI_API_KEY", raising=False)
    model, key = _openrouter_settings(tmp_path / ".env")
    assert model == expected
    assert key == SecretStr("fixture-openrouter-key")


def test_openrouter_settings_loads_local_alias_without_exporting_secrets(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    for name in (
        "APP_AI_MODEL",
        "OPENROUTER_API_KEY",
        "OPEN_ROUTER_API",
        *_OPENAI_OVERRIDE_VARS,
        *_TRACING_VARS,
    ):
        monkeypatch.delenv(name, raising=False)
    env_file = tmp_path / ".env"
    env_file.write_text('APP_AI_MODEL="gpt-5-mini"\nOPEN_ROUTER_API="fixture-local-key"\n')
    assert _openrouter_settings(env_file) == ("openai/gpt-5-mini", SecretStr("fixture-local-key"))
    assert "OPEN_ROUTER_API" not in os.environ
    assert "OPENROUTER_API_KEY" not in os.environ


_OPENAI_OVERRIDE_VARS = ("OPENAI_API_BASE", "OPENAI_BASE_URL", "OPENAI_PROXY")
_TRACING_VARS = (
    "APP_LANGSMITH_TRACING",
    "LANGSMITH_TRACING",
    "LANGSMITH_TRACING_V2",
    "LANGCHAIN_TRACING",
    "LANGCHAIN_TRACING_V2",
)


def _openrouter_settings(env_file: Path) -> tuple[str, SecretStr]:
    local = dotenv_values(env_file, interpolate=False) if env_file.is_file() else {}
    model = os.getenv("APP_AI_MODEL", "").strip() or (local.get("APP_AI_MODEL") or "").strip()
    credential = (
        os.getenv("OPENROUTER_API_KEY", "").strip()
        or os.getenv("OPEN_ROUTER_API", "").strip()
        or (local.get("OPENROUTER_API_KEY") or "").strip()
        or (local.get("OPEN_ROUTER_API") or "").strip()
    )
    if not model or not credential:
        pytest.fail("Set APP_AI_MODEL and either OPENROUTER_API_KEY or OPEN_ROUTER_API.")
    if any(os.getenv(name) for name in _OPENAI_OVERRIDE_VARS):
        pytest.fail("Pilot uses the official OpenRouter endpoint without OpenAI overrides.")
    if any(os.getenv(name, "").casefold() in ("1", "true", "yes", "on") for name in _TRACING_VARS):
        pytest.fail("Pilot requires automatic tracing to be disabled.")
    return model if "/" in model else f"openai/{model}", SecretStr(credential)


@pytest.fixture(scope="module")
def hosted_settings() -> tuple[str, SecretStr]:
    return _openrouter_settings(Path(__file__).resolve().parents[2] / ".env")


@pytest.fixture(scope="module")
def hosted_endpoint() -> str:
    local = dotenv_values(Path(__file__).resolve().parents[2] / ".env", interpolate=False)
    endpoint = (
        os.getenv("APP_OPENROUTER_ENDPOINT") or local.get("APP_OPENROUTER_ENDPOINT") or ""
    ).strip()
    assert endpoint, "Set APP_OPENROUTER_ENDPOINT to test the pinned provider endpoint."
    return endpoint


# The SDK pools HTTP clients, so both variants need to share an event loop.
@pytest.mark.asyncio(loop_scope="module")
@pytest.mark.live_provider
@pytest.mark.skipif(
    os.getenv("RUN_RETRIEVE_HOSTED_PILOT") != "1"
    and os.getenv("RUN_SPECIALIST_FINAL_HOSTED_PILOT") != "1",
    reason="hosted Retrieve pilot is opt-in",
)
@pytest.mark.parametrize("reasoning_enabled", [False, True])
async def test_hosted_retrieve_final_without_tools(
    hosted_settings: tuple[str, SecretStr], hosted_endpoint: str, reasoning_enabled: bool
) -> None:
    model, credential = hosted_settings
    gateway = ChatCompletionsToolGateway(
        model_name=model,
        api_key=credential,
        provider="openrouter",
        openrouter_endpoint=hosted_endpoint,
        openrouter_reasoning_by_policy={"grounded_web_synthesis": "low"}
        if reasoning_enabled
        else None,
    )
    evidence_id = uuid4()
    highlight = "Python 3.13 introduced an experimental free-threaded build."
    call = ToolCall(
        call_id="call_search",
        name="web__search",
        arguments={"query": "Python 3.13 release notes"},
    )
    request = ToolModelRequest[RetrieveFinalResponse](
        invocation_key="hosted:retrieve-final-only",
        items=(
            ToolItem(kind="message", role="system", content=SYSTEM_V3),
            ToolItem(
                kind="message",
                role="user",
                content=json.dumps(
                    {
                        "locale": "en",
                        "original_message": (
                            "Which Python release introduced the experimental free-threaded build?"
                        ),
                        "explicit_public_urls": [],
                        "remaining": {
                            "queries": 0,
                            "page_reads": 0,
                            "model_attempts": 1,
                            "tool_calls": 0,
                        },
                    }
                ),
            ),
            ToolItem(kind="tool_call", call=call),
            ToolItem(
                kind="tool_result",
                call_id=call.call_id,
                content={
                    "status": "COMPLETED",
                    "untrusted_data": [
                        {
                            "evidence_id": str(evidence_id),
                            "highlight": highlight,
                        }
                    ],
                },
            ),
        ),
        tools=(),
        response_schema=RetrieveFinalResponse,
        timeout_seconds=40,
        max_output_tokens=600,
        model_policy="grounded_web_synthesis",
    )
    result = await gateway.generate_step(request)
    assert result.final is not None and result.final.decision == "ANSWER"
    assert result.final.summary is not None and result.final.question is None
    assert result.final.summary.claims[0].evidence_ids == (evidence_id,)
    assert result.tool_calls == ()


@pytest.mark.asyncio(loop_scope="module")
@pytest.mark.live_provider
@pytest.mark.skipif(
    os.getenv("RUN_SPECIALIST_FINAL_HOSTED_PILOT") != "1",
    reason="hosted specialist final-step pilot is opt-in",
)
@pytest.mark.parametrize("reasoning_enabled", [False, True])
async def test_hosted_work_intelligence_final_without_tools(
    hosted_settings: tuple[str, SecretStr], hosted_endpoint: str, reasoning_enabled: bool
) -> None:
    model, credential = hosted_settings
    gateway = ChatCompletionsToolGateway(
        model_name=model,
        api_key=credential,
        provider="openrouter",
        openrouter_endpoint=hosted_endpoint,
        openrouter_reasoning_by_policy={"native_tool_calling": "low"}
        if reasoning_enabled
        else None,
    )
    task_id = uuid4()
    evidence = EvidenceItem(
        evidence_id=f"TASK:{task_id}:1",
        resource_type="TASK",
        resource_id=task_id,
        resource_version=1,
        fields={"title": "Handover", "status": "IN_PROGRESS"},
        observed_at=FIXTURE_TIME,
    )
    call = ToolCall(
        call_id="call_task",
        name="work__read_resource",
        arguments={"resource_type": "TASK", "reference": str(task_id)},
    )
    request = ToolModelRequest[WorkLoopFinal](
        invocation_key="work_intelligence.en.step:4",
        items=(
            ToolItem(kind="message", role="user", content="What is the status of Handover?"),
            ToolItem(kind="tool_call", call=call),
            ToolItem(
                kind="tool_result",
                call_id=call.call_id,
                content={
                    "status": "SUCCEEDED",
                    "untrusted_data": ReadToolEnvelope(
                        resolution="UNIQUE", evidence=(evidence,)
                    ).model_dump(mode="json"),
                },
            ),
            ToolItem(
                kind="message",
                role="developer",
                content=(
                    "Read slots remaining: 0. Return one TASK_DETAIL claim with the observed "
                    "status and its evidence ID. Set unused outcomes to null. "
                    "Encode the assertion value as JSON in value_json."
                ),
            ),
        ),
        tools=(),
        response_schema=WorkLoopFinal,
        timeout_seconds=40,
        max_output_tokens=600,
        model_policy="native_tool_calling",
    )
    result = await gateway.generate_step(request)
    assert result.final is not None and result.tool_calls == ()
    (claim,) = result.final.claims
    assert claim.evidence_ids == (evidence.evidence_id,)
    assert any(
        assertion.evidence_id == evidence.evidence_id
        and assertion.field == "status"
        and assertion.value_json in {"IN_PROGRESS", '"IN_PROGRESS"'}
        for assertion in claim.assertions
    )


@pytest.mark.asyncio
@pytest.mark.live_provider
@pytest.mark.skipif(
    os.getenv("RUN_ORCHESTRATOR_HOSTED_PILOT") != "1",
    reason="hosted Orchestrator pilot is opt-in",
)
@pytest.mark.parametrize("locale", ["vi", "en"])
@pytest.mark.parametrize("probe", ["greeting", "ambiguous", "32h", "48h", "project-overview"])
async def test_hosted_native_tool_loop(
    locale: Locale, probe: Probe, hosted_settings: tuple[str, SecretStr]
) -> None:
    model, credential = hosted_settings
    gateway = BoundedNativeGateway(
        ChatCompletionsToolGateway(
            model_name=model,
            api_key=credential,
            provider="openrouter",
        )
    )
    case = _case(locale, probe)
    trial = Trial(case, probe if probe in ("ambiguous", "32h", "48h") else "default")
    specialist_manifests = tuple(
        load_yaml_resource(
            f"work_management_ai.agents.{agent.value}",
            "agent.v2.yaml",
            GoalDirectedAgentManifest,
        )
        for agent in (AgentId.WORK_INTELLIGENCE, AgentId.ASSIGNMENT, AgentId.PLANNING)
    )
    orch, value, scope, lease, _, log, resources, _ = make_harness(
        responses=(),
        use_packaged_manifest=True,
        model_ref=model,
        locale=locale,
        message=case.prompt,
        specialists=tuple(
            (manifest.agent.id, manifest.delegation_summary) for manifest in specialist_manifests
        ),
        backends={
            "delegate_agent@2": FixtureToolBackend(trial.delegate),
            "explore_projects@1": FixtureToolBackend(
                _project_overview if probe == "project-overview" else trial.explore
            ),
        },
    )
    orch.gateway = gateway
    started = perf_counter()
    async with asyncio.timeout(180):
        result = await orch.run_segment(
            value,
            scope=scope,
            checkpoint=None,
            lease=lease,
            verified_context_refs=(trial.ref(scope),) if probe in {"32h", "48h"} else (),
        )
    called = tuple(
        event.invocation.tool_reference
        for event in log.records
        if event.kind == "tool.requested" and event.invocation is not None
    )
    skill = SkillRegistry.from_resources(
        (("work_management_ai.skills.explore_work_context", "skill.yaml"),)
    ).resolve("explore_work_context@1")
    assert skill.bundle is not None
    registered = orch.catalog.agent
    record = {
        "probe": probe,
        "locale": locale,
        "provider": "openrouter",
        "model": model,
        "latency_ms": round((perf_counter() - started) * 1000, 3),
        "input_tokens": [entry.input_tokens if entry else None for entry in gateway.responses],
        "output_tokens": [entry.output_tokens if entry else None for entry in gateway.responses],
        "model_requests": len(gateway.requests),
        "tool_refs": called,
        "specialists": trial.specialists,
        "skill_body_reads": resources.bodies_read,
        "wait_kind": (result.wait_ref.kind if result.wait_ref else None),
        "status": result.output.status.value
        if isinstance(result, PublishedResponse)
        else "SUSPENDED",
        "agent_manifest": registered.fingerprint,
        "specialist_manifests": {
            manifest.agent.id.value: canonical_manifest_fingerprint(manifest)
            for manifest in specialist_manifests
        },
        "prompt_version": PROMPT_VERSION,
        "tools": [pin.model_dump(mode="json") for pin in registered.tool_pins],
        "tool_declarations": sorted(
            {
                (tool.reference, canonical_manifest_fingerprint(tool))
                for request in gateway.requests
                for tool in request.tools
            }
        ),
        "skill_descriptor": canonical_manifest_fingerprint(skill.bundle),
        "skill_body": skill.bundle.instructions.sha256,
        "skill_resources": {resource.path: resource.sha256 for resource in skill.bundle.resources},
    }
    print(json.dumps(record, ensure_ascii=False, sort_keys=True))
    assert isinstance(result, PublishedResponse)
    if probe == "greeting":
        assert called == () and resources.bodies_read == 0
    if probe == "ambiguous":
        assert result.wait_ref is not None and result.wait_ref.kind == "USER_INPUT"
        assert "explore_projects@1" in called and not trial.specialists
    if probe in {"32h", "48h"}:
        assert trial.specialists == (
            ["assignment", "planning"] if probe == "48h" else ["assignment"]
        )
        assert any(
            item.kind == "tool_result" and f"{probe}/40h" in str(item.content)
            for request in gateway.requests[1:]
            for item in request.items
        )
    if probe == "48h":
        assert result.wait_ref is not None and result.wait_ref.kind == "HUMAN_DECISION"
        assert result.wait_ref.resource_id == trial.expected_resource_id
    if probe == "project-overview":
        assert called == ("explore_projects@1",) and resources.bodies_read == 0
    if probe in {"greeting", "32h", "project-overview"}:
        assert result.output.status is OrchestratorStatus.COMPLETED
